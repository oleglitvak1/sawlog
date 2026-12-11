"""The comparison check (design doc step 2, section 3).  Stub implementations print fixed bytes, so
every expected result is known by construction."""
import contextlib
import io
import json
import os
import shlex
import sys
import tempfile
import unittest
from pathlib import Path
from unittest import mock

from sawlog_bench import compare, diff

from tests import mutation_check as mc

SKIP = unittest.skipIf(os.environ.get(mc.IN_MUTATION_RUN), "inside a mutation run")
PYDIR = Path(__file__).resolve().parent.parent

REPORT = {
    "format_version": 1,
    "levels": {"DEBUG": 0, "ERROR": 0, "FATAL": 0, "INFO": 1, "TRACE": 0, "WARN": 0},
    "new": [1], "rare": [1],
    "templates": [{"count": 1, "first_line": 1, "first_ts": "t", "last_line": 1, "last_ts": "t",
                   "levels": {"INFO": 1}, "template": "x"}],
    "templates_total": 1, "time": {"first": "t", "last": "t"},
    "totals": {"blank": 0, "bytes": 3, "lines": 1, "parsed": 1, "unparsed": 0},
    "unparsed_samples": [],
}


def enc(obj):
    return json.dumps(obj, sort_keys=True, separators=(",", ":")).encode("ascii") + b"\n"


CAT = "import sys;sys.stdout.buffer.write(open(sys.argv[1],'rb').read())"


class Base(unittest.TestCase):
    def setUp(self):
        self._t = tempfile.TemporaryDirectory()
        self.addCleanup(self._t.cleanup)
        self.d = Path(self._t.name)
        self.input = self.d / "in.log"
        self.input.write_bytes(b"whatever\n")

    def stub(self, name, content, code=CAT):
        """An --impl argument whose command prints `content` (bytes) and runs `code` after it."""
        f = self.d / (name + ".bin")
        f.write_bytes(content)
        return "%s=%s" % (name, shlex.join([sys.executable, "-c", code, str(f), "{input}"]))

    def run_main(self, *argv):
        out, err = io.StringIO(), io.StringIO()
        with contextlib.redirect_stdout(out), contextlib.redirect_stderr(err):
            try:
                code = compare.main(list(argv))
            except SystemExit as e:
                code = e.code
        return code, out.getvalue(), err.getvalue()

    def cmp(self, a, b, *extra, input_path=None):
        return self.run_main(str(input_path or self.input), "--impl", a, "--impl", b,
                             *extra, "--only", a.split("=")[0], b.split("=")[0])


