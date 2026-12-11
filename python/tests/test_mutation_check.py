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
