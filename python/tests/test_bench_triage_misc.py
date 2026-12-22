"""Edge cases of the small modules of sawlog_bench: stats, runner, suite, record, machine, diff, impls.
Expected values are written out by hand (or by an independent tool)."""
import copy
import json
import os
import shlex
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path
from unittest import mock

from sawlog_bench import diff, impls, machine, record, runner, stats, suite

from tests import mutation_check as mc
from tests.test_bench_diff import BASE, edited, enc, tpl
from tests.test_bench_machine import BARE, fake
from tests.test_bench_record import impl_entry, sample_record

SKIP = unittest.skipIf(os.environ.get(mc.IN_MUTATION_RUN), "inside a mutation run")


@SKIP
class StatsEdges(unittest.TestCase):
    def test_empty_message(self):
        with self.assertRaisesRegex(ValueError, "^no timings$"):
            stats.summarize([])

    def test_a_negative_mean_has_no_cv_and_negative_seconds_no_throughput(self):
        self.assertIsNone(stats.summarize([-1.0, -2.0])["cv"])
        self.assertIsNone(stats.mb_per_s(10, -1.0))
        self.assertEqual(stats.mb_per_s(2_000_000, 1.0), 2.0)


@SKIP
class RunnerEdges(unittest.TestCase):
    def test_rss_units_by_platform(self):
        self.assertEqual(runner.rss_bytes(1000, "cygwin"), 1_024_000)  # anything but darwin is KiB
        self.assertEqual(runner.rss_bytes(1000, "darwin"), 1000)
        with mock.patch.object(sys, "platform", "darwin"):
            self.assertEqual(runner.rss_bytes(1000), 1000)           # the default is this machine's platform
        with mock.patch.object(sys, "platform", "linux"):
            self.assertEqual(runner.rss_bytes(1000), 1_024_000)

    def test_start_error_names_the_program_not_the_last_argument(self):
        with self.assertRaises(runner.StartError) as cm:
            runner.run(["/nonexistent/prog", "arg"], os.devnull, 5)
        self.assertTrue(str(cm.exception).startswith("cannot start '/nonexistent/prog': "), str(cm.exception))
        self.assertTrue(str(cm.exception).endswith("'/nonexistent/prog'"), str(cm.exception))  # the OS message, nothing appended

    def test_a_timer_that_fires_just_after_the_child_exited_is_not_a_timeout(self):
        # simulate the race: the timer's callback runs after wait4 has returned and before the run is marked done
        callbacks = []
        for code, why in (("pass", "exit 0"), ("import os, signal; signal.signal(signal.SIGTERM, signal.SIG_DFL); os.kill(os.getpid(), signal.SIGTERM)", "died of SIGTERM")):
            callbacks.clear()

            class FakeTimer:
                def __init__(self, interval, fn):
                    callbacks.append(fn)

                def start(self):
                    pass

                def cancel(self):
                    pass
            real = os.wait4

            def wait4_then_fire(pid, opts, real=real):
                result = real(pid, opts)
                callbacks[0]()
                return result
            with self.subTest(why=why), mock.patch.object(runner.threading, "Timer", FakeTimer), \
                    mock.patch.object(runner.os, "wait4", wait4_then_fire):
                r = runner.run([sys.executable, "-c", code], os.devnull, 30)
            self.assertFalse(r.timed_out)

    def test_an_interrupt_ends_the_harness_with_the_interrupt_not_another_error(self):
        import signal
        import time
        with tempfile.TemporaryDirectory() as d:
            pidfile = Path(d) / "pid"
            pydir = Path(__file__).resolve().parent.parent
            code = ("import signal, sys\nsys.path.insert(0, %r)\nfrom sawlog_bench import runner\n"
                    "signal.signal(signal.SIGINT, signal.default_int_handler)\n"  # a job started in the background has SIGINT ignored
                    "runner.run(['sh', '-c', 'echo $$ > ' + sys.argv[1] + '; exec sleep 37'], '/dev/null', 600)\n" % str(pydir))
            harness = subprocess.Popen([sys.executable, "-c", code, str(pidfile)], stderr=subprocess.DEVNULL)
            try:
                for _ in range(100):
                    if pidfile.exists() and pidfile.read_text().strip():
                        break
                    time.sleep(0.1)
                else:
                    self.fail("the child never started")
                harness.send_signal(signal.SIGINT)
                self.assertEqual(harness.wait(timeout=30), -signal.SIGINT)  # KeyboardInterrupt, not an OSError from the cleanup
            finally:
                harness.kill()
                harness.wait()


