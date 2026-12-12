"""Statistics and the process runner of sawlog_bench (design doc step 2, sections 4.1 and 4.2)."""
import hashlib
import json
import os
import statistics
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path

from sawlog_bench import runner, stats

from tests import mutation_check as mc

PYDIR = Path(__file__).resolve().parent.parent
SKIP = unittest.skipIf(os.environ.get(mc.IN_MUTATION_RUN), "inside a mutation run")


@SKIP
class StatsTests(unittest.TestCase):
    def test_hand_computed_values(self):
        # 1, 2, 3, 10: mean 4, median 2.5, sample variance (9+4+1+36)/3 = 50/3
        s = stats.summarize([10.0, 1.0, 3.0, 2.0])
        self.assertEqual((s["n"], s["min"], s["max"], s["median"], s["mean"]), (4, 1.0, 10.0, 2.5, 4.0))
        self.assertAlmostEqual(s["stdev"], (50 / 3) ** 0.5, places=12)
        self.assertAlmostEqual(s["cv"], (50 / 3) ** 0.5 / 4.0, places=12)

    def test_odd_count_median_and_agreement_with_stdlib(self):
        for xs in ([5.0], [2.0, 9.0], [3.0, 1.0, 2.0], [0.5, 0.25, 0.75, 0.125, 1.0]):
            with self.subTest(xs=xs):
                s = stats.summarize(xs)
                self.assertEqual(s["median"], statistics.median(xs))
                self.assertAlmostEqual(s["mean"], statistics.mean(xs))
                if len(xs) > 1:
                    self.assertAlmostEqual(s["stdev"], statistics.stdev(xs))  # sample, not population

    def test_one_run_has_zero_stdev_and_zero_cv(self):
        s = stats.summarize([2.0])
        self.assertEqual((s["stdev"], s["cv"]), (0.0, 0.0))

    def test_zero_mean_gives_no_cv(self):
        self.assertIsNone(stats.summarize([0.0, 0.0])["cv"])

    def test_empty_is_an_error(self):
        with self.assertRaises(ValueError):
            stats.summarize([])

    def test_noisy_threshold_is_five_percent_strictly_over(self):
        self.assertFalse(stats.is_noisy({"cv": 0.05}))
        self.assertTrue(stats.is_noisy({"cv": 0.0501}))
        self.assertFalse(stats.is_noisy({"cv": None}))

    def test_throughput_uses_decimal_megabytes(self):
        self.assertEqual(stats.mb_per_s(10_000_000, 2.0), 5.0)
        self.assertIsNone(stats.mb_per_s(10, 0.0))


def py(code):
    return [sys.executable, "-c", code]


