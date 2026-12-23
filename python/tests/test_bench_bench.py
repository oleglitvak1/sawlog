"""The benchmark harness (design doc step 2, section 4 and 6).  Stub implementations make the
expected order of runs, answers and exit codes known by construction."""
import contextlib
import io
import json
import os
import shlex
import shutil
import sys
import tempfile
import unittest
from pathlib import Path
from unittest import mock

from sawlog_bench import bench, impls, record

from tests import mutation_check as mc
from tests.test_bench_machine import BARE, fake

SKIP = unittest.skipIf(os.environ.get(mc.IN_MUTATION_RUN), "inside a mutation run")
SIZE = "100KB"  # the smallest size the generator takes, and not the tiny file the startup estimate uses
REPORT_A = b'{"a":1}\n'
REPORT_B = b'{"a":2}\n'
# prints the report; first appends "<name> <basename of input>" to a log; sleeps; allocates
STUB = ("import sys,time,os\n"
        "log,name,rep,inp,delay,mb=sys.argv[1:7]\n"
        "open(log,'a').write(name+' '+os.path.basename(inp)+'\\n')\n"
        "time.sleep(float(delay))\n"
        "b=bytearray(int(mb)*1024*1024); b[::4096]=b'x'*len(b[::4096])\n"
        "sys.stdout.buffer.write(open(rep,'rb').read())\n")
# the first call prints the first report and later calls the second
FLIP = ("import sys,os\n"
        "cnt,rep1,rep2=sys.argv[1:4]\n"
        "if '100KB' not in sys.argv[4]:\n"        # the startup estimate runs on another file and is not counted
        "    sys.stdout.buffer.write(open(rep1,'rb').read()); sys.exit(0)\n"
        "n=int(open(cnt).read()) if os.path.exists(cnt) else 0\n"
        "open(cnt,'w').write(str(n+1))\n"
        "sys.stdout.buffer.write(open(rep1 if n==0 else rep2,'rb').read())\n")


# prints the first report on its second call only (after the warm-up) and the second report on every other call
FLIP_SECOND = ("import sys,os\n"
               "cnt,rep1,rep2=sys.argv[1:4]\n"
               "if '100KB' not in sys.argv[4]:\n"
               "    sys.stdout.buffer.write(open(rep1,'rb').read()); sys.exit(0)\n"
               "n=int(open(cnt).read()) if os.path.exists(cnt) else 0\n"
               "open(cnt,'w').write(str(n+1))\n"
               "sys.stdout.buffer.write(open(rep2 if n==1 else rep1,'rb').read())\n")


class Base(unittest.TestCase):
    def setUp(self):
        self._t = tempfile.TemporaryDirectory()
        self.addCleanup(self._t.cleanup)
        self.d = Path(self._t.name)
        self.out_dir, self.data_dir, self.log = self.d / "out", self.d / "data", self.d / "log.txt"
        (self.d / "a.json").write_bytes(REPORT_A)
        (self.d / "b.json").write_bytes(REPORT_B)

    def stub(self, name, report="a.json", delay=0, mb=1, code=STUB):
        argv = [sys.executable, "-c", code, str(self.log), name, str(self.d / report), "{input}", str(delay), str(mb)]
        return "%s=%s" % (name, shlex.join(argv))

    def run_bench(self, *args, src=None, code=None):
        out, err = io.StringIO(), io.StringIO()
        full = ["--sizes", SIZE, "--out", str(self.out_dir), "--data-dir", str(self.data_dir), "--timeout", "120", *args]
        with contextlib.redirect_stdout(out), contextlib.redirect_stderr(err):
            try:
                rc = bench.main(full, src=src, code=code)
            except SystemExit as e:
                rc = e.code
        return rc, out.getvalue(), err.getvalue()

    def records(self):
        return [json.loads(p.read_text()) for p in sorted(self.out_dir.glob("*.json"))]