@SKIP
class SuiteEdges(unittest.TestCase):
    def test_unknown_suite_message(self):
        with self.assertRaisesRegex(ValueError, r"^unknown suite 'huge' \(smoke or full\)$"):
            suite.suite_specs("huge")

    def test_a_recorded_hash_that_sorts_above_the_real_one_is_still_stale(self):
        with tempfile.TemporaryDirectory() as d:
            spec = suite.GenSpec(7, "tiny", False, False)
            p = suite.ensure(spec, d)
            good = p.read_bytes()
            side = Path(str(p) + ".sha256")
            for fake_hash in ("f" * 64, "0" * 64):
                side.write_text("%s  %s\n" % (fake_hash, p.name))
                p.write_bytes(b"x")
                suite.ensure(spec, d)
                self.assertEqual(p.read_bytes(), good, fake_hash)

    def test_the_record_is_in_sha256sum_format_and_checks_with_sha256sum(self):
        with tempfile.TemporaryDirectory() as d:
            p = suite.ensure(suite.GenSpec(7, "tiny", False, False), d)
            side = Path(str(p) + ".sha256")
            self.assertRegex(side.read_text(), r"^[0-9a-f]{64}  gen-7-tiny\.log\n$")
            done = subprocess.run(["sha256sum", "-c", side.name], cwd=d, capture_output=True, text=True)
            self.assertEqual((done.returncode, done.stdout), (0, "gen-7-tiny.log: OK\n"))

    def test_a_generator_that_fails_is_reported_with_its_command_and_message(self):
        failed = subprocess.CompletedProcess([], 2, stdout="", stderr=" boom \n")
        with tempfile.TemporaryDirectory() as d, mock.patch.object(suite.subprocess, "run", return_value=failed) as run:
            with self.assertRaises(suite.SuiteError) as cm:
                suite.ensure(suite.GenSpec(1, "tiny", True, True), d)
        out = str(Path(d).resolve() / "gen-1-tiny-clean-nofinalnl.log")
        self.assertEqual(str(cm.exception),
                         "the generator failed (--seed 1 --size tiny --out %s --clean --no-final-newline): boom" % out)
        self.assertEqual(run.call_args.args[0][3:], ["--seed", "1", "--size", "tiny", "--out", out, "--clean", "--no-final-newline"])
        # killed by a signal is a failure too
        killed = subprocess.CompletedProcess([], -9, stdout="", stderr="")
        with tempfile.TemporaryDirectory() as d, mock.patch.object(suite.subprocess, "run", return_value=killed):
            with self.assertRaises(suite.SuiteError):
                suite.ensure(suite.GenSpec(1, "tiny", False, False), d)


