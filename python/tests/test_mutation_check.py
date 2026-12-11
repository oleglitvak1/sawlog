"""Unit tests for tests/mutation_check.py, on a tiny throwaway project (never the real suite)."""
import os
import sys
import tempfile
import unittest
from pathlib import Path

from tests import mutation_check as mc

CALC = "def add(a, b):\n    return a + b\n\n\ndef sub(a, b):\n    return a - b\n"
CALC_TEST = (
    "import unittest\n"
    "from pkg import calc\n\n\n"
    "class T(unittest.TestCase):\n"
    "    def test_add(self):\n"
    "        self.assertEqual(calc.add(2, 3), 5)\n\n"
    "    def test_sub(self):\n"
    "        self.assertEqual(calc.sub(5, 3), 2)\n"
)


# Tests of the tooling say nothing about the analyzer, so a mutant copy need not run them.
@unittest.skipIf(os.environ.get(mc.IN_MUTATION_RUN), "inside a mutation run")
class MutationCheck(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.root = Path(tmp.name) / "proj"
        (self.root / "pkg").mkdir(parents=True)
        (self.root / "tests").mkdir()
        (self.root / "pkg" / "__init__.py").write_text("")
        (self.root / "tests" / "__init__.py").write_text("")
        (self.root / "pkg" / "calc.py").write_text(CALC)
        (self.root / "tests" / "test_calc.py").write_text(CALC_TEST)

    def run_all(self, mutants=(), equivalents=()):
        return mc.evaluate(self.root, list(mutants), list(equivalents), jobs=2, timeout=60)

    def status(self, report, mid):
        return next(r.status for r in report.results if r.id == mid)

    def test_trivially_killed_mutant_is_killed(self):
        m = mc.Mutant("add-minus", "pkg/calc.py", "return a + b", "return a - b", "wrong sign")
        rep = self.run_all([m])
        self.assertEqual(self.status(rep, "add-minus"), "killed")
        self.assertEqual(rep.exit_code(), 0)

    def test_noop_mutant_survives_and_fails_the_run(self):
        m = mc.Mutant("add-swap", "pkg/calc.py", "return a + b", "return b + a", "same result")
        rep = self.run_all([m])
        self.assertEqual(self.status(rep, "add-swap"), "survived")
        self.assertNotEqual(rep.exit_code(), 0)

    def test_old_text_missing_or_repeated_is_an_error(self):
        missing = mc.Mutant("gone", "pkg/calc.py", "return a * b", "return a", "no such text")
        twice = mc.Mutant("twice", "pkg/calc.py", "return a", "return b", "occurs twice")
        rep = self.run_all([missing, twice])
        self.assertEqual(self.status(rep, "gone"), "error")
        self.assertEqual(self.status(rep, "twice"), "error")
        self.assertNotEqual(rep.exit_code(), 0)
        # the same holds for an equivalent entry that has gone stale
        rep = self.run_all(equivalents=[missing])
        self.assertEqual(self.status(rep, "gone"), "error")
        self.assertNotEqual(rep.exit_code(), 0)

    def test_adjacent_edits_are_not_overlapping(self):
        m = mc.Mutant("adj", "pkg/calc.py", ("def add(a, b):", "\n    return a + b"), ("def add(a, b):  # x", "\n    return a - b"), "touching edits")
        self.assertEqual(self.status(self.run_all([m]), "adj"), "killed")

    def test_identical_old_and_new_text_is_an_error(self):
        m = mc.Mutant("same", "pkg/calc.py", "return a + b", "return a + b", "changes nothing")
        self.assertEqual(self.status(self.run_all([m]), "same"), "error")

    def test_overlapping_edits_are_an_error(self):
        m = mc.Mutant("overlap", "pkg/calc.py", ("return a + b", "a + b"), ("x", "y"), "overlap")
        self.assertEqual(self.status(self.run_all([m]), "overlap"), "error")

    def test_a_mutant_that_hangs_the_suite_counts_as_killed(self):
        (self.root / "tests" / "test_slow.py").write_text(
            "import time, unittest\n"
            "from pkg import calc\n\n\n"
            "class S(unittest.TestCase):\n"
            "    def test_slow(self):\n"
            "        if calc.add(1, 1) != 2:\n"
            "            time.sleep(30)\n")
        m = mc.Mutant("hang", "pkg/calc.py", "return a + b", "return 3", "hangs the slow test")
        rep = mc.evaluate(self.root, [m], [], cmd=(sys.executable, "-m", "unittest", "tests.test_slow"),
                          jobs=1, timeout=2)
        self.assertEqual(self.status(rep, "hang"), "killed")
        self.assertIn("timeout", rep.results[0].detail)

    def test_a_mutant_that_allocates_too_much_memory_is_killed_not_left_to_eat_the_machine(self):
        # Untouched zero-filled memory is lazy, so without a limit this mutant returns the right
        # answer and survives; with the address-space limit the allocation fails.
        big = "return len(bytearray(%d)) * 0 + a + b" % (3 * 1024 ** 3)
        m = mc.Mutant("greedy", "pkg/calc.py", "return a + b", big, "allocates 3 GiB, then adds")
        self.assertEqual(self.status(self.run_all([m]), "greedy"), "killed")

    def test_the_memory_limit_can_be_raised_for_a_suite_that_needs_more(self):
        (self.root / "tests" / "test_big.py").write_text(
            "import unittest\n\n\nclass T(unittest.TestCase):\n    def test_big(self):\n"
            "        self.assertEqual(len(bytearray(1200 * 1024 * 1024)), 1200 * 1024 * 1024)\n")
        m = mc.Mutant("x", "pkg/calc.py", "return a + b", "return a - b", "r")
        cmd = (sys.executable, "-m", "unittest", "tests.test_big")
        default = mc.evaluate(self.root, [m], [], cmd=cmd, jobs=1, timeout=60)
        self.assertFalse(default.baseline_ok)  # 1200 MiB does not fit the default 1 GiB
        raised = mc.evaluate(self.root, [m], [], cmd=cmd, jobs=1, timeout=60, memory_limit=3 * 1024 ** 3)
        self.assertTrue(raised.baseline_ok)
        # the limit reaches each mutant's run too: a mutant that changes nothing the big test sees survives
        noop = mc.Mutant("noop", "pkg/calc.py", "return a + b", "return b + a", "same result")
        self.assertEqual(self.status(mc.evaluate(self.root, [noop], [], cmd=cmd, jobs=1, timeout=60,
                                                 memory_limit=3 * 1024 ** 3), "noop"), "survived")

    def test_mutant_that_does_not_compile_is_an_error_not_a_kill(self):
        m = mc.Mutant("syntax", "pkg/calc.py", "return a + b", "return a +", "broken syntax")
        self.assertEqual(self.status(self.run_all([m]), "syntax"), "error")

    def test_multi_edit_mutant_applies_every_edit(self):
        m = mc.Mutant("both", "pkg/calc.py", ("return a + b", "return a - b"),
                      ("return a - b", "return a + b"), "swap both")
        self.assertEqual(self.status(self.run_all([m]), "both"), "killed")
        # the same edits listed in reverse file order give the same result
        m = mc.Mutant("both-rev", "pkg/calc.py", ("return a - b", "return a + b"),
                      ("return a + b", "return a - b"), "swap both, listed backwards")
        self.assertEqual(self.status(self.run_all([m]), "both-rev"), "killed")
        out = mc.apply_edits(CALC, m)
        self.assertEqual(out, CALC.replace("a + b", "@").replace("a - b", "a + b").replace("@", "a - b"))

    def test_equivalent_that_survives_is_fine_and_one_that_dies_fails(self):
        alive = mc.Mutant("eq-ok", "pkg/calc.py", "return a + b", "return b + a", "commutative")
        dead = mc.Mutant("eq-stale", "pkg/calc.py", "return a - b", "return a", "claimed equal")
        rep = self.run_all(equivalents=[alive])
        self.assertEqual(self.status(rep, "eq-ok"), "survived")
        self.assertEqual(rep.exit_code(), 0)
        rep = self.run_all(equivalents=[dead])
        self.assertEqual(self.status(rep, "eq-stale"), "killed")
        self.assertNotEqual(rep.exit_code(), 0)

    def test_real_tree_is_untouched(self):
        m = mc.Mutant("add-minus", "pkg/calc.py", "return a + b", "return a - b", "wrong sign")
        self.run_all([m])
        self.assertEqual((self.root / "pkg" / "calc.py").read_text(), CALC)

    def test_failing_baseline_aborts(self):
        (self.root / "pkg" / "calc.py").write_text(CALC.replace("a + b", "a * b"))
        m = mc.Mutant("sub", "pkg/calc.py", "return a - b", "return a", "x")
        rep = self.run_all([m])
        self.assertFalse(rep.baseline_ok)
        self.assertNotEqual(rep.exit_code(), 0)

    def test_main_prints_a_report_and_returns_the_exit_code(self):
        import contextlib
        import io
        killed = mc.Mutant("add-minus", "pkg/calc.py", "return a + b", "return a - b", "wrong sign")
        noop = mc.Mutant("add-swap", "pkg/calc.py", "return a + b", "return b + a", "same result")
        for mutants, code, words in (([killed], 0, ["KILLED", "OK"]),
                                     ([killed, noop], 1, ["SURVIVED", "<-- PROBLEM", "FAIL"])):
            out = io.StringIO()
            with contextlib.redirect_stdout(out):
                got = mc.main(["-j", "2"], root=self.root, mutants=mutants, equivalents=[])
            self.assertEqual(got, code)
            for w in words:
                self.assertIn(w, out.getvalue())

    def test_old_and_new_of_different_length_are_rejected(self):
        m = mc.Mutant("x", "pkg/calc.py", ("return a + b", "return a - b"), ("return 0",), "r")
        with self.assertRaises(ValueError):
            m.edits()

    def test_duplicate_ids_are_rejected(self):
        m = mc.Mutant("dup", "pkg/calc.py", "return a + b", "return a - b", "r")
        with self.assertRaises(ValueError):
            self.run_all([m], [m])


@unittest.skipIf(os.environ.get(mc.IN_MUTATION_RUN), "inside a mutation run")
class Texts(unittest.TestCase):
    """The exact wording of the report and of the errors: it is what a person reads in a CI log."""

    def test_constants(self):
        self.assertEqual(mc.IN_MUTATION_RUN, "SAWLOG_IN_MUTATION_RUN")
        self.assertEqual(mc.MEMORY_LIMIT_BYTES, 1024 ** 3)
        self.assertEqual(mc.DEFAULT_CMD, (sys.executable, "-m", "unittest", "discover", "-s", "tests", "-t", ".", "-f"))

    def test_report_with_every_kind_of_line(self):
        rep = mc.Report([
            mc.Result("m-kill", False, "killed", "FAILED (failures=1)", 0.04),
            mc.Result("m-live", False, "survived", "OK", 2.5),
            mc.Result("m-err", False, "error", "boom", 0.0),
            mc.Result("e-live", True, "survived", "", 1.0),
            mc.Result("e-dead", True, "killed", "x", 0.04),
        ])
        self.assertEqual(mc.format_report(rep, {"e-live": "commutative"}).split("\n"), [
            "KILLED   m-kill (0.0s)",
            "SURVIVED m-live (2.5s)  [OK]   <-- PROBLEM",
            "ERROR    m-err (0.0s)  [boom]   <-- PROBLEM",
            "SURVIVED equivalent e-live (1.0s)",
            "KILLED   equivalent e-dead (0.0s)  [x]   <-- PROBLEM",
            "",
            "Known equivalent mutants (no test can tell them from the original):",
            "  e-live: commutative",
            "  e-dead: ",
            "",
            "3 mutants: 1 killed, 1 survived, 1 errors; 2 equivalent entries: 1 still survive",
            "FAIL: 3 problem(s)",
        ])

    def test_clean_report_and_baseline_failure(self):
        ok = mc.Report([mc.Result("k", False, "killed", "", 0.0)])
        self.assertEqual(mc.format_report(ok).split("\n"), [
            "KILLED   k (0.0s)", "", "1 mutants: 1 killed, 0 survived, 0 errors; 0 equivalent entries: 0 still survive", "OK"])
        self.assertEqual(mc.format_report(mc.Report([], False, "base text")),
                         "BASELINE FAILED: the unmutated copy does not pass its own suite: base text")

    def test_counts_by_kind_use_the_right_lists(self):
        # equivalent entries are counted apart from mutants, in both directions
        rep = mc.Report([mc.Result("a", False, "killed"), mc.Result("b", False, "killed"), mc.Result("c", True, "survived"),
                         mc.Result("d", True, "survived"), mc.Result("e", True, "survived")])
        self.assertIn("2 mutants: 2 killed, 0 survived, 0 errors; 3 equivalent entries: 3 still survive", mc.format_report(rep))

    def test_error_messages_of_edits(self):
        calc = "def add(a, b):\n    return a + b\n"
        cases = [
            (mc.Mutant("m", "f", "return a + b", "return a + b", "r"), "old and new text are identical"),
            (mc.Mutant("m", "f", "return a * b", "return a", "r"), "old text occurs 0 times, need exactly 1: 'return a * b'"),
            (mc.Mutant("m", "f", "return", "x", "r"), "old text occurs 1 times, need exactly 1: 'return'"),
            (mc.Mutant("m", "f", ("return a + b", "a + b"), ("x", "y"), "r"), "edits overlap"),
            (mc.Mutant("m", "f", "z" * 80, "y", "r"), "old text occurs 0 times, need exactly 1: %r" % ("z" * 70)),
        ]
        cases[2] = (mc.Mutant("m", "f", "a", "x", "r"), "old text occurs 3 times, need exactly 1: 'a'")
        for mutant, want in cases:
            with self.subTest(want=want):
                with self.assertRaises(ValueError) as cm:
                    mc.apply_edits(calc, mutant)
                self.assertEqual(str(cm.exception), want)

    def test_edits_of_different_length_name_the_mutant(self):
        with self.assertRaises(ValueError) as cm:
            mc.Mutant("the-id", "f", ("a", "b"), ("c",), "r").edits()
        self.assertEqual(str(cm.exception), "the-id: old and new differ in length")

    def test_edits_where_new_is_the_longer_list_are_also_refused(self):
        with self.assertRaises(ValueError) as cm:
            mc.Mutant("the-id", "f", ("a",), ("c", "d"), "r").edits()
        self.assertEqual(str(cm.exception), "the-id: old and new differ in length")

    def test_defaults_of_result_and_report(self):
        r = mc.Result("i", False, "killed")
        self.assertEqual((r.detail, r.seconds), ("", 0.0))
        rep = mc.Report([])
        self.assertEqual((rep.baseline_ok, rep.baseline_detail), (True, ""))

    def test_duplicate_ids_message(self):
        m = mc.Mutant("dup", "f", "a", "b", "r")
        with self.assertRaises(ValueError) as cm:
            mc.evaluate(".", [m], [m])
        self.assertEqual(str(cm.exception), "duplicate mutant ids")


@unittest.skipIf(os.environ.get(mc.IN_MUTATION_RUN), "inside a mutation run")
class SuiteRun(unittest.TestCase):
    """What the suite process sees and what is reported back from it."""

    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.root = Path(tmp.name) / "proj"
        (self.root / "pkg" / "__pycache__").mkdir(parents=True)
        (self.root / "tests").mkdir()
        (self.root / ".git").mkdir()
        (self.root / ".git" / "HEAD").write_text("ref")
        (self.root / "pkg" / "__pycache__" / "x.pyc").write_text("")
        (self.root / "pkg" / "__pycache__" / "note.txt").write_text("not a pyc")
        (self.root / "pkg" / "stale.pyc").write_text("")
        (self.root / "pkg" / "__init__.py").write_text("")
        (self.root / "pkg" / "calc.py").write_text(CALC + "# caf\u00e9\n")
        (self.root / "tests" / "__init__.py").write_text("")

    NOOP = mc.Mutant("noop", "pkg/calc.py", "return a + b", "return b + a", "same result")

    def detail(self, body, **kw):
        """The note of a mutant run whose whole suite is the python code `body`."""
        rep = mc.evaluate(self.root, [self.NOOP], [], cmd=(sys.executable, "-c", body), jobs=1, timeout=kw.pop("timeout", 60), **kw)
        self.assertTrue(rep.baseline_ok, rep.baseline_detail)
        return rep.results[0]

    def test_the_environment_of_the_suite(self):
        body = ("import os; keys = ['SAWLOG_FUZZ_N', 'PYTHONPATH', 'PYTHONDONTWRITEBYTECODE', 'SAWLOG_IN_MUTATION_RUN', 'KEEP_ME']; "
                "print(' '.join(k + '=' + os.environ.get(k, '-') for k in keys))")
        old = dict(os.environ)
        for k in ("PYTHONDONTWRITEBYTECODE", mc.IN_MUTATION_RUN):  # set by an outer mutation run: the runner must set them
            os.environ.pop(k, None)
        os.environ.update(SAWLOG_FUZZ_N="5", PYTHONPATH="/nonexistent", KEEP_ME="yes")
        self.addCleanup(lambda: (os.environ.clear(), os.environ.update(old)))
        r = self.detail(body)
        self.assertEqual(r.status, "survived")
        self.assertEqual(r.detail, "SAWLOG_FUZZ_N=- PYTHONPATH=- PYTHONDONTWRITEBYTECODE=1 SAWLOG_IN_MUTATION_RUN=1 KEEP_ME=yes")

    def test_the_copy_leaves_out_caches_and_git_and_the_suite_runs_inside_it(self):
        body = ("import os; print(' '.join(sorted(os.path.join(d, f)[2:] for d, _, fs in os.walk('.') for f in fs)))")
        self.assertEqual(self.detail(body).detail, "pkg/__init__.py pkg/calc.py tests/__init__.py")
        self.assertFalse((self.root / "pkg" / "calc.py").read_text().count("b + a"))  # and the real tree is untouched

    def test_the_suite_runs_in_a_directory_called_proj_inside_a_sawlog_mut_temp_dir(self):
        # tempfile adds 8 random characters to the prefix
        probe = ("import os, re, sys; c = os.getcwd(); parent = os.path.basename(os.path.dirname(c))\n"
                 "ok = os.path.basename(c) == 'proj' and re.fullmatch(r'sawlog-mut-[a-z0-9_]{8}', parent)\n")
        self.assertEqual(self.detail(probe + "print('layout ok' if ok else 'layout wrong')").detail, "layout ok")
        baseline = mc.evaluate(self.root, [], [], cmd=(sys.executable, "-c", probe + "sys.exit(0 if ok else 1)"), timeout=30)
        self.assertTrue(baseline.baseline_ok)  # the baseline copy has the same layout

    def test_a_suite_killed_by_a_signal_is_a_kill(self):
        body = "import os, signal\nif 'b + a' in open('pkg/calc.py').read():\n    os.kill(os.getpid(), signal.SIGKILL)\n"
        rep = mc.evaluate(self.root, [self.NOOP], [], cmd=(sys.executable, "-c", body), jobs=1, timeout=30)
        self.assertTrue(rep.baseline_ok)
        self.assertEqual(rep.results[0].status, "killed")

    def test_the_worker_count(self):
        from unittest import mock
        real = mc.cf.ThreadPoolExecutor
        seen = []

        def spy(max_workers=None, **kw):
            seen.append(max_workers)
            return real(max_workers=1)
        for jobs, cpus, want in ((3, 8, 3), (None, 8, 8), (None, None, 2), (0, 5, 5)):
            seen.clear()
            with self.subTest(jobs=jobs, cpus=cpus), mock.patch.object(mc.cf, "ThreadPoolExecutor", spy), \
                    mock.patch.object(mc.os, "cpu_count", return_value=cpus):
                mc.evaluate(self.root, [self.NOOP], [], cmd=(sys.executable, "-c", "pass"), jobs=jobs, timeout=30)
            self.assertEqual(seen, [want])

    def test_the_mutated_file_is_written_as_utf_8(self):
        body = "print(repr(open('pkg/calc.py', 'rb').read().splitlines()[-1]))"
        self.assertEqual(self.detail(body).detail, repr(b"# caf\xc3\xa9"))

    def test_the_note_is_the_last_line_of_stderr_if_there_is_any_else_of_stdout(self):
        cases = [
            ("print('out one'); print('out two')", "survived", "out two"),
            ("import sys; print('out'); sys.stderr.write('err one\\nerr two\\n')", "survived", "err two"),
            ("pass", "survived", ""),
            ("import sys; sys.stderr.write('  padded  \\n\\n')", "survived", "padded"),
            ("import sys; print('why'); sys.exit(3 if 'b + a' in open('pkg/calc.py').read() else 0)", "killed", "why"),
            ("import sys; sys.stderr.buffer.write(b'bad \\xff byte')", "survived", "bad \ufffd byte"),
        ]
        for body, status, want in cases:
            with self.subTest(body=body):
                r = self.detail(body)
                self.assertEqual((r.status, r.detail), (status, want))

    def test_a_timeout_is_reported_with_its_length(self):
        rep = mc.evaluate(self.root, [self.NOOP], [], cmd=(sys.executable, "-c", "import os, time\n"
                          "if 'b + a' in open('pkg/calc.py').read():\n    time.sleep(30)"), jobs=1, timeout=2)
        self.assertEqual((rep.results[0].status, rep.results[0].detail), ("killed", "timeout after 2s"))

    def test_a_baseline_timeout_is_a_failed_baseline_with_the_same_note(self):
        rep = mc.evaluate(self.root, [self.NOOP], [], cmd=(sys.executable, "-c", "import time; time.sleep(30)"), jobs=1, timeout=1)
        self.assertEqual((rep.baseline_ok, rep.baseline_detail), (False, "timeout after 1s"))

    def test_error_results_carry_the_error_text_and_the_time(self):
        gone = mc.Mutant("gone", "pkg/calc.py", "return a * b", "return a", "r")
        rep = mc.evaluate(self.root, [gone], [], cmd=(sys.executable, "-c", "pass"), jobs=1, timeout=30)
        r = rep.results[0]
        self.assertEqual((r.status, r.detail), ("error", "old text occurs 0 times, need exactly 1: 'return a * b'"))
        self.assertGreaterEqual(r.seconds, 0.0)
        missing = mc.Mutant("nofile", "pkg/none.py", "x", "y", "r")
        self.assertEqual(mc.evaluate(self.root, [missing], [], cmd=(sys.executable, "-c", "pass"), jobs=1).results[0].status, "error")

    def test_results_come_back_in_the_order_given_mutants_first_then_equivalents(self):
        muts = [mc.Mutant("m%d" % i, "pkg/calc.py", "return a + b", "return a - %d" % i, "r") for i in range(3)]
        eqs = [mc.Mutant("e%d" % i, "pkg/calc.py", "return a + b", "return b + a", "r") for i in range(2)]
        rep = mc.evaluate(self.root, muts, eqs, cmd=(sys.executable, "-c", "pass"), jobs=3, timeout=30)
        self.assertEqual([(r.id, r.equivalent) for r in rep.results],
                         [("m0", False), ("m1", False), ("m2", False), ("e0", True), ("e1", True)])
        self.assertEqual(mc.evaluate(self.root, muts, eqs, cmd=(sys.executable, "-c", "pass"), jobs=None, timeout=30).exit_code(), 1)


@unittest.skipIf(os.environ.get(mc.IN_MUTATION_RUN), "inside a mutation run")
class Main(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.root = Path(tmp.name) / "proj"
        (self.root / "pkg").mkdir(parents=True)
        (self.root / "tests").mkdir()
        (self.root / "pkg" / "__init__.py").write_text("")
        (self.root / "tests" / "__init__.py").write_text("")
        (self.root / "pkg" / "calc.py").write_text(CALC)
        (self.root / "tests" / "test_calc.py").write_text(CALC_TEST)
        self.muts = [mc.Mutant("kill-one", "pkg/calc.py", "return a + b", "return a - b", "w"),
                     mc.Mutant("live-two", "pkg/calc.py", "return a + b", "return b + a", "s")]
        self.eqs = [mc.Mutant("eq-one", "pkg/calc.py", "return a + b", "return b + a", "commutes")]

    def run_main(self, *argv, **kw):
        import contextlib
        import io
        out = io.StringIO()
        with contextlib.redirect_stdout(out), contextlib.redirect_stderr(out):
            code = mc.main(list(argv), root=self.root, mutants=list(self.muts), equivalents=list(self.eqs), **kw)
        return code, out.getvalue()

    def test_the_report_then_a_wall_time_line(self):
        import re
        code, text = self.run_main("-j", "1")
        lines = text.split("\n")
        self.assertEqual(code, 1)  # live-two survives
        self.assertRegex(lines[0], r"^KILLED   kill-one \(\d+\.\ds\)$")
        self.assertRegex(lines[1], r"^SURVIVED live-two \(\d+\.\ds\)  \[OK\]   <-- PROBLEM$")
        self.assertRegex(lines[2], r"^SURVIVED equivalent eq-one \(\d+\.\ds\)$")
        self.assertIn("  eq-one: commutes", lines)
        self.assertEqual(lines[-3], "FAIL: 1 problem(s)")
        self.assertTrue(re.fullmatch(r"\(wall time \d+s\)", lines[-2]), lines[-2])
        self.assertEqual(lines[-1], "")

    def test_k_filters_mutants_and_equivalents_by_id(self):
        code, text = self.run_main("-k", "kill")
        self.assertEqual(code, 0)
        self.assertIn("1 mutants: 1 killed, 0 survived, 0 errors; 0 equivalent entries: 0 still survive", text)
        code, text = self.run_main("-k", "eq")
        self.assertEqual(code, 0)
        self.assertIn("0 mutants: 0 killed, 0 survived, 0 errors; 1 equivalent entries: 1 still survive", text)
        code, text = self.run_main("-k", "no-such")
        self.assertIn("0 mutants: 0 killed, 0 survived, 0 errors; 0 equivalent entries: 0 still survive", text)

    def test_timeout_and_cmd_are_passed_on(self):
        code, text = self.run_main("--timeout", "1", cmd=(sys.executable, "-c", "import time; time.sleep(30)"))
        self.assertEqual(code, 1)
        self.assertTrue(text.startswith("BASELINE FAILED: the unmutated copy does not pass its own suite: timeout after 1s"), text)

    def test_the_defaults_main_passes_to_evaluate(self):
        from unittest import mock

        from tests import mutant_catalogue as cat
        with mock.patch.object(mc, "evaluate", return_value=mc.Report([])) as fake, \
                mock.patch("sys.stdout", new_callable=__import__("io").StringIO):
            mc.main([])
        args, _ = fake.call_args
        self.assertEqual(args[0], mc.DEFAULT_ROOT)
        self.assertEqual((args[1], args[2]), (cat.MUTANTS, cat.EQUIVALENT))  # the catalogue, when none is given
        self.assertEqual((args[3], args[4], args[5]), (mc.DEFAULT_CMD, None, 600))  # cmd, jobs, timeout
        import inspect
        self.assertEqual(inspect.signature(mc.evaluate).parameters["timeout"].default, 600)

    def test_help_names_the_program_and_the_options(self):
        import contextlib
        import io
        out = io.StringIO()
        with self.assertRaises(SystemExit) as cm, contextlib.redirect_stdout(out):
            mc.main(["-h"])
        self.assertEqual(cm.exception.code, 0)
        text = " ".join(out.getvalue().split())
        self.assertTrue(text.startswith("usage: python -m tests.mutation_check "), text)
        for part in ("-j JOBS", "--timeout TIMEOUT", "default 600"):
            self.assertIn(part, text)
        self.assertIn("SUBSTRING", text.split())  # the whole word
        self.assertIn("-k", text.split())


@unittest.skipIf(os.environ.get(mc.IN_MUTATION_RUN), "inside a mutation run")
class Catalogue(unittest.TestCase):
    def test_real_catalogue_is_well_formed(self):
        from tests import mutant_catalogue as cat
        ids = [m.id for m in cat.MUTANTS + cat.EQUIVALENT]
        self.assertEqual(len(ids), len(set(ids)))
        root = mc.DEFAULT_ROOT
        for m in cat.MUTANTS + cat.EQUIVALENT:
            self.assertTrue(m.reason.strip(), m.id)
            with self.subTest(mutant=m.id):  # stale entries fail in the normal job too
                source = (root / m.file).read_text(encoding="utf-8")
                compile(mc.apply_edits(source, m), m.file, "exec")


if __name__ == "__main__":
    unittest.main()
