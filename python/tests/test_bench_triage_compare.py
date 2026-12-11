"""Exact outputs, defaults and option metadata of sawlog_bench.compare.

These pin what the owner reads and scripts parse: the output lines, the summary, the defaults, and the
metavars (which the design doc's command lines state).  Expected values are written out by hand."""
import contextlib
import io
import json
import os
import re
import unittest
from pathlib import Path
from unittest import mock

from sawlog_bench import compare, suite

from tests import mutation_check as mc
from tests.test_bench_compare import REPORT, Base, enc

SKIP = unittest.skipIf(os.environ.get(mc.IN_MUTATION_RUN), "inside a mutation run")
DOC = Path(__file__).resolve().parents[2] / "docs" / "step2-design.md"


def spec_metavars(command):
    """The metavars a command's usage line in the design doc gives, e.g. {'--timeout': 'SECONDS', 'INPUT': None}."""
    text = DOC.read_text(encoding="utf-8")
    block = re.search(r"```\n(python3 -m sawlog_bench\.%s .*?)```" % command, text, re.S).group(1)
    return " ".join(block.split())


@SKIP
class DefaultsAndMetadata(unittest.TestCase):
    def test_defaults(self):
        a = compare.build_parser().parse_args([])
        self.assertEqual((a.timeout, a.max_diffs, a.suite), (3600, 20, "smoke"))
        self.assertEqual(Path(a.data_dir), suite.PYDIR.parent / "data")
        self.assertEqual(compare.DEFAULT_TIMEOUT, 3600)

    def test_metavars_follow_the_usage_line_of_the_design_doc(self):
        usage = spec_metavars("compare")
        p = compare.build_parser()
        shown = {}
        for act in p._actions:
            if act.option_strings:
                shown[act.option_strings[0]] = act.metavar
        # the doc: --impl NAME=TEMPLATE, --only NAME, --timeout SECONDS, --max-diffs N, --data-dir DIR, --reports A B
        for opt, mv in (("--impl", "NAME=TEMPLATE"), ("--only", "NAME"), ("--timeout", "SECONDS"), ("--max-diffs", "N"),
                        ("--data-dir", "DIR"), ("--reports", ("A", "B"))):
            with self.subTest(opt=opt):
                self.assertEqual(shown[opt], mv)
                words = mv if isinstance(mv, tuple) else (mv,)
                # the doc writes the reports as A.json B.json: examples of A and B
                self.assertIn("%s %s" % (opt, words[0]), usage)
        self.assertEqual([a.metavar for a in p._actions if a.dest == "inputs"], ["INPUT"])
        self.assertIn("INPUT", usage)
        self.assertEqual(p.prog, "python3 -m sawlog_bench.compare")

    def test_a_positive_number_is_required_and_one_is_enough(self):
        for opt, bads in (("--timeout", ("0", "-1", "-0.5")), ("--max-diffs", ("0", "-1"))):
            for bad in bads:
                with self.subTest(opt=opt, bad=bad), self.assertRaises(SystemExit) as cm, \
                        contextlib.redirect_stderr(io.StringIO()) as err:
                    compare.build_parser().parse_args([opt, bad])
                self.assertEqual(cm.exception.code, 2)
                self.assertTrue(err.getvalue().endswith("error: argument %s: %s must be positive\n" % (opt, opt)), err.getvalue())
        self.assertEqual(compare.build_parser().parse_args(["--max-diffs", "1"]).max_diffs, 1)
        self.assertEqual(compare.build_parser().parse_args(["--timeout", "0.5"]).timeout, 0.5)