@SKIP
class RecordEdges(unittest.TestCase):
    def table(self, rec):
        return record.render_markdown(rec).split("\n")

    def test_banner_rejects_every_other_kind(self):
        for kind in ("", "a", "q", "zzz", "Smoke"):
            with self.subTest(kind=kind), self.assertRaises(ValueError) as cm:
                record.banner(kind, {}, {})
            self.assertEqual(str(cm.exception), "unknown kind %r" % kind)

    def test_published_banner_with_no_commit(self):
        m = {"cpu_model": "C", "cores": 2, "platform": "P"}
        self.assertEqual(record.banner("published", m, {"commit": None}),
                         "PUBLISHED BENCHMARK: C, 2 cores, P; commit , clean tree, answers verified on every run.")

    def test_both_kinds_validate_and_other_values_do_not(self):
        self.assertEqual(record.validate(sample_record("published")), [])
        self.assertEqual(record.validate(sample_record("smoke")), [])
        self.assertEqual(record.validate(dict(sample_record(), kind="publishedX")), ["kind must be smoke or published"])

    def test_wrong_values_are_named(self):
        rec = sample_record()
        self.assertEqual(record.validate(dict(rec, schema_version=True)), ["schema_version has the wrong type"])
        for v in (0, 2):
            self.assertEqual(record.validate(dict(rec, schema_version=v)), ["schema_version must be 1"])
        for banner in ("", "A", "z" * 300):
            self.assertEqual(record.validate(dict(rec, banner=banner)), ["banner does not match the kind"])

    def test_nothing_to_table_when_there_are_no_results(self):
        rec = sample_record(impls=[])
        self.assertIn("## gen-42-small.log (10000000 bytes)", self.table(rec))

    def test_zero_and_negative_medians_have_no_ratios_and_no_cv(self):
        rec = sample_record(impls=[impl_entry("py-scan", "same-task", [0.0, 0.0]), impl_entry("py-re", "same-task", [-1.0])])
        rows = {ln.split(" | ")[0].lstrip("| "): ln for ln in self.table(rec) if ln.startswith("| ") and "median" not in ln and "---" not in ln}
        self.assertEqual(rows["py-scan"], "| py-scan | same-task | 2 | 0.000 | 0.000 | - | - | 31.0 | 2.00 | - | - |  |")
        self.assertEqual(rows["py-re"], "| py-re | same-task | 1 | -1.000 | -1.000 | - | - | 31.0 | 2.00 | - | - | runs: 1 |")

    def test_a_row_with_no_positive_median_has_no_ratio_against_a_good_reference(self):
        rec = sample_record(impls=[impl_entry("py-scan", "same-task", [2.0]), impl_entry("zero", "same-task", [0.0]),
                                   impl_entry("neg", "same-task", [-1.0])])
        rows = {ln.split(" | ")[0].lstrip("| "): ln for ln in self.table(rec) if ln.startswith("| ") and "median" not in ln and "---" not in ln}
        self.assertTrue(rows["zero"].endswith("| - | - | runs: 1 |"), rows["zero"])
        self.assertTrue(rows["neg"].endswith("| - | - | runs: 1 |"), rows["neg"])
        self.assertIn("| 1.00x |", rows["py-scan"])

    def test_several_skipped_implementations_are_listed_with_commas(self):
        rec = sample_record(impls=[impl_entry("py-scan", "same-task", [2.0]),
                                   {"name": "a", "class": "floor", "answer_checked": False, "skipped": "not installed: a"},
                                   {"name": "b", "class": "floor", "answer_checked": False, "skipped": "failed: exit code 7", "failed": True}])
        self.assertIn("Skipped: a (not installed: a), b (failed: exit code 7)", self.table(rec))

    def test_with_nothing_answer_checked_there_is_no_best_same_task(self):
        rec = sample_record(impls=[impl_entry("wc-l", "floor", [2.0, 2.0], checked=False)])
        row = next(ln for ln in self.table(rec) if ln.startswith("| wc-l "))
        self.assertEqual(row, "| wc-l | floor | 2 | 2.000 | 2.000 | 0.0% | 5.0 | 31.0 | 2.00 | 1.00x | - | not answer-checked |")

    def test_the_exact_markdown_of_a_record(self):
        rec = sample_record()
        rec["code"] = {"commit": "0123456789abcdef", "dirty": True}
        rec["failures"] = ["FAILED   x on gen-42-small.log: exit code 7"]
        text = record.render_markdown(rec)
        want = (
            "# " + record.SMOKE_BANNER + "\n\n"
            "Machine: Fancy CPU, 4 cores, Linux-6\n"
            "Commit: 0123456789ab (dirty tree)\n\n"
            "## gen-42-small.log (10000000 bytes)\n\n"
            "| implementation | class | runs | median s | min s | CV | MB/s | peak MB | CPU s | speed vs ref | speed vs best same-task | flags |\n"
            "|---|---|---|---|---|---|---|---|---|---|---|---|\n"
            "| py-scan | same-task | 5 | 2.000 | 2.000 | 0.0% | 5.0 | 31.0 | 2.00 | 1.00x | 0.25x |  |\n"
            "| py-re | same-task | 5 | 0.500 | 0.500 | 20.3% | 20.0 | 31.0 | 2.00 | 4.00x | 1.00x | noisy |\n"
            "| wc-l | floor | 1 | 0.010 | 0.010 | 0.0% | 1000.0 | 31.0 | 2.00 | 200.00x | 50.00x | runs: 1, not answer-checked |\n\n"
            "Skipped: rg-count (not installed)\n\n"
            "Failures:\n- FAILED   x on gen-42-small.log: exit code 7\n\n"
            + record.SMOKE_BANNER + "\n")
        self.assertEqual(text, want)

    def test_a_record_with_nothing_skipped_and_no_failures_and_no_commit(self):
        rec = sample_record(impls=[impl_entry("py-scan", "same-task", [2.0, 2.0])])
        rec["code"] = {"commit": None, "dirty": False}
        text = record.render_markdown(rec)
        self.assertNotIn("Skipped", text)
        self.assertNotIn("Failures", text)
        self.assertIn("Commit: unknown\n", text)
        self.assertNotIn("dirty", text)
        self.assertTrue(text.endswith(record.SMOKE_BANNER + "\n"))
        self.assertEqual(text.count("\n\n"), 4)  # after the title, the machine block, the heading, the table


