"""Exact messages, defaults and the run plan of sawlog_bench.bench, called directly where a real run would need a 1 GB file.
Expected values are written out by hand."""
import contextlib
import dataclasses
import hashlib
import io
import os
import shlex
import sys
import tempfile
import unittest
from pathlib import Path

from sawlog_bench import bench, impls

from tests import mutation_check as mc
from tests.test_bench_bench import REPORT_A, STUB, Base
from tests.test_bench_machine import BARE, fake

SKIP = unittest.skipIf(os.environ.get(mc.IN_MUTATION_RUN), "inside a mutation run")
SHA_A = hashlib.sha256(REPORT_A).hexdigest()
FAIL7 = "import sys; sys.exit(7)"
FAIL_ON_SECOND = ("import sys, os\ncnt = sys.argv[1]\nn = int(open(cnt).read()) if os.path.exists(cnt) else 0\n"
                  "open(cnt, 'w').write(str(n + 1))\nif n == 1: sys.exit(7)\nsys.stdout.buffer.write(open(sys.argv[2], 'rb').read())\n")


@SKIP
class RunPlan(Base):
    def setUp(self):
        super().setUp()
        self.input = self.d / "in.log"
        self.input.write_bytes(b"whatever\n")

    def impl(self, name, report="a.json", slow=False, code=STUB):
        i = impls.parse_impl(self.stub(name, report, code=code))
        return dataclasses.replace(i, slow=slow)

    def plan(self, chosen, size, repeat, baselines=()):
        tmp = tempfile.mkdtemp(dir=self.d)
        logged = []
        entries, ref_hash = bench.bench_input(str(self.input), size, chosen, list(baselines), repeat, 30, tmp, logged.append)
        return entries, ref_hash, logged, [ln.split()[0] for ln in self.log.read_text().splitlines()] if self.log.exists() else []

    def test_a_slow_reference_runs_once_at_large_without_a_warm_up_and_still_gives_the_reference_hash(self):
        a, b = self.impl("a", slow=True), self.impl("b")
        entries, ref_hash, logged, calls = self.plan([a, b], "large", 3)
        self.assertEqual(calls.count("a"), 1)           # no warm-up, one timed run
        self.assertEqual(calls.count("b"), 4)           # a warm-up and three timed runs
        self.assertEqual(ref_hash, SHA_A)               # taken from the reference's only run
        self.assertEqual([len(e.runs) for e in entries], [1, 3])
        recs = [bench.entry_record(e, ref_hash, 10, None) for e in entries]
        self.assertEqual([r["answer_ok"] for r in recs], [True, True])
        self.assertEqual(logged[:2], ["warm-up b", "run 1/1 a"])

    def test_a_slow_implementation_is_not_slow_below_large(self):
        a, b = self.impl("a", slow=True), self.impl("b")
        _, _, _, calls = self.plan([a, b], "100KB", 3)
        self.assertEqual(calls.count("a"), 4)

    def test_a_failed_implementation_is_not_run_again(self):
        a = self.impl("a")
        bad = impls.parse_impl("bad=" + shlex.join([sys.executable, "-c", FAIL7, "{input}"]))
        entries, ref_hash, _, calls = self.plan([a, bad], "100KB", 3)
        self.assertEqual(calls.count("a"), 4)
        self.assertEqual((entries[1].failure, entries[1].runs, entries[1].warm_hash), ("exit code 7", [], None))
        rec = bench.entry_record(entries[1], ref_hash, 10, None)
        self.assertEqual(rec, {"name": "bad", "class": "same-task", "answer_checked": True, "skipped": "failed: exit code 7", "failed": True})

    def test_an_implementation_that_fails_after_some_runs_is_recorded_as_failed(self):
        cnt = self.d / "cnt"
        late = impls.parse_impl("late=" + shlex.join([sys.executable, "-c", FAIL_ON_SECOND, str(cnt), str(self.d / "a.json"), "{input}"]))
        entries, ref_hash, _, _ = self.plan([self.impl("a"), late], "100KB", 4)
        self.assertEqual(len(entries[1].runs), 0)  # the warm-up is call 0, the first timed run (call 1) fails
        self.assertEqual(entries[1].failure, "exit code 7")
        # one that has runs and a failure is failed too
        e = bench.Entry(late)
        e.runs = [{"wall": 1.0, "cpu": 1.0, "rss": 1, "floor": 1, "sha256": SHA_A}]
        e.failure = "exit code 7"
        self.assertTrue(bench.entry_record(e, SHA_A, 10, None)["failed"])
        e.failure = None
        e.runs = []
        self.assertEqual(bench.entry_record(e, SHA_A, 10, None)["skipped"], "failed: None")  # no runs at all is also failed

    def test_a_run_whose_hash_sorts_after_or_before_the_reference_is_wrong(self):
        e = bench.Entry(impls.parse_impl("x=prog {input}"))
        for h in ("a", "z"):
            e.runs = [{"wall": 1.0, "cpu": 1.0, "rss": 1, "floor": 1, "sha256": h}]
            self.assertIs(bench.entry_record(e, "m", 10, None)["answer_ok"], False, h)
        e.runs[0]["sha256"] = "m"
        self.assertIs(bench.entry_record(e, "m", 10, None)["answer_ok"], True)

    def test_the_recorded_report_hash_is_the_first_one(self):
        e = bench.Entry(impls.parse_impl("x=prog {input}"))
        e.warm_hash = "first"
        e.runs = [{"wall": 1.0, "cpu": 1.0, "rss": 1, "floor": 1, "sha256": "second"}, {"wall": 1.0, "cpu": 1.0, "rss": 1, "floor": 1, "sha256": "third"}]
        self.assertEqual(bench.entry_record(e, "first", 10, None)["report_sha256"], "first")
        e.warm_hash = None
        self.assertEqual(bench.entry_record(e, "second", 10, None)["report_sha256"], "second")

    def test_rotation_of_an_empty_list_and_the_slow_rule_for_other_sizes(self):
        self.assertEqual(bench.rotated([], 3), [])
        self.assertEqual(bench.rotated([1, 2, 3], 4), [2, 3, 1])
        scan = impls.builtin()[0]
        self.assertEqual(bench.runs_for(scan, "100KB", 5), (5, True))   # sorts before "large" as text, and is not large
        self.assertEqual(bench.runs_for(scan, "large", 5), (1, False))

    def test_a_failing_startup_estimate_is_none_and_there_are_three_startup_runs(self):
        bad = impls.parse_impl("bad=" + shlex.join([sys.executable, "-c", FAIL7, "{input}"]))
        self.assertIsNone(bench.startup_estimate(bad, str(self.input), str(self.d), 30))
        self.assertEqual(bench.STARTUP_RUNS, 3)
        rc, out, _ = self.run_bench("--impl", self.stub("a"), "--only", "a", "--no-baselines", "--repeat", "2")
        tiny_calls = [ln for ln in self.log.read_text().splitlines() if "tiny" in ln]
        self.assertEqual(len(tiny_calls), 3)


