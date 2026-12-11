"""Generated mutants with a ratchet: no survivor may be unexplained.

    cd python && python3 -m tests.generated_mutation_check [--sample N --seed S | --shard I/N] [-j N]

Generates mutants of the oracle (tests/mutant_generator.py), runs each in a temp copy
with the suite (failfast, in parallel, via tests/mutation_check.py) and sorts them into
killed and survived.  The ledger (tests/mutation_equivalents.json) lists the survivors
that were triaged as equivalent, each with a reason.  Exit code 1 if:
  - a mutant survives that is not in the ledger,
  - a ledger entry no longer survives (a test now kills it: delete the entry),
  - a ledger entry no longer exists (its line moved or the code changed: re-triage),
  - a mutant could not be run (error).
With --sample, or --shard I/N (the I-th of N equal parts, for parallel CI jobs), only those
mutants run, so only they can survive or be killed; "no longer exists" is still checked against the
full set.  A survivor that is a real
gap is never added to the ledger: write the test (or sweep) that kills the class.

Ledger format: {"version": 1, "equivalents": [{"id": ..., "reason": ..., ...}]}.  The check reads
only `id` and `reason`.  The other fields (file, line, operator, replacement, replacement_hash,
line_text, column) are written by `--rekey`, which uses them to carry a reason to the same mutant
when a code change moved its line (ids contain the line number).
"""
import argparse
import hashlib
import json
import random
import sys
import time
from dataclasses import dataclass, field
from pathlib import Path

from tests import mutant_generator
from tests import mutation_check as mc

DEFAULT_ROOT = Path(__file__).resolve().parent.parent  # the python/ directory
REPO_ROOT = DEFAULT_ROOT.parent
# A hanging mutant (an endless loop) counts as killed, so keep the limit well above one
# suite run but far below the catalogue's 600 s.  A surviving mutant runs every test: about 13 s on a
# 4-core sandbox and about 2.5 times that on a CI runner with four runs at once (the generator's tests
# are most of it), and a run that hits the limit looks killed, which makes a ledger entry look stale.
DEFAULT_TIMEOUT = 150
# Modules that kill the most mutants cheapest go first and the slow fuzz last, so a kill (failfast)
# usually stops within a second.  Every test module still runs for a survivor.
FAST_FIRST = ("test_lines", "test_report", "test_normalize", "test_cli")
SLOW_LAST = ("test_fuzz",)


def module_command(modules, chdir=None):
    """Run these test modules failfast with the self-skip of the tooling tests switched off.

    The tests of the tools skip themselves inside a mutation run (SAWLOG_IN_MUTATION_RUN), because
    a mutant of the analyzer need not run them.  When the tools are what is mutated they must run.
    """
    lines = ["import os, sys, unittest", "os.environ.pop(%r, None)" % mc.IN_MUTATION_RUN]
    if chdir:
        lines.append("os.chdir(%r)" % chdir)
    lines.append("unittest.main(module=None, argv=['unittest', '-f'] + sys.argv[1:])")
    code = "\n".join(lines) + "\n"
    return (sys.executable, "-c", code) + tuple(modules)


def suite_command(root):
    """`python -m unittest -f <every tests/test_*.py module, fast ones first>`."""
    names = sorted(p.stem for p in (Path(root) / "tests").glob("test_*.py"))
    def rank(n):
        return (0, FAST_FIRST.index(n)) if n in FAST_FIRST else (2, 0) if n in SLOW_LAST else (1, 0)
    return (sys.executable, "-m", "unittest", "-f") + tuple("tests." + n for n in sorted(names, key=lambda n: (rank(n), n)))


@dataclass(frozen=True)
class Target:
    """What to mutate and how to tell: files under `root`, the suite to run, a ledger of equivalents."""
    root: Path
    files: tuple
    ledger: Path
    timeout: int
    command: object = None  # None: the oracle's suite_command(root)
    memory_limit: int = mc.MEMORY_LIMIT_BYTES  # address space per suite run

    def cmd(self):
        return self.command if self.command is not None else suite_command(self.root)


# The tools' own tests, quick classes first and the ones that start nested runs (seconds each) last,
# so a kill stops early.  A test checks that this names every class.
TOOLS_TEST_ORDER = ["tests.test_mutation_check"] + ["tests.test_generated_mutation." + c for c in (
    "GeneratorTests", "Helpers", "PatternTokens", "ClassMembers", "Ratchet", "LedgerFile", "Selection",
    "Rekey", "SuiteCommand", "Targets", "EndToEnd")]