@SKIP
class MachineEdges(unittest.TestCase):
    def test_read_survives_invalid_utf8_and_missing_files(self):
        with tempfile.TemporaryDirectory() as d:
            p = Path(d) / "f"
            p.write_bytes(b"ab\xffcd")
            self.assertEqual(machine._read(str(p)), "ab\ufffdcd")
            self.assertIsNone(machine._read(str(Path(d) / "missing")))

    def test_command_runs_with_a_limit_and_keeps_only_a_clean_exit(self):
        with mock.patch.object(machine.subprocess, "run", return_value=subprocess.CompletedProcess([], 0, stdout="x")) as run:
            self.assertEqual(machine._command(["a"]), "x")
        self.assertEqual(run.call_args.kwargs, {"capture_output": True, "text": True, "timeout": 10})
        self.assertEqual(machine._command(["sh", "-c", "echo hi"]), "hi\n")
        self.assertIsNone(machine._command(["sh", "-c", "echo hi; exit 3"]))
        self.assertIsNone(machine._command(["sh", "-c", "kill -9 $$"]))
        self.assertIsNone(machine._command(["/nonexistent/prog"]))
        with mock.patch.object(machine.subprocess, "run", side_effect=subprocess.TimeoutExpired("x", 10)):
            self.assertIsNone(machine._command(["x"]))

    def test_platform_is_darwin_only_when_it_says_so(self):
        for plat, want in (("darwin", True), ("linux", False), ("aix", False), ("cygwin", False), ("freebsd", False)):
            self.assertIs(machine._darwin(fake(plat=plat)), want, plat)
        src = fake(files={"/proc/cpuinfo": "model name\t: Linux CPU\n"}, commands={("sysctl", "-n", "machdep.cpu.brand_string"): "Mac\n"}, plat="cygwin")
        self.assertEqual(machine.cpu_model(src), "Linux CPU")

    def test_cpu_model_edges(self):
        mac = lambda out: fake(commands={("sysctl", "-n", "machdep.cpu.brand_string"): out}, plat="darwin")  # noqa: E731
        self.assertIsNone(machine.cpu_model(mac("\n")))
        self.assertIsNone(machine.cpu_model(mac(None)))
        self.assertEqual(machine.cpu_model(mac("  M3 \n")), "M3")
        self.assertEqual(machine.cpu_model(fake(files={"/proc/cpuinfo": "model nam\t: Wrong\nmodel name\t: Right\n"})), "Right")
        self.assertIsNone(machine.cpu_model(fake(files={"/proc/cpuinfo": "model name\t:\n"})))

    def test_ram_edges(self):
        mac = lambda out: fake(commands={("sysctl", "-n", "hw.memsize"): out}, plat="darwin")  # noqa: E731
        for out in (None, "", "abc\n", "-5\n"):
            self.assertIsNone(machine.ram_bytes(mac(out)), out)
        mem = lambda text: fake(files={"/proc/meminfo": text})  # noqa: E731
        self.assertEqual(machine.ram_bytes(mem("MemFree: 3 kB\nMemTotal: 7 kB\n")), 7168)
        self.assertEqual(machine.ram_bytes(mem("MemTotalFoo: 5 kB\nMemTotal: 7 kB\n")), 7168)
        self.assertEqual(machine.ram_bytes(mem("MemTotal: 7\n")), 7168)          # no unit: still two fields
        self.assertIsNone(machine.ram_bytes(mem("MemTotal:\n")))                   # no value
        self.assertIsNone(machine.ram_bytes(mem("MemTotal: abc kB\n")))
        self.assertIsNone(machine.ram_bytes(mem("MemFree: 3 kB\n")))
        self.assertIsNone(machine.ram_bytes(fake()))

    def test_governor_edges(self):
        p = "/sys/devices/system/cpu/cpu0/cpufreq/scaling_governor"
        self.assertIsNone(machine.governor(fake(files={p: "  \n"})))
        self.assertEqual(machine.governor(fake(files={p: " powersave \n"})), "powersave")

    def test_power_edges(self):
        mac = lambda out: fake(commands={("pmset", "-g", "ps"): out}, plat="darwin")  # noqa: E731
        for out in (None, "", "Now drawing from 'UPS'", "AC Powe", "Battery Powe", "Now on something"):
            self.assertIsNone(machine.on_ac_power(mac(out)), out)
        self.assertIs(machine.on_ac_power(fake(files={"/sys/class/power_supply/ADP1/online": "1\n"})), True)
        self.assertIs(machine.on_ac_power(fake(files={"/sys/class/power_supply/ADP1/online": "0\n"})), False)
        # an unreadable value is skipped, and the next supply is tried
        src = fake(files={"/sys/class/power_supply/AC/online": "5\n", "/sys/class/power_supply/ACAD/online": "1\n"})
        self.assertIs(machine.on_ac_power(src), True)
        self.assertIsNone(machine.on_ac_power(fake(files={"/sys/class/power_supply/AC/online": "5\n"})))
        self.assertIsNone(machine.on_ac_power(fake(files={"/sys/class/power_supply/AC/online": ""})))

    def test_tool_version_edges(self):
        v = lambda out: machine.tool_version(fake(commands={("t", "--version"): out}), "t")  # noqa: E731
        self.assertIsNone(v("  \n"))
        self.assertIsNone(v(""))
        self.assertEqual(v("\ntool 1.0\n"), "")  # the first line, as printed (empty here), stripped

    def test_marker_edges(self):
        files = lambda **kw: {**BARE["files"], **kw}  # noqa: E731
        for name in ("docke", "kubepod", "lx", "container"):
            with self.subTest(name=name):
                self.assertEqual(machine.virtualization_markers(fake(files=files(**{"/proc/1/cgroup": "12:cpu:/%s/abc\n" % name}))), [])
        self.assertEqual(machine.virtualization_markers(fake(files=files(**{"/proc/cpuinfo": "flagged\t: hypervisor\nflags\t: fpu\n"}))), [])
        self.assertEqual(machine.virtualization_markers(fake(files=files(**{"/proc/cpuinfo": "flags: hypervisor\n"}))), ["hypervisor flag in /proc/cpuinfo"])
        # the macOS check is for macOS only
        self.assertEqual(machine.virtualization_markers(fake(**BARE, commands={("sysctl", "-n", "kern.hv_vmm_present"): "1\n"}, plat="linux")), [])
        mac = lambda out: machine.virtualization_markers(fake(commands={("sysctl", "-n", "kern.hv_vmm_present"): out}, plat="darwin"))  # noqa: E731
        for out in (None, "", "0\n", "2\n"):
            self.assertEqual(mac(out), [], out)

    def test_collect_with_no_load_average_and_code_facts_keys(self):
        src = fake(**BARE)
        src.loadavg = lambda: None
        self.assertIsNone(machine.collect(src)["load_before"])
        with tempfile.TemporaryDirectory() as d:
            (Path(d) / "a.py").write_bytes(b"x")
            cmds = {("git", "-C", "/r", "rev-parse", "HEAD"): "abc\n", ("git", "-C", "/r", "status", "--porcelain"): ""}
            facts = machine.code_facts("/r", d, fake(commands=cmds))
            self.assertEqual(sorted(facts), ["commit", "dirty", "harness_sha256"])
            self.assertEqual(facts["harness_sha256"], machine.source_hash(d))
            self.assertIsNone(machine.code_facts("/r", str(Path(d) / "missing"), fake(commands=cmds))["harness_sha256"])

    def test_the_vm_problem_lists_every_marker(self):
        src = fake(files={**BARE["files"], "/.dockerenv": "", "/proc/cpuinfo": "flags: hypervisor\n"})
        got = machine.published_problems(src, {"commit": "a", "dirty": False}, {"small": 5}, "n")
        self.assertEqual(got, ["this looks like a container or virtual machine (/.dockerenv, hypervisor flag in /proc/cpuinfo)"])


