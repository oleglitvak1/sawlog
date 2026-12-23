"""Tests of the mutant generator and the survivor ledger ratchet, on a tiny throwaway project.

Expected values here come from hand reasoning about each operator, never from running the
generator.  The real analyzer is not touched.
"""
import contextlib
import io
import json
import os
import re
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path

from tests import generated_mutation_check as gmc
from tests import mutant_generator as mg
from tests import mutation_check as mc

# Line numbers matter: the tests below name them.
CALC = '''import re


def _table(chars):
    t = [False] * 256
    for c in chars:
        t[c] = True
    return tuple(t)


_DIGITS = b"012"
_DOTX = b".x"
IS_DIGIT = _table(_DIGITS)
IS_DOTX = _table(_DOTX)
_GS = b"g"
IS_GS = _table(b"xyz" + _GS)
LIMIT = 3
_RE = re.compile(rb"(?<![a-z])ax{2,3}[0-9]?")


def small(n):
    return n < LIMIT and n >= 0


def first(xs):
    if xs:
        return xs[0]
    return None


def _end_ok(s, i):
    return i >= len(s)


def label():
    return {"key": b"<X>"}


def spin(n):
    i = 0
    while i < n:
        i += 1
    return i


def pick(a, b):
    return a if a else b


def evens(xs):
    return [x for x in xs if x % 2 == 0]


def between(k):
    return 1 <= k <= 3


def member(x, xs):
    return x in xs or xs is None


_RE2 = re.compile(rb"y{4}z*v??w{1,2}q{2,2}(?:ab)")


def is_x(c):
    return c in b"xXx"


if __name__ == "__main__":
    print(small(1) or 7, b"zz" in b"zzy")
'''

CALC_TEST = '''import unittest
from pkg import calc


class T(unittest.TestCase):
    def test_small(self):
        self.assertTrue(calc.small(2))
        self.assertFalse(calc.small(3))

    def test_first(self):
        self.assertEqual(calc.first([5]), 5)
        self.assertIsNone(calc.first([]))

    def test_table_has_zero_and_one(self):
        self.assertTrue(calc.IS_DIGIT[0x30] and calc.IS_DIGIT[0x31])

    def test_label(self):
        self.assertEqual(calc.label(), {"key": b"<X>"})
'''

F = "pkg/calc.py"


def line_of(text):
    """1-based line number of the one line containing text (computed from CALC itself)."""
    hits = [i for i, ln in enumerate(CALC.split("\n"), 1) if text in ln]
    assert len(hits) == 1, (text, hits)
    return hits[0]


def make_project(tmp, calc=CALC):
    root = Path(tmp) / "proj"
    (root / "pkg").mkdir(parents=True)
    (root / "tests").mkdir()
    (root / "pkg" / "__init__.py").write_text("")
    (root / "tests" / "__init__.py").write_text("")
    (root / "pkg" / "calc.py").write_text(calc)
    (root / "tests" / "test_calc.py").write_text(CALC_TEST)
    return root


