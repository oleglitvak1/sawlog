"""Unit tests for tests/mutation_generate.py, on tiny throwaway code (never the real suite)."""
import ast
import os
import tempfile
import unittest
from pathlib import Path

from tests import mutation_check as mc
from tests import mutation_generate as mg

TINY = '''\
import re

LIMIT = 3
IS_AB = _table(b"ab")
_RE = re.compile(rb"(?<![a-z])x{2,3}[0-9]?(?:-y)?[ab]")


def ok(n, flag):
    """doc"""
    if n < LIMIT and flag:
        return "yes"
    return "no"
'''


def by_op(muts, op):
    return {(m.original, m.replacement) for m in muts if m.op == op}


def mutated_texts(muts, op, source=TINY):
    return {m.mutate(source) for m in muts if m.op == op}


@unittest.skipIf(os.environ.get(mc.IN_MUTATION_RUN), "inside a mutation run")
class Operators(unittest.TestCase):
    def setUp(self):
        self.muts = mg.generate(TINY, "tiny.py")

    def test_integer_literals_plus_and_minus_one(self):
        self.assertIn(("3", "4"), by_op(self.muts, "int+1"))
        self.assertIn(("3", "2"), by_op(self.muts, "int-1"))

    def test_comparison_operators_move_and_negate(self):
        got = by_op(self.muts, "cmp")
        self.assertIn(("n < LIMIT", "(n <= LIMIT)"), got)
        self.assertIn(("n < LIMIT", "(n >= LIMIT)"), got)

    def test_boolean_operators_swapped_and_operands_dropped(self):
        got = by_op(self.muts, "bool")
        self.assertIn(("n < LIMIT and flag", "(n < LIMIT or flag)"), got)
        self.assertIn(("n < LIMIT and flag", "(n < LIMIT)"), got)
        self.assertIn(("n < LIMIT and flag", "(flag)"), got)

    def test_membership_and_identity_tests_are_negated(self):
        src = "def f(x, y):\n    return x in y, x is y, x not in y, x is not y\n"
        got = {(m.original, m.replacement) for m in mg.generate(src, "t.py") if m.op == "cmp"}
        self.assertEqual(got, {("x in y", "(x not in y)"), ("x is y", "(x is not y)"),
                               ("x not in y", "(x in y)"), ("x is not y", "(x is y)")})

    def test_guards_forced_true_and_false(self):
        got = by_op(self.muts, "guard")
        self.assertIn(("n < LIMIT and flag", "True"), got)
        self.assertIn(("n < LIMIT and flag", "False"), got)

    def test_string_constants_changed_but_not_docstrings(self):
        got = by_op(self.muts, "const")
        self.assertIn(('"yes"', "'yesX'"), got)
        self.assertFalse([o for o, _ in got if "doc" in o])

    def test_byte_class_members_removed_and_probes_added(self):
        removed = mutated_texts(self.muts, "table-")
        self.assertTrue(any("c != 97" in t for t in removed))
        added = mutated_texts(self.muts, "table+")
        self.assertTrue(any("bytes([103])" in t for t in added))  # probe g
        self.assertFalse(any("bytes([97])" in t for t in added))  # a is already a member

    def patterns(self, op=None):
        """Mutated regex patterns: for these operators the replacement is a bytes literal."""
        return {ast.literal_eval(m.replacement) for m in self.muts if m.op.startswith("re-") and op in (None, m.op)}

    def test_regex_quantifier_numbers_move(self):
        got = self.patterns("re-quant")
        for want in (rb"(?<![a-z])x{1,3}[0-9]?(?:-y)?[ab]", rb"(?<![a-z])x{3,3}[0-9]?(?:-y)?[ab]",
                     rb"(?<![a-z])x{2,2}[0-9]?(?:-y)?[ab]", rb"(?<![a-z])x{2,4}[0-9]?(?:-y)?[ab]"):
            self.assertIn(want, got)

    def test_regex_class_widened_lookaround_removed_optional_toggled(self):
        got = self.patterns()
        self.assertIn(rb"(?<![a-z_])x{2,3}[0-9]?(?:-y)?[ab]", got)    # class widened by _
        self.assertIn(rb"x{2,3}[0-9]?(?:-y)?[ab]", got)                # lookbehind removed
        self.assertIn(rb"(?<![a-z])x{2,3}[0-9](?:-y)?[ab]", got)       # ? removed
        self.assertIn(rb"(?<![a-z])x{2,3}[0-9]?(?:-y)[ab]", got)       # ? removed
        self.assertIn(rb"(?<![a-z])x{2,3}[0-9]?(?:-y)?[ab]?", got)     # ? added after a class

    def test_class_widening_skips_bytes_the_class_already_matches(self):
        widened = {ast.literal_eval(m.replacement) for m in self.muts if m.op == "re-class"}
        for already_inside in (b"g", b"x"):  # letters are inside [a-z]
            self.assertNotIn(rb"(?<![a-z%s])x{2,3}[0-9]?(?:-y)?[ab]" % already_inside, widened)
        self.assertIn(rb"(?<![a-z_])x{2,3}[0-9]?(?:-y)?[ab]", widened)  # _ is not in [a-z]

    def test_regex_classes_are_narrowed_at_range_ends_singletons_and_the_middle(self):
        got = self.patterns("re-narrow")
        tail = rb"x{2,3}[0-9]?(?:-y)?[ab]"
        for want in (rb"(?<![b-z])" + tail, rb"(?<![a-y])" + tail,           # range ends of [a-z]
                     rb"(?<![a-ln-z])" + tail,                                # the middle byte (m) removed
                     rb"(?<![a-z])x{2,3}[1-9]?(?:-y)?[ab]", rb"(?<![a-z])x{2,3}[0-8]?(?:-y)?[ab]",
                     rb"(?<![a-z])x{2,3}[0-9]?(?:-y)?[b]", rb"(?<![a-z])x{2,3}[0-9]?(?:-y)?[a]"):  # singletons
            self.assertIn(want, got)

    def test_negated_classes_are_not_narrowed(self):
        src = 'import re\nR = re.compile(rb"[^ab]c")\n'
        self.assertEqual([m for m in mg.generate(src) if m.op == "re-narrow"], [])

    def test_every_mutant_compiles_and_changes_the_source(self):
        for m in self.muts:
            out = m.mutate(TINY)
            with self.subTest(mutant=m.id):
                self.assertNotEqual(out, TINY)
                compile(out, "tiny.py", "exec")

    def test_ids_are_unique_stable_and_survive_edits_elsewhere(self):
        ids = [m.id for m in self.muts]
        self.assertEqual(len(ids), len(set(ids)))
        shifted = mg.generate("# a new comment line\n\n" + TINY, "tiny.py")
        self.assertEqual(sorted(ids), sorted(m.id for m in shifted))
        self.assertEqual(ids, [m.id for m in mg.generate(TINY, "tiny.py")])


