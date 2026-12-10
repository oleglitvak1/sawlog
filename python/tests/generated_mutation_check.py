"""Generated mutants with a ratchet: no survivor may be unexplained.

    cd python && python3 -m tests.generated_mutation_check [--sample N --seed S] [-j N]

Generates mutants of the oracle (tests/mutant_generator.py), runs each in a temp copy
with the suite (failfast, in parallel, via tests/mutation_check.py) and sorts them into
killed and survived.  The ledger (tests/mutation_equivalents.json) lists the survivors
that were triaged as equivalent, each with a reason.  Exit code 1 if:
  - a mutant survives that is not in the ledger,
  - a ledger entry no longer survives (a test now kills it: delete the entry),
  - a ledger entry no longer exists (its line moved or the code changed: re-triage),
  - a mutant could not be run (error).
With --sample only the sampled mutants run, so only they can survive or be killed;
"no longer exists" is still checked against the full set.  A survivor that is a real
gap is never added to the ledger: write the test (or sweep) that kills the class.

Ledger format: {"version": 1, "equivalents": [{"id": ..., "reason": ..., ...}]}.  Extra
fields (file, line, operator, replacement) are for the human reader; only `id` and
`reason` are read.
"""
import argparse
import json
import random
import sys
import time
from dataclasses import dataclass, field
from pathlib import Path

from tests import mutant_generator
from tests import mutation_check as mc

DEFAULT_FILES = ("sawlog_ref/analyzer.py",)
DEFAULT_LEDGER = Path(__file__).resolve().parent / "mutation_equivalents.json"
# A hanging mutant (an endless loop) counts as killed, so keep the limit well above one
# suite run (about 10 s on a slow runner) but far below the catalogue's 600 s.
DEFAULT_TIMEOUT = 60
# Modules that kill the most mutants cheapest go first and the slow fuzz last, so a kill (failfast)
# usually stops within a second.  Every test module still runs for a survivor.
FAST_FIRST = ("test_lines", "test_report", "test_normalize", "test_cli")
SLOW_LAST = ("test_fuzz",)


def suite_command(root):
    """`python -m unittest -f <every tests/test_*.py module, fast ones first>`."""
    names = sorted(p.stem for p in (Path(root) / "tests").glob("test_*.py"))
    def rank(n):
        return (0, FAST_FIRST.index(n)) if n in FAST_FIRST else (2, 0) if n in SLOW_LAST else (1, 0)
    return (sys.executable, "-m", "unittest", "-f") + tuple("tests." + n for n in sorted(names, key=lambda n: (rank(n), n)))


def load_ledger(path):
    """Return {id: entry}.  A missing file is an empty ledger; a malformed one is an error."""
    path = Path(path)
    if not path.exists():
        return {}
    try:
        data = json.loads(path.read_text(encoding="utf-8"))
    except ValueError as e:
        raise ValueError("%s: not valid JSON: %s" % (path, e)) from e
    if not isinstance(data, dict) or data.get("version") != 1 or not isinstance(data.get("equivalents"), list):
        raise ValueError('%s: expected {"version": 1, "equivalents": [...]}' % path)
    out = {}
    for e in data["equivalents"]:
        if not isinstance(e, dict) or not isinstance(e.get("id"), str) or not e["id"]:
            raise ValueError("%s: entry without an id: %r" % (path, e))
        if not isinstance(e.get("reason"), str) or not e["reason"].strip():
            raise ValueError("%s: entry %s has no reason" % (path, e["id"]))
        if e["id"] in out:
            raise ValueError("%s: duplicate id %s" % (path, e["id"]))
        out[e["id"]] = e
    return out


def select(mutants, sample, seed):
    """All mutants, or a reproducible random sample of `sample` of them."""
    mutants = list(mutants)
    if sample is None or sample >= len(mutants):
        return mutants
    pool = sorted(mutants, key=lambda m: m.id)  # a fixed order, so the seed alone decides
    return sorted(random.Random(seed).sample(pool, sample), key=lambda m: (m.file, m.line, m.id))


def ratchet(universe, results, ledger):
    """Problems (a list of text lines) between the run's results and the ledger.

    universe: ids of every generated mutant.  results: {id: Result} of those that ran.
    """
    problems = []
    for mid in sorted(results):
        r = results[mid]
        if r.status == "error":
            problems.append("error: %s could not be run: %s" % (mid, r.detail))
        elif r.status == "survived" and mid not in ledger:
            problems.append("unknown survivor: %s is not in the ledger (write the test that kills it, "
                            "or triage it as equivalent with a reason)" % mid)
    for mid in sorted(ledger):
        if mid not in universe:
            problems.append("stale ledger entry: %s no longer exists (the code changed; re-triage)" % mid)
        elif mid in results and results[mid].status == "killed":
            problems.append("stale ledger entry: %s no longer survives (a test kills it now; delete the entry)" % mid)
    return problems