@SKIP
class RunTests(Base):
    def test_a_normal_run_and_its_record(self):
        rc, out, err = self.run_bench("--impl", self.stub("a"), "--impl", self.stub("b"), "--only", "a", "b",
                                      "--no-baselines", "--repeat", "3")
        self.assertEqual(rc, 0, out + err)
        lines = out.rstrip("\n").split("\n")
        self.assertEqual(lines[0], "# " + record.SMOKE_BANNER)
        self.assertEqual(lines[-1], record.SMOKE_BANNER)
        (rec,) = self.records()
        self.assertEqual(record.validate(rec), [])
        self.assertEqual(rec["kind"], "smoke")
        (res,) = rec["results"]
        self.assertEqual([e["name"] for e in res["impls"]], ["a", "b"])
        for e in res["impls"]:
            self.assertEqual((e["runs"], len(e["wall_times"]), e["answer_ok"]), (3, 3, True))
            self.assertEqual(e["stats"]["median"], sorted(e["wall_times"])[1])
            self.assertEqual(len(e["report_sha256"]), 64)
        md = next(self.out_dir.glob("*.md")).read_text()
        self.assertEqual(md.split("\n")[0], "# " + record.SMOKE_BANNER)
        self.assertIn("| a | same-task | 3 |", md)

    def test_order_warm_up_and_rotation(self):
        rc, out, err = self.run_bench("--impl", self.stub("a"), "--impl", self.stub("b"), "--impl", self.stub("c"),
                                      "--only", "a", "b", "c", "--no-baselines", "--repeat", "3")
        self.assertEqual(rc, 0, out + err)
        # warm-up in the given order, then rounds rotated left by one each time
        want = ["a", "b", "c"] + ["a", "b", "c"] + ["b", "c", "a"] + ["c", "a", "b"]
        self.assertEqual(self.logged_input_only(), want)
        self.assertIn("run 1/3 a", err)
        self.assertIn("run 3/3 c", err)
        self.assertNotIn("run 4/3", err)
        self.assertNotIn("run 0/3", err)

    def logged_input_only(self):
        return [ln.split()[0] for ln in self.log.read_text().splitlines() if "100kb" in ln.lower()]

    def test_the_warm_up_is_not_in_the_statistics(self):
        # the first call of every stub is slow: with a warm-up it never reaches the timings
        cnt = self.d / "cnt"
        slow_first = ("import sys,os,time\n"
                      "cnt=sys.argv[1]\n"
                      "n=0\n"
                      "if '100KB' in sys.argv[3]:\n"      # the startup estimate runs on another file and is not counted
                      "    n=int(open(cnt).read()) if os.path.exists(cnt) else 0\n"
                      "    open(cnt,'w').write(str(n+1))\n"
                      "time.sleep(0.6 if n==0 and '100KB' in sys.argv[3] else 0)\n"
                      "sys.stdout.buffer.write(open(sys.argv[2],'rb').read())\n")
        argv = [sys.executable, "-c", slow_first, str(cnt), str(self.d / "a.json"), "{input}"]
        spec = "slow=" + shlex.join(argv)
        rc, out, _ = self.run_bench("--impl", spec, "--impl", self.stub("b"), "--only", "slow", "b", "--no-baselines",
                                    "--repeat", "3")
        self.assertEqual(rc, 0, out)
        (rec,) = self.records()
        slow = rec["results"][0]["impls"][0]
        self.assertEqual(len(slow["wall_times"]), 3)
        self.assertLess(max(slow["wall_times"]), 0.5)

    def test_known_sleep_shows_in_median_and_memory_in_peak(self):
        rc, out, _ = self.run_bench("--impl", self.stub("a", delay=0.3, mb=400), "--impl", self.stub("b"),
                                    "--only", "a", "b", "--no-baselines", "--repeat", "3")
        self.assertEqual(rc, 0, out)
        a, b = self.records()[0]["results"][0]["impls"]
        self.assertGreaterEqual(a["stats"]["median"], 0.3)
        self.assertGreaterEqual(a["peak_rss_bytes"], 400 * 1024 * 1024)
        self.assertTrue(a["rss_exact"])
        self.assertLess(b["peak_rss_bytes"], a["peak_rss_bytes"])
        self.assertFalse(b["rss_exact"])  # 1 MB is below the harness's own peak, so it reads as the floor
        self.assertLess(b["peak_rss_bytes"] - b["rss_floor_bytes"], 1024 * 1024)
        self.assertGreaterEqual(a["startup_seconds"], 0.3)

    def test_wrong_answer_is_exit_1_and_has_no_number(self):
        rc, out, _ = self.run_bench("--impl", self.stub("a"), "--impl", self.stub("b", report="b.json"), "--only", "a", "b",
                                    "--no-baselines", "--repeat", "2")
        self.assertEqual(rc, 1)
        row = next(ln for ln in out.split("\n") if ln.startswith("| b "))
        self.assertIn("WRONG ANSWER", row)
        self.assertNotRegex(row, r"\d\.\d\d\d")
        b = self.records()[0]["results"][0]["impls"][1]
        self.assertIs(b["answer_ok"], False)
        self.assertIs(self.records()[0]["results"][0]["impls"][0]["answer_ok"], True)

    def test_the_reference_must_agree_with_its_own_warm_up(self):
        cnt = self.d / "cnt"
        argv = [sys.executable, "-c", FLIP, str(cnt), str(self.d / "a.json"), str(self.d / "b.json"), "{input}"]
        rc, out, _ = self.run_bench("--impl", "flip=" + shlex.join(argv), "--impl", self.stub("b"), "--only", "flip", "b",
                                    "--no-baselines", "--repeat", "2")
        self.assertEqual(rc, 1, out)
        self.assertIn("WRONG ANSWER", out)

    def test_one_wrong_run_in_the_middle_is_caught(self):
        # b answers wrongly only on its second call, which is its first timed run
        cnt = self.d / "cnt2"
        argv = [sys.executable, "-c", FLIP_SECOND, str(cnt), str(self.d / "a.json"), str(self.d / "b.json"), "{input}"]
        rc, out, _ = self.run_bench("--impl", self.stub("a"), "--impl", "mid=" + shlex.join(argv), "--only", "a", "mid",
                                    "--no-baselines", "--repeat", "3")
        self.assertEqual(rc, 1, out)
        self.assertIs(self.records()[0]["results"][0]["impls"][1]["answer_ok"], False)

    def test_the_reference_hash_comes_from_its_warm_up(self):
        # the reference prints A when warmed up and B afterwards; b always prints B: against the warm-up b is wrong
        cnt = self.d / "cnt"
        argv = [sys.executable, "-c", FLIP, str(cnt), str(self.d / "a.json"), str(self.d / "b.json"), "{input}"]
        rc, out, _ = self.run_bench("--impl", "flip=" + shlex.join(argv), "--impl", self.stub("b", report="b.json"),
                                    "--only", "flip", "b", "--no-baselines", "--repeat", "2")
        self.assertEqual(rc, 1, out)
        flip, b = self.records()[0]["results"][0]["impls"]
        self.assertEqual((flip["answer_ok"], b["answer_ok"]), (False, False))

    def test_cpu_time_is_not_wall_time(self):
        rc, out, _ = self.run_bench("--impl", self.stub("a", delay=0.5), "--only", "a", "--no-baselines", "--repeat", "2")
        self.assertEqual(rc, 0, out)
        a = self.records()[0]["results"][0]["impls"][0]
        self.assertGreaterEqual(a["stats"]["median"], 0.5)
        self.assertLess(a["cpu_seconds"], 0.3)

    def test_a_failing_reference_does_not_make_the_others_wrong(self):
        bad = "bad=" + shlex.join([sys.executable, "-c", "import sys; sys.exit(7)", "{input}"])
        rc, out, _ = self.run_bench("--impl", bad, "--impl", self.stub("a"), "--only", "bad", "a", "--no-baselines", "--repeat", "2")
        self.assertEqual(rc, 3, out)
        self.assertNotIn("WRONG ANSWER", out)
        a = self.records()[0]["results"][0]["impls"][1]
        self.assertIsNone(a["answer_ok"])  # nothing to check it against
        row = next(ln for ln in out.split("\n") if ln.startswith("| a "))
        self.assertIn("| - | 1.00x |", row)  # and no speed against the failed reference

    def test_a_rival_added_on_the_command_line_is_timed_and_not_answer_checked(self):
        rc, out, err = self.run_bench("--impl", self.stub("a"), "--only", "a", "--no-baselines", "--repeat", "2",
                                      "--rival", "other=" + shlex.join([sys.executable, "-c", "print('not our report')", "{input}"]))
        self.assertEqual(rc, 0, out + err)
        a, other = self.records()[0]["results"][0]["impls"]
        self.assertEqual((other["name"], other["class"], other["answer_checked"], other["answer_ok"]), ("other", "rival", False, None))
        self.assertIn("not answer-checked", out)
        self.assertEqual(self.records()[0]["params"]["baselines"], ["other"])

    def test_the_output_directory_may_be_nested_and_may_exist(self):
        self.out_dir = self.d / "a" / "b"
        for _ in range(2):  # the second run finds it there
            rc, _, err = self.run_bench("--impl", self.stub("a"), "--only", "a", "--no-baselines", "--repeat", "1")
            self.assertEqual(rc, 0, err)
        self.assertTrue(self.records())

    def test_a_scratch_directory_that_is_already_gone_does_not_fail_the_run(self):
        real = shutil.rmtree

        def gone_first(path, *args, **kwargs):
            real(path)
            real(path, *args, **kwargs)

        with mock.patch.object(bench.shutil, "rmtree", gone_first):
            rc, _, err = self.run_bench("--impl", self.stub("a"), "--only", "a", "--no-baselines", "--repeat", "1")
        self.assertEqual(rc, 0, err)

    def test_a_bad_rival_spec_exits_2(self):
        self.assertEqual(self.run_bench("--rival", "nope")[0], 2)

    def test_a_rival_whose_program_is_missing_is_a_usage_error_not_a_skip(self):
        # a baseline that is not installed is skipped, but a tool the owner asked for by name must be there
        rc, _, err = self.run_bench("--impl", self.stub("a"), "--only", "a", "--no-baselines", "--rival", "x=/nonexistent/tool {input}")
        self.assertEqual(rc, 2)
        self.assertIn("/nonexistent/tool", err)

    def test_an_out_file_implementation_is_checked_on_every_run(self):
        # writes its report to {out}, but only on its first call: the later runs wrote nothing
        marker = self.d / "marker"
        code = ("import sys, os\n"
                "def report(): open(sys.argv[1], 'wb').write(open(sys.argv[4], 'rb').read())\n"
                "if '100KB' not in sys.argv[3]:\n"           # the startup estimate runs on another file
                "    report(); sys.exit(0)\n"
                "if os.path.exists(sys.argv[2]):\n"          # every call on the benchmark input after the first
                "    sys.exit(0)\n"
                "open(sys.argv[2], 'w').close(); report()\n")
        lazy = "lazy=" + shlex.join([sys.executable, "-c", code, "{out}", str(marker), "{input}", str(self.d / "a.json")])
        rc, out, _ = self.run_bench("--impl", self.stub("a"), "--impl", lazy, "--only", "a", "lazy", "--no-baselines", "--repeat", "3")
        self.assertEqual(rc, 3, out)
        self.assertIn("FAILED   lazy", out)
        self.assertIn("empty output", out)

    def test_an_input_the_generator_rejects_and_an_unwritable_output_exit_2(self):
        for args in (["--sizes", "50KB"], ["--out", "/proc/nope/x"], ["--data-dir", "/proc/nope/data"], ["--timeout", "-1"], ["--timeout", "0"]):
            with self.subTest(args=args):
                rc, _, err = self.run_bench("--impl", self.stub("a"), "--only", "a", "--no-baselines", *args)
                self.assertEqual(rc, 2)
                self.assertTrue(err)

    def test_inputs_record_their_flags(self):
        self.run_bench("--impl", self.stub("a"), "--only", "a", "--no-baselines", "--repeat", "2")
        self.assertEqual(self.records()[0]["inputs"][0]["flags"], {"clean": False, "no_final_newline": False})

    def test_failures_exit_3(self):
        bad = "bad=" + shlex.join([sys.executable, "-c", "import sys; sys.exit(7)", "{input}"])
        rc, out, _ = self.run_bench("--impl", self.stub("a"), "--impl", bad, "--only", "a", "bad", "--no-baselines", "--repeat", "2")
        self.assertEqual(rc, 3)
        self.assertIn("FAILED   bad", out)
        self.assertIn("exit code 7", out)

    def test_a_failure_and_a_wrong_answer_exit_3(self):
        bad = "bad=" + shlex.join([sys.executable, "-c", "import sys; sys.exit(7)", "{input}"])
        rc, out, _ = self.run_bench("--impl", self.stub("a"), "--impl", self.stub("w", report="b.json"), "--impl", bad,
                                    "--only", "a", "w", "bad", "--no-baselines", "--repeat", "2")
        self.assertEqual(rc, 3, out)
        self.assertIn("WRONG ANSWER", out)

    def test_usage_errors_exit_2(self):
        for args in (["--repeat", "0"], ["--impl", "nope"], ["--only", "zzz"], ["--baseline", "zzz"]):
            with self.subTest(args=args):
                rc, _, err = self.run_bench(*args)
                self.assertEqual(rc, 2)
                self.assertTrue(err)
        rc, _, _ = self.run_bench("--sizes", "nonsense")
        self.assertEqual(rc, 2)

    def test_note_and_params_are_recorded(self):
        rc, out, _ = self.run_bench("--impl", self.stub("a"), "--only", "a", "--no-baselines", "--repeat", "2", "--note", "lid open")
        self.assertEqual(rc, 0, out)
        p = self.records()[0]["params"]
        self.assertEqual((p["note"], p["seed"], p["sizes"], p["repeat"]), ("lid open", 42, [SIZE], {SIZE: 2}))
        self.assertIn("a", p["implementations"])

    def test_machine_facts_and_both_load_readings_are_recorded(self):
        loads = iter([(1.0, 2.0, 3.0), (4.0, 5.0, 6.0)] + [(9.0, 9.0, 9.0)] * 5)
        src = fake(**BARE, cores=6)
        src.loadavg = lambda: next(loads)
        rc, _, _ = self.run_bench("--impl", self.stub("a"), "--only", "a", "--no-baselines", "--repeat", "2", src=src)
        self.assertEqual(rc, 0)
        m = self.records()[0]["machine"]
        self.assertEqual((m["cores"], m["cpu_model"], m["load_before"], m["load_after"]), (6, "Fancy CPU @ 3.0GHz", [1.0, 2.0, 3.0], [4.0, 5.0, 6.0]))

    def test_baselines_run_unchecked_and_missing_ones_are_skipped(self):
        rc, out, err = self.run_bench("--impl", self.stub("a"), "--only", "a", "--baseline", "wc-l", "--repeat", "2")
        self.assertEqual(rc, 0, out + err)
        a, wc = self.records()[0]["results"][0]["impls"]
        self.assertEqual((wc["name"], wc["class"], wc["answer_checked"], wc["answer_ok"], wc["runs"]), ("wc-l", "floor", False, None, 2))
        self.assertIsNone(wc["report_sha256"])
        self.assertIsNone(wc["startup_seconds"])
        empty = self.d / "empty"
        empty.mkdir()
        with mock.patch.dict(os.environ, {"PATH": str(empty)}):
            rc, out, err = self.run_bench("--impl", self.stub("a"), "--only", "a", "--baseline", "wc-l", "--repeat", "2",
                                          "--out", str(self.d / "out2"))
        self.assertEqual(rc, 0, out + err)
        entries = json.loads(next((self.d / "out2").glob("*.json")).read_text())["results"][0]["impls"]
        self.assertEqual(entries[1], {"name": "wc-l", "class": "floor", "answer_checked": False, "skipped": "not installed: wc"})
        self.assertIn("Skipped: wc-l (not installed: wc)", out)

    def test_no_baselines(self):
        rc, _, _ = self.run_bench("--impl", self.stub("a"), "--only", "a", "--no-baselines", "--repeat", "2")
        self.assertEqual(rc, 0)
        self.assertEqual([e["name"] for e in self.records()[0]["results"][0]["impls"]], ["a"])