# The comparison and benchmark tools (python/sawlog_bench/), against their own tests, which start real
# processes: quick modules first, the ones that run the whole harness last.  A test checks that this names every module.
BENCH_TEST_ORDER = ["tests.test_bench_" + n for n in (
    "diff", "machine", "record", "impls", "stats_runner", "compare", "triage_compare", "bench", "triage_bench", "triage_misc")]
BENCH_FILES = tuple("python/sawlog_bench/%s.py" % n for n in (
    "bench", "compare", "diff", "impls", "machine", "record", "runner", "stats", "suite"))

TESTS = DEFAULT_ROOT / "tests"
TARGETS = {
    # The oracle: its suite, failfast, fast modules first.  A suite run is a few seconds.
    "oracle": Target(DEFAULT_ROOT, ("sawlog_ref/analyzer.py",), TESTS / "mutation_equivalents.json", DEFAULT_TIMEOUT),
    # The repo rules script, against its own tests.
    "scripts": Target(REPO_ROOT, ("scripts/check_rules.py",), TESTS / "mutation_equivalents_scripts.json", 120,
                      (sys.executable, "-m", "unittest", "discover", "-s", "scripts", "-f"),
                      2 * 1024 ** 3),  # its tests run git, which fails under 1 GiB
    # The mutation tooling, against its own tests (which run nested mutation runs, so about 20 s
    # when idle), from a copy of the whole repo because those tests look at it.  A timeout counts
    # as a kill, so the limit is generous.  Only mutation_check.py so far (317 mutants, 17 equivalents,
    # 13 minutes on 4 cores in a sandbox): the other two tool files have 40% survivors in a first
    # sample and a suite that takes a minute per survivor, so they wait for their own triage.
    "tools": Target(REPO_ROOT, ("python/tests/mutation_check.py",),
                    TESTS / "mutation_equivalents_tools.json", 300,
                    module_command(TOOLS_TEST_ORDER, chdir="python"),
                    4 * 1024 ** 3),  # its tests start runs with up to 3 GiB; an unprivileged child cannot exceed its parent's limit
    # The comparison check and the benchmark harness, against their own tests (step 2).  Their tests start
    # processes and one allocates 300 MB in a child, so the address-space limit is higher than the default.
    # From a copy of the whole repo, because some tests read the design doc.
    "bench": Target(REPO_ROOT, BENCH_FILES, TESTS / "mutation_equivalents_bench.json", 300,
                    module_command(BENCH_TEST_ORDER, chdir="python"), 3 * 1024 ** 3),
}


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


def parse_shard(text):
    """'I/N' to (I, N) with 1 <= I <= N, else ValueError."""
    parts = text.split("/")
    if len(parts) != 2 or not all(p.isdigit() for p in parts):
        raise ValueError("a shard looks like I/N, for example 2/4")
    i, n = int(parts[0]), int(parts[1])
    if not 1 <= i <= n:
        raise ValueError("a shard I/N needs 1 <= I <= N")
    return i, n


def select(mutants, sample, seed, shard=None):
    """All mutants, a reproducible random sample of `sample`, or the I-th of N equal shards."""
    mutants = list(mutants)
    if shard is not None:
        if sample is not None:
            raise ValueError("--shard and --sample cannot be combined")
        i, n = shard
        pool = sorted(mutants, key=lambda m: m.id)  # a fixed order: the shards depend on the ids only
        return sorted(pool[i - 1::n], key=lambda m: (m.file, m.line, m.id))
    if sample is None or sample >= len(mutants):
        return mutants
    pool = sorted(mutants, key=lambda m: m.id)  # a fixed order, so the seed alone decides
    return sorted(random.Random(seed).sample(pool, sample), key=lambda m: (m.file, m.line, m.id))


def _recorded(entry):
    """The code an entry recorded under its id: line text, column and (if known) the scope."""
    return tuple(entry[f] for f in ("line_text", "column", "scope") if f in entry)