@SKIP
class RunnerTests(unittest.TestCase):
    def setUp(self):
        self._t = tempfile.TemporaryDirectory()
        self.addCleanup(self._t.cleanup)
        self.out = Path(self._t.name) / "out.bin"

    def test_output_goes_to_the_file_and_exit_code_is_returned(self):
        r = runner.run(py("import sys; sys.stdout.write('hi'); sys.exit(3)"), self.out, timeout=30)
        self.assertEqual((r.returncode, r.timed_out), (3, False))
        self.assertEqual(self.out.read_bytes(), b"hi")

    def test_wall_time_covers_a_known_sleep(self):
        r = runner.run(py("import time; time.sleep(0.3)"), self.out, timeout=30)
        self.assertGreaterEqual(r.wall, 0.3)
        self.assertLess(r.wall, 5.0)

    def test_cpu_time_of_a_spinner_versus_a_sleeper(self):
        spin = runner.run(py("import time\nt=time.process_time()\nwhile time.process_time()-t<0.4: pass"), self.out, timeout=30)
        sleep = runner.run(py("import time; time.sleep(0.4)"), self.out, timeout=30)
        self.assertGreater(spin.user + spin.system, 0.3)
        self.assertLess(sleep.user + sleep.system, 0.2)

    def test_peak_memory_is_per_child_not_the_running_maximum(self):
        # What this proves: a small child that runs after a big one does not read the big one's peak, which
        # RUSAGE_CHILDREN would give.  A child never reads below this process's own peak (the floor), and that
        # peak depends on what the test process has done so far, so the claim is stated against the floor.
        touch = "b = bytearray(%d*1024*1024); b[::4096] = b'x' * len(b[::4096])"  # the slice write touches every page
        big = runner.run(py(touch % 300), self.out, timeout=30)
        small = runner.run(py(touch % 8), self.out, timeout=30)
        mib = 1024 * 1024
        self.assertGreaterEqual(big.maxrss, 300 * mib)
        self.assertLessEqual(small.maxrss, max(small.floor, 64 * mib) + 2 * mib)  # its floor, or its own few MB
        # the check only means something while the floor is well below the big child's peak
        self.assertLess(small.floor, 250 * mib, "the test process is too big for this check to tell the cases apart")

    def fresh(self, code):
        """Run `code` in a new interpreter: the peak of a process never goes down, so tests of the floor need their own."""
        done = subprocess.run([sys.executable, "-c", "import json, sys\nsys.path.insert(0, %r)\n" % str(PYDIR) + code],
                              capture_output=True, text=True, check=True)
        return json.loads(done.stdout)

    def test_a_small_child_reads_as_the_harness_floor_not_below_it(self):
        # the kernel keeps the parent's peak across exec: with a big parent a small child reads as the parent's peak
        got = self.fresh(
            "from sawlog_bench import runner\n"
            "big = bytearray(150*1024*1024); big[::4096] = b'x'*len(big[::4096])\n"
            "r = runner.run([sys.executable, '-c', 'b = bytearray(8*1024*1024); b[::4096] = b\"x\"*len(b[::4096])'], '/dev/null', 30)\n"
            "print(json.dumps([r.floor, r.maxrss]))\n")
        floor, maxrss = got
        self.assertGreaterEqual(floor, 150 * 1024 * 1024)
        self.assertGreaterEqual(maxrss, floor)
        self.assertLess(maxrss - floor, 2 * 1024 * 1024)  # reads as the floor: the true peak is unknown, at most this

    def test_a_child_above_the_floor_reads_its_own_peak(self):
        floor, maxrss = self.fresh(
            "from sawlog_bench import runner\n"
            "r = runner.run([sys.executable, '-c', 'b = bytearray(300*1024*1024); b[::4096] = b\"x\"*len(b[::4096])'], '/dev/null', 30)\n"
            "print(json.dumps([r.floor, r.maxrss]))\n")
        self.assertLess(floor, 300 * 1024 * 1024)      # below the child's own peak, whatever the test process has grown to
        self.assertGreaterEqual(maxrss, 300 * 1024 * 1024)
        self.assertLess(maxrss, 300 * 1024 * 1024 + 60 * 1024 * 1024)  # the child's own 300 MB, not floor plus 300

    def test_maxrss_unit_conversion(self):
        self.assertEqual(runner.rss_bytes(1000, "linux"), 1_024_000)  # KiB on Linux
        self.assertEqual(runner.rss_bytes(1000, "darwin"), 1000)      # bytes on macOS

    def test_timeout_kills_the_process(self):
        r = runner.run(py("import time; time.sleep(60)"), self.out, timeout=0.5)
        self.assertTrue(r.timed_out)
        self.assertLess(r.wall, 10.0)

    def test_a_timeout_kills_the_children_of_the_process_too(self):
        pidfile = Path(self._t.name) / "pid"
        code = ("import subprocess, sys, time\n"
                "p = subprocess.Popen([sys.executable, '-c', 'import time; time.sleep(60)'])\n"
                "open(sys.argv[1], 'w').write(str(p.pid))\n"
                "time.sleep(60)\n")
        r = runner.run(py(code) + [str(pidfile)], self.out, timeout=1.5)
        self.assertTrue(r.timed_out)
        pid = int(pidfile.read_text())
        for _ in range(50):  # the kill is asynchronous
            try:
                os.kill(pid, 0)
            except ProcessLookupError:
                break
            import time
            time.sleep(0.1)
        else:
            os.kill(pid, 9)
            self.fail("the grandchild survived the timeout")

    def test_an_interrupt_kills_the_child_it_was_waiting_for(self):
        # Ctrl-C reaches the harness only, because the child has its own session: the harness must clean up
        import signal
        import time
        pidfile = Path(self._t.name) / "pid"
        code = ("import signal, sys\nsys.path.insert(0, %r)\nfrom sawlog_bench import runner\n"
                "signal.signal(signal.SIGINT, signal.default_int_handler)\n"  # a job started in the background has SIGINT ignored
                "runner.run(['sh', '-c', 'echo $$ > ' + sys.argv[1] + '; exec sleep 37'], '/dev/null', 600)\n" % str(PYDIR))
        harness = subprocess.Popen([sys.executable, "-c", code, str(pidfile)], stderr=subprocess.DEVNULL)
        for _ in range(100):
            if pidfile.exists() and pidfile.read_text().strip():
                break
            time.sleep(0.1)
        pid = int(pidfile.read_text())
        harness.send_signal(signal.SIGINT)
        self.assertNotEqual(harness.wait(timeout=30), 0)  # it died of the interrupt
        for _ in range(50):
            try:
                os.kill(pid, 0)
            except ProcessLookupError:
                break
            time.sleep(0.1)
        else:
            os.kill(pid, 9)
            self.fail("the child outlived the interrupted harness")

    def test_the_timer_does_not_keep_the_process_alive_after_a_fast_run(self):
        # a timer left running would hold the interpreter open until the timeout, an hour by default
        code = ("import sys\nsys.path.insert(0, %r)\nfrom sawlog_bench import runner\n"
                "runner.run([sys.executable, '-c', 'pass'], '/dev/null', 600)\n" % str(PYDIR))
        subprocess.run([sys.executable, "-c", code], timeout=60, check=True)

    def test_a_run_that_finishes_is_never_reported_as_timed_out(self):
        for _ in range(30):
            r = runner.run(py("pass"), self.out, timeout=0.05)
            if not r.timed_out:
                self.assertEqual(r.returncode, 0)  # whichever way the race went, the flag matches what happened

    def test_a_missing_program_raises(self):
        with self.assertRaises(runner.StartError):
            runner.run(["/nonexistent/prog"], self.out, timeout=5)

    def test_stdin_is_dev_null_and_the_environment_is_inherited_and_extended(self):
        code = ("import os; n = os.stat('/dev/null'); i = os.fstat(0); "
                "print(i.st_rdev == n.st_rdev and i.st_mode == n.st_mode, 'PATH' in os.environ, os.environ.get('SAWLOG_T'))")
        r = runner.run(py(code), self.out, timeout=30, env={"SAWLOG_T": "v"})
        self.assertEqual(r.returncode, 0)
        self.assertEqual(self.out.read_text().strip(), "True True v")

    def test_env_and_cwd_are_applied(self):
        r = runner.run(py("import os; print(os.environ['SAWLOG_T'], os.getcwd())"), self.out, timeout=30,
                       env={"SAWLOG_T": "v"}, cwd=self._t.name)
        self.assertEqual(r.returncode, 0)
        self.assertEqual(self.out.read_text().split()[0], "v")
        self.assertEqual(os.path.realpath(self.out.read_text().split()[1]), os.path.realpath(self._t.name))

    def test_hash_file_matches_an_independent_sha256_and_streams(self):
        data = os.urandom(3 * 1024 * 1024 + 17)
        self.out.write_bytes(data)
        want = subprocess.run(["sha256sum", str(self.out)], capture_output=True, text=True, check=True).stdout.split()[0]
        self.assertEqual(runner.hash_file(self.out), want)  # an independent tool
        self.assertEqual(runner.hash_file(self.out, chunk=1000), hashlib.sha256(data).hexdigest())
        self.out.write_bytes(b"")
        self.assertEqual(runner.hash_file(self.out), hashlib.sha256(b"").hexdigest())
