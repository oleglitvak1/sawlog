"""Mutation check: break the code on purpose and require the test suite to notice.

    cd python && python3 -m tests.mutation_check [-j N] [-k SUBSTRING] [--timeout S]

The mutants are data in tests/mutant_catalogue.py.  For each one this copies the
project to a temp dir, replaces text in the copy (each old text must occur exactly
once), runs the unittest suite there and requires it to FAIL.  The real tree is never
modified.  Mutants known to be equivalent (no test can tell them from the original)
are listed separately and must SURVIVE, so a stale entry is noticed.

Exit code 1 if: a mutant survives, an old text is not found exactly once, a mutant
does not compile, an equivalent mutant is killed, or the unmutated copy fails.
A mutant that makes the suite hang past the timeout counts as killed.
"""
import argparse
import concurrent.futures as cf
import os
import shutil
import subprocess
import sys
import tempfile
import time
from dataclasses import dataclass
from pathlib import Path

IN_MUTATION_RUN = "SAWLOG_IN_MUTATION_RUN"
# A mutant can loop and grow a buffer without end; cap each suite run's address space so it
# fails with MemoryError instead of eating the machine.  A plain run needs well under 200 MiB.
MEMORY_LIMIT_BYTES = 1024 * 1024 * 1024
DEFAULT_ROOT = Path(__file__).resolve().parent.parent  # the python/ directory
# -f: stop at the first failure, which is all a kill needs.
DEFAULT_CMD = (sys.executable, "-m", "unittest", "discover", "-s", "tests", "-t", ".", "-f")


@dataclass(frozen=True)
class Mutant:
    """Replace `old` by `new` in `file` (relative to the project root).

    `old` and `new` may be tuples of equal length for a mutant that needs several
    edits at once.  Every old text must occur exactly once in the original file.
    """
    id: str
    file: str
    old: object
    new: object
    reason: str

    def edits(self):
        old = (self.old,) if isinstance(self.old, str) else tuple(self.old)
        new = (self.new,) if isinstance(self.new, str) else tuple(self.new)
        if len(old) != len(new):
            raise ValueError("%s: old and new differ in length" % self.id)
        return list(zip(old, new, strict=True))


@dataclass
class Result:
    id: str
    equivalent: bool
    status: str  # killed | survived | error
    detail: str = ""
    seconds: float = 0.0

    @property
    def ok(self):
        return self.status == ("survived" if self.equivalent else "killed")


@dataclass
class Report:
    results: list
    baseline_ok: bool = True
    baseline_detail: str = ""

    def exit_code(self):
        return 0 if self.baseline_ok and all(r.ok for r in self.results) else 1


def apply_edits(source, mutant):
    """Return the mutated source, or raise ValueError saying what is wrong."""
    spans = []
    for old, new in mutant.edits():
        if old == new:
            raise ValueError("old and new text are identical")
        n = source.count(old)
        if n != 1:
            raise ValueError("old text occurs %d times, need exactly 1: %r" % (n, old[:70]))
        at = source.index(old)
        spans.append((at, at + len(old), new))
    spans.sort()
    for (_, end, _), (start, _, _) in zip(spans, spans[1:], strict=False):
        if start < end:
            raise ValueError("edits overlap")
    out, pos = [], 0
    for start, end, new in spans:
        out += [source[pos:start], new]
        pos = end
    out.append(source[pos:])
    return "".join(out)


def _copy_project(root, dest):
    shutil.copytree(root, dest, ignore=shutil.ignore_patterns("__pycache__", "*.pyc", ".git"))


def _limit_memory_to(limit):
    def apply():  # runs in the child, between fork and exec
        import resource
        resource.setrlimit(resource.RLIMIT_AS, (limit, limit))
    return apply


def _run_suite(workdir, cmd, timeout, memory_limit=MEMORY_LIMIT_BYTES):
    """Return (passed, note)."""
    env = {k: v for k, v in os.environ.items() if k not in ("SAWLOG_FUZZ_N", "PYTHONPATH")}
    env["PYTHONDONTWRITEBYTECODE"] = "1"
    env[IN_MUTATION_RUN] = "1"  # lets tests of this tooling skip themselves inside a mutant copy
    try:
        p = subprocess.run(list(cmd), cwd=workdir, env=env, capture_output=True, timeout=timeout,
                           preexec_fn=_limit_memory_to(memory_limit) if os.name == "posix" else None)
    except subprocess.TimeoutExpired:
        return False, "timeout after %ds" % timeout
    tail = (p.stderr or p.stdout).decode("utf-8", "replace").strip().splitlines()
    return p.returncode == 0, (tail[-1] if tail else "")


