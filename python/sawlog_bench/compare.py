"""The comparison check (design doc step 2, section 3).

    python3 -m sawlog_bench.compare [--suite smoke|full] [--impl NAME=TEMPLATE ...] [--only NAME ...]
                                    [--timeout SECONDS] [--max-diffs N] [--data-dir DIR] [INPUT ...]
    python3 -m sawlog_bench.compare --reports A B

Exit codes: 0 all agree, 1 a mismatch, 2 usage or I/O error, 3 an implementation failed to run.
"""
import argparse
import os
import sys
import tempfile
from pathlib import Path

from sawlog_bench import diff, impls, runner, suite

DEFAULT_TIMEOUT = 3600
DEFAULT_DATA_DIR = suite.PYDIR.parent / "data"


class UsageError(Exception):
    pass


def run_impl(impl, input_path, out_path, timeout):
    """Run one implementation.  Returns (hash, None) or (None, reason)."""
    argv = impls.expand(impl, input_path, out_path)
    to_file = impls.uses_out_file(impl)
    stdout_to = os.devnull if to_file else out_path
    try:
        result = runner.run(argv, stdout_to, timeout, env=impl.env, cwd=impl.cwd)
    except runner.StartError as e:
        return None, str(e)
    if result.timed_out:
        return None, "timed out after %g seconds" % timeout
    if result.returncode < 0:
        return None, "killed by signal %d" % -result.returncode
    if result.returncode not in impl.ok_codes:
        return None, "exit code %d" % result.returncode
    if not os.path.exists(out_path) or os.path.getsize(out_path) == 0:
        return None, "empty output"
    return runner.hash_file(out_path), None


class Tally:
    def __init__(self):
        self.inputs = self.passed = self.mismatches = self.failures = 0


def check_input(chosen, input_path, args, tally, out):
    tally.inputs += 1
    ref = chosen[0]
    with tempfile.TemporaryDirectory(prefix="sawlog-compare-") as tmp:
        paths = {i.name: os.path.join(tmp, i.name + ".out") for i in chosen}
        ref_hash, why = run_impl(ref, input_path, paths[ref.name], args.timeout)
        if why:
            tally.failures += 1
            print("FAILED   %s on %s: %s" % (ref.name, input_path, why), file=out)
            for other in chosen[1:]:
                print("skipped   %s on %s: the reference failed" % (other.name, input_path), file=out)
            return
        print("ref      %s on %s sha256=%s" % (ref.name, input_path, ref_hash[:12]), file=out)
        for impl in chosen[1:]:
            got_hash, why = run_impl(impl, input_path, paths[impl.name], args.timeout)
            if why:
                tally.failures += 1
                print("FAILED   %s on %s: %s" % (impl.name, input_path, why), file=out)
            elif got_hash == ref_hash:
                tally.passed += 1
                print("ok       %s on %s sha256=%s" % (impl.name, input_path, got_hash[:12]), file=out)
            else:
                tally.mismatches += 1
                explain(ref.name, impl.name, input_path, Path(paths[ref.name]).read_bytes(),
                        Path(paths[impl.name]).read_bytes(), args.max_diffs, out)


def explain(ref_name, got_name, where, ref_bytes, got_bytes, max_diffs, out):
    res = diff.compare(ref_bytes, got_bytes, max_diffs)
    print("MISMATCH %s vs %s on %s: %d differences" % (got_name, ref_name, where, res.total), file=out)
    for f in res.findings:
        print("  - " + f, file=out)
    if res.total > len(res.findings):
        print("  ... and %d more" % (res.total - len(res.findings)), file=out)


def positive(kind, text):
    def conv(s):
        v = kind(s)
        if v <= 0:
            raise argparse.ArgumentTypeError("%s must be positive" % text)
        return v
    return conv


def build_parser():
    p = argparse.ArgumentParser(prog="python3 -m sawlog_bench.compare",
                                description="Check that implementations give byte-identical reports.")
    p.add_argument("inputs", nargs="*", metavar="INPUT", help="log files; default: the --suite")
    p.add_argument("--suite", default="smoke", help="smoke (default) or full, used when no INPUT is listed")
    p.add_argument("--impl", action="append", default=[], metavar="NAME=TEMPLATE",
                   help="add an implementation: a command with {input} (and optionally {out})")
    p.add_argument("--only", nargs="+", metavar="NAME", help="compare only these; the first is the reference (put INPUT paths before it, or after --)")
    p.add_argument("--timeout", type=positive(float, "--timeout"), default=DEFAULT_TIMEOUT, metavar="SECONDS")
    p.add_argument("--max-diffs", type=positive(int, "--max-diffs"), default=20, metavar="N")
    p.add_argument("--data-dir", default=str(DEFAULT_DATA_DIR), metavar="DIR")
    p.add_argument("--reports", nargs=2, metavar=("A", "B"), help="compare two report files; run nothing")
    return p


def compare_reports(a, b, max_diffs, out):
    try:
        ra, rb = Path(a).read_bytes(), Path(b).read_bytes()
    except OSError as e:
        raise UsageError(str(e)) from e
    if ra == rb:
        print("ok       %s == %s" % (a, b), file=out)
        return 0
    explain(a, b, "the two files", ra, rb, max_diffs, out)
    return 1


def main(argv=None, out=None):
    out = out or sys.stdout
    args = build_parser().parse_args(argv)
    try:
        if args.reports:
            return compare_reports(args.reports[0], args.reports[1], args.max_diffs, out)
        extra = [impls.parse_impl(s) for s in args.impl]
        chosen = impls.select(impls.with_extra(impls.builtin(), extra), args.only)
        if len(chosen) < 2:
            raise UsageError("need at least two implementations to compare")
        if args.inputs:
            paths = [os.path.abspath(p) for p in args.inputs]
            for p in paths:
                if not os.path.isfile(p):
                    raise UsageError("no such input file: %s" % p)
        else:
            paths = []
            for spec in suite.suite_specs(args.suite):
                try:
                    paths.append(str(spec.path if isinstance(spec, suite.PathSpec) else suite.ensure(spec, args.data_dir)))
                except suite.SuiteError as e:
                    raise UsageError(str(e)) from e
    except (ValueError, UsageError) as e:
        print("compare: %s" % e, file=sys.stderr)
        return 2
    tally = Tally()
    for p in paths:
        check_input(chosen, p, args, tally, out)
    print("compare: %d inputs, %d comparisons passed, %d mismatches, %d failures"
          % (tally.inputs, tally.passed, tally.mismatches, tally.failures), file=out)
    return 3 if tally.failures else 1 if tally.mismatches else 0


if __name__ == "__main__":
    sys.exit(main())
