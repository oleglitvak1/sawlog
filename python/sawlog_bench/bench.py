"""The benchmark harness (design doc step 2, sections 4 to 6).

    python3 -m sawlog_bench.bench [--sizes tiny,small,...] [--seed N] [--repeat N]
                                  [--impl NAME=TEMPLATE ...] [--only NAME ...]
                                  [--baseline NAME ...] [--no-baselines]
                                  [--published] [--note TEXT] [--out DIR] [--data-dir DIR] [--timeout SECONDS]

Exit codes: 0 ok, 1 a timed run gave a wrong answer, 2 usage or I/O error, 3 something failed to run,
4 --published refused.  Progress goes to stderr; stdout is the report, which starts and ends with the banner.
"""
import argparse
import datetime
import os
import re
import shutil
import sys
import tempfile
from pathlib import Path

from sawlog_bench import impls, machine, record, runner, stats, suite

DEFAULT_OUT = impls.PYDIR.parent / "data" / "bench"
DEFAULT_REPEAT = {"tiny": 7, "small": 7, "medium": 5, "large": 3}
OTHER_SIZE_REPEAT = 5
SIZE_RE = re.compile(r"^(tiny|small|medium|large|\d+(KB|MB|GB))$")
STARTUP_RUNS = 3
FLOOR_MARGIN = 1 << 20  # a reading this close to the harness floor is not told apart from it


class UsageError(Exception):
    pass


def repeat_for(size, override):
    return override if override else DEFAULT_REPEAT.get(size, OTHER_SIZE_REPEAT)


def runs_for(impl, size, repeat):
    """(timed runs, whether there is a warm-up).  A slow implementation runs once at large, with no warm-up."""
    if impl.slow and size == "large":
        return 1, False
    return repeat, True


def rotated(items, r):
    k = r % len(items) if items else 0
    return items[k:] + items[:k]


def positive_int(s):
    v = int(s)
    if v <= 0:
        raise argparse.ArgumentTypeError("must be positive")
    return v


def positive_float(s):
    v = float(s)
    if v <= 0:
        raise argparse.ArgumentTypeError("must be positive")
    return v


def build_parser():
    p = argparse.ArgumentParser(prog="python3 -m sawlog_bench.bench", description="Time implementations and baselines.")
    p.add_argument("--sizes", default="small", help="comma list of tiny, small, medium, large, or N KB/MB/GB (default small)")
    p.add_argument("--seed", type=int, default=42)
    p.add_argument("--repeat", type=positive_int, help="timed runs per implementation (default 7, 5 or 3 by size)")
    p.add_argument("--impl", action="append", default=[], metavar="NAME=TEMPLATE")
    p.add_argument("--only", nargs="+", metavar="NAME", help="time only these; the first is the reference")
    p.add_argument("--baseline", nargs="+", metavar="NAME", help="time only these baselines")
    p.add_argument("--rival", action="append", default=[], metavar="NAME=TEMPLATE",
                   help="add a tool that does less or other work (lnav, angle-grinder, ...): timed, not answer-checked")
    p.add_argument("--no-baselines", action="store_true")
    p.add_argument("--published", action="store_true", help="a benchmark for the write-up; refused unless every gate holds")
    p.add_argument("--note", help="the conditions of the run, in your own words (required with --published)")
    p.add_argument("--out", default=str(DEFAULT_OUT), metavar="DIR")
    p.add_argument("--data-dir", default=str(suite.PYDIR.parent / "data"), metavar="DIR")
    p.add_argument("--timeout", type=positive_float, default=3600, metavar="SECONDS")
    return p