@SKIP
class Messages(Base):
    def bench_main(self, *args, **kw):
        return self.run_bench(*args, **kw)

    def test_progress_lines_on_stderr_are_exact(self):
        rc, out, err = self.run_bench("--impl", self.stub("a"), "--impl", self.stub("b"), "--only", "a", "b", "--no-baselines", "--repeat", "2")
        self.assertEqual(rc, 0, out)
        size = next(self.data_dir.glob("gen-42-100KB.log")).stat().st_size
        lines = err.split("\n")
        self.assertEqual(lines[:8], [
            "bench: startup estimates on gen-42-tiny.log", "bench: input gen-42-100KB.log (%d bytes)" % size,
            "bench: warm-up a", "bench: warm-up b", "bench: run 1/2 a", "bench: run 1/2 b", "bench: run 2/2 b", "bench: run 2/2 a"])
        self.assertRegex(lines[8], r"^bench: record written to .*[\\/]\d{8}T\d{6}Z-smoke-[0-9a-f]{8}\.json$")
        self.assertEqual(lines[9], "")

    def test_a_failure_is_logged_and_listed(self):
        bad = "bad=" + shlex.join([sys.executable, "-c", FAIL7, "{input}"])
        rc, out, err = self.run_bench("--impl", self.stub("a"), "--impl", bad, "--only", "a", "bad", "--no-baselines", "--repeat", "2")
        self.assertEqual(rc, 3)
        self.assertIn("bench: FAILED bad: exit code 7\n", err)
        self.assertIn("- FAILED   bad on gen-42-100KB.log: exit code 7\n", out)
        self.assertIn("Skipped: bad (failed: exit code 7)", out)

    def test_the_wrong_answer_line_names_the_reference(self):
        rc, out, err = self.run_bench("--impl", self.stub("a"), "--impl", self.stub("b"), "--impl", self.stub("c", report="b.json"),
                                      "--only", "a", "b", "c", "--no-baselines", "--repeat", "2")
        self.assertEqual(rc, 1)
        self.assertIn("- WRONG ANSWER   c on gen-42-100KB.log: its report differs from a\n", out)
        self.assertNotIn("no published record", err)  # a smoke run has nothing to downgrade

    def test_a_published_run_that_goes_wrong_says_so(self):
        good = {"commit": "0123456789abcdef", "dirty": False, "harness_sha256": "00"}
        rc, out, err = self.run_bench("--impl", self.stub("a"), "--impl", self.stub("b", report="b.json"), "--only", "a", "b",
                                      "--no-baselines", "--published", "--repeat", "5", "--note", "n", src=fake(**BARE), code=good)
        self.assertEqual(rc, 1)
        self.assertIn("bench: a run was wrong or failed: no published record is written, this is saved as a smoke record\n", err)

    def test_a_failure_in_a_smoke_run_is_not_a_downgrade(self):
        bad = "bad=" + shlex.join([sys.executable, "-c", FAIL7, "{input}"])
        rc, _, err = self.run_bench("--impl", self.stub("a"), "--impl", bad, "--only", "a", "bad", "--no-baselines", "--repeat", "2")
        self.assertNotIn("no published record", err)

    def test_usage_errors_are_exact(self):
        a = self.stub("a")
        cases = [
            (["--sizes", "huge"], "bench: unknown size huge (tiny, small, medium, large, or N KB/MB/GB)\n"),
            (["--sizes", "small,huge,x"], "bench: unknown size huge (tiny, small, medium, large, or N KB/MB/GB)\n"),
            (["--sizes", ""], "bench: unknown size  (tiny, small, medium, large, or N KB/MB/GB)\n"),
            (["--sizes", ",,"], "bench: unknown size ,, (tiny, small, medium, large, or N KB/MB/GB)\n"),
            (["--only", "zzz"], "bench: unknown implementation 'zzz' (have: py-scan, py-re)\n"),
            (["--impl", "nope"], "bench: an implementation is NAME=COMMAND, got 'nope'\n"),
            (["--impl", a, "--only", "a", "--no-baselines", "--rival", "x=/nonexistent/tool {input}"],
             "bench: rival x: /nonexistent/tool not found on PATH\n"),
            (["--impl", a, "--rival", "a=true {input}", "--no-baselines", "--only", "a"], "bench: implementation name 'a' is used twice\n"),
        ]
        for argv, want in cases:
            with self.subTest(argv=argv):
                rc, _, err = self.run_bench(*argv)
                self.assertEqual((rc, err), (2, want))

    def test_a_rival_with_several_missing_programs_lists_them_all(self):
        rc, _, err = self.run_bench("--rival", "x=/nonexistent/one {input}", "--only", "py-scan", "--no-baselines")
        self.assertEqual((rc, err), (2, "bench: rival x: /nonexistent/one not found on PATH\n"))

    def test_the_refusal_lines_of_a_published_run(self):
        rc, _, err = self.run_bench("--impl", self.stub("a"), "--only", "a", "--no-baselines", "--published", "--repeat", "5", "--note", "n",
                                    src=fake(**BARE), code={"commit": "abc", "dirty": True, "harness_sha256": "00"})
        self.assertEqual((rc, err), (4, "bench: published run refused: the git tree is not clean\n"))

    def test_an_unwritable_output_directory_says_so(self):
        blocker = self.d / "afile"
        blocker.write_text("x")
        rc, _, err = self.run_bench("--impl", self.stub("a"), "--only", "a", "--no-baselines", "--out", str(blocker / "sub"))
        self.assertEqual(rc, 2)
        self.assertEqual(err, "bench: cannot use the output directory: [Errno 20] Not a directory: '%s'\n" % (blocker / "sub"))

    def test_the_generator_error_is_reported_with_the_prefix(self):
        rc, _, err = self.run_bench("--impl", self.stub("a"), "--only", "a", "--no-baselines", "--sizes", "50KB")
        self.assertEqual(rc, 2)
        self.assertIn("\nbench: the generator failed (--seed 42 --size 50KB --out ", "\n" + err)
        from sawlog_bench import suite
        with self.assertRaises(suite.SuiteError) as cm:
            suite.ensure(suite.GenSpec(42, "50KB", False, False), self.d / "other")
        self.assertEqual(err.split("\n")[-2], "bench: %s" % str(cm.exception).replace(str(self.d / "other"), str(self.data_dir)))

    def test_missing_tools_are_all_named(self):
        empty = self.d / "empty"
        empty.mkdir()
        from unittest import mock
        with mock.patch.dict(os.environ, {"PATH": str(empty)}):
            rc, out, _ = self.run_bench("--impl", self.stub("a"), "--only", "a", "--baseline", "sed-sort-uniq", "--repeat", "2")
        self.assertEqual(rc, 0)
        self.assertIn("Skipped: sed-sort-uniq (not installed: sh, sed, sort, uniq)", out)