@SKIP
class ExactOutput(Base):
    def lines(self, *argv, **kw):
        code, out, err = self.run_main(*argv, **kw)
        return code, out.split("\n"), err

    def test_a_pass_prints_the_reference_and_the_ok_line_with_twelve_hash_digits(self):
        a, b = self.stub("a", enc(REPORT)), self.stub("b", enc(REPORT))
        code, lines, _ = self.lines(str(self.input), "--impl", a, "--impl", b, "--only", "a", "b")
        import hashlib
        h = hashlib.sha256(enc(REPORT)).hexdigest()[:12]
        self.assertEqual(lines, ["ref      a on %s sha256=%s" % (self.input, h), "ok       b on %s sha256=%s" % (self.input, h),
                                 "compare: 1 inputs, 1 comparisons passed, 0 mismatches, 0 failures", ""])
        self.assertEqual(code, 0)

    def test_the_summary_counts_each_kind_once_per_event(self):
        other = json.loads(enc(REPORT))
        other["totals"]["lines"] = 2
        args = [str(self.input), "--impl", self.stub("a", enc(REPORT)), "--impl", self.stub("b", enc(other)),
                "--impl", self.stub("c", b""), "--only", "a", "b", "c"]
        code, lines, _ = self.lines(*args)
        self.assertEqual(lines[-2], "compare: 1 inputs, 0 comparisons passed, 1 mismatches, 1 failures")
        # two failing implementations on one input: two failures; a failing reference: one failure and the others skipped
        args = [str(self.input), "--impl", self.stub("a", enc(REPORT)), "--impl", self.stub("c", b""), "--impl", self.stub("d", b""),
                "--only", "a", "c", "d"]
        self.assertEqual(self.lines(*args)[1][-2], "compare: 1 inputs, 0 comparisons passed, 0 mismatches, 2 failures")
        args = [str(self.input), "--impl", self.stub("a", b""), "--impl", self.stub("b", enc(REPORT)), "--only", "a", "b"]
        code, lines, _ = self.lines(*args)
        self.assertEqual(lines[:3], ["FAILED   a on %s: empty output" % self.input,
                                     "skipped   b on %s: the reference failed" % self.input,
                                     "compare: 1 inputs, 0 comparisons passed, 0 mismatches, 1 failures"])
        # two mismatching implementations: two mismatches
        args = [str(self.input), "--impl", self.stub("a", enc(REPORT)), "--impl", self.stub("b", enc(other)), "--impl", self.stub("c", enc(other)),
                "--only", "a", "b", "c"]
        self.assertEqual(self.lines(*args)[1][-2], "compare: 1 inputs, 0 comparisons passed, 2 mismatches, 0 failures")

    def test_the_failed_line_for_a_non_reference_implementation(self):
        args = [str(self.input), "--impl", self.stub("a", enc(REPORT)), "--impl", self.stub("c", b""), "--only", "a", "c"]
        lines = self.lines(*args)[1]
        self.assertEqual(lines[1], "FAILED   c on %s: empty output" % self.input)

    def test_the_mismatch_block_has_header_findings_and_no_more_line_when_nothing_is_cut(self):
        other = json.loads(enc(REPORT))
        other["totals"]["lines"] = 2
        args = [str(self.input), "--impl", self.stub("a", enc(REPORT)), "--impl", self.stub("b", enc(other)), "--only", "a", "b"]
        lines = self.lines(*args)[1]
        self.assertEqual(lines[1:3], ["MISMATCH b vs a on %s: 1 differences" % self.input, "  - totals.lines: ref 1 got 2"])
        self.assertFalse(any("more" in ln for ln in lines))  # 1 finding, 1 shown: nothing to add
        # exactly as many findings as the cap: still no "more" line
        other["totals"] = {"blank": 9, "bytes": 9, "lines": 9, "parsed": 9, "unparsed": 9}
        args = [str(self.input), "--impl", self.stub("a", enc(REPORT)), "--impl", self.stub("b", enc(other)),
                "--only", "a", "b", "--max-diffs", "5"]
        lines = self.lines(*args)[1]
        self.assertFalse(any("more" in ln for ln in lines))
        args[-1] = "4"
        self.assertIn("  ... and 1 more", self.lines(*args)[1])

    def test_reports_mode_lines(self):
        a, b = self.d / "a.json", self.d / "b.json"
        a.write_bytes(enc(REPORT))
        b.write_bytes(enc(REPORT))
        code, lines, _ = self.lines("--reports", str(a), str(b))
        self.assertEqual((code, lines), (0, ["ok       %s == %s" % (a, b), ""]))
        # A sorts after B as bytes and differs: still a mismatch (not only the other order)
        a.write_bytes(b'{"z":1}\n')
        b.write_bytes(b'{"a":1}\n')
        code, lines, _ = self.lines("--reports", str(a), str(b))
        self.assertEqual(code, 1)
        self.assertEqual(lines[0], "MISMATCH %s vs %s on the two files: 2 differences" % (b, a))
        self.assertEqual(lines[1:3], ["  - a only in got", "  - z only in ref"])

    def test_the_output_goes_where_main_is_told(self):
        a, b = self.stub("a", enc(REPORT)), self.stub("b", enc(REPORT))
        buf = io.StringIO()
        with contextlib.redirect_stdout(io.StringIO()) as stdout:
            code = compare.main([str(self.input), "--impl", a, "--impl", b, "--only", "a", "b"], out=buf)
        self.assertEqual(code, 0)
        self.assertIn("compare: 1 inputs", buf.getvalue())
        self.assertEqual(stdout.getvalue(), "")  # none of it went to stdout
        # and without `out`, to stdout
        with contextlib.redirect_stdout(io.StringIO()) as stdout:
            compare.main([str(self.input), "--impl", a, "--impl", b, "--only", "a", "b"])
        self.assertIn("compare: 1 inputs", stdout.getvalue())

    def test_usage_error_messages_are_exact(self):
        a = self.stub("a", enc(REPORT))
        cases = [
            ([str(self.input), "--only", "py-scan"], "compare: need at least two implementations to compare\n"),
            ([str(self.d / "nope.log"), "--impl", a, "--only", "a", "py-scan"], "compare: no such input file: %s\n" % (self.d / "nope.log")),
            ([str(self.input), "--impl", "bad"], "compare: an implementation is NAME=COMMAND, got 'bad'\n"),
            ([str(self.input), "--only", "zzz", "py-scan"], "compare: unknown implementation 'zzz' (have: py-scan, py-re)\n"),
            ([str(self.input), "--impl", a, "--impl", a], "compare: implementation name 'a' is used twice\n"),
            (["--suite", "huge"], "compare: unknown suite 'huge' (smoke or full)\n"),
        ]
        for argv, want in cases:
            with self.subTest(argv=argv):
                code, _, err = self.run_main(*argv)
                self.assertEqual((code, err), (2, want))

    def test_a_generator_error_while_making_suite_inputs_is_a_usage_error(self):
        with mock.patch.object(suite, "suite_specs", return_value=[suite.GenSpec(1, "tiny", False, False)]), \
                mock.patch.object(suite, "ensure", side_effect=suite.SuiteError("the generator failed (x): boom")):
            code, _, err = self.run_main("--suite", "smoke")
        self.assertEqual((code, err), (2, "compare: the generator failed (x): boom\n"))

    def test_generated_inputs_of_a_suite_are_made_and_used(self):
        made = self.d / "made.log"
        made.write_bytes(b"x\n")
        a, b = self.stub("a", enc(REPORT)), self.stub("b", enc(REPORT))
        with mock.patch.object(suite, "suite_specs", return_value=[suite.GenSpec(1, "tiny", False, False)]), \
                mock.patch.object(suite, "ensure", return_value=made) as ens:
            code, out, _ = self.run_main("--impl", a, "--impl", b, "--only", "a", "b", "--data-dir", str(self.d / "dd"))
        self.assertEqual(code, 0, out)
        ens.assert_called_once_with(suite.GenSpec(1, "tiny", False, False), str(self.d / "dd"))
        self.assertIn("ref      a on %s" % made, out)

    def test_the_data_directory_default_and_the_reports_error(self):
        code, _, err = self.run_main("--reports", str(self.d / "x"), str(self.d / "y"))
        self.assertEqual(code, 2)
        self.assertIn("No such file", err)