@SKIP
class RunCountTests(unittest.TestCase):
    def test_default_repeats_by_size(self):
        self.assertEqual({s: bench.repeat_for(s, None) for s in ("tiny", "small", "medium", "large")},
                         {"tiny": 7, "small": 7, "medium": 5, "large": 3})
        self.assertEqual(bench.repeat_for("large", 9), 9)
        self.assertEqual(bench.repeat_for("12MB", None), 5)

    def test_the_slow_implementations_run_once_at_large_only(self):
        scan, other = impls.builtin()[0], impls.parse_impl("x=prog {input}")
        self.assertEqual(bench.runs_for(scan, "large", 3), (1, False))   # one run, no warm-up
        self.assertEqual(bench.runs_for(scan, "medium", 5), (5, True))
        self.assertEqual(bench.runs_for(other, "large", 3), (3, True))

    def test_a_memory_reading_within_a_megabyte_of_the_floor_is_not_exact(self):
        entry = bench.Entry(impls.parse_impl("x=prog {input}"))
        mib = 1024 * 1024
        for extra, want in ((0, False), (mib, False), (mib + 1, True), (50 * mib, True)):
            entry.runs = [{"wall": 1.0, "cpu": 1.0, "rss": 100 * mib + extra, "floor": 100 * mib, "sha256": "h"}]
            entry.warm_hash = "h"
            with self.subTest(extra=extra):
                self.assertIs(bench.entry_record(entry, "h", 10, None)["rss_exact"], want)

    def test_no_warm_up_means_no_warm_up_hash_in_the_answer_check(self):
        entry = bench.Entry(impls.parse_impl("x=prog {input}"))
        entry.runs = [{"wall": 1.0, "cpu": 1.0, "rss": 1, "floor": 1, "sha256": "h"}]
        self.assertEqual(entry.hashes(), ["h"])
        entry.warm_hash = "w"
        self.assertEqual(entry.hashes(), ["w", "h"])
        entry.warm_hash = None
        self.assertIs(bench.entry_record(entry, "h", 10, None)["answer_ok"], True)

    def test_the_peak_is_the_largest_run_and_the_cpu_the_median(self):
        entry = bench.Entry(impls.parse_impl("x=prog {input}"))
        entry.warm_hash = "h"
        mib = 1024 * 1024
        entry.runs = [{"wall": 1.0, "cpu": c, "rss": r * mib, "floor": 10 * mib, "sha256": "h"} for c, r in ((0.5, 20), (0.9, 50), (0.7, 30))]
        rec = bench.entry_record(entry, "h", 10, None)
        self.assertEqual((rec["peak_rss_bytes"], rec["cpu_seconds"]), (50 * mib, 0.7))

    def test_the_default_output_directory(self):
        self.assertEqual(bench.DEFAULT_OUT, impls.PYDIR.parent / "data" / "bench")