@unittest.skipIf(os.environ.get(mc.IN_MUTATION_RUN), "inside a mutation run")
class GeneratorTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.muts = mg.generate_source(F, CALC)

    def lines_for(self, operator, on_line):
        """The mutated text of the line `on_line`, for each mutant of `operator` there."""
        out = []
        for m in self.muts:
            if m.operator == operator and m.line == on_line:
                out.append(mc.apply_edits(CALC, m).split("\n")[on_line - 1])
        return sorted(out)

    def test_integer_literals_plus_and_minus_one(self):
        n = line_of("LIMIT = 3")
        self.assertEqual(self.lines_for("int+1", n), ["LIMIT = 4"])
        self.assertEqual(self.lines_for("int-1", n), ["LIMIT = 2"])

    def test_comparison_flips_cover_the_other_five_operators(self):
        n = line_of("return n < LIMIT")
        self.assertEqual(self.lines_for("cmp-flip", n), sorted([
            "    return n <= LIMIT and n >= 0", "    return n > LIMIT and n >= 0",
            "    return n >= LIMIT and n >= 0", "    return n == LIMIT and n >= 0",
            "    return n != LIMIT and n >= 0",
            "    return n < LIMIT and n > 0", "    return n < LIMIT and n <= 0",
            "    return n < LIMIT and n < 0", "    return n < LIMIT and n == 0",
            "    return n < LIMIT and n != 0",
        ]))

    def test_and_or_swapped_and_each_operand_dropped(self):
        n = line_of("return n < LIMIT")
        self.assertEqual(self.lines_for("bool-swap", n), ["    return n < LIMIT or n >= 0"])
        self.assertEqual(self.lines_for("bool-drop", n),
                         ["    return n < LIMIT", "    return n >= 0"])

    def test_if_guards_forced_true_and_false(self):
        n = line_of("if xs:")
        self.assertEqual(self.lines_for("guard-true", n), ["    if True:"])
        self.assertEqual(self.lines_for("guard-false", n), ["    if False:"])

    def test_while_is_only_ever_forced_false_never_true(self):
        n = line_of("while i < n:")
        self.assertEqual(self.lines_for("guard-true", n), [])
        self.assertEqual(self.lines_for("guard-false", n), ["    while False:"])

    def test_conditional_expression_and_comprehension_guards(self):
        n = line_of("return a if a else b")
        self.assertEqual(self.lines_for("guard-true", n), ["    return a if True else b"])
        self.assertEqual(self.lines_for("guard-false", n), ["    return a if False else b"])
        n = line_of("for x in xs if")
        self.assertEqual(self.lines_for("guard-true", n), ["    return [x for x in xs if True]"])
        self.assertEqual(self.lines_for("guard-false", n), ["    return [x for x in xs if False]"])

    def test_chained_comparison_flips_each_operator_separately(self):
        n = line_of("return 1 <= k <= 3")
        got = self.lines_for("cmp-flip", n)
        self.assertEqual(len(got), 10)
        self.assertIn("    return 1 < k <= 3", got)
        self.assertIn("    return 1 <= k != 3", got)
        self.assertNotIn("    return 1 < k < 3", got)  # one operator at a time

    def test_membership_and_identity_comparisons_are_negated(self):
        n = line_of("return x in xs")
        self.assertEqual(self.lines_for("cmp-flip", n), sorted([
            "    return x not in xs or xs is None", "    return x in xs or xs is not None"]))

    BASE2 = rb"y{4}z*v??w{1,2}q{2,2}(?:ab)"

    def test_single_number_and_ranged_quantifiers(self):
        n = line_of("_RE2 = re.compile")
        got = self.regex_patterns("re-quant+1", n) + self.regex_patterns("re-quant-1", n)
        b = self.BASE2
        want = [b.replace(b"y{4}", b"y{5}"), b.replace(b"y{4}", b"y{3}"),
                b.replace(b"w{1,2}", b"w{2,2}"), b.replace(b"w{1,2}", b"w{1,3}"),
                b.replace(b"w{1,2}", b"w{0,2}"), b.replace(b"w{1,2}", b"w{1,1}"),
                b.replace(b"q{2,2}", b"q{2,3}"), b.replace(b"q{2,2}", b"q{1,2}")]
        # q{3,2} and q{2,1} do not compile, so they are not generated
        self.assertEqual(sorted(got), sorted(want))

    def test_star_and_lazy_quantifiers_are_neither_dropped_nor_given_a_question_mark(self):
        n = line_of("_RE2 = re.compile")
        self.assertEqual(self.regex_patterns("re-opt-drop", n), [])  # `??` is lazy-optional, not a plain `?`
        b = self.BASE2
        self.assertEqual(sorted(self.regex_patterns("re-opt-add", n)), sorted([
            b.replace(b"(?:ab)", b"(?:ab)?"), b.replace(b"(?:ab)", b"(?:a?b)"), b.replace(b"(?:ab)", b"(?:ab?)")]))

    def test_a_non_capturing_group_is_not_a_lookaround(self):
        self.assertEqual(self.regex_patterns("re-lookaround-drop", line_of("_RE2 = re.compile")), [])

    def test_bool_constants_get_no_integer_mutants(self):
        n = line_of("t = [False]")
        self.assertEqual(self.lines_for("int+1", n), ["    t = [False] * 257"])
        self.assertEqual(self.lines_for("int-1", n), ["    t = [False] * 255"])

    def test_bool_constants_are_flipped(self):
        src = "a = True\nb = f(x, keep=False)\nc = None\n"
        got = sorted((m.line, mc.apply_edits(src, m).split("\n")[m.line - 1])
                     for m in mg.generate_source(F, src) if m.operator == "bool-flip")
        self.assertEqual(got, [(1, "a = False"), (2, "b = f(x, keep=True)")])

    def flips(self, src):
        return [mc.apply_edits(src, m) for m in mg.generate_source(F, src) if m.operator == "bool-flip"]

    def test_a_loop_test_is_not_flipped(self):
        # `while False:` to `while True:` hangs
        self.assertEqual(self.flips("while False:\n    pass\n"), [])

    def test_a_literal_if_or_ternary_test_is_flipped(self):
        # guard-true and guard-false skip a literal test, so nothing else covers it
        self.assertEqual(self.flips("if True:\n    pass\n"), ["if False:\n    pass\n"])
        self.assertEqual(self.flips("x = 1 if True else 2\n"), ["x = 1 if False else 2\n"])

    def test_both_branches_of_a_ternary_are_flipped(self):
        self.assertEqual(sorted(self.flips("y = True if c else False\n")),
                         ["y = False if c else False\n", "y = True if c else True\n"])

    def test_a_helper_return_is_not_flipped_twice(self):
        src = "def _end_ok():\n    return True\n"
        self.assertEqual([m.operator for m in mg.generate_source(F, src) if m.operator == "bool-flip"], [])

    def test_membership_literal_probes_and_removals_use_the_literal_alone(self):
        n = line_of('return c in b"xXx"')
        removed = self.lines_for("bytes-remove", n)
        self.assertEqual(removed, ["    return c in b'xx'"])  # dropping an x leaves the same set
        probes = self.lines_for("bytes-probe", n)
        self.assertEqual(len(probes), 9)  # not x, which is a member
        self.assertNotIn("    return c in b'xXxx'", probes)
        self.assertIn("    return c in b'xXxg'", probes)

    def test_non_ascii_source_is_edited_at_the_right_place(self):
        src = 'x = "\u00e9\u00e9"; y = 5\n'  # two 2-byte characters before the 5
        got = {mc.apply_edits(src, m) for m in mg.generate_source(F, src) if m.operator == "int+1"}
        self.assertEqual(got, {'x = "\u00e9\u00e9"; y = 6\n'})

    def test_two_mutants_with_the_same_line_operator_and_text_get_different_ids(self):
        got = [m for m in mg.generate_source(F, "x = 1 + 1\n") if m.operator == "int+1"]
        self.assertEqual(len(got), 2)
        self.assertEqual(got[0].new == got[1].new, False)  # different places
        self.assertEqual(len({m.id for m in got}), 2)
        self.assertEqual({m.id for m in got},
                         {mg.mutant_id(F, 1, "int+1", "2", 0), mg.mutant_id(F, 1, "int+1", "2", 1)})

    def test_different_replacements_on_one_line_both_have_ordinal_zero(self):
        got = {m.id for m in mg.generate_source(F, "x = 1 + 2\n") if m.operator == "int+1"}
        self.assertEqual(got, {mg.mutant_id(F, 1, "int+1", "2", 0), mg.mutant_id(F, 1, "int+1", "3", 0)})

    def test_mutants_know_the_function_or_class_they_are_in(self):
        src = "X = 1\n\n\nclass A:\n    def m(self):\n        def inner():\n            return 7\n        return 1\n\n\ndef f():\n    return 2\n"
        scopes = {m.source_line: m.scope for m in mg.generate_source(F, src) if m.operator == "int+1"}
        self.assertEqual(scopes, {"X = 1": "<module>", "return 7": "A.m.inner", "return 1": "A.m", "return 2": "f"})

    def test_async_functions_are_scopes_too(self):
        got = {m.scope for m in mg.generate_source(F, "async def g():\n    return 1\n") if m.operator == "int+1"}
        self.assertEqual(got, {"g"})

    def test_id_is_the_hash_of_file_line_operator_and_replacement(self):
        m = next(m for m in self.muts if m.operator == "int+1" and m.line == line_of("LIMIT = 3"))
        self.assertEqual(m.id, mg.mutant_id(F, m.line, "int+1", "4", 0))

    def test_mutants_come_sorted_by_line_then_id(self):
        keys = [(m.line, m.id) for m in self.muts]
        self.assertEqual(keys, sorted(keys))

    def test_the_main_guard_is_never_mutated(self):
        n = line_of('if __name__ == "__main__":')
        self.assertEqual([m for m in self.muts if m.line in (n, n + 1)], [])  # incl. the bytes in the body

    def test_boundary_helper_return_forced_and_negated(self):
        n = line_of("return i >= len(s)")
        self.assertEqual(self.lines_for("helper-true", n), ["    return True"])
        self.assertEqual(self.lines_for("helper-false", n), ["    return False"])
        self.assertEqual(self.lines_for("helper-not", n), ["    return not (i >= len(s))"])

    def test_byte_table_source_each_member_removed_once(self):
        n = line_of('_DIGITS = b"012"')
        self.assertEqual(self.lines_for("bytes-remove", n),
                         ["_DIGITS = b'01'", "_DIGITS = b'02'", "_DIGITS = b'12'"])

    def test_byte_table_source_each_probe_added_unless_already_a_member(self):
        n = line_of('_DIGITS = b"012"')
        got = self.lines_for("bytes-probe", n)
        self.assertEqual(len(got), 10)
        self.assertIn("_DIGITS = b'012g'", got)
        self.assertIn("_DIGITS = b'012 '", got)
        self.assertIn("_DIGITS = b'012\\x80'", got)
        m = line_of('_DOTX = b".x"')
        got = self.lines_for("bytes-probe", m)
        self.assertEqual(len(got), 8)  # '.' and 'x' are already members
        self.assertNotIn("_DOTX = b'.x.'", got)
        self.assertNotIn("_DOTX = b'.xx'", got)

    def test_byte_probe_or_removal_that_leaves_every_table_unchanged_is_not_generated(self):
        # _GS only feeds IS_GS = _table(b"xyz" + _GS), which already has x, y and z:
        n = line_of('_GS = b"g"')
        got = self.lines_for("bytes-probe", n)
        self.assertNotIn("_GS = b'gx'", got)
        self.assertIn("_GS = b'gZ'", got)
        self.assertEqual(len(got), 8)  # g is a member; x is in the other literal
        # the literal b"xyz" inside the call: removing x or adding g changes nothing / something
        m = line_of('IS_GS = _table(b"xyz" + _GS)')
        removed = self.lines_for("bytes-remove", m)
        self.assertEqual(removed, ["IS_GS = _table(b'xy' + _GS)", "IS_GS = _table(b'xz' + _GS)", "IS_GS = _table(b'yz' + _GS)"])
        added = self.lines_for("bytes-probe", m)
        self.assertNotIn("IS_GS = _table(b'xyzg' + _GS)", added)  # g is already in _GS
        self.assertIn("IS_GS = _table(b'xyzZ' + _GS)", added)

    def test_regex_quantifier_numbers_plus_and_minus_one(self):
        n = line_of("_RE = re.compile")
        pats = self.regex_patterns("re-quant+1", n) + self.regex_patterns("re-quant-1", n)
        want = [rb"(?<![a-z])ax{3,3}[0-9]?", rb"(?<![a-z])ax{1,3}[0-9]?",
                rb"(?<![a-z])ax{2,4}[0-9]?", rb"(?<![a-z])ax{2,2}[0-9]?"]
        self.assertEqual(sorted(pats), sorted(want))

    def regex_patterns(self, operator, on_line):
        out = []
        for m in self.muts:
            if m.operator == operator and m.line == on_line:
                text = mc.apply_edits(CALC, m).split("\n")[on_line - 1]
                head, _, tail = text.partition("re.compile(")
                self.assertTrue(head.startswith("_RE"), text)
                out.append(eval(tail[:-1]))
        return out

    def test_regex_class_widened_by_each_probe(self):
        n = line_of("_RE = re.compile")
        pats = self.regex_patterns("re-class-probe", n)
        self.assertEqual(len(pats), 18)  # [a-z] takes the 8 probes outside it, [0-9] all 10
        self.assertIn(rb"(?<![a-zZ])ax{2,3}[0-9]?", pats)
        self.assertNotIn(rb"(?<![a-zg])ax{2,3}[0-9]?", pats)  # g is already in [a-z]
        self.assertNotIn(rb"(?<![a-zx])ax{2,3}[0-9]?", pats)
        self.assertIn(b"(?<![a-z])ax{2,3}[0-9\x80]?", pats)  # the byte 0x80 itself

    def test_regex_lookaround_removed(self):
        n = line_of("_RE = re.compile")
        self.assertEqual(self.regex_patterns("re-lookaround-drop", n), [rb"ax{2,3}[0-9]?"])

    def test_regex_optional_removed_and_added(self):
        n = line_of("_RE = re.compile")
        self.assertEqual(self.regex_patterns("re-opt-drop", n), [rb"(?<![a-z])ax{2,3}[0-9]"])
        added = self.regex_patterns("re-opt-add", n)
        self.assertIn(rb"(?<![a-z])a?x{2,3}[0-9]?", added)  # after the plain atom a
        self.assertNotIn(rb"(?<![a-z])ax{2,3}?[0-9]?", added)  # that would be lazy, not optional
        self.assertNotIn(rb"(?<![a-z])ax{2,3}[0-9]??", added)

    def test_string_and_bytes_constants_changed(self):
        n = line_of('return {"key"')
        self.assertEqual(self.lines_for("const-append", n),
                         sorted(['    return {"keyX": b"<X>"}', '    return {"key": b"<X>X"}']))
        self.assertEqual(self.lines_for("const-trunc", n),
                         sorted(['    return {"ke": b"<X>"}', '    return {"key": b"<X"}']))

    def test_every_mutant_applies_compiles_and_differs(self):
        self.assertTrue(self.muts)
        for m in self.muts:
            out = mc.apply_edits(CALC, m)
            self.assertNotEqual(out, CALC, m.id)
            code = compile(out, F, "exec")
            try:
                exec(code, {"__name__": "calc"})
            except re.error as e:  # a pattern that does not compile must never be generated
                self.fail("%s: %s" % (m.id, e))
            except Exception:
                pass  # a mutant may misbehave when run; only an invalid regex is the generator's fault

    def test_ids_are_unique_and_stable(self):
        ids = [m.id for m in self.muts]
        self.assertEqual(len(ids), len(set(ids)))
        self.assertEqual(ids, [m.id for m in mg.generate_source(F, CALC)])

    def test_id_changes_with_line_file_operator_and_replacement(self):
        a = mg.mutant_id("f.py", 10, "int+1", "4")
        self.assertEqual(a, mg.mutant_id("f.py", 10, "int+1", "4"))
        for other in (("g.py", 10, "int+1", "4"), ("f.py", 11, "int+1", "4"),
                      ("f.py", 10, "int-1", "4"), ("f.py", 10, "int+1", "5")):
            self.assertNotEqual(a, mg.mutant_id(*other))

    def test_generated_ids_do_not_depend_on_other_lines_content(self):
        # inserting an unrelated comment at the end changes no id
        more = mg.generate_source(F, CALC + "# trailing comment\n")
        self.assertEqual([m.id for m in self.muts], [m.id for m in more])
        # inserting a line at the top moves every line number, so ids change
        shifted = mg.generate_source(F, "# top\n" + CALC)
        self.assertTrue({m.id for m in self.muts}.isdisjoint({m.id for m in shifted}))

    def test_pieces_of_an_f_string_are_not_mutated_but_its_expressions_are(self):
        src = 'def f(g):\n    return f"empty {g:>5} {g + 1}"\n'
        got = mg.generate_source(F, src)
        self.assertEqual({m.operator for m in got}, {"int+1", "int-1"})  # only the 1 in {g + 1}
        self.assertEqual({mc.apply_edits(src, m).split("\n")[1] for m in got},
                         {'    return f"empty {g:>5} {g + 2}"', '    return f"empty {g:>5} {g + 0}"'})

    def test_an_edit_that_does_not_compile_is_dropped(self):
        from unittest import mock
        real = mg._collect

        def with_bad_edit(file, text):
            c = real(file, text)
            c.out.append(("bad", 0, 1, "("))  # replaces the first character by an open parenthesis
            return c
        with mock.patch.object(mg, "_collect", with_bad_edit):
            got = mg.generate_source(F, CALC)
        self.assertNotIn("bad", {m.operator for m in got})
        self.assertEqual([m.id for m in got], [m.id for m in self.muts])

    def test_docstrings_and_help_text_are_not_mutated(self):
        src = 'def f(p):\n    """doc 7"""\n    p.add(help="h 5", description="d")\n    return 0\n'
        ops = {(m.operator, m.line) for m in mg.generate_source(F, src)}
        self.assertFalse(any(line in (2, 3) for _, line in ops), ops)
        self.assertIn(("int+1", 4), ops)

    def test_generate_reads_files_from_a_root(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = make_project(tmp)
            got = mg.generate(root, [F])
            self.assertEqual([m.id for m in got], [m.id for m in self.muts])
            self.assertTrue(all(m.file == F for m in got))


@unittest.skipIf(os.environ.get(mc.IN_MUTATION_RUN), "inside a mutation run")
class Helpers(unittest.TestCase):
    def test_unique_edit_uses_the_least_context_that_makes_the_text_unique(self):
        # "a" occurs twice; "ab" once, so one byte of context to the right is enough
        self.assertEqual(mg._unique_edit("ab ac", 0, 1, "X"), ("ab", "Xb"))
        # to the left: "xa" is unique, "a" is not
        self.assertEqual(mg._unique_edit("xa ya", 1, 2, "X"), ("xa", "xX"))
        # already unique: no context at all
        self.assertEqual(mg._unique_edit("abc", 1, 2, "X"), ("b", "X"))

    def test_a_replacement_equal_to_the_original_text_is_not_a_mutant(self):
        c = mg._Collector("f.py", "x = 1")
        c.add("op", 4, 5, "1")
        self.assertEqual(c.out, [])
        c.add("op", 4, 5, "2")
        self.assertEqual(c.out, [("op", 4, 5, "2")])


@unittest.skipIf(os.environ.get(mc.IN_MUTATION_RUN), "inside a mutation run")
class PatternTokens(unittest.TestCase):
    def test_hex_escape_is_one_atom_and_a_leading_bracket_is_literal(self):
        self.assertEqual(mg._tokenize_pattern(r"a\x41?b"),
                         [("atom", 0, 1, None), ("atom", 1, 5, None), ("quant", 5, 6, "?"), ("atom", 6, 7, None)])
        self.assertEqual(mg._tokenize_pattern("a[]x]?b"),
                         [("atom", 0, 1, None), ("class", 1, 5, None), ("quant", 5, 6, "?"), ("atom", 6, 7, None)])
        self.assertEqual(mg._tokenize_pattern("a[^]x]b")[1], ("class", 1, 6, None))

    def test_possessive_and_lazy_suffixes_belong_to_the_quantifier(self):
        self.assertEqual(mg._tokenize_pattern("ab*+c")[2], ("quant", 2, 4, "*+"))
        self.assertEqual(mg._tokenize_pattern("ab*?c")[2], ("quant", 2, 4, "*?"))
        self.assertEqual(mg._tokenize_pattern("ab{2}+c")[2], ("quant", 2, 6, "{2}+"))


@unittest.skipIf(os.environ.get(mc.IN_MUTATION_RUN), "inside a mutation run")
class ClassMembers(unittest.TestCase):
    """What a character class body matches (used to skip probes that are already members)."""

    def test_ranges_escapes_and_literals(self):
        self.assertEqual(mg._class_members("a-c"), {97, 98, 99})
        self.assertEqual(mg._class_members("0-9a-f"), set(b"0123456789abcdef"))
        self.assertEqual(mg._class_members(r"\x80"), {0x80})
        self.assertEqual(mg._class_members(r"\-"), {0x2D})
        self.assertEqual(mg._class_members(r"x\-z"), {0x78, 0x2D, 0x7A})
        self.assertEqual(mg._class_members("a-"), {0x61, 0x2D})  # a trailing dash is a literal
        self.assertEqual(mg._class_members(r"\.\/"), {0x2E, 0x2F})
        self.assertEqual(mg._class_members(r"\d"), set(b"0123456789"))
        self.assertEqual(mg._class_members(r"\s"), set(b" \t\n\r\x0b\x0c"))
        self.assertEqual(mg._class_members(r"\w"), set(b"ABCDEFGHIJKLMNOPQRSTUVWXYZabcdefghijklmnopqrstuvwxyz0123456789_"))

    def test_unsure_cases_give_none_so_no_probe_is_skipped(self):
        for body in ("^a", r"\b", r"\p", "a-\\x41"):
            with self.subTest(body=body):
                self.assertIsNone(mg._class_members(body))


@unittest.skipIf(os.environ.get(mc.IN_MUTATION_RUN), "inside a mutation run")
class Ratchet(unittest.TestCase):
    def res(self, **status):
        return {k: mc.Result(k, False, v) for k, v in status.items()}

    def ledger(self, *ids):
        return {i: {"id": i, "reason": "because"} for i in ids}

    def test_clean_run_has_no_problems(self):
        self.assertEqual(gmc.ratchet({"a", "b"}, self.res(a="killed", b="survived"), self.ledger("b")), [])

    def test_unknown_survivor_fails(self):
        problems = gmc.ratchet({"a", "b"}, self.res(a="killed", b="survived"), self.ledger())
        self.assertEqual(len(problems), 1)
        self.assertIn("b", problems[0])
        self.assertIn("not in the ledger", problems[0])

    def test_ledger_entry_that_no_longer_survives_fails(self):
        problems = gmc.ratchet({"a"}, self.res(a="killed"), self.ledger("a"))
        self.assertEqual(len(problems), 1)
        self.assertIn("no longer survives", problems[0])

    def test_ledger_entry_that_no_longer_exists_fails_even_in_a_sample(self):
        problems = gmc.ratchet({"a"}, self.res(a="killed"), self.ledger("gone"))
        self.assertEqual(len(problems), 1)
        self.assertIn("no longer exists", problems[0])

    def test_ledger_entry_outside_the_sample_is_not_judged(self):
        self.assertEqual(gmc.ratchet({"a", "b"}, self.res(a="killed"), self.ledger("b")), [])

    def test_ledger_entry_whose_id_exists_but_whose_code_changed_fails(self):
        ledger = {"a": {"id": "a", "reason": "r", "line_text": "x = 1", "column": 4}}
        problems = gmc.ratchet({"a"}, {}, ledger, {"a": ("x = 2", 4)})
        self.assertEqual(len(problems), 1)
        self.assertIn("code under this id changed", problems[0])
        self.assertEqual(gmc.ratchet({"a"}, {}, ledger, {"a": ("x = 1", 4)}), [])
        self.assertEqual(len(gmc.ratchet({"a"}, {}, ledger, {"a": ("x = 1", 8)})), 1)  # the column moved
        self.assertEqual(gmc.ratchet({"a"}, {}, {"a": {"id": "a", "reason": "r"}}, {"a": ("x = 2", 4)}), [])  # no fields recorded
        # an old entry without a scope still matches the full record
        self.assertEqual(gmc.ratchet({"a"}, {}, ledger, {"a": ("x = 1", 4, "f")}), [])
        scoped = {"a": {"id": "a", "reason": "r", "line_text": "x = 1", "column": 4, "scope": "f"}}
        self.assertEqual(gmc.ratchet({"a"}, {}, scoped, {"a": ("x = 1", 4, "f")}), [])
        self.assertEqual(len(gmc.ratchet({"a"}, {}, scoped, {"a": ("x = 1", 4, "g")})), 1)  # same text, other function

    def test_error_result_fails(self):
        problems = gmc.ratchet({"a"}, self.res(a="error"), self.ledger())
        self.assertEqual(len(problems), 1)
        self.assertIn("error", problems[0])

    def test_error_result_for_a_ledger_entry_also_fails(self):
        self.assertEqual(len(gmc.ratchet({"a"}, self.res(a="error"), self.ledger("a"))), 1)


@unittest.skipIf(os.environ.get(mc.IN_MUTATION_RUN), "inside a mutation run")
class LedgerFile(unittest.TestCase):
    def write(self, data):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        p = Path(tmp.name) / "ledger.json"
        p.write_text(data if isinstance(data, str) else json.dumps(data))
        return p

    def test_loads_entries_by_id(self):
        p = self.write({"version": 1, "equivalents": [{"id": "x", "reason": "r"}]})
        self.assertEqual(gmc.load_ledger(p)["x"]["reason"], "r")

    def test_missing_file_is_an_empty_ledger(self):
        self.assertEqual(gmc.load_ledger(Path("/nonexistent/ledger.json")), {})

    def test_bad_ledgers_are_rejected(self):
        for bad in ("not json",
                    {"version": 2, "equivalents": []},
                    {"version": 1, "equivalents": [{"id": "x", "reason": ""}]},
                    {"version": 1, "equivalents": [{"id": "x", "reason": "   "}]},
                    {"version": 1, "equivalents": [{"reason": "r"}]},
                    {"version": 1, "equivalents": [{"id": "x", "reason": "r"}, {"id": "x", "reason": "s"}]}):
            with self.subTest(bad=bad):
                with self.assertRaises(ValueError):
                    gmc.load_ledger(self.write(bad))


@unittest.skipIf(os.environ.get(mc.IN_MUTATION_RUN), "inside a mutation run")
class Selection(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.MUTS = mg.generate_source(F, CALC)

    def test_no_sample_selects_everything(self):
        self.assertEqual(gmc.select(self.MUTS, None, 0), self.MUTS)

    def test_sample_is_deterministic_for_a_seed_and_differs_between_seeds(self):
        a = gmc.select(self.MUTS, 30, 1)
        self.assertEqual(len(a), 30)
        self.assertEqual([m.id for m in a], [m.id for m in gmc.select(self.MUTS, 30, 1)])
        self.assertNotEqual([m.id for m in a], [m.id for m in gmc.select(self.MUTS, 30, 2)])
        self.assertEqual(len({m.id for m in a}), 30)

    def test_sample_does_not_depend_on_the_order_of_the_input(self):
        a = gmc.select(self.MUTS, 30, 1)
        b = gmc.select(list(reversed(self.MUTS)), 30, 1)
        self.assertEqual([m.id for m in a], [m.id for m in b])

    def test_sample_is_ordered_by_file_and_line(self):
        got = gmc.select(self.MUTS, 30, 1)
        self.assertEqual([(m.file, m.line) for m in got], sorted((m.file, m.line) for m in got))

    def test_shards_partition_the_mutants(self):
        parts = [gmc.select(self.MUTS, None, 0, shard=(i, 3)) for i in (1, 2, 3)]
        ids = [m.id for part in parts for m in part]
        self.assertEqual(sorted(ids), sorted(m.id for m in self.MUTS))  # together everything, nothing twice
        self.assertEqual(len(set(ids)), len(ids))
        sizes = sorted(len(p) for p in parts)
        self.assertLessEqual(sizes[-1] - sizes[0], 1)  # balanced

    def test_a_shard_does_not_depend_on_input_order_and_keeps_line_order(self):
        a = gmc.select(self.MUTS, None, 0, shard=(2, 4))
        b = gmc.select(list(reversed(self.MUTS)), None, 0, shard=(2, 4))
        self.assertEqual([m.id for m in a], [m.id for m in b])
        self.assertEqual([(m.file, m.line) for m in a], sorted((m.file, m.line) for m in a))

    def test_parse_shard(self):
        self.assertEqual(gmc.parse_shard("2/4"), (2, 4))
        self.assertEqual(gmc.parse_shard("4/4"), (4, 4))  # the last shard
        self.assertEqual(gmc.parse_shard("1/1"), (1, 1))
        for bad in ("0/4", "5/4", "1/0", "a/b", "3", "1/2/3", "-1/2", ""):
            with self.subTest(bad=bad):
                with self.assertRaises(ValueError):
                    gmc.parse_shard(bad)

    def test_shard_and_sample_cannot_be_combined(self):
        with self.assertRaises(ValueError):
            gmc.select(self.MUTS, 5, 0, shard=(1, 2))

    def test_sample_larger_than_the_pool_selects_everything(self):
        self.assertEqual(len(gmc.select(self.MUTS, 10 ** 6, 1)), len(self.MUTS))


@unittest.skipIf(os.environ.get(mc.IN_MUTATION_RUN), "inside a mutation run")
class Rekey(unittest.TestCase):
    """`--rekey`: carry ledger reasons over when code moved, never invent one."""

    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.root = make_project(tmp.name)
        self.ledger = Path(tmp.name) / "ledger.json"

    def write(self, entries):
        self.ledger.write_text(json.dumps({"version": 1, "equivalents": entries}))

    def entries(self):
        return {e["id"]: e for e in gmc.load_ledger(self.ledger).values()}

    def mutant(self, operator, text, text_in_replacement=None):
        return next(m for m in mg.generate(self.root, [F]) if m.operator == operator and m.source_line == text
                    and (text_in_replacement is None or m.replacement == text_in_replacement))

    def test_mutants_know_their_replacement_and_source_line(self):
        m = self.mutant("int+1", "LIMIT = 3")
        self.assertEqual((m.replacement, m.source_line, m.line), ("4", "LIMIT = 3", line_of("LIMIT = 3")))

    def test_backfill_adds_the_source_line_to_entries_that_still_exist(self):
        m = self.mutant("int+1", "LIMIT = 3")
        self.write([{"id": m.id, "reason": "r"}])
        out = gmc.rekey(self.root, [F], self.ledger)
        e = self.entries()[m.id]
        self.assertEqual((e["line_text"], e["file"], e["line"], e["operator"], e["replacement"]),
                         ("LIMIT = 3", F, m.line, "int+1", "4"))
        self.assertEqual(e["reason"], "r")
        self.assertIn("1 entries", out)
        self.assertIn("rekeyed 0 ", out)  # nothing moved: no entry is counted as carried over

    def test_moved_code_keeps_its_reason_under_a_new_id(self):
        m = self.mutant("int+1", "LIMIT = 3")
        self.write([{"id": m.id, "reason": "the reason"}])
        gmc.rekey(self.root, [F], self.ledger)  # backfill
        (self.root / F).write_text("# a new first line\n" + CALC)
        moved = self.mutant("int+1", "LIMIT = 3")
        self.assertNotEqual(moved.id, m.id)
        out = gmc.rekey(self.root, [F], self.ledger)
        got = self.entries()
        self.assertEqual(list(got), [moved.id])
        self.assertEqual((got[moved.id]["reason"], got[moved.id]["line"]), ("the reason", moved.line))
        self.assertIn("rekeyed 1", out)

    def test_entry_without_a_line_text_cannot_be_rekeyed_and_is_left_alone(self):
        self.write([{"id": "gen/int+1/pkg/calc.py:99/0000000000", "reason": "old"}])
        out = gmc.rekey(self.root, [F], self.ledger)
        self.assertEqual(list(self.entries()), ["gen/int+1/pkg/calc.py:99/0000000000"])
        self.assertIn("unmatched 1", out)

    def test_an_entry_that_still_exists_stays_when_an_identical_line_is_added_below(self):
        m = self.mutant("int+1", "LIMIT = 3")
        self.write([{"id": m.id, "reason": "r"}])
        gmc.rekey(self.root, [F], self.ledger)
        (self.root / F).write_text(CALC.replace("LIMIT = 3", "LIMIT = 3\nLIMIT = 3"))
        out = gmc.rekey(self.root, [F], self.ledger)
        self.assertEqual(list(self.entries()), [m.id])
        self.assertIn("rekeyed 0 ", out)

    def test_the_written_ledger_is_ordered_by_file_then_line(self):
        a, b = sorted((m for m in mg.generate(self.root, [F]) if m.operator == "int+1"), key=lambda m: m.line)[:2]
        self.write([{"id": b.id, "reason": "second"}, {"id": a.id, "reason": "first"}])
        gmc.rekey(self.root, [F], self.ledger)
        data = json.loads(self.ledger.read_text())["equivalents"]
        self.assertEqual([e["reason"] for e in data], ["first", "second"])

    def test_changed_line_text_is_not_matched(self):
        m = self.mutant("int+1", "LIMIT = 3")
        self.write([{"id": m.id, "reason": "r"}])
        gmc.rekey(self.root, [F], self.ledger)
        (self.root / F).write_text(CALC.replace("LIMIT = 3", "LIMIT = 30"))
        out = gmc.rekey(self.root, [F], self.ledger)
        self.assertEqual(list(self.entries()), [m.id])  # untouched: now stale, to be triaged by a person
        self.assertIn("unmatched 1", out)

    def test_two_candidates_for_one_entry_are_ambiguous_and_left_alone(self):
        m = self.mutant("int+1", "LIMIT = 3")
        self.write([{"id": m.id, "reason": "r"}])
        gmc.rekey(self.root, [F], self.ledger)
        (self.root / F).write_text("# shifted\n" + CALC.replace("LIMIT = 3", "LIMIT = 3\nLIMIT = 3"))
        out = gmc.rekey(self.root, [F], self.ledger)
        self.assertEqual(list(self.entries()), [m.id])
        self.assertIn("ambiguous 1", out)

    def test_identical_lines_with_equal_numbers_of_entries_and_candidates_are_paired_in_line_order(self):
        twice = CALC.replace("LIMIT = 3", "LIMIT = 3\nLIMIT = 3")
        (self.root / F).write_text(twice)
        first, second = sorted((m for m in mg.generate(self.root, [F]) if m.operator == "int+1" and m.source_line == "LIMIT = 3"),
                               key=lambda m: m.line)
        self.write([{"id": first.id, "reason": "same"}, {"id": second.id, "reason": "same"}])
        gmc.rekey(self.root, [F], self.ledger)
        (self.root / F).write_text("# shifted\n" + twice)
        out = gmc.rekey(self.root, [F], self.ledger)
        self.assertIn("rekeyed 2", out)
        self.assertIn("2 by line order", out)
        moved = sorted((m for m in mg.generate(self.root, [F]) if m.operator == "int+1" and m.source_line == "LIMIT = 3"),
                       key=lambda m: m.line)
        self.assertEqual(sorted(self.entries()), sorted(m.id for m in moved))

    def test_a_new_id_equal_to_another_moving_entrys_old_id_loses_no_entry(self):
        # x = 1 and y = 1 both make `2`; shifting by one line gives x the id y had.
        (self.root / F).write_text("x = 1\ny = 1\n")
        ms = {m.source_line: m for m in mg.generate(self.root, [F]) if m.operator == "int+1"}
        self.write([{"id": ms["x = 1"].id, "reason": "about x"}, {"id": ms["y = 1"].id, "reason": "about y"}])
        gmc.rekey(self.root, [F], self.ledger)
        (self.root / F).write_text("# shifted\nx = 1\ny = 1\n")
        gmc.rekey(self.root, [F], self.ledger)
        now = {m.source_line: m for m in mg.generate(self.root, [F]) if m.operator == "int+1"}
        self.assertEqual(now["x = 1"].id, ms["y = 1"].id)  # the collision this test is about
        got = self.entries()
        self.assertEqual({got[now[k].id]["reason"] for k in now}, {"about x", "about y"})
        self.assertEqual(got[now["x = 1"].id]["reason"], "about x")

    def test_an_entry_whose_id_still_exists_but_whose_code_changed_is_reported_not_trusted(self):
        (self.root / F).write_text("a = 1\n")
        m = next(m for m in mg.generate(self.root, [F]) if m.operator == "int+1")
        self.write([{"id": m.id, "reason": "about a = 1"}])
        gmc.rekey(self.root, [F], self.ledger)
        # same file, line, operator, replacement and ordinal, so the same id, but other code
        (self.root / F).write_text("z = 1 + 0\n")
        same = [x for x in mg.generate(self.root, [F]) if x.id == m.id]
        self.assertEqual(len(same), 1)
        out = gmc.rekey(self.root, [F], self.ledger)
        self.assertIn("unmatched 1", out)  # kept as it is, but not counted as carried over
        self.assertEqual(list(self.entries()), [m.id])

    def test_an_entry_never_matches_a_mutant_that_already_has_an_entry(self):
        a, b = [self.mutant("int+1", "LIMIT = 3"), self.mutant("int-1", "LIMIT = 3")]
        self.write([{"id": a.id, "reason": "ra"}, {"id": b.id, "reason": "rb"}])
        gmc.rekey(self.root, [F], self.ledger)
        (self.root / F).write_text("# x\n" + CALC)
        gmc.rekey(self.root, [F], self.ledger)
        got = {e["operator"]: e["reason"] for e in self.entries().values()}
        self.assertEqual(got, {"int+1": "ra", "int-1": "rb"})

    def test_identical_mutations_at_different_columns_of_a_line_keep_their_own_reasons(self):
        (self.root / F).write_text("x = 1 + 1\n")
        first, second = sorted((m for m in mg.generate(self.root, [F]) if m.operator == "int+1"), key=lambda m: m.column)
        self.assertEqual((first.column, second.column), (4, 8))
        self.write([{"id": first.id, "reason": "first"}, {"id": second.id, "reason": "second"}])
        gmc.rekey(self.root, [F], self.ledger)
        (self.root / F).write_text("# shifted\nx = 1 + 1\n")
        out = gmc.rekey(self.root, [F], self.ledger)
        self.assertIn("rekeyed 2", out)
        moved = sorted((m for m in mg.generate(self.root, [F]) if m.operator == "int+1"), key=lambda m: m.column)
        got = self.entries()
        self.assertEqual((got[moved[0].id]["reason"], got[moved[1].id]["reason"]), ("first", "second"))

    def test_long_replacements_that_differ_only_after_80_characters_are_told_apart(self):
        src = 'import re\n_R = re.compile(rb"%s[0-9][a-z]")\n' % ("a" * 90)
        (self.root / F).write_text(src)
        want = [m for m in mg.generate(self.root, [F]) if m.operator == "re-class-probe"]
        a, b = (next(m for m in want if tail in m.replacement) for tail in ("[0-9.][a-z]", "[0-9][a-z.]"))
        self.assertEqual(a.replacement[:80], b.replacement[:80])
        self.write([{"id": a.id, "reason": "A"}, {"id": b.id, "reason": "B"}])
        gmc.rekey(self.root, [F], self.ledger)
        (self.root / F).write_text("# shifted\n" + src)
        gmc.rekey(self.root, [F], self.ledger)
        self.assertEqual(sorted(e["reason"] for e in self.entries().values()), ["A", "B"])
        moved = {m.replacement: m.id for m in mg.generate(self.root, [F])}
        self.assertEqual({e["reason"]: e["id"] for e in self.entries().values()},
                         {"A": moved[a.replacement], "B": moved[b.replacement]})

    TWINS = "def f(e):\n    return e > 0\n\n\ndef g(e):\n    return e > 0\n"

    def twin(self, scope):
        return next(m for m in mg.generate(self.root, [F]) if m.operator == "cmp-flip" and m.scope == scope and m.replacement == ">=")

    def test_identical_lines_in_different_functions_keep_their_own_reasons_when_functions_swap_places(self):
        (self.root / F).write_text(self.TWINS)
        self.write([{"id": self.twin("f").id, "reason": "about f"}, {"id": self.twin("g").id, "reason": "about g"}])
        gmc.rekey(self.root, [F], self.ledger)
        (self.root / F).write_text("def g(e):\n    return e > 0\n\n\ndef f(e):\n    return e > 0\n")
        gmc.rekey(self.root, [F], self.ledger)
        got = self.entries()
        self.assertEqual((got[self.twin("f").id]["reason"], got[self.twin("g").id]["reason"]), ("about f", "about g"))

    def test_an_edited_twin_does_not_take_the_reason_to_the_other_twin(self):
        (self.root / F).write_text(self.TWINS)
        self.write([{"id": self.twin("f").id, "reason": "about f"}])
        gmc.rekey(self.root, [F], self.ledger)
        (self.root / F).write_text(self.TWINS.replace("def f(e):\n    return e > 0", "def f(e):\n    return e > 5"))
        out = gmc.rekey(self.root, [F], self.ledger)
        self.assertIn("unmatched 1", out)
        self.assertEqual([e["reason"] for e in self.entries().values()], ["about f"])
        self.assertEqual(self.entries().popitem()[1]["scope"], "f")  # still pointing at f, not g

    def test_identical_lines_with_different_reasons_are_never_paired_by_order(self):
        src = "def f(e):\n    a = e > 0\n    a = e > 0\n"
        (self.root / F).write_text(src)
        two = sorted((m for m in mg.generate(self.root, [F]) if m.operator == "cmp-flip" and m.replacement == ">="),
                     key=lambda m: m.line)
        self.assertEqual(len(two), 2)
        self.write([{"id": two[0].id, "reason": "one"}, {"id": two[1].id, "reason": "two"}])
        gmc.rekey(self.root, [F], self.ledger)
        before = dict(self.entries())
        (self.root / F).write_text("# shifted\n" + src)
        out = gmc.rekey(self.root, [F], self.ledger)
        self.assertEqual(self.entries().keys(), before.keys())  # untouched
        self.assertIn("ambiguous 2", out)

    def test_a_move_onto_the_id_of_an_entry_that_is_not_moving_is_refused_not_overwritten(self):
        (self.root / F).write_text("a = 1\nb = 1\n")
        ms = {m.source_line: m for m in mg.generate(self.root, [F]) if m.operator == "int+1"}
        self.write([{"id": ms["a = 1"].id, "reason": "about a"}, {"id": ms["b = 1"].id, "reason": "about b"}])
        gmc.rekey(self.root, [F], self.ledger)
        (self.root / F).write_text("# c\na = 1\n")  # b is gone, a moves to the line b had
        out = gmc.rekey(self.root, [F], self.ledger)
        self.assertEqual(len(self.entries()), 2)
        self.assertEqual(sorted(e["reason"] for e in self.entries().values()), ["about a", "about b"])
        self.assertIn("refused 1", out)

    def test_ambiguous_counts_only_the_stale_entries_not_the_valid_ones_in_the_group(self):
        twice = CALC.replace("LIMIT = 3", "LIMIT = 3\nLIMIT = 3")
        (self.root / F).write_text(twice)
        ms = sorted((m for m in mg.generate(self.root, [F]) if m.operator == "int+1" and m.source_line == "LIMIT = 3"),
                    key=lambda m: m.line)
        self.write([{"id": ms[0].id, "reason": "same"}, {"id": ms[1].id, "reason": "same"}])
        gmc.rekey(self.root, [F], self.ledger)
        # one line up top and a third copy: the first entry's id is gone, the second still exists
        (self.root / F).write_text("# up\n" + CALC.replace("LIMIT = 3", "LIMIT = 3\nLIMIT = 3\nLIMIT = 3"))
        out = gmc.rekey(self.root, [F], self.ledger)
        self.assertIn("ambiguous 1,", out)

    def test_a_chain_of_moves_through_a_refused_move_loses_no_entry(self):
        (self.root / F).write_text("a = 1\nb = 1\nc = 1\n")
        ms = {m.source_line: m for m in mg.generate(self.root, [F]) if m.operator == "int+1"}
        self.write([{"id": ms["a = 1"].id, "reason": "about a"}, {"id": ms["b = 1"].id, "reason": "about b"},
                    {"id": ms["c = 1"].id, "reason": "about c"}])
        gmc.rekey(self.root, [F], self.ledger)
        (self.root / F).write_text("c = 1\na = 1\n")  # b is gone; a moves onto b's id (refused); c onto a's id
        out = gmc.rekey(self.root, [F], self.ledger)
        self.assertEqual(sorted(e["reason"] for e in self.entries().values()), ["about a", "about b", "about c"])
        self.assertIn("3 entries", out)
        self.assertIn("refused 2", out)   # a's move, then c's (a stays where it is)
        self.assertIn("unmatched 1", out)  # b, whose code is gone

    def test_an_entry_without_a_line_does_not_crash_rekey(self):
        m = self.mutant("int+1", "LIMIT = 3")
        self.write([{"id": m.id, "reason": "r"}])
        gmc.rekey(self.root, [F], self.ledger)
        data = json.loads(self.ledger.read_text())
        del data["equivalents"][0]["line"]
        self.ledger.write_text(json.dumps(data))
        (self.root / F).write_text("# shifted\n" + CALC)
        out = gmc.rekey(self.root, [F], self.ledger)
        self.assertIn("rekeyed 1", out)

    def test_a_partly_filled_entry_is_backfilled(self):
        m = self.mutant("int+1", "LIMIT = 3")
        # the old ledger format: id, reason, file, line, operator, replacement only
        self.write([{"id": m.id, "reason": "r", "file": F, "line": m.line, "operator": "int+1", "replacement": "4"}])
        gmc.rekey(self.root, [F], self.ledger)
        e = self.entries()[m.id]
        self.assertEqual((e["line_text"], e["column"], e["scope"]), ("LIMIT = 3", m.column, "<module>"))
        self.assertTrue(e["replacement_hash"])

    def test_entries_listed_out_of_line_order_are_still_paired_in_line_order(self):
        twice = CALC.replace("LIMIT = 3", "LIMIT = 3\nLIMIT = 3")
        (self.root / F).write_text(twice)
        first, second = sorted((m for m in mg.generate(self.root, [F]) if m.operator == "int+1" and m.source_line == "LIMIT = 3"),
                               key=lambda m: m.line)
        self.write([{"id": second.id, "reason": "same"}, {"id": first.id, "reason": "same"}])
        gmc.rekey(self.root, [F], self.ledger)
        data = json.loads(self.ledger.read_text())
        data["equivalents"].reverse()  # a hand edit or a merge left them out of order
        self.ledger.write_text(json.dumps(data))
        (self.root / F).write_text("# shifted\n" + twice)
        gmc.rekey(self.root, [F], self.ledger)
        now = sorted((m for m in mg.generate(self.root, [F]) if m.operator == "int+1" and m.source_line == "LIMIT = 3"),
                     key=lambda m: m.line)
        self.assertEqual(sorted(self.entries()), sorted(m.id for m in now))
        self.assertEqual(sorted((e["line"] for e in self.entries().values())), [m.line for m in now])

    def test_summary_counts_are_exact(self):
        # A and B move alone; the two F lines move together (same reason, paired by order);
        # C disappears (unmatched); the lone E entry now has three candidates (ambiguous).
        src = "A = 1\nB = 1\nC = 7\nD = 8\nF = 6\nF = 6\nE = 9\nE = 9\nE = 9\n"
        (self.root / F).write_text(src)
        ms = [m for m in mg.generate(self.root, [F]) if m.operator == "int+1"]

        def of(t):
            return sorted((m for m in ms if m.source_line == t), key=lambda m: m.line)
        self.write([{"id": of("A = 1")[0].id, "reason": "r"}, {"id": of("B = 1")[0].id, "reason": "r"},
                    {"id": of("C = 7")[0].id, "reason": "r"}, {"id": of("F = 6")[0].id, "reason": "r"},
                    {"id": of("F = 6")[1].id, "reason": "r"}, {"id": of("E = 9")[0].id, "reason": "r"}])
        gmc.rekey(self.root, [F], self.ledger)
        (self.root / F).write_text("# s\n# t\nA = 1\nB = 1\nD = 8\nF = 6\nF = 6\nE = 9\nE = 9\nE = 9\n")
        out = gmc.rekey(self.root, [F], self.ledger)
        self.assertIn("6 entries, rekeyed 4 (2 by line order), ambiguous 1, unmatched 1, refused 0", out)

    def test_main_rekey_prints_a_summary(self):
        out = io.StringIO()
        self.write([])
        with contextlib.redirect_stdout(out):
            code = gmc.main(["--rekey", "--ledger", str(self.ledger)], root=self.root, files=[F])
        self.assertEqual(code, 0)
        self.assertIn("rekey:", out.getvalue())

    def test_ratchet_message_for_a_missing_entry_points_to_rekey(self):
        problems = gmc.ratchet({"a"}, {}, {"gone": {"id": "gone", "reason": "r"}})
        self.assertIn("--rekey", problems[0])


@unittest.skipIf(os.environ.get(mc.IN_MUTATION_RUN), "inside a mutation run")
class Targets(unittest.TestCase):
    """What the check can be pointed at: the oracle, the scripts, the test tooling itself."""

    def test_names_and_what_each_one_mutates(self):
        self.assertEqual(sorted(gmc.TARGETS), ["bench", "oracle", "scripts", "tools"])
        self.assertEqual(gmc.TARGETS["oracle"].files, ("sawlog_ref/analyzer.py",))
        self.assertEqual(gmc.TARGETS["scripts"].files, ("scripts/check_rules.py",))
        # the tools run from a copy of the whole repo, like the scripts, because their tests look at it
        self.assertEqual(gmc.TARGETS["tools"].files, ("python/tests/mutation_check.py",))
        self.assertEqual(gmc.TARGETS["tools"].root, gmc.REPO_ROOT)

    def test_every_target_file_and_ledger_exists_and_the_ledger_loads(self):
        for name, t in gmc.TARGETS.items():
            with self.subTest(target=name):
                for f in t.files:
                    self.assertTrue((t.root / f).is_file(), f)
                gmc.load_ledger(t.ledger)  # a missing file is an empty ledger; a bad one raises
                self.assertTrue(t.ledger.parent.is_dir())

    def test_the_bench_target_covers_every_module_of_the_package_and_runs_every_bench_test(self):
        pkg = sorted(p.name for p in (gmc.DEFAULT_ROOT / "sawlog_bench").glob("*.py") if p.name != "__init__.py")
        self.assertEqual(sorted(Path(f).name for f in gmc.TARGETS["bench"].files), pkg)
        for f in gmc.TARGETS["bench"].files:
            self.assertTrue((gmc.REPO_ROOT / f).is_file(), f)
        self.assertEqual(gmc.TARGETS["bench"].root, gmc.REPO_ROOT)  # the tests read the design doc
        on_disk = sorted("tests." + p.stem for p in (gmc.DEFAULT_ROOT / "tests").glob("test_bench_*.py"))
        self.assertEqual(sorted(gmc.BENCH_TEST_ORDER), on_disk)
        # the self-skip of the tooling tests is switched off, or the bench tests would all skip and nothing would be killed
        self.assertIn("os.environ.pop", gmc.TARGETS["bench"].cmd()[2])
        self.assertIn("os.chdir('python')", gmc.TARGETS["bench"].cmd()[2])
        self.assertEqual(gmc.TARGETS["bench"].cmd()[3:], tuple(gmc.BENCH_TEST_ORDER))

    def test_the_tools_target_gets_more_time_than_the_oracle(self):
        # a timeout counts as "killed", so a slow survivor must not be cut off
        self.assertGreater(gmc.TARGETS["tools"].timeout, gmc.TARGETS["oracle"].timeout)
        self.assertGreaterEqual(gmc.TARGETS["tools"].timeout, 300)

    def test_a_target_that_runs_git_gets_more_memory_than_the_default(self):
        # git commit fails under the 1 GiB address-space limit (found by the first scripts run)
        self.assertGreaterEqual(gmc.TARGETS["scripts"].memory_limit, 2 * 1024 ** 3)
        self.assertEqual(gmc.TARGETS["oracle"].memory_limit, mc.MEMORY_LIMIT_BYTES)
        # the tools' own tests start nested runs with 3 GiB, and a child cannot raise its limit above its parent's
        self.assertGreaterEqual(gmc.TARGETS["tools"].memory_limit, 4 * 1024 ** 3)

    def test_ledgers_are_separate_per_target(self):
        ledgers = [t.ledger for t in gmc.TARGETS.values()]
        self.assertEqual(len(set(ledgers)), 4)

    def test_check_passes_the_memory_limit_to_the_runner(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = make_project(tmp)
            (root / "tests" / "test_big.py").write_text(
                "import unittest\n\n\nclass T(unittest.TestCase):\n    def test_big(self):\n"
                "        self.assertEqual(len(bytearray(1200 * 1024 * 1024)), 1200 * 1024 * 1024)\n")
            ledger = Path(tmp) / "l.json"
            cmd = (sys.executable, "-m", "unittest", "tests.test_big")
            low = gmc.check(root, [F], ledger, 3, 0, jobs=1, timeout=60, cmd=cmd)
            high = gmc.check(root, [F], ledger, 3, 0, jobs=1, timeout=60, cmd=cmd, memory_limit=3 * 1024 ** 3)
        self.assertFalse(low.baseline_ok)
        self.assertTrue(high.baseline_ok)

    def test_the_tools_suite_runs_with_the_self_skip_switched_off(self):
        with tempfile.TemporaryDirectory() as tmp:
            (Path(tmp) / "tests").mkdir()
            (Path(tmp) / "tests" / "__init__.py").write_text("")
            (Path(tmp) / "tests" / "test_env.py").write_text(
                "import os, unittest\n\n\nclass T(unittest.TestCase):\n"
                "    def test_switch_is_off(self):\n        self.assertNotIn('SAWLOG_IN_MUTATION_RUN', os.environ)\n")
            cmd = gmc.module_command(["tests.test_env"])
            env = dict(os.environ, SAWLOG_IN_MUTATION_RUN="1")
            r = subprocess.run(cmd, cwd=tmp, env=env, capture_output=True)
            self.assertEqual(r.returncode, 0, r.stderr.decode())
            # and a failing module still fails (failfast, exit code 1)
            (Path(tmp) / "tests" / "test_env.py").write_text(
                "import unittest\n\n\nclass T(unittest.TestCase):\n    def test_x(self):\n        self.fail('no')\n")
            self.assertNotEqual(subprocess.run(cmd, cwd=tmp, env=env, capture_output=True).returncode, 0)

    def test_the_tools_suite_names_every_test_class_of_the_generator_tests_and_ends_with_the_slow_ones(self):
        import inspect
        mine = {n for n, c in inspect.getmembers(sys.modules[__name__], inspect.isclass)
                if issubclass(c, unittest.TestCase) and c.__module__ == __name__ and n != "T"}
        named = [m.rsplit(".", 1)[1] for m in gmc.TOOLS_TEST_ORDER if m.startswith("tests.test_generated_mutation.")]
        self.assertEqual(sorted(named), sorted(mine))  # a new test class must be added to the list
        self.assertEqual(len(named), len(set(named)))
        self.assertEqual(named[-1], "EndToEnd")  # nested runs take seconds each: last
        self.assertEqual(gmc.TOOLS_TEST_ORDER[0], "tests.test_mutation_check")

    def test_the_scripts_suite_command_passes_on_the_real_scripts(self):
        t = gmc.TARGETS["scripts"]
        r = subprocess.run(t.cmd(), cwd=t.root, capture_output=True, env={**os.environ, mc.IN_MUTATION_RUN: "1"})
        self.assertEqual(r.returncode, 0, r.stderr.decode()[-300:])

    def test_the_suite_command_can_start_in_a_subdirectory(self):
        with tempfile.TemporaryDirectory() as tmp:
            (Path(tmp) / "sub" / "tests").mkdir(parents=True)
            (Path(tmp) / "sub" / "tests" / "__init__.py").write_text("")
            (Path(tmp) / "sub" / "tests" / "test_where.py").write_text(
                "import os, unittest\n\n\nclass T(unittest.TestCase):\n    def test_cwd(self):\n"
                "        self.assertEqual(os.path.basename(os.getcwd()), 'sub')\n")
            ok = subprocess.run(gmc.module_command(["tests.test_where"], chdir="sub"), cwd=tmp, capture_output=True)
            self.assertEqual(ok.returncode, 0, ok.stderr.decode())
            bad = subprocess.run(gmc.module_command(["tests.test_where"]), cwd=tmp, capture_output=True)
            self.assertNotEqual(bad.returncode, 0)  # without chdir the module is not found

    def test_main_passes_the_targets_own_settings_to_check(self):
        from unittest import mock
        for name in ("oracle", "scripts", "tools"):
            t = gmc.TARGETS[name]
            with self.subTest(target=name), mock.patch.object(gmc, "check") as fake:
                fake.return_value = gmc.Outcome({}, [], "report")
                with contextlib.redirect_stdout(io.StringIO()):
                    gmc.main(["--target", name, "--sample", "5"])
            args, kw = fake.call_args
            self.assertEqual((args[0], args[1], args[2]), (t.root, t.files, str(t.ledger)))
            self.assertEqual(args[6], t.timeout)  # positional: root, files, ledger, sample, seed, jobs, timeout
            self.assertEqual(kw["cmd"], t.cmd())
            self.assertEqual(kw["memory_limit"], t.memory_limit)

    def test_main_options_override_the_targets_defaults(self):
        from unittest import mock
        with mock.patch.object(gmc, "check") as fake:
            fake.return_value = gmc.Outcome({}, [], "report")
            with contextlib.redirect_stdout(io.StringIO()):
                gmc.main(["--target", "scripts", "--ledger", "L.json", "--timeout", "7", "--sample", "5"])
        args, _ = fake.call_args
        self.assertEqual((args[2], args[6]), ("L.json", 7))

    def test_rekey_uses_the_selected_targets_ledger(self):
        from unittest import mock
        with mock.patch.object(gmc, "rekey", return_value="done") as fake, contextlib.redirect_stdout(io.StringIO()):
            gmc.main(["--target", "scripts", "--rekey"])
        self.assertEqual(fake.call_args[0][2], str(gmc.TARGETS["scripts"].ledger))
        self.assertEqual(fake.call_args[0][1], gmc.TARGETS["scripts"].files)

    def test_main_target_option(self):
        out = io.StringIO()
        with contextlib.redirect_stdout(out):
            code = gmc.main(["--target", "scripts", "--list"])
        self.assertEqual(code, 0)
        self.assertIn("total", out.getvalue())
        with self.assertRaises(SystemExit) as cm, contextlib.redirect_stderr(io.StringIO()):
            gmc.main(["--target", "nope", "--list"])
        self.assertEqual(cm.exception.code, 2)

    # The tools' own ledger lists mutants of the very files these tests run against.  Inside a mutant
    # copy (which has no .git) a mutant of one of its lines changes the ids this test looks for, so the
    # test would kill every one of those entries itself and none could ever survive.  In a real checkout
    # (and in CI) the test runs, so a stale tools ledger is caught on a pull request.
    SELF_HOSTED = ("tools",)

    @staticmethod
    def inside_a_mutant_copy(repo_root):
        return not (Path(repo_root) / ".git").exists()

    def test_the_exemption_applies_only_inside_a_mutant_copy(self):
        with tempfile.TemporaryDirectory() as tmp:
            self.assertTrue(self.inside_a_mutant_copy(tmp))
            (Path(tmp) / ".git").mkdir()
            self.assertFalse(self.inside_a_mutant_copy(tmp))

    def test_only_the_target_whose_files_are_the_tests_own_tooling_is_self_hosted(self):
        for name, t in gmc.TARGETS.items():
            self.assertEqual(any(f.startswith("python/tests/") for f in t.files), name in self.SELF_HOSTED, name)

    def test_the_real_ledgers_have_no_stale_entries_against_the_current_code(self):
        for name, t in gmc.TARGETS.items():
            if name in self.SELF_HOSTED and self.inside_a_mutant_copy(gmc.REPO_ROOT):
                continue
            ids = {m.id for m in mg.generate(t.root, t.files)}
            for mid in gmc.load_ledger(t.ledger):
                with self.subTest(target=name, entry=mid):
                    self.assertIn(mid, ids)


@unittest.skipIf(os.environ.get(mc.IN_MUTATION_RUN), "inside a mutation run")
class SuiteCommand(unittest.TestCase):
    def test_fast_modules_first_fuzz_last_and_no_module_dropped(self):
        with tempfile.TemporaryDirectory() as tmp:
            (Path(tmp) / "tests").mkdir()
            for n in ("test_fuzz", "test_zeta", "test_cli", "test_alpha", "test_normalize", "test_lines", "test_report"):
                (Path(tmp) / "tests" / (n + ".py")).write_text("")
            (Path(tmp) / "tests" / "helper.py").write_text("")
            cmd = gmc.suite_command(Path(tmp))
        self.assertEqual(cmd[1:4], ("-m", "unittest", "-f"))
        self.assertEqual([c[len("tests."):] for c in cmd[4:]],
                         ["test_lines", "test_report", "test_normalize", "test_cli", "test_alpha", "test_zeta", "test_fuzz"])


@unittest.skipIf(os.environ.get(mc.IN_MUTATION_RUN), "inside a mutation run")
class EndToEnd(unittest.TestCase):
    """Run the whole check on the tiny project with its own tiny suite."""

    @classmethod
    def setUpClass(cls):
        cls.tmp = tempfile.TemporaryDirectory()
        cls.root = make_project(cls.tmp.name)
        cls.empty = Path(cls.tmp.name) / "empty.json"
        cls.empty.write_text(json.dumps({"version": 1, "equivalents": []}))
        cls.first = gmc.check(cls.root, [F], cls.empty, None, 0, jobs=4, timeout=60)

    @classmethod
    def tearDownClass(cls):
        cls.tmp.cleanup()

    def survivors(self):
        return sorted(i for i, r in self.first.results.items() if r.status == "survived")

    def test_a_known_mutant_is_killed_and_a_known_one_survives(self):
        by = {m.id: m for m in mg.generate(self.root, [F])}
        killed = [i for i, r in self.first.results.items() if r.status == "killed"]
        self.assertTrue(killed)
        # LIMIT 3 -> 4 makes small(3) true: the suite asserts it is false
        limit = next(m for m in by.values() if m.operator == "int+1" and m.line == line_of("LIMIT = 3"))
        self.assertEqual(self.first.results[limit.id].status, "killed")
        # removing the member 2 from _DIGITS changes nothing the tiny suite looks at
        rm2 = next(m for m in by.values() if m.operator == "bytes-remove"
                   and m.line == line_of('_DIGITS = b"012"') and "b'01'" in m.new)
        self.assertEqual(self.first.results[rm2.id].status, "survived")

    def test_unknown_survivors_fail_the_ratchet(self):
        self.assertTrue(self.survivors())
        self.assertNotEqual(self.first.exit_code(), 0)
        self.assertIn("not in the ledger", self.first.text)

    def test_a_full_ledger_passes_and_a_stale_entry_then_fails(self):
        ledger = Path(self.tmp.name) / "full.json"
        entries = [{"id": i, "reason": "triaged in test"} for i in self.survivors()]
        ledger.write_text(json.dumps({"version": 1, "equivalents": entries}))
        ok = gmc.check(self.root, [F], ledger, None, 0, jobs=4, timeout=60)
        self.assertEqual(ok.problems, [])
        self.assertEqual(ok.exit_code(), 0)
        # a sample with the full ledger: entries outside the sample still exist and are not judged
        part = gmc.check(self.root, [F], ledger, 12, 5, jobs=4, timeout=60)
        self.assertEqual(part.problems, [])
        self.assertEqual(len(part.results), 12)
        killed = next(i for i, r in self.first.results.items() if r.status == "killed")
        stale = Path(self.tmp.name) / "stale.json"
        stale.write_text(json.dumps({"version": 1, "equivalents": entries + [{"id": killed, "reason": "wrong"}]}))
        bad = gmc.check(self.root, [F], stale, None, 0, jobs=4, timeout=60)
        self.assertEqual(bad.exit_code(), 1)
        self.assertIn("no longer survives", bad.text)
        gone = Path(self.tmp.name) / "gone.json"
        gone.write_text(json.dumps({"version": 1, "equivalents": entries + [{"id": "gen/none", "reason": "x"}]}))
        bad = gmc.check(self.root, [F], gone, None, 0, jobs=4, timeout=60)
        self.assertEqual(bad.exit_code(), 1)
        self.assertIn("no longer exists", bad.text)

    def test_sample_runs_only_n_mutants(self):
        part = gmc.check(self.root, [F], self.empty, 12, 5, jobs=4, timeout=60)
        self.assertEqual(len(part.results), 12)

    def test_unknown_survivors_are_listed_with_their_ids(self):
        self.assertIn("Survivors not in the ledger:", self.first.text)
        for i in self.survivors()[:3]:
            self.assertIn("  " + i + "\n", self.first.text)

    def test_a_failing_baseline_aborts_with_exit_1_and_says_so(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = make_project(tmp, CALC.replace("return n < LIMIT and n >= 0", "return False"))
            out = gmc.check(root, [F], self.empty, 5, 1, jobs=2, timeout=60)
        self.assertEqual(out.exit_code(), 1)
        self.assertFalse(out.baseline_ok)
        self.assertIn("BASELINE FAILED", out.text)
        self.assertEqual(out.results, {})

    def test_list_prints_counts_per_operator_and_runs_nothing(self):
        out = io.StringIO()
        with contextlib.redirect_stdout(out):
            code = gmc.main(["--list"], root=self.root, files=[F])
        self.assertEqual(code, 0)
        lines = out.getvalue().splitlines()
        counts = {}
        for m in mg.generate(self.root, [F]):
            counts[m.operator] = counts.get(m.operator, 0) + 1
        for op, n in counts.items():
            self.assertIn("%-20s %d" % (op, n), lines)
        self.assertEqual(lines[-1], "%-20s %d" % ("total", sum(counts.values())))

    def test_an_entry_whose_recorded_code_is_no_longer_under_its_id_fails_the_check(self):
        ids = self.survivors()
        by = {m.id: m for m in mg.generate(self.root, [F])}
        entries = [{"id": i, "reason": "r", "line_text": by[i].source_line, "column": by[i].column} for i in ids]
        entries[0]["line_text"] = "something else"
        ledger = Path(self.tmp.name) / "changed.json"
        ledger.write_text(json.dumps({"version": 1, "equivalents": entries}))
        out = gmc.check(self.root, [F], ledger, None, 0, jobs=4, timeout=60)
        self.assertEqual(out.exit_code(), 1)
        self.assertIn("code under this id changed", out.text)
        # the same text under the same id but in another function is also caught
        entries[0]["line_text"] = by[ids[0]].source_line
        for e in entries:
            e["scope"] = by[e["id"]].scope
        ledger.write_text(json.dumps({"version": 1, "equivalents": entries}))
        self.assertEqual(gmc.check(self.root, [F], ledger, None, 0, jobs=4, timeout=60).problems, [])
        entries[0]["scope"] = "somewhere_else"
        ledger.write_text(json.dumps({"version": 1, "equivalents": entries}))
        self.assertEqual(gmc.check(self.root, [F], ledger, None, 0, jobs=4, timeout=60).exit_code(), 1)

    def test_shards_together_run_everything_and_say_which_shard_ran(self):
        total = len(mg.generate(self.root, [F]))
        ran = 0
        for i in (1, 2):
            out = gmc.check(self.root, [F], self.empty, None, 0, jobs=4, timeout=60, shard=(i, 2))
            ran += len(out.results)
            self.assertIn("shard %d/2" % i, out.text)
        self.assertEqual(ran, total)

    def test_main_accepts_shard_and_rejects_a_bad_one(self):
        out = io.StringIO()
        with contextlib.redirect_stdout(out):
            code = gmc.main(["--shard", "1/40", "-j", "4", "--ledger", str(self.empty)], root=self.root, files=[F])
        self.assertIn("shard 1/40", out.getvalue())
        self.assertIn(code, (0, 1))
        with self.assertRaises(SystemExit) as cm, contextlib.redirect_stderr(io.StringIO()):
            gmc.main(["--shard", "9/2"], root=self.root, files=[F])
        self.assertEqual(cm.exception.code, 2)
        with self.assertRaises(SystemExit) as cm, contextlib.redirect_stderr(io.StringIO()):
            gmc.main(["--shard", "1/2", "--sample", "5"], root=self.root, files=[F])
        self.assertEqual(cm.exception.code, 2)  # a usage error, not a traceback

    def test_an_empty_shard_is_a_usage_error_not_no_shard(self):
        for argv in (["--shard", ""], ["--shard", "", "--sample", "5"]):
            with self.subTest(argv=argv):
                with self.assertRaises(SystemExit) as cm, contextlib.redirect_stderr(io.StringIO()):
                    gmc.main(argv, root=self.root, files=[F])
                self.assertEqual(cm.exception.code, 2)

    def test_shard_with_list_or_rekey_is_a_usage_error(self):
        for extra in ("--list", "--rekey"):
            with self.subTest(extra=extra):
                with self.assertRaises(SystemExit) as cm, contextlib.redirect_stderr(io.StringIO()):
                    gmc.main(["--shard", "1/2", extra, "--ledger", str(self.empty)], root=self.root, files=[F])
                self.assertEqual(cm.exception.code, 2)

    def test_an_empty_filter_is_not_the_same_as_no_filter(self):
        out = gmc.check(self.root, [F], self.empty, None, 0, jobs=2, timeout=60, only="")
        self.assertIn("filtered by -k ", out.text)
        self.assertEqual(len(out.results), len(mg.generate(self.root, [F])))  # "" is in every id

    def test_filter_runs_only_matching_mutants_and_says_so(self):
        part = gmc.check(self.root, [F], self.empty, None, 0, jobs=4, timeout=60, only="/int+1/")
        self.assertTrue(part.results)
        self.assertTrue(all("/int+1/" in i for i in part.results))
        self.assertIn("filtered", part.text)

    def test_real_tree_is_untouched(self):
        self.assertEqual((self.root / F).read_text(), CALC)

    def test_main_prints_the_report_and_returns_the_exit_code(self):
        out = io.StringIO()
        with contextlib.redirect_stdout(out):
            code = gmc.main(["--sample", "6", "--seed", "3", "-j", "4", "--ledger", str(self.empty)],
                            root=self.root, files=[F])
        self.assertIn(code, (0, 1))
        self.assertIn("generated mutants", out.getvalue())
        self.assertEqual(code, 1 if "FAIL" in out.getvalue() else 0)


if __name__ == "__main__":
    unittest.main()