@dataclass
class Outcome:
    results: dict
    problems: list
    text: str
    baseline_ok: bool = True
    universe: int = 0
    ledger_size: int = 0
    mutants: dict = field(default_factory=dict)

    def exit_code(self):
        return 0 if self.baseline_ok and not self.problems else 1


def check(root, files, ledger_path, sample, seed, jobs=None, timeout=DEFAULT_TIMEOUT, cmd=None, only=None):
    ledger = load_ledger(ledger_path)
    everything = mutant_generator.generate(root, files)
    universe = {m.id for m in everything}
    chosen = select([m for m in everything if only is None or only in m.id], sample, seed)
    t0 = time.monotonic()
    report = mc.evaluate(root, chosen, [], cmd or suite_command(root), jobs, timeout)
    if not report.baseline_ok:
        text = mc.format_report(report)
        return Outcome({}, [text], text, False, len(universe), len(ledger))
    results = {r.id: r for r in report.results}
    problems = ratchet(universe, results, ledger)
    by_id = {m.id: m for m in chosen}
    survivors = [r for r in report.results if r.status == "survived"]
    killed = sum(r.status == "killed" for r in report.results)
    how = "sample of %d, seed %s" % (sample, seed) if sample is not None and sample < len(everything) else \
        "filtered by -k %s" % only if only is not None else "all"
    lines = ["generated mutants: %d in total, %d run (%s), %d killed, %d survived (%d in the ledger), %d ledger entries"
             % (len(everything), len(chosen), how,
                killed, len(survivors), sum(r.id in ledger for r in survivors), len(ledger))]
    ops = {}
    for m in chosen:
        ops[m.operator] = ops.get(m.operator, 0) + 1
    lines.append("by operator: " + ", ".join("%s %d" % kv for kv in sorted(ops.items())))
    unknown = [r for r in survivors if r.id not in ledger]
    if unknown:
        lines.append("")
        lines.append("Survivors not in the ledger:")
        for r in unknown:
            lines.append("  %s\n      %s" % (r.id, by_id[r.id].reason))
    known = [r for r in survivors if r.id in ledger]
    if known:
        lines.append("")
        lines.append("Survivors in the ledger (equivalent, with reasons):")
        for r in known:
            lines.append("  %s: %s" % (r.id, ledger[r.id]["reason"]))
    if problems:
        lines.append("")
        lines += problems
    lines.append("")
    lines.append("FAIL: %d problem(s)" % len(problems) if problems else "OK")
    lines.append("(wall time %.0fs)" % (time.monotonic() - t0))
    return Outcome(results, problems, "\n".join(lines), True, len(universe), len(ledger), by_id)


def main(argv=None, root=None, files=DEFAULT_FILES):
    ap = argparse.ArgumentParser(prog="python -m tests.generated_mutation_check", description=__doc__.split("\n")[0])
    ap.add_argument("--sample", type=int, default=None, metavar="N", help="run N random mutants instead of all")
    ap.add_argument("--seed", type=int, default=0, help="seed for --sample (default 0)")
    ap.add_argument("-j", "--jobs", type=int, default=None, help="parallel mutants (default: CPU count)")
    ap.add_argument("-k", metavar="SUBSTRING", help="only mutants whose id contains this text")
    ap.add_argument("--timeout", type=int, default=DEFAULT_TIMEOUT, help="seconds per suite run")
    ap.add_argument("--ledger", default=str(DEFAULT_LEDGER), help="the equivalents ledger (JSON)")
    ap.add_argument("--list", action="store_true", help="only count the generated mutants per operator")
    args = ap.parse_args(argv)
    root = root or mc.DEFAULT_ROOT
    if args.list:
        ops = {}
        for m in mutant_generator.generate(root, files):
            ops[m.operator] = ops.get(m.operator, 0) + 1
        for k, v in sorted(ops.items()):
            print("%-20s %d" % (k, v))
        print("%-20s %d" % ("total", sum(ops.values())))
        return 0
    out = check(root, files, args.ledger, args.sample, args.seed, args.jobs, args.timeout, only=args.k)
    print(out.text)
    return out.exit_code()


if __name__ == "__main__":
    sys.exit(main())