@SKIP
class PublishedTests(Base):
    GOOD = {"commit": "0123456789abcdef", "dirty": False, "harness_sha256": "00"}

    def pub(self, *args, src=None, code=None):
        return self.run_bench("--impl", self.stub("a"), "--impl", self.stub("b"), "--only", "a", "b", "--no-baselines",
                              "--published", *args, src=src or fake(**BARE), code=code or self.GOOD)

    def test_a_refused_run_exits_4_names_every_gate_and_runs_nothing(self):
        rc, out, err = self.pub("--repeat", "2", code=dict(self.GOOD, dirty=True))
        self.assertEqual(rc, 4)
        self.assertIn("the git tree is not clean", err)
        self.assertIn("runs only 2 times", err)
        self.assertIn("--note", err)
        self.assertFalse(self.log.exists())
        self.assertEqual(list(self.out_dir.glob("*")) if self.out_dir.exists() else [], [])

    def test_a_virtual_machine_is_refused(self):
        rc, _, err = self.pub("--repeat", "5", "--note", "n", src=fake(files={**BARE["files"], "/.dockerenv": ""}))
        self.assertEqual(rc, 4)
        self.assertIn("container or virtual machine", err)

    def test_a_passing_published_run(self):
        rc, out, err = self.pub("--repeat", "5", "--note", "plugged in, quiet")
        self.assertEqual(rc, 0, out + err)
        banner = record.banner("published", self.records()[0]["machine"], self.GOOD)
        self.assertEqual(out.split("\n")[0], "# " + banner)
        self.assertEqual(out.rstrip("\n").split("\n")[-1], banner)
        rec = self.records()[0]
        self.assertEqual((rec["kind"], rec["params"]["note"], rec["code"]["commit"]), ("published", "plugged in, quiet", self.GOOD["commit"]))
        self.assertIn("-published-", next(self.out_dir.glob("*.json")).name)

    def test_a_failure_leaves_no_published_record_either(self):
        bad = "bad=" + shlex.join([sys.executable, "-c", "import sys; sys.exit(7)", "{input}"])
        rc, out, _ = self.run_bench("--impl", self.stub("a"), "--impl", bad, "--only", "a", "bad", "--no-baselines",
                                    "--published", "--repeat", "5", "--note", "n", src=fake(**BARE), code=self.GOOD)
        self.assertEqual(rc, 3)
        self.assertEqual(list(self.out_dir.glob("*published*")), [])
        self.assertNotIn("PUBLISHED BENCHMARK", out)
        self.assertEqual(self.records()[0]["kind"], "smoke")

    def test_a_wrong_answer_leaves_no_published_record(self):
        rc, out, _ = self.run_bench("--impl", self.stub("a"), "--impl", self.stub("b", report="b.json"), "--only", "a", "b",
                                    "--no-baselines", "--published", "--repeat", "5", "--note", "n",
                                    src=fake(**BARE), code=self.GOOD)
        self.assertEqual(rc, 1)
        self.assertEqual(list(self.out_dir.glob("*published*")), [])
        self.assertNotIn("PUBLISHED BENCHMARK", out)


@SKIP
class RealRun(Base):
    def test_builtins_and_baselines_on_a_small_file(self):
        rc, out, err = self.run_bench("--repeat", "2")
        self.assertEqual(rc, 0, out + err)
        (rec,) = self.records()
        self.assertEqual(record.validate(rec), [])
        names = [e["name"] for e in rec["results"][0]["impls"]]
        self.assertEqual(names[:2], ["py-scan", "py-re"])
        self.assertTrue(all(e["answer_ok"] for e in rec["results"][0]["impls"][:2]))
        self.assertEqual(rec["results"][0]["impls"][0]["report_sha256"], rec["results"][0]["impls"][1]["report_sha256"])
        self.assertTrue({"wc-l", "rg-count", "sed-sort-uniq"} & set(names))