@SKIP
class DiffEdges(unittest.TestCase):
    def check(self, ref, got, want):
        out = diff.compare(enc(ref), enc(got), max_diffs=1000)
        self.assertEqual(out.findings, want)

    def test_a_dict_against_a_scalar_and_the_other_way(self):
        self.check({"o": {"a": 1}}, {"o": 5}, ["o: ref {'a': 1} got 5"])
        self.check({"o": 5}, {"o": {"a": 1}}, ["o: ref 5 got {'a': 1}"])
        self.check({"o": [1]}, {"o": 5}, ["o: ref [1] got 5"])
        self.check({"o": 5}, {"o": [1]}, ["o: ref 5 got [1]"])

    def test_lists_nested_in_dicts_are_compared_as_lists(self):
        self.check({"o": {"l": [1]}}, {"o": {"l": [2]}},
                   ["o.l: only in ref: [1]", "o.l: only in got: [2]", "o.l: first difference at index 0: ref 1 got 2"])

    def test_keys_present_on_one_side_at_the_top_level(self):
        self.check({"a": 1}, {"a": 1, "extra": 2}, ["extra only in got"])
        self.check({"a": 1, "gone": 2}, {"a": 1}, ["gone only in ref"])
        r = copy.deepcopy(BASE)
        g = copy.deepcopy(BASE)
        del g["templates"]
        self.check(r, g, ["templates only in ref"])
        g = copy.deepcopy(BASE)
        del r["templates"]
        self.check(r, g, ["templates only in got"])

    def test_templates_are_matched_by_the_exact_value_of_their_template_field(self):
        # 1, 1.0 and true are equal in Python but are three different templates in the JSON
        for other in (1.0, True, "1"):
            r = edited(lambda r: r["templates"][0].update(template=1))
            g = edited(lambda r, o=other: r["templates"][0].update(template=o))
            out = diff.compare(enc(r), enc(g))
            with self.subTest(other=other):
                self.assertEqual(out.kind, "structure")
                self.assertEqual(out.findings[0], "templates: only in ref: 1 (first_line 2)")
                self.assertTrue(out.findings[1].startswith("templates: only in got: %s " % json.dumps(other)), out.findings)

    def test_the_order_of_the_findings_is_scalars_templates_then_the_other_lists(self):
        def many(r):
            r["levels"]["ERROR"] = 7
            r["new"] = [9]
            r["rare"] = [8]
            r["templates"][0]["count"] = 5
            r["totals"]["lines"] = 6
            r["unparsed_samples"] = []
        out = diff.compare(enc(BASE), enc(edited(many)), max_diffs=100)
        self.assertEqual(out.findings, [
            "levels.ERROR: ref 1 got 7",
            "totals.lines: ref 5 got 6",
            'templates["a <NUM>"].count: ref 2 got 5',
            "new: only in ref: [4]", "new: only in got: [9]", "new: first difference at index 0: ref 4 got 9",
            "rare: only in ref: [1, 4]", "rare: only in got: [8]", "rare: first difference at index 0: ref 1 got 8",
            "unparsed_samples: only in ref: [{'line': 5, 'text': 'junk'}]",
            "unparsed_samples: first difference at index 0: ref {'line': 5, 'text': 'junk'} got <end>"])
        # a templates value that is not a list is reported among the scalars, in key order (between rare and totals)
        out = diff.compare(enc(BASE), enc(edited(lambda r: (r.update(templates=None), r["totals"].update(lines=6), r.update(rare=[8])))),
                           max_diffs=100)
        self.assertEqual([f.split(":")[0] for f in out.findings], ["templates", "totals.lines", "rare", "rare", "rare"])

    def test_a_key_that_is_the_empty_string_has_a_dotted_path_one_level_down(self):
        out = diff.compare(enc({"": {"a": 1}}), enc({"": {"a": 2}}))
        self.assertEqual(out.findings, [".a: ref 1 got 2"])

    def test_two_elements_are_shown_with_a_comma_and_a_space(self):
        self.check(edited(lambda r: r.update(rare=[1])), edited(lambda r: r.update(rare=[1, 8, 9])),
                   ["rare: only in got: [8, 9]", "rare: first difference at index 1: ref <end> got 8"])

    def test_the_first_difference_is_found_whichever_side_is_larger(self):
        self.check(edited(lambda r: r.update(rare=[5])), edited(lambda r: r.update(rare=[4])),
                   ["rare: only in ref: [5]", "rare: only in got: [4]", "rare: first difference at index 0: ref 5 got 4"])

    def test_template_rows_that_are_not_templates_fall_back_to_a_list_diff(self):
        for ref_rows, got_rows in (([1, 2], [1, 3]), ([{"x": 1}], [{"x": 2}]), ([tpl("a", 1, 1, 1, {})], [5]), ([5], [tpl("a", 1, 1, 1, {})])):
            r = edited(lambda r, rows=ref_rows: r.update(templates=rows, templates_total=len(rows)))
            g = edited(lambda r, rows=got_rows: r.update(templates=rows, templates_total=len(rows)))
            out = diff.compare(enc(r), enc(g), max_diffs=1000)
            with self.subTest(ref_rows=ref_rows, got_rows=got_rows):
                self.assertTrue(out.findings[0].startswith("templates: only in ref: ["), out.findings)

    def test_a_template_listed_twice_on_the_reference_side(self):
        dup = copy.deepcopy(BASE["templates"][1])
        r = edited(lambda r: (r["templates"].append(dup), r.update(templates_total=4)))
        out = diff.compare(enc(r), enc(BASE), max_diffs=1000)
        self.assertEqual(out.findings, ["templates_total: ref 4 got 3", 'ref: duplicate template "b"'])

    def test_order_is_only_judged_among_templates_both_have(self):
        extra = tpl("x", 1, 9, 9, {"INFO": 1})
        r = copy.deepcopy(BASE)
        g = edited(lambda r: (r["templates"].insert(0, extra), r.update(templates_total=4)))
        out = diff.compare(enc(r), enc(g), max_diffs=1000)
        self.assertEqual(out.findings, ["templates_total: ref 3 got 4", 'templates: only in got: "x" (first_line 9)'])

    def test_order_is_reported_in_either_direction(self):
        def reorder(order):
            return edited(lambda r: r.update(templates=[r["templates"][i] for i in order]))
        for order, want in (((0, 2, 1), 'templates order: ref has "b" at index 1, got index 2'),
                            ((1, 0, 2), 'templates order: ref has "a <NUM>" at index 0, got index 1'),
                            ((2, 1, 0), 'templates order: ref has "a <NUM>" at index 0, got index 2')):
            with self.subTest(order=order):
                self.check(BASE, reorder(order), [want])
        # and when the reference is the reordered one: the first template that differs is "b", now larger than the other side's
        self.check(reorder((1, 0, 2)), BASE, ['templates order: ref has "b" at index 0, got index 1'])

    def test_templates_total_edge_cases(self):
        self.check(edited(lambda r: r.update(templates_total=True)), edited(lambda r: r.update(templates_total=True)), [])
        r = edited(lambda r: r.update(templates=r["templates"][:2], templates_total=True))
        self.assertEqual(diff.compare(enc(r), enc(r)).kind, "equal")
        out = diff.compare(enc(edited(lambda r: r.update(templates_total=True))), enc(edited(lambda r: r.update(templates_total=1))))
        self.assertEqual([f for f in out.findings if "templates_total" in f], ["templates_total: ref True got 1", "got: templates_total 1 but 3 templates"])
        out = diff.compare(enc(edited(lambda r: r.update(templates_total="x"))), enc(BASE))
        self.assertEqual(out.findings, ["templates_total: ref 'x' got 3"])
        out = diff.compare(enc(edited(lambda r: r.update(templates=None, templates_total=3))), enc(BASE))
        self.assertTrue(out.findings[0].startswith("templates: ref None got ["), out.findings)
        out = diff.compare(enc(edited(lambda r: r.update(templates_total=2))), enc(BASE))
        self.assertEqual(out.findings, ["templates_total: ref 2 got 3", "ref: templates_total 2 but 3 templates"])
        out = diff.compare(enc(BASE), enc(edited(lambda r: r.update(templates_total=2))))
        self.assertEqual(out.findings, ["templates_total: ref 3 got 2", "got: templates_total 2 but 3 templates"])

    def test_nan_and_infinity_are_not_valid_in_a_report(self):
        for const in ("NaN", "Infinity", "-Infinity"):
            ok = ('{"templates":[{"template":"x","count":1}]}\n').encode()
            bad = ('{"templates":[{"template":%s,"count":1}]}\n' % const).encode()
            with self.subTest(const=const):
                out = diff.compare(ok, bad)
                self.assertEqual((out.kind, out.findings), ("invalid", ["got is not valid JSON: %s is not allowed in a report" % const]))
                out = diff.compare(bad, bad + b"\n")
                self.assertEqual((out.kind, out.findings), ("invalid", ["ref is not valid JSON: %s is not allowed in a report" % const,
                                                                         "got is not valid JSON: %s is not allowed in a report" % const]))

    def test_error_messages_are_exact(self):
        self.assertEqual(diff.compare(enc(BASE), b"{").findings[0], "got is not valid JSON: Expecting property name enclosed in double quotes: line 1 column 2 (char 1)")
        self.assertEqual(diff.compare(b"[]\n", enc(BASE)).findings, ["ref is not a JSON object"])
        self.assertEqual(diff.compare(b"{}", b"{}\n").findings[0], "ref does not end with a newline")
        self.assertEqual(diff.compare(b"{}\n", b"{}").findings, ["got does not end with a newline", "same content, different bytes: first difference at offset 2: ref b'{}\\n' got b'{}'"])

    def test_the_context_window_and_the_first_difference(self):
        # the reference byte is smaller than the other side's
        out = diff.compare(b'{"a": 1}\n', b'{"a":1}\n')
        self.assertEqual(out.findings, ["same content, different bytes: first difference at offset 5: ref b'{\"a\": 1}\\n' got b'{\"a\":1}\\n'"])
        # a difference in the first bytes starts the window at the start, one further along shows 40 before
        out = diff.compare(b" " + enc({"a": 1}), enc({"a": 1}))
        self.assertTrue(out.findings[0].startswith("same content, different bytes: first difference at offset 0: ref b' {"), out.findings)

    def test_the_default_cap_is_twenty(self):
        r = {"k%02d" % i: i for i in range(25)}
        g = {k: v + 1 for k, v in r.items()}
        out = diff.compare(enc(r), enc(g))
        self.assertEqual((len(out.findings), out.total), (20, 25))