def _evaluate_one(root, mutant, equivalent, cmd, timeout, memory_limit=MEMORY_LIMIT_BYTES):
    t0 = time.monotonic()
    try:
        path = root / mutant.file
        source = path.read_text(encoding="utf-8")
        mutated = apply_edits(source, mutant)
        compile(mutated, mutant.file, "exec")
    except (ValueError, SyntaxError, OSError) as e:
        return Result(mutant.id, equivalent, "error", str(e), time.monotonic() - t0)
    with tempfile.TemporaryDirectory(prefix="sawlog-mut-") as tmp:
        work = Path(tmp) / "proj"
        _copy_project(root, work)
        (work / mutant.file).write_text(mutated, encoding="utf-8")
        passed, note = _run_suite(work, cmd, timeout, memory_limit)
    status = "survived" if passed else "killed"
    return Result(mutant.id, equivalent, status, note, time.monotonic() - t0)


def evaluate(root, mutants, equivalents, cmd=DEFAULT_CMD, jobs=None, timeout=600, memory_limit=MEMORY_LIMIT_BYTES):
    """Run the baseline, then every mutant and equivalent in parallel."""
    root = Path(root)
    ids = [m.id for m in list(mutants) + list(equivalents)]
    if len(ids) != len(set(ids)):
        raise ValueError("duplicate mutant ids")
    with tempfile.TemporaryDirectory(prefix="sawlog-mut-") as tmp:
        work = Path(tmp) / "proj"
        _copy_project(root, work)
        ok, note = _run_suite(work, cmd, timeout, memory_limit)
    if not ok:
        return Report([], False, note)
    tasks = [(m, False) for m in mutants] + [(m, True) for m in equivalents]
    with cf.ThreadPoolExecutor(max_workers=jobs or os.cpu_count() or 2) as pool:
        futures = [pool.submit(_evaluate_one, root, m, eq, cmd, timeout, memory_limit) for m, eq in tasks]
        return Report([f.result() for f in futures])


def format_report(report, reasons=None):
    reasons = reasons or {}
    lines = []
    if not report.baseline_ok:
        lines.append("BASELINE FAILED: the unmutated copy does not pass its own suite: %s" % report.baseline_detail)
        return "\n".join(lines)
    for r in report.results:
        label = {"killed": "KILLED  ", "survived": "SURVIVED", "error": "ERROR   "}[r.status]
        flag = "" if r.ok else "   <-- PROBLEM"
        kind = "equivalent " if r.equivalent else ""
        extra = ""
        if r.status == "error" or (not r.ok):
            extra = "  [%s]" % r.detail
        lines.append("%s %s%s (%.1fs)%s%s" % (label, kind, r.id, r.seconds, extra, flag))
    eq = [r for r in report.results if r.equivalent]
    if eq:
        lines.append("")
        lines.append("Known equivalent mutants (no test can tell them from the original):")
        for r in eq:
            lines.append("  %s: %s" % (r.id, reasons.get(r.id, "")))
    mut = [r for r in report.results if not r.equivalent]
    bad = [r for r in report.results if not r.ok]
    lines.append("")
    lines.append("%d mutants: %d killed, %d survived, %d errors; %d equivalent entries: %d still survive"
                 % (len(mut), sum(r.status == "killed" for r in mut), sum(r.status == "survived" for r in mut),
                    sum(r.status == "error" for r in mut), len(eq), sum(r.status == "survived" for r in eq)))
    lines.append("FAIL: %d problem(s)" % len(bad) if bad else "OK")
    return "\n".join(lines)


def main(argv=None, root=None, mutants=None, equivalents=None, cmd=DEFAULT_CMD):
    ap = argparse.ArgumentParser(prog="python -m tests.mutation_check", description=__doc__.split("\n")[0])
    ap.add_argument("-j", "--jobs", type=int, default=None, help="parallel mutants (default: CPU count)")
    ap.add_argument("-k", metavar="SUBSTRING", help="only mutants whose id contains this text")
    ap.add_argument("--timeout", type=int, default=600, help="seconds per suite run (default 600)")
    args = ap.parse_args(argv)
    if mutants is None:
        from tests import mutant_catalogue
        mutants, equivalents = mutant_catalogue.MUTANTS, mutant_catalogue.EQUIVALENT
    if args.k:
        mutants = [m for m in mutants if args.k in m.id]
        equivalents = [m for m in equivalents if args.k in m.id]
    t0 = time.monotonic()
    report = evaluate(root or DEFAULT_ROOT, mutants, equivalents, cmd, args.jobs, args.timeout)
    print(format_report(report, {m.id: m.reason for m in equivalents}))
    print("(wall time %.0fs)" % (time.monotonic() - t0))
    return report.exit_code()


if __name__ == "__main__":
    sys.exit(main())
