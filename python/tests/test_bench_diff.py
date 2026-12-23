"""The structural diff and its explanation (design doc step 2, section 3.3).

Reports are built here with json.dumps and every expected finding is written by hand; one test starts
from a real report of the analyzer.
"""
import copy
import json
import os
import unittest
from pathlib import Path

from sawlog_bench import diff

from tests import mutation_check as mc

SKIP = unittest.skipIf(os.environ.get(mc.IN_MUTATION_RUN), "inside a mutation run")


def tpl(text, count, first, last, levels, fts="2026-01-01T00:00:00.000Z", lts="2026-01-01T00:00:01.000Z"):
    return {"count": count, "first_line": first, "first_ts": fts, "last_line": last, "last_ts": lts,
            "levels": levels, "template": text}


BASE = {
    "format_version": 1,
    "levels": {"DEBUG": 0, "ERROR": 1, "FATAL": 0, "INFO": 3, "TRACE": 0, "WARN": 0},
    "new": [4],
    "rare": [1, 4],
    "templates": [
        tpl("a <NUM>", 2, 2, 3, {"INFO": 2}),
        tpl("b", 1, 1, 1, {"INFO": 1}),
        tpl("c", 1, 4, 4, {"ERROR": 1}),
    ],
    "templates_total": 3,
    "time": {"first": "2026-01-01T00:00:00.000Z", "last": "2026-01-01T00:00:01.000Z"},
    "totals": {"blank": 0, "bytes": 100, "lines": 5, "parsed": 4, "unparsed": 1},
    "unparsed_samples": [{"line": 5, "text": "junk"}],
}


def enc(obj):
    return json.dumps(obj, sort_keys=True, separators=(",", ":")).encode("ascii") + b"\n"


def edited(fn):
    r = copy.deepcopy(BASE)
    fn(r)
    return r