@SKIP
class ImplEdges(unittest.TestCase):
    def test_parse_errors_are_exact_and_each_condition_is_checked(self):
        cases = [("noequals", "an implementation is NAME=COMMAND, got 'noequals'"), ("=x {input}", "an implementation is NAME=COMMAND, got '=x {input}'"),
                 ("x=", "an implementation is NAME=COMMAND, got 'x='"), ("x=  ", "an implementation is NAME=COMMAND, got 'x=  '"),
                 ("bad name=p {input}", "bad implementation name 'bad name' (letters, digits, . _ - only)"),
                 ("x=prog {input", "the command of 'x' has no {input} placeholder"), ("x=prog none", "the command of 'x' has no {input} placeholder")]
        for spec, msg in cases:
            with self.subTest(spec=spec), self.assertRaises(ValueError) as cm:
                impls.parse_impl(spec)
            self.assertEqual(str(cm.exception), msg)

    def test_out_marker_must_be_complete(self):
        self.assertFalse(impls.uses_out_file(impls.parse_impl("x=prog {output} {input}")))
        self.assertTrue(impls.uses_out_file(impls.parse_impl("x=prog {out} {input}")))

    def test_selection_messages(self):
        base = impls.builtin()
        with self.assertRaisesRegex(ValueError, r"^unknown implementation 'zzz' \(have: py-scan, py-re\)$"):
            impls.select(base, ["zzz"])
        with self.assertRaisesRegex(ValueError, r"^implementation name 'py-re' is used twice$"):
            impls.with_extra(base, [impls.parse_impl("py-re=prog {input}")])
        with self.assertRaisesRegex(ValueError, r"^implementation name 'x' is used twice$"):
            impls.with_extra(base, [impls.parse_impl("x=a {input}"), impls.parse_impl("x=b {input}")])

    def test_baseline_definitions_in_full(self):
        by = {b.name: b for b in impls.baselines()}
        for b in by.values():
            self.assertEqual(b.env, {"LC_ALL": "C"})
        self.assertEqual(by["wc-l"].tools, ("wc",))
        self.assertEqual(by["rg-count"].tools, ("rg",))
        self.assertEqual(by["rg-count"].template[0], "rg")
        self.assertTrue(by["rg-count"].empty_ok)  # rg -c prints nothing when no line matches
        self.assertEqual(by["sed-sort-uniq"].template[-2:], ["sh", "{input}"])
        self.assertEqual(by["wc-l"].template[0], "wc")

    def test_sed_rewrites_every_number_on_a_line(self):
        b = next(b for b in impls.baselines() if b.name == "sed-sort-uniq")
        with tempfile.TemporaryDirectory() as d:
            f = Path(d) / "in.log"
            f.write_bytes(b"a 1 b 22 c 0xAB d 7\n")
            out = Path(d) / "o"
            r = runner.run(impls.expand(b, str(f), None), out, 30, env=b.env)
            self.assertEqual(r.returncode, 0)
            self.assertEqual(" ".join(out.read_text().split()), "1 a <NUM> b <NUM> c <HEX> d <NUM>")

    def test_stdout_of_an_out_file_program_does_not_end_up_in_the_report(self):
        code = "import sys; open(sys.argv[1], 'wb').write(b'report\\n'); print('noise', flush=True)"  # noise after the report
        i = impls.parse_impl("o=" + shlex.join([sys.executable, "-c", code, "{out}", "{input}"]))
        with tempfile.TemporaryDirectory() as d:
            out = Path(d) / "o"
            self.assertIsNone(impls.execute(i, "x", str(out), 30).why)
            self.assertEqual(out.read_bytes(), b"report\n")

    def test_failure_messages_are_exact(self):
        with tempfile.TemporaryDirectory() as d:
            out = str(Path(d) / "o")
            slow = impls.parse_impl("s=" + shlex.join([sys.executable, "-c", "import time; time.sleep(30)", "{input}"]))
            self.assertEqual(impls.execute(slow, "x", out, 0.5).why, "timed out after 0.5 seconds")
            for sig, name in ((9, "kill"), (1, "hup")):
                killed = impls.parse_impl("k=" + shlex.join([sys.executable, "-c", "import os, signal\nif %d != 9:\n    signal.signal(%d, signal.SIG_DFL)\nos.kill(os.getpid(), %d)" % (sig, sig, sig), "{input}"]))  # a signal ignored by the parent (nohup) is ignored here too
                self.assertEqual(impls.execute(killed, "x", out, 30).why, "killed by signal %d" % sig, name)
            bad = impls.parse_impl("b=" + shlex.join([sys.executable, "-c", "import sys; sys.exit(7)", "{input}"]))
            self.assertEqual(impls.execute(bad, "x", out, 30).why, "exit code 7")
            missing = impls.parse_impl("m=/nonexistent/prog {input}")
            self.assertTrue(impls.execute(missing, "x", out, 30).why.startswith("cannot start '/nonexistent/prog': "))