CALC = "def add(a, b):\n    return a + b\n\n\ndef clamp(n):\n    if n > 10:\n        return 10\n    return n\n"
CALC_TEST = (
    "import unittest\nfrom pkg import calc\n\n\nclass T(unittest.TestCase):\n"
    "    def test_add(self):\n        self.assertEqual(calc.add(2, 3), 5)\n\n"
    "    def test_clamp(self):\n        self.assertEqual(calc.clamp(11), 10)\n        self.assertEqual(calc.clamp(5), 5)\n"
)


@unittest.skipIf(os.environ.get(mc.IN_MUTATION_RUN), "inside a mutation run")
class RealLedger(unittest.TestCase):
    def test_every_ledger_entry_names_a_mutant_that_still_exists(self):
        source = (mc.DEFAULT_ROOT / mg.DEFAULT_FILE).read_text(encoding="utf-8")
        ids = {m.id for m in mg.generate(source, mg.DEFAULT_FILE)}
        ledger = mg.load_ledger(mg.DEFAULT_LEDGER)  # also rejects empty or TODO reasons
        self.assertEqual(sorted(set(ledger) - ids), [], "stale ledger entries: the code changed")


@unittest.skipIf(os.environ.get(mc.IN_MUTATION_RUN), "inside a mutation run")
class Ratchet(unittest.TestCase):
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
        self.ledger = Path(tmp.name) / "ledger.json"

    def run_gen(self, ledger=None, **kw):
        if ledger is not None:
            self.ledger.write_text(mg.dump_ledger(ledger))
        return mg.evaluate_generated(self.root, "pkg/calc.py", self.ledger, jobs=2, timeout=60, **kw)

    def survivors(self):
        rep = self.run_gen([])
        return [r for r in rep.results if r.status == "survived"]

    def entries(self, ids, reason="equivalent: returns 10 either way"):
        return [{"id": i, "reason": reason} for i in ids]

    def test_a_survivor_not_in_the_ledger_fails_the_run(self):
        rep = self.run_gen([])
        self.assertTrue(rep.unknown)
        self.assertNotEqual(rep.exit_code(), 0)
        self.assertIn("n > 10", mg.format_report(rep))

    def test_a_ledger_that_covers_every_survivor_passes(self):
        ids = [r.id for r in self.survivors()]
        self.assertTrue(ids)
        rep = self.run_gen(self.entries(ids))
        self.assertEqual((rep.unknown, rep.stale, rep.missing), ([], [], []))
        self.assertEqual(rep.exit_code(), 0)

    def test_a_ledger_entry_that_is_now_killed_fails_the_run(self):
        killed = next(r.id for r in self.run_gen([]).results if r.status == "killed")
        ids = [r.id for r in self.survivors()] + [killed]
        rep = self.run_gen(self.entries(ids))
        self.assertEqual(rep.stale, [killed])
        self.assertNotEqual(rep.exit_code(), 0)

    def test_a_ledger_entry_for_a_mutant_that_no_longer_exists_fails_a_full_run(self):
        ids = [r.id for r in self.survivors()] + ["deadbeef00"]
        rep = self.run_gen(self.entries(ids))
        self.assertEqual(rep.missing, ["deadbeef00"])
        self.assertNotEqual(rep.exit_code(), 0)

    def test_a_sampled_run_checks_only_what_it_ran(self):
        ids = [r.id for r in self.survivors()] + ["deadbeef00"]
        rep = self.run_gen(self.entries(ids), sample=5, seed=1)
        self.assertEqual(len(rep.results), 5)
        self.assertEqual(rep.missing, [])

    def test_only_runs_the_named_mutants(self):
        ids = [r.id for r in self.run_gen([]).results][:3]
        rep = self.run_gen([], only=ids)
        self.assertEqual(sorted(r.id for r in rep.results), sorted(ids))
        self.assertFalse(rep.full)
        with self.assertRaises(ValueError):
            self.run_gen([], only=["nosuchid"])

    def test_sample_must_be_positive_and_the_seed_is_reported(self):
        with self.assertRaises(ValueError):
            self.run_gen([], sample=0)
        self.assertIn("seed 7", mg.format_report(self.run_gen([], sample=4, seed=7)))

    def test_sampling_is_deterministic_by_seed(self):
        a = [r.id for r in self.run_gen([], sample=6, seed=7).results]
        b = [r.id for r in self.run_gen([], sample=6, seed=7).results]
        c = [r.id for r in self.run_gen([], sample=6, seed=8).results]
        self.assertEqual(a, b)
        self.assertNotEqual(a, c)

    def test_an_entry_without_a_real_reason_is_rejected(self):
        for reason in ("", "   ", "TODO"):
            with self.subTest(reason=reason):
                with self.assertRaises(ValueError):
                    self.run_gen(self.entries(["abc"], reason))

    def test_duplicate_ledger_ids_are_rejected(self):
        with self.assertRaises(ValueError):
            self.run_gen(self.entries(["abc", "abc"]))


if __name__ == "__main__":
    unittest.main()