@SKIP
class DiffTests(unittest.TestCase):
    def test_key_order_inside_a_list_is_not_a_content_difference(self):
        # json.dumps without sort_keys, so the two sides really differ in bytes
        ref, got = b'{"x":[{"a":1,"b":2}]}\n', b'{"x":[{"b":2,"a":1}]}\n'
        self.assertEqual(diff.compare(ref, got).kind, "bytes")

    def check(self, got_obj, want_findings, kind="structure"):
        out = diff.compare(enc(BASE), enc(got_obj))
        self.assertEqual(out.kind, kind)
        self.assertEqual(out.findings, want_findings)
        self.assertEqual(out.total, len(want_findings))

    def test_equal(self):
        out = diff.compare(enc(BASE), enc(BASE))
        self.assertEqual((out.kind, out.findings, out.total), ("equal", [], 0))

    def test_top_level_scalar_and_nested_scalars(self):
        self.check(edited(lambda r: r.update(format_version=2)), ["format_version: ref 1 got 2"])
        self.check(edited(lambda r: r["totals"].update(lines=6)), ["totals.lines: ref 5 got 6"])
        self.check(edited(lambda r: r["levels"].update(ERROR=2)), ["levels.ERROR: ref 1 got 2"])
        self.check(edited(lambda r: r["time"].update(last=None)), ["time.last: ref '2026-01-01T00:00:01.000Z' got None"])

    def test_a_type_change_is_a_difference(self):
        self.check(edited(lambda r: r["totals"].update(lines=5.0)), ["totals.lines: ref 5 got 5.0"])
        self.check(edited(lambda r: r["totals"].update(blank=False)), ["totals.blank: ref 0 got False"])

    def test_keys_on_one_side_only(self):
        self.check(edited(lambda r: r["totals"].pop("blank")), ["totals.blank only in ref"])
        self.check(edited(lambda r: r["totals"].update(extra=1)), ["totals.extra only in got"])
        self.check(edited(lambda r: r.pop("rare")), ["rare only in ref"])

    def test_extra_and_missing_templates(self):
        extra = tpl("d", 1, 5, 5, {"INFO": 1})
        self.check(edited(lambda r: (r["templates"].append(extra), r.update(templates_total=4))),
                   ["templates_total: ref 3 got 4", 'templates: only in got: "d" (first_line 5)'])
        self.check(edited(lambda r: (r["templates"].pop(1), r.update(templates_total=2))),
                   ["templates_total: ref 3 got 2", 'templates: only in ref: "b" (first_line 1)'])

    def test_a_missing_template_does_not_shift_the_others(self):
        # match by template text: removing the first row must not report fields of the rest
        self.check(edited(lambda r: (r["templates"].pop(0), r.update(templates_total=2))),
                   ["templates_total: ref 3 got 2", 'templates: only in ref: "a <NUM>" (first_line 2)'])

    def test_a_template_listed_twice_is_named(self):
        dup = copy.deepcopy(BASE["templates"][1])
        self.check(edited(lambda r: (r["templates"].append(dup), r.update(templates_total=4))),
                   ["templates_total: ref 3 got 4", 'got: duplicate template "b"'])

    def test_each_template_field(self):
        for field, new, want in [
            ("count", 3, 'templates["a <NUM>"].count: ref 2 got 3'),
            ("first_line", 9, 'templates["a <NUM>"].first_line: ref 2 got 9'),
            ("last_line", 9, 'templates["a <NUM>"].last_line: ref 3 got 9'),
            ("first_ts", "x", 'templates["a <NUM>"].first_ts: ref \'2026-01-01T00:00:00.000Z\' got \'x\''),
            ("last_ts", "x", 'templates["a <NUM>"].last_ts: ref \'2026-01-01T00:00:01.000Z\' got \'x\''),
        ]:
            with self.subTest(field=field):
                self.check(edited(lambda r, f=field, n=new: r["templates"][0].update({f: n})), [want])

    def test_template_levels(self):
        self.check(edited(lambda r: r["templates"][0]["levels"].update(INFO=1)),
                   ['templates["a <NUM>"].levels.INFO: ref 2 got 1'])
        self.check(edited(lambda r: r["templates"][0]["levels"].update(WARN=1)),
                   ['templates["a <NUM>"].levels.WARN only in got'])

    def test_templates_that_are_not_lists_are_compared_as_values(self):
        self.check(edited(lambda r: r.update(templates=None)), ["templates: ref %r got None" % BASE["templates"]])

    def test_template_order(self):
        # same rows, rows b and c swapped
        def swap(r):
            r["templates"][1], r["templates"][2] = r["templates"][2], r["templates"][1]
        self.check(edited(swap), ['templates order: ref has "b" at index 1, got index 2'])

    def test_templates_total_against_the_list_length(self):
        self.check(edited(lambda r: r.update(templates_total=4)),
                   ["templates_total: ref 3 got 4", "got: templates_total 4 but 3 templates"])

    def test_rare_and_new(self):
        self.check(edited(lambda r: r.update(rare=[1])),
                   ["rare: only in ref: [4]", "rare: first difference at index 1: ref 4 got <end>"])
        self.check(edited(lambda r: r.update(new=[4, 5])),
                   ["new: only in got: [5]", "new: first difference at index 1: ref <end> got 5"])
        self.check(edited(lambda r: r.update(rare=[4, 1])),
                   ["rare: same elements in a different order, first difference at index 0: ref 1 got 4"])
        self.check(edited(lambda r: r.update(rare=[1, 5])),
                   ["rare: only in ref: [4]", "rare: only in got: [5]", "rare: first difference at index 1: ref 4 got 5"])

    def test_unparsed_samples(self):
        self.check(edited(lambda r: r["unparsed_samples"][0].update(text="junk2")),
                   ["unparsed_samples: only in ref: [{'line': 5, 'text': 'junk'}]",
                    "unparsed_samples: only in got: [{'line': 5, 'text': 'junk2'}]",
                    "unparsed_samples: first difference at index 0: ref {'line': 5, 'text': 'junk'} got {'line': 5, 'text': 'junk2'}"])

    def test_findings_are_capped_but_counted(self):
        def many(r):
            r["totals"].update(blank=1, bytes=1, lines=1, parsed=1, unparsed=2)
        out = diff.compare(enc(BASE), enc(edited(many)), max_diffs=2)
        self.assertEqual(len(out.findings), 2)
        self.assertEqual(out.total, 5)

    def test_same_structure_different_bytes(self):
        text = enc(BASE)
        spaced = text.replace(b'"format_version":1', b'"format_version": 1')
        out = diff.compare(text, spaced)
        self.assertEqual(out.kind, "bytes")
        self.assertEqual(out.findings[0].split(":")[0], "same content, different bytes")
        self.assertIn("offset %d" % (text.index(b":1,") + 1), out.findings[0])
        # key order
        reordered = json.dumps(dict(reversed(list(BASE.items()))), separators=(",", ":")).encode() + b"\n"
        self.assertEqual(diff.compare(text, reordered).kind, "bytes")
        # raw non-ASCII versus an escape: not even the same text, but the same JSON value
        a = b'{"t":"\\u00e9"}\n'
        b = '{"t":"\u00e9"}\n'.encode("utf-8")
        self.assertEqual(diff.compare(a, b).kind, "bytes")
        # CRLF as the line end
        self.assertEqual(diff.compare(text, text[:-1] + b"\r\n").kind, "bytes")

    def test_the_context_is_forty_bytes_on_each_side_of_the_first_difference(self):
        ref = b'{"a":"' + b"x" * 100 + b'","b":"' + b"y" * 100 + b'"}\n'
        got = ref.replace(b'","b"', b'", "b"')  # one space after the comma: same JSON value, different bytes
        n = ref.index(b",") + 1                    # the first byte that differs, counted by hand
        out = diff.compare(ref, got)
        self.assertEqual(out.kind, "bytes")
        self.assertEqual(out.findings[0], "same content, different bytes: first difference at offset %d: ref %s got %s" % (
            n, ascii(ref[n - 40:n + 40]), ascii(got[n - 40:n + 40])))
        self.assertEqual(ref[n - 40:n], b"x" * 38 + b'",')   # 40 before, and the next 40 start at the `"` of "b"
        self.assertEqual(ref[n:n + 40], b'"b":"' + b"y" * 35)

    def test_missing_trailing_newline_is_named(self):
        out = diff.compare(enc(BASE), enc(BASE)[:-1])
        self.assertEqual(out.kind, "bytes")
        self.assertIn("got does not end with a newline", out.findings)

    def test_first_byte_offset_is_a_hand_count(self):
        out = diff.compare(b'{"a":1}\n', b'{"a":2}\n')
        self.assertEqual(out.kind, "structure")
        out = diff.compare(b'{"a":1}\n', b'{"a": 1}\n')
        self.assertEqual(out.kind, "bytes")
        self.assertIn("offset 5", out.findings[0])  # '{"a":' is 5 bytes
        # one side is a prefix of the other
        out = diff.compare(b'{"a":1}\n', b'{"a":1}\n\n')
        self.assertIn("offset 8", out.findings[0])

    def test_invalid_input(self):
        for got, want in [(b"", "got is empty"), (b"not json\n", "got is not valid JSON"),
                          (b"\xff\xfe\n", "got is not valid JSON"), (b"[1]\n", "got is not a JSON object")]:
            with self.subTest(got=got):
                out = diff.compare(enc(BASE), got)
                self.assertEqual(out.kind, "invalid")
                self.assertTrue(out.findings[0].startswith(want), out.findings)
        out = diff.compare(b"", enc(BASE))
        self.assertEqual((out.kind, out.findings[0]), ("invalid", "ref is empty"))

    def test_every_single_field_edit_of_a_real_report_is_found_with_its_path(self):
        """A real report (the analyzer on a corpus file), every leaf edited in turn: each edit must be reported
        by name, and the unedited report must give no finding.  The edits are made here with json, not by the diff."""
        from sawlog_ref import analyzer
        data = Path(__file__).resolve().parent.joinpath("corpus", "table.log").read_bytes()
        real = analyzer.report_bytes(data)
        base = json.loads(real)
        self.assertEqual(diff.compare(real, real).kind, "equal")
        self.assertEqual(diff.compare(real, json.dumps(base, sort_keys=True, separators=(",", ":")).encode() + b"\n").kind, "equal")

        def leaves(obj, path=()):
            if isinstance(obj, dict):
                for k, v in obj.items():
                    yield from leaves(v, path + (k,))
            elif isinstance(obj, list):
                for i, v in enumerate(obj):
                    yield from leaves(v, path + (i,))
            else:
                yield path
        n = 0
        for path in leaves(base):
            r = copy.deepcopy(base)
            node = r
            for p in path[:-1]:
                node = node[p]
            old = node[path[-1]]
            node[path[-1]] = "EDIT" if not isinstance(old, int) or isinstance(old, bool) else old + 7
            named = [p for p in path if isinstance(p, str)]
            # the name that must appear: the last string in the path (a field, or the list for a list element)
            want = named[-1]
            with self.subTest(path=path):
                out = diff.compare(real, enc(r), max_diffs=10_000)
                self.assertIn(out.kind, ("structure", "invalid"))
                self.assertTrue(any(want in f for f in out.findings), (want, out.findings[:3]))
                n += 1
        self.assertGreater(n, 100)  # the walk really covered a large report