def ratchet(universe, results, ledger, texts=None):
    """Problems (a list of text lines) between the run's results and the ledger.

    universe: ids of every generated mutant.  results: {id: Result} of those that ran.
    texts: {id: (source line, column, scope)} of every generated mutant; an entry that recorded its
    line text and column must still find the same code under its id.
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
            problems.append("stale ledger entry: %s no longer exists (the code changed: run --rekey to carry "
                            "reasons over to moved mutants, then re-triage what is left)" % mid)
        elif texts and "line_text" in ledger[mid] and "column" in ledger[mid] \
                and _recorded(ledger[mid]) != (texts.get(mid) or ())[:len(_recorded(ledger[mid]))]:
            problems.append("stale ledger entry: %s has other code under its id now (the code under this id changed: "
                            "re-triage, or run --rekey if lines only moved)" % mid)
        elif mid in results and results[mid].status == "killed":
            problems.append("stale ledger entry: %s no longer survives (a test kills it now; delete the entry)" % mid)
    return problems


def _digest(text):
    return hashlib.sha1(text.encode("utf-8", "surrogateescape")).hexdigest()[:12]


def _fields_of(m):
    return (m.file, m.operator, _digest(m.replacement), m.source_line, m.column, m.scope)


_FIELDS = ("file", "operator", "replacement_hash", "line_text", "column", "scope")


def rekey(root, files, ledger_path):
    """Carry ledger reasons over to mutants whose line numbers moved.  Returns a summary text.

    The aim is that a reason never ends up on other code, so it is conservative.  An entry that
    lacks descriptive fields but whose id exists gets them filled in.  Entries and mutants are
    then grouped by (file, operator, replacement hash, source line, column, enclosing function or
    class), which an insertion of lines elsewhere does not change.  A group with as many entries
    as mutants is paired in line order, but only if the entries share one reason (identical-looking
    lines with different reasons could be swapped).  Otherwise one stale entry and one free mutant
    are paired.  A move onto the id of an entry that is not moving is refused.  Everything else is
    left as it is and counted as ambiguous or unmatched.  A reason is never invented.
    """
    ledger_path = Path(ledger_path)
    ledger = load_ledger(ledger_path)
    mutants = mutant_generator.generate(root, files)
    by_id = {m.id: m for m in mutants}
    entries = {}
    for mid, e in ledger.items():
        e = dict(e)
        m = by_id.get(mid)
        if m is not None and not all(f in e for f in _FIELDS):
            e.update(file=m.file, line=m.line, operator=m.operator, replacement=m.replacement[:80],
                     replacement_hash=_digest(m.replacement), line_text=m.source_line, column=m.column,
                     scope=m.scope)
        entries[mid] = e

    def group(items, get):
        out = {}
        for item in items:
            out.setdefault(get(item), []).append(item)
        return out

    ent_groups = group([e for e in entries.values() if all(f in e for f in _FIELDS)],
                       lambda e: tuple(e[f] for f in _FIELDS))
    mut_groups = group(mutants, _fields_of)
    moves = []  # (entry, mutant, paired by line order)
    ambiguous = set()  # ids of entries left alone because the match was not unique
    for k, es in ent_groups.items():
        ms = sorted(mut_groups.get(k, []), key=lambda m: m.line)
        es = sorted(es, key=lambda e: e.get("line", 0))
        if len(es) == len(ms):
            pairs = [(e, m, len(es) > 1) for e, m in zip(es, ms, strict=True) if e["id"] != m.id]
            if len(es) > 1 and len({e["reason"] for e in es}) > 1:
                ambiguous.update(e["id"] for e, _, _ in pairs)  # identical-looking lines, different reasons: could swap
                continue
        else:
            stale = [e for e in es if e["id"] not in by_id]
            free = [m for m in ms if m.id not in entries]
            if len(stale) == 1 and len(free) == 1:
                pairs = [(stale[0], free[0], False)]
            else:
                if free:
                    ambiguous.update(e["id"] for e in stale)
                continue
        moves += pairs
    # A new id may equal the old id of an entry that moves too (fine: all moves apply at once) or of
    # one that does not (refused: it would overwrite that entry).  A refused entry does not move, so
    # that can refuse further moves: repeat until nothing changes.
    refused = set()  # ids of entries whose move was refused
    while True:
        moving = {e["id"] for e, _, _ in moves}
        bad = [mv for mv in moves if mv[1].id in entries and mv[1].id not in moving]
        if not bad:
            break
        refused.update(e["id"] for e, _, _ in bad)
        moves = [mv for mv in moves if mv not in bad]
    for e, _, _ in moves:
        entries.pop(e["id"])
    for e, m, _ in moves:
        e.update(id=m.id, line=m.line)
        entries[m.id] = e
    unmatched = sum(1 for mid, e in entries.items()
                    if (mid not in by_id or tuple(e.get(f) for f in _FIELDS) != _entry_key(by_id[mid]))
                    and mid not in ambiguous and mid not in refused)
    ordered = sorted(entries.values(), key=lambda e: (e.get("file", ""), e.get("line", 0), e["id"]))
    ledger_path.write_text(json.dumps({"version": 1, "equivalents": ordered}, indent=1) + "\n", encoding="utf-8")
    return "rekey: %d entries, rekeyed %d (%d by line order), ambiguous %d, unmatched %d, refused %d (the others " \
           "are left as they are: triage them by hand)" % (len(entries), len(moves), sum(1 for mv in moves if mv[2]),
                                                              len(ambiguous), unmatched, len(refused))


def _entry_key(m):
    return _fields_of(m)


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


def check(root, files, ledger_path, sample, seed, jobs=None, timeout=DEFAULT_TIMEOUT, cmd=None, only=None,
          shard=None, memory_limit=mc.MEMORY_LIMIT_BYTES):
    ledger = load_ledger(ledger_path)
    everything = mutant_generator.generate(root, files)
    universe = {m.id for m in everything}
    chosen = select([m for m in everything if only is None or only in m.id], sample, seed, shard)
    t0 = time.monotonic()
    report = mc.evaluate(root, chosen, [], cmd or suite_command(root), jobs, timeout, memory_limit)
    if not report.baseline_ok:
        text = mc.format_report(report)
        return Outcome({}, [text], text, False, len(universe), len(ledger))
    results = {r.id: r for r in report.results}
    problems = ratchet(universe, results, ledger, {m.id: (m.source_line, m.column, m.scope) for m in everything})
    by_id = {m.id: m for m in chosen}
    survivors = [r for r in report.results if r.status == "survived"]
    killed = sum(r.status == "killed" for r in report.results)
    how = "shard %d/%d" % shard if shard is not None else \
        "sample of %d, seed %s" % (sample, seed) if sample is not None and sample < len(everything) else \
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


def main(argv=None, root=None, files=None):
    ap = argparse.ArgumentParser(prog="python -m tests.generated_mutation_check", description=__doc__.split("\n")[0])
    ap.add_argument("--sample", type=int, default=None, metavar="N", help="run N random mutants instead of all")
    ap.add_argument("--shard", metavar="I/N", help="run only the I-th of N equal parts of the mutants (for parallel CI jobs); "
                    "with -k it splits the filtered set; not with --sample, --list or --rekey")
    ap.add_argument("--seed", type=int, default=0, help="seed for --sample (default 0)")
    ap.add_argument("-j", "--jobs", type=int, default=None, help="parallel mutants (default: CPU count)")
    ap.add_argument("-k", metavar="SUBSTRING", help="only mutants whose id contains this text")
    ap.add_argument("--timeout", type=int, default=None, help="seconds per suite run (default: the target's)")
    ap.add_argument("--target", choices=sorted(TARGETS), default="oracle",
                    help="what to mutate: the oracle (default), scripts/check_rules.py, or the mutation tooling itself")
    ap.add_argument("--ledger", default=None, help="the equivalents ledger (JSON); default: the target's own")
    ap.add_argument("--rekey", action="store_true",
                    help="after a code change moved lines: carry ledger reasons over to the moved mutants")
    ap.add_argument("--list", action="store_true", help="only count the generated mutants per operator")
    args = ap.parse_args(argv)
    target = TARGETS[args.target]
    custom = root is not None or files is not None  # tests point the check at a throwaway project
    root = root or target.root
    files = files or target.files
    cmd = None if custom else target.cmd()
    timeout = args.timeout if args.timeout is not None else target.timeout
    ledger = args.ledger or str(target.ledger)
    try:
        shard = parse_shard(args.shard) if args.shard is not None else None
        if shard and (args.sample is not None or args.list or args.rekey):
            raise ValueError("--shard cannot be combined with --sample, --list or --rekey")
    except ValueError as e:
        ap.error(str(e))
    if args.rekey:
        print(rekey(root, files, ledger))
        return 0
    if args.list:
        ops = {}
        for m in mutant_generator.generate(root, files):
            ops[m.operator] = ops.get(m.operator, 0) + 1
        for k, v in sorted(ops.items()):
            print("%-20s %d" % (k, v))
        print("%-20s %d" % ("total", sum(ops.values())))
        return 0
    out = check(root, files, ledger, args.sample, args.seed, args.jobs, timeout, cmd=cmd, only=args.k, shard=shard,
                memory_limit=target.memory_limit)
    print(out.text)
    return out.exit_code()


if __name__ == "__main__":
    sys.exit(main())