@SKIP
class CompareTests(Base):
    def test_identical_bytes_pass_without_any_diff(self):
        a, b = self.stub("a", enc(REPORT)), self.stub("b", enc(REPORT))
        with mock.patch.object(diff, "compare", side_effect=AssertionError("fast path must not diff")):
            code, out, _ = self.cmp(a, b)
        self.assertEqual(code, 0, out)
        self.assertIn("ok", out)
        self.assertIn("1 inputs, 1 comparisons passed, 0 mismatches, 0 failures", out)

    def test_a_different_count_is_a_mismatch_with_its_explanation(self):
        other = json.loads(enc(REPORT))
        other["totals"]["lines"] = 2
        code, out, _ = self.cmp(self.stub("a", enc(REPORT)), self.stub("b", enc(other)))
        self.assertEqual(code, 1)
        self.assertIn("MISMATCH b vs a on %s: 1 differences" % self.input, out)
        self.assertIn("  - totals.lines: ref 1 got 2", out)

    def test_same_structure_different_bytes_is_a_mismatch(self):
        code, out, _ = self.cmp(self.stub("a", enc(REPORT)), self.stub("b", enc(REPORT).replace(b'"bytes":3', b'"bytes": 3')))
        self.assertEqual(code, 1)
        self.assertIn("same content, different bytes", out)

    def test_the_cap_on_the_explanation(self):
        other = json.loads(enc(REPORT))
        other["totals"] = {"blank": 9, "bytes": 9, "lines": 9, "parsed": 9, "unparsed": 9}
        code, out, _ = self.cmp(self.stub("a", enc(REPORT)), self.stub("b", enc(other)), "--max-diffs", "2")
        self.assertEqual(code, 1)
        self.assertEqual(out.count("  - "), 2)
        self.assertIn("5 differences", out)
        self.assertIn("  ... and 3 more", out)

    def test_failures_exit_3(self):
        good = self.stub("a", enc(REPORT))
        cases = {
            "nonzero": (self.stub("b", enc(REPORT), CAT + ";sys.exit(5)"), "exit code 5"),
            "empty": (self.stub("b", b""), "empty output"),
            "crash": (self.stub("b", b"", "import os; os.kill(os.getpid(), 9)"), "killed by signal 9"),
        }
        for name, (bad, text) in cases.items():
            with self.subTest(name):
                code, out, _ = self.cmp(good, bad)
                self.assertEqual(code, 3, out)
                self.assertIn("FAILED   b on %s: %s" % (self.input, text), out)

    def test_timeout_is_a_failure(self):
        slow = self.stub("b", b"", "import time; time.sleep(30)")
        code, out, _ = self.cmp(self.stub("a", enc(REPORT)), slow, "--timeout", "0.5")
        self.assertEqual(code, 3)
        self.assertIn("timed out after 0.5 seconds", out)

    def test_a_program_that_does_not_exist_is_a_failure(self):
        code, out, _ = self.cmp(self.stub("a", enc(REPORT)), "b=/nonexistent/prog {input}")
        self.assertEqual(code, 3)
        self.assertIn("FAILED   b", out)
        self.assertIn("cannot start", out)

    def test_mismatch_and_failure_together_exit_3_and_print_both(self):
        other = json.loads(enc(REPORT))
        other["totals"]["lines"] = 2
        args = [str(self.input), "--impl", self.stub("a", enc(REPORT)), "--impl", self.stub("b", enc(other)),
                "--impl", self.stub("c", b""), "--only", "a", "b", "c"]
        code, out, _ = self.run_main(*args)
        self.assertEqual(code, 3)
        self.assertIn("MISMATCH b vs a", out)
        self.assertIn("FAILED   c on", out)

    def test_a_failing_reference_fails_the_others_are_not_compared(self):
        code, out, _ = self.cmp(self.stub("a", b""), self.stub("b", enc(REPORT)))
        self.assertEqual(code, 3)
        self.assertIn("FAILED   a on", out)
        self.assertIn("skipped   b", out)
        self.assertNotIn("MISMATCH", out)

    def test_usage_and_io_errors_exit_2(self):
        a = self.stub("a", enc(REPORT))
        for args in ([str(self.d / "missing.log"), "--impl", a, "--only", "a", "py-scan"],
                     [str(self.input), "--impl", "bad"],
                     [str(self.input), "--impl", a, "--impl", a],
                     [str(self.input), "--only", "nope", "py-scan"],
                     ["--suite", "huge"],
                     [str(self.input), "--max-diffs", "0"],
                     [str(self.input), "--timeout", "0"]):
            with self.subTest(args=args):
                code, _, err = self.run_main(*args)
                self.assertEqual(code, 2)
                self.assertTrue(err)

    def test_one_implementation_alone_is_a_usage_error(self):
        code, _, err = self.run_main(str(self.input), "--only", "py-scan")
        self.assertEqual(code, 2)
        self.assertIn("at least two", err)

    def test_reports_mode(self):
        a, b = self.d / "a.json", self.d / "b.json"
        a.write_bytes(enc(REPORT))
        b.write_bytes(enc(REPORT))
        self.assertEqual(self.run_main("--reports", str(a), str(b))[0], 0)
        other = json.loads(enc(REPORT))
        other["rare"] = []
        b.write_bytes(enc(other))
        code, out, _ = self.run_main("--reports", str(a), str(b))
        self.assertEqual(code, 1)
        self.assertIn("rare: only in ref: [1]", out)
        self.assertEqual(self.run_main("--reports", str(a), str(self.d / "nope"))[0], 2)

    def test_large_report_goes_through_the_hash_path(self):
        # a multi-megabyte report: identical bytes pass; one flipped byte at the end is caught
        big = dict(REPORT, unparsed_samples=[{"line": i, "text": "x" * 100} for i in range(40000)])
        data = enc(big)
        self.assertGreater(len(data), 4_000_000)
        code, _, _ = self.cmp(self.stub("a", data), self.stub("b", data))
        self.assertEqual(code, 0)
        flipped = data[:-8] + b"y" + data[-7:]  # an x inside the last text
        code, out, _ = self.cmp(self.stub("a", data), self.stub("b", flipped))
        self.assertEqual(code, 1)
        self.assertIn("unparsed_samples: first difference at index 39999", out)

    def test_inputs_come_from_a_suite_when_none_are_listed(self):
        a, b = self.stub("a", enc(REPORT)), self.stub("b", enc(REPORT))
        with mock.patch.object(compare.suite, "suite_specs", return_value=[compare.suite.PathSpec(str(self.input))]) as m:
            code, out, _ = self.run_main("--impl", a, "--impl", b, "--suite", "full", "--only", "a", "b")
        m.assert_called_once_with("full")
        self.assertEqual(code, 0, out)


@SKIP
class RealImplementations(Base):
    def test_scan_and_re_agree_on_the_corpus_and_a_tiny_file(self):
        corpus = sorted((PYDIR / "tests" / "corpus").glob("*.log"))
        code, out, err = self.run_main(*[str(p) for p in corpus])
        self.assertEqual(code, 0, out + err)
        self.assertIn("%d inputs, %d comparisons passed, 0 mismatches, 0 failures" % (len(corpus), len(corpus)), out)

    def test_a_tiny_generated_file_agrees_too(self):
        from sawlog_bench import suite
        tiny = suite.ensure(suite.GenSpec(5, "tiny", False, False), self.d / "data")
        code, out, err = self.run_main(str(tiny))
        self.assertEqual(code, 0, out + err)
        self.assertIn("1 inputs, 1 comparisons passed", out)

    def test_a_relative_input_path_is_made_absolute(self):
        # the built-in implementations run with another working directory, so a relative path would name another file
        (self.d / "rel.log").write_bytes(b"2026-01-01T00:00:00.000Z INFO job 1 done\n")
        old = os.getcwd()
        os.chdir(self.d)
        try:
            code, out, err = self.run_main("rel.log")
        finally:
            os.chdir(old)
        self.assertEqual(code, 0, out + err)
        self.assertIn(str(self.d / "rel.log"), out)

    def test_a_wrapper_that_flips_one_count_is_caught(self):
        code_src = ("import subprocess,sys,json;"
                    "o=subprocess.run([sys.executable,'-m','sawlog_ref.analyzer','--normalizer','re',sys.argv[1]],"
                    "capture_output=True,cwd=%r,check=True).stdout;"
                    "r=json.loads(o);r['totals']['lines']+=1;"
                    "sys.stdout.write(json.dumps(r,sort_keys=True,separators=(',',':'))+'\\n')") % str(PYDIR)
        bad = "flip=" + shlex.join([sys.executable, "-c", code_src, "{input}"])
        code, out, _ = self.run_main(str(PYDIR / "tests" / "corpus" / "table.log"), "--impl", bad, "--only", "py-scan", "flip")
        self.assertEqual(code, 1, out)
        self.assertIn("totals.lines: ref", out)