def utc_now():
    return datetime.datetime.now(datetime.timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")


class Entry:
    """What one implementation did on one input."""

    def __init__(self, impl):
        self.impl, self.runs, self.warm_hash, self.failure = impl, [], None, None

    def hashes(self):
        return ([self.warm_hash] if self.warm_hash else []) + [r["sha256"] for r in self.runs]


def run_once(entry, path, tmp, timeout, log):
    ex = impls.execute(entry.impl, path, os.path.join(tmp, entry.impl.name + ".out"), timeout)
    if ex.why:
        entry.failure = ex.why
        log("FAILED %s: %s" % (entry.impl.name, ex.why))
        return None
    return ex


def bench_input(path, size, chosen, baseline_list, repeat, timeout, tmp, log):
    entries = [Entry(i) for i in chosen + baseline_list]
    ref = entries[0]
    ref_hash = None
    plan = {id(e): runs_for(e.impl, size, repeat) for e in entries}
    for e in entries:
        if plan[id(e)][1]:
            log("warm-up %s" % e.impl.name)
            ex = run_once(e, path, tmp, timeout, log)
            if ex:
                e.warm_hash = ex.sha256
    if ref.failure is None and ref.warm_hash:
        ref_hash = ref.warm_hash
    for r in range(max(n for n, _ in plan.values())):
        active = [e for e in entries if e.failure is None and r < plan[id(e)][0]]
        for e in rotated(active, r):
            log("run %d/%d %s" % (r + 1, plan[id(e)][0], e.impl.name))
            ex = run_once(e, path, tmp, timeout, log)
            if ex:
                e.runs.append({"wall": ex.result.wall, "cpu": ex.result.user + ex.result.system,
                               "rss": ex.result.maxrss, "floor": ex.result.floor, "sha256": ex.sha256})
                if ref_hash is None and e is ref:
                    ref_hash = ex.sha256
    return entries, ref_hash


def entry_record(e, ref_hash, nbytes, startup):
    impl = e.impl
    base = {"name": impl.name, "class": impl.klass, "answer_checked": impl.answer_checked}
    if e.failure or not e.runs:
        return dict(base, skipped="failed: %s" % e.failure, failed=True)
    walls = [r["wall"] for r in e.runs]
    s = stats.summarize(walls)
    ok = None  # nothing to check against when the reference itself failed
    if impl.answer_checked and ref_hash is not None:
        ok = all(h == ref_hash for h in e.hashes())
    return dict(base, runs=len(walls), wall_times=walls, stats=s,
                cpu_seconds=stats.summarize([r["cpu"] for r in e.runs])["median"],
                peak_rss_bytes=max(r["rss"] for r in e.runs), rss_floor_bytes=max(r["floor"] for r in e.runs),
                rss_exact=max(r["rss"] for r in e.runs) > max(r["floor"] for r in e.runs) + FLOOR_MARGIN,
                startup_seconds=startup,
                report_sha256=e.hashes()[0] if impl.answer_checked else None, answer_ok=ok,
                mb_per_s=stats.mb_per_s(nbytes, s["median"]))


def startup_estimate(impl, tiny_path, tmp, timeout):
    times = []
    for _ in range(STARTUP_RUNS):
        ex = impls.execute(impl, tiny_path, os.path.join(tmp, impl.name + ".startup"), timeout)
        if ex.why:
            return None
        times.append(ex.result.wall)
    return stats.summarize(times)["median"]


def main(argv=None, out=None, src=None, code=None):
    out = out or sys.stdout
    args = build_parser().parse_args(argv)

    def log(msg):
        print("bench: " + msg, file=sys.stderr)

    try:
        sizes = [s for s in args.sizes.split(",") if s]
        bad = [s for s in sizes if not SIZE_RE.match(s)]
        if not sizes or bad:
            raise UsageError("unknown size %s (tiny, small, medium, large, or N KB/MB/GB)" % (bad or [args.sizes])[0])
        extra = [impls.parse_impl(s) for s in args.impl]
        chosen = impls.select(impls.with_extra(impls.builtin(), extra), args.only)
        all_baselines = impls.baselines()
        if args.no_baselines:
            wanted = []
        else:
            wanted = impls.select(all_baselines, args.baseline)
        rivals = [impls.parse_rival(r) for r in args.rival]
        for r in rivals:
            absent = impls.missing_tools(r)
            if absent:
                raise UsageError("rival %s: %s not found on PATH" % (r.name, ", ".join(absent)))
        wanted = wanted + rivals
        impls.with_extra(chosen, wanted)  # the names must not clash
    except (ValueError, UsageError) as e:
        print("bench: %s" % e, file=sys.stderr)
        return 2
    src = src or machine.real_sources()
    code = code or machine.code_facts(impls.PYDIR.parent, Path(__file__).resolve().parent, src)
    kind = "published" if args.published else "smoke"
    repeats = {s: repeat_for(s, args.repeat) for s in sizes}
    if args.published:
        problems = machine.published_problems(src, code, repeats, args.note)
        if problems:
            for p in problems:
                print("bench: published run refused: %s" % p, file=sys.stderr)
            return 4

    out_dir, data_dir = Path(args.out), Path(args.data_dir)
    try:
        out_dir.mkdir(parents=True, exist_ok=True)
    except OSError as e:
        print("bench: cannot use the output directory: %s" % e, file=sys.stderr)
        return 2
    mach = machine.collect(src, tools=sorted({t for b in wanted for t in b.tools}))
    started = utc_now()
    inputs, results, failures = [], [], []
    wrong = False
    baseline_skips = {b.name: machine_missing for b in wanted if (machine_missing := impls.missing_tools(b))}
    runnable_baselines = [b for b in wanted if b.name not in baseline_skips]
    tmp = tempfile.mkdtemp(prefix=".tmp-", dir=out_dir)
    try:
        tiny = suite.ensure(suite.GenSpec(args.seed, "tiny", False, False), data_dir)
        log("startup estimates on %s" % tiny.name)
        startups = {i.name: startup_estimate(i, str(tiny), tmp, args.timeout) for i in chosen}
        for size in sizes:
            path = suite.ensure(suite.GenSpec(args.seed, size, False, False), data_dir)
            nbytes = path.stat().st_size
            inputs.append({"name": path.name, "bytes": nbytes, "sha256": runner.hash_file(path), "seed": args.seed, "size": size,
                           "flags": {"clean": False, "no_final_newline": False}})
            log("input %s (%d bytes)" % (path.name, nbytes))
            entries, ref_hash = bench_input(str(path), size, chosen, runnable_baselines, repeats[size], args.timeout, tmp, log)
            recs = [entry_record(e, ref_hash, nbytes, startups.get(e.impl.name)) for e in entries]
            for b in wanted:
                if b.name in baseline_skips:
                    recs.append({"name": b.name, "class": b.klass, "answer_checked": b.answer_checked,
                                 "skipped": "not installed: " + ", ".join(baseline_skips[b.name])})
            for e, r in zip(entries, recs, strict=False):
                if e.failure:
                    failures.append("FAILED   %s on %s: %s" % (e.impl.name, path.name, e.failure))
                elif r.get("answer_ok") is False:
                    wrong = True
                    failures.append("WRONG ANSWER   %s on %s: its report differs from %s" % (e.impl.name, path.name, chosen[0].name))
            results.append({"input": path.name, "impls": recs})
    except (suite.SuiteError, OSError) as e:
        print("bench: %s" % e, file=sys.stderr)
        return 2
    finally:
        shutil.rmtree(tmp, ignore_errors=True)
    load = src.loadavg()
    mach["load_after"] = list(load) if load else None
    if kind == "published" and (wrong or failures):
        kind = "smoke"
        log("a run was wrong or failed: no published record is written, this is saved as a smoke record")
    rec = {
        "schema_version": record.SCHEMA_VERSION, "kind": kind, "started_utc": started, "finished_utc": utc_now(),
        "banner": record.banner(kind, mach, code), "code": code, "machine": mach,
        "params": {"sizes": sizes, "seed": args.seed, "repeat": repeats, "note": args.note, "timeout": args.timeout,
                   "implementations": {i.name: i.template for i in chosen},
                   "baselines": [b.name for b in wanted]},
        "inputs": inputs, "results": results, "failures": failures,
    }
    stem = record.file_stem(rec)
    (out_dir / (stem + ".json")).write_bytes(record.to_json_bytes(rec))
    text = record.render_markdown(rec)
    (out_dir / (stem + ".md")).write_text(text, encoding="utf-8")
    out.write(text)
    log("record written to %s" % (out_dir / (stem + ".json")))
    return 3 if any(f.startswith("FAILED") for f in failures) else 1 if wrong else 0


if __name__ == "__main__":
    sys.exit(main())