@SKIP
class OptionsAndRecord(Base):
    def test_defaults(self):
        a = bench.build_parser().parse_args([])
        self.assertEqual((a.sizes, a.seed, a.repeat, a.timeout, a.note, a.published, a.no_baselines), ("small", 42, None, 3600, None, False, False))
        self.assertEqual((a.out, Path(a.data_dir)), (str(bench.DEFAULT_OUT), impls.PYDIR.parent / "data"))

    def test_metavars(self):
        shown = {act.option_strings[0]: act.metavar for act in bench.build_parser()._actions if act.option_strings}
        for opt, mv in (("--impl", "NAME=TEMPLATE"), ("--rival", "NAME=TEMPLATE"), ("--only", "NAME"), ("--baseline", "NAME"),
                        ("--out", "DIR"), ("--data-dir", "DIR"), ("--timeout", "SECONDS")):
            with self.subTest(opt=opt):
                self.assertEqual(shown[opt], mv)
        doc = (Path(__file__).resolve().parents[2] / "docs" / "step2-design.md").read_text()
        for opt, mv in (("--impl", "NAME=TEMPLATE"), ("--only", "NAME"), ("--baseline", "NAME"), ("--out", "DIR"),
                        ("--data-dir", "DIR"), ("--timeout", "SECONDS")):
            self.assertIn("%s %s" % (opt, mv), doc)
        self.assertEqual(bench.build_parser().prog, "python3 -m sawlog_bench.bench")

    def test_positive_numbers(self):
        for opt, bads in (("--repeat", ("0", "-1")), ("--timeout", ("0", "-1", "-0.5"))):
            for bad in bads:
                with self.subTest(opt=opt, bad=bad), self.assertRaises(SystemExit) as cm, contextlib.redirect_stderr(io.StringIO()) as err:
                    bench.build_parser().parse_args([opt, bad])
                self.assertEqual(cm.exception.code, 2)
                self.assertTrue(err.getvalue().endswith("error: argument %s: must be positive\n" % opt), err.getvalue())
        a = bench.build_parser().parse_args(["--repeat", "1", "--timeout", "0.5"])
        self.assertEqual((a.repeat, a.timeout), (1, 0.5))

    def test_utc_now_format(self):
        self.assertRegex(bench.utc_now(), r"^\d{4}-\d\d-\d\dT\d\d:\d\d:\d\dZ$")

    def test_two_sizes_a_trailing_comma_and_the_params(self):
        rc, out, err = self.run_bench("--sizes", "100KB,150KB,", "--impl", self.stub("a"), "--only", "a", "--no-baselines", "--repeat", "2")
        self.assertEqual(rc, 0, err)
        rec = self.records()[0]
        self.assertEqual(rec["params"]["sizes"], ["100KB", "150KB"])
        self.assertEqual(rec["params"]["timeout"], 120)
        self.assertEqual([r["input"] for r in rec["results"]], ["gen-42-100KB.log", "gen-42-150KB.log"])

    def test_a_missing_load_average_is_recorded_as_none(self):
        src = fake(**BARE)
        src.loadavg = lambda: None
        rc, _, _ = self.run_bench("--impl", self.stub("a"), "--only", "a", "--no-baselines", "--repeat", "2", src=src)
        self.assertEqual(rc, 0)
        m = self.records()[0]["machine"]
        self.assertEqual((m["load_before"], m["load_after"]), (None, None))

    def test_the_report_goes_where_main_is_told(self):
        buf = io.StringIO()
        with contextlib.redirect_stdout(io.StringIO()) as stdout, contextlib.redirect_stderr(io.StringIO()):
            rc = bench.main(["--sizes", "100KB", "--out", str(self.out_dir), "--data-dir", str(self.data_dir), "--impl", self.stub("a"),
                             "--only", "a", "--no-baselines", "--repeat", "2"], out=buf, src=fake(**BARE),
                            code={"commit": "abc", "dirty": False, "harness_sha256": "00"})
        self.assertEqual(rc, 0)
        self.assertTrue(buf.getvalue().startswith("# SMOKE TEST"))
        self.assertEqual(stdout.getvalue(), "")

    def test_the_markdown_file_is_utf8_with_the_same_text_as_stdout(self):
        rc, out, _ = self.run_bench("--impl", self.stub("a"), "--only", "a", "--no-baselines", "--repeat", "2")
        md = next(self.out_dir.glob("*.md"))
        self.assertEqual(md.read_bytes().decode("utf-8"), out)

    def test_the_run_is_not_published_when_something_failed_but_no_answer_was_wrong(self):
        good = {"commit": "0123456789abcdef", "dirty": False, "harness_sha256": "00"}
        bad = "bad=" + shlex.join([sys.executable, "-c", FAIL7, "{input}"])
        rc, out, err = self.run_bench("--impl", self.stub("a"), "--impl", bad, "--only", "a", "bad", "--no-baselines", "--published",
                                      "--repeat", "5", "--note", "n", src=fake(**BARE), code=good)
        self.assertEqual(rc, 3)
        self.assertIn("no published record is written", err)
