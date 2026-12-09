"""Report schema, canonical JSON and text encoding (section 5), with
hand-written whole-file fixtures.  Expected values are typed by hand; the
json module appears only as a cross-check of the escape table."""
import json
import random
import unittest

from sawlog_ref import analyzer


def enc(raw):
    """Encoded JSON string literal for raw bytes, as ASCII bytes."""
    return analyzer.encode_text(raw).encode("ascii")


class EscapeTable(unittest.TestCase):
    CASES = [
        (b"", b'""'),
        (b"abc", b'"abc"'),
        (b'"', rb'"\""'),
        (b"\\", rb'"\\"'),
        (b"\x08", rb'"\b"'),
        (b"\x0c", rb'"\f"'),
        (b"\x0a", rb'"\n"'),
        (b"\x0d", rb'"\r"'),
        (b"\x09", rb'"\t"'),
        (b"\x00", rb'"\u0000"'),
        (b"\x01", rb'"\u0001"'),
        (b"\x0b", rb'"\u000b"'),            # lower-case hex
        (b"\x1b", rb'"\u001b"'),            # ESC
        (b"\x1f", rb'"\u001f"'),
        (b" ", b'" "'),
        (b"/", b'"/"'),                      # slash is not escaped
        (b"~", b'"~"'),
        (b"\x7f", rb'"\u007f"'),            # DEL
        (b"\xc2\x80", rb'"\u0080"'),
        ("é".encode(), rb'"\u00e9"'),
        ("\u2028".encode(), rb'"\u2028"'),
        (b"\xef\xbf\xbf", rb'"\uffff"'),
        ("\U0001F600".encode(), rb'"\ud83d\ude00"'),     # surrogate pair
        ("\U00010000".encode(), rb'"\ud800\udc00"'),
        ("\U0010FFFF".encode(), rb'"\udbff\udfff"'),
        (b"\x80", rb'"\udc80"'),            # invalid byte
        (b"\xff", rb'"\udcff"'),
        (b"\xc3", rb'"\udcc3"'),
        (b"\xc3(", rb'"\udcc3("'),
        (b"\\udc80", rb'"\\udc80"'),        # literal text stays distinct from the byte
        (b"\xc0\x80", rb'"\udcc0\udc80"'),               # overlong
        (b"\xed\xa0\x80", rb'"\udced\udca0\udc80"'),     # encoded surrogate
        (b"\xf4\x90\x80\x80", rb'"\udcf4\udc90\udc80\udc80"'),  # above U+10FFFF
        (b"\xe2\x82a", rb'"\udce2\udc82a"'),             # truncated sequence
        (b"\xf0\x9f\x98", rb'"\udcf0\udc9f\udc98"'),
    ]

    def test_table(self):
        for raw, want in self.CASES:
            with self.subTest(raw=raw):
                self.assertEqual(enc(raw), want)

    def test_distinct_bytes_distinct_text(self):
        self.assertNotEqual(enc(b"\x80"), enc(b"\\udc80"))


_UTF8_RANGES = [
    (0xC2, 0xDF, [(0x80, 0xBF)]),
    (0xE0, 0xE0, [(0xA0, 0xBF), (0x80, 0xBF)]),
    (0xE1, 0xEC, [(0x80, 0xBF)] * 2),
    (0xED, 0xED, [(0x80, 0x9F), (0x80, 0xBF)]),
    (0xEE, 0xEF, [(0x80, 0xBF)] * 2),
    (0xF0, 0xF0, [(0x90, 0xBF), (0x80, 0xBF), (0x80, 0xBF)]),
    (0xF1, 0xF3, [(0x80, 0xBF)] * 3),
    (0xF4, 0xF4, [(0x80, 0x8F), (0x80, 0xBF), (0x80, 0xBF)]),
]


def _ref_sequence(b, i):
    """Code point and length of a well-formed sequence at b[i], else None."""
    c = b[i]
    for lo, hi, conts in _UTF8_RANGES:
        if lo <= c <= hi:
            n = len(conts)
            if i + n < len(b) and all(a <= b[i + 1 + k] <= z for k, (a, z) in enumerate(conts)):
                cp = c & (0x1F if n == 1 else 0x0F if n == 2 else 0x07)
                for k in range(n):
                    cp = (cp << 6) | (b[i + 1 + k] & 0x3F)
                return cp, n + 1
    return None


def ref_decode(b):
    """Independent strict UTF-8 reader (Unicode table 3-7), one bad byte at a time."""
    out, i = [], 0
    while i < len(b):
        if b[i] < 0x80:
            out.append(b[i])
            i += 1
            continue
        seq = _ref_sequence(b, i)
        if seq is None:
            out.append(0xDC00 + b[i])
            i += 1
        else:
            out.append(seq[0])
            i += seq[1]
    return out


class TextEncodingCrossCheck(unittest.TestCase):
    POOL = [0x00, 0x1F, 0x22, 0x5C, 0x7F, 0x80, 0xBF, 0xC0, 0xC2, 0xC3, 0xE0, 0xE2,
            0xED, 0xEF, 0xF0, 0xF4, 0xF5, 0xFF, 0x41, 0x2F, 0x9F, 0xA0, 0x82, 0xAC, 0x98]

    def test_random_bytes_match_reference_decoder_and_json_dumps(self):
        rng = random.Random(1)
        for _ in range(5000):
            raw = bytes(rng.choice(self.POOL) for _ in range(rng.randrange(0, 9)))
            with self.subTest(raw=raw):
                s = analyzer.decode_text(raw)
                self.assertEqual([ord(c) for c in s], ref_decode(raw))
                want = json.dumps(raw.decode("utf-8", "surrogateescape"), ensure_ascii=True)
                self.assertEqual(analyzer.encode_text(raw), want)


class CanonicalJson(unittest.TestCase):
    def test_sorted_compact_ascii_newline(self):
        out = analyzer.canonical_json({"b": 1, "a": [1, {"z": None, "y": b"x"}], "c": {}})
        self.assertEqual(out, b'{"a":[1,{"y":"x","z":null}],"b":1,"c":{}}\n')

    def test_empty_report(self):
        want = (
            b'{"format_version":1,"levels":{"DEBUG":0,"ERROR":0,"FATAL":0,"INFO":0,'
            b'"TRACE":0,"WARN":0},"new":[],"rare":[],"templates":[],"templates_total":0,'
            b'"time":{"first":null,"last":null},'
            b'"totals":{"blank":0,"bytes":0,"lines":0,"parsed":0,"unparsed":0},'
            b'"unparsed_samples":[]}\n'
        )
        self.assertEqual(analyzer.report_bytes(b""), want)


# ---------------------------------------------------------------------------
# Whole-file fixtures.  Inputs and expected reports are written by hand.
# ---------------------------------------------------------------------------

FIXTURE_A = (
    b"2026-01-01T00:00:00.000Z INFO worker-1 started job 3f2a9c10-0b1d-4e5f-8a77-1c2d3e4f5a6b\n"
    b"2026-01-01T00:00:01.000Z DEBUG cache miss key=/a/b\n"
    b"2026-01-01T00:00:02.000Z INFO worker-2 started job 11111111-2222-3333-4444-555555555555\n"
    b"not a log line\n"
    b"\n"
    b"2026-01-01T00:00:03.000Z ERROR connect 10.0.0.5:5432 refused\n"
    b"2026-01-01T00:00:04.000Z DEBUG cache miss key=/c\n"
    b"2026-01-01T00:00:05.000Z ERROR connect 10.0.0.6:5432 refused\r\n"
    b"  indented\n"
    b"2026-01-01T00:00:06.000Z WARN brand new thing 7"
)
FIXTURE_A_BYTES = 473  # counted by hand, cross-checked with wc -c

EXPECTED_A = (
    b'{"format_version":1,'
    b'"levels":{"DEBUG":2,"ERROR":2,"FATAL":0,"INFO":2,"TRACE":0,"WARN":1},'
    b'"new":[10],"rare":[10],'
    b'"templates":['
    b'{"count":2,"first_line":1,"first_ts":"2026-01-01T00:00:00.000Z","last_line":3,'
    b'"last_ts":"2026-01-01T00:00:02.000Z","levels":{"INFO":2},'
    b'"template":"worker-<NUM> started job <UUID>"},'
    b'{"count":2,"first_line":2,"first_ts":"2026-01-01T00:00:01.000Z","last_line":7,'
    b'"last_ts":"2026-01-01T00:00:04.000Z","levels":{"DEBUG":2},'
    b'"template":"cache miss key=<PATH>"},'
    b'{"count":2,"first_line":6,"first_ts":"2026-01-01T00:00:03.000Z","last_line":8,'
    b'"last_ts":"2026-01-01T00:00:05.000Z","levels":{"ERROR":2},'
    b'"template":"connect <IP> refused"},'
    b'{"count":1,"first_line":10,"first_ts":"2026-01-01T00:00:06.000Z","last_line":10,'
    b'"last_ts":"2026-01-01T00:00:06.000Z","levels":{"WARN":1},'
    b'"template":"brand new thing <NUM>"}],'
    b'"templates_total":4,'
    b'"time":{"first":"2026-01-01T00:00:00.000Z","last":"2026-01-01T00:00:06.000Z"},'
    b'"totals":{"blank":1,"bytes":473,"lines":10,"parsed":7,"unparsed":2},'
    b'"unparsed_samples":[{"line":4,"text":"not a log line"},'
    b'{"line":9,"text":"  indented"}]}\n'
)

# Encoding fixture: non-ASCII, quote, backslash, invalid byte, BOM line, and a
# 131-byte unparsed line whose 120-byte cut lands inside a two-byte character.
FIXTURE_C = (
    b'2026-01-01T00:00:00.000Z INFO caf\xc3\xa9 "q" \\ \x80 end\n'
    b"\xef\xbb\xbf2026-01-01T00:00:01.000Z INFO x\n"
    b"a" + b"\xc3\xa9" * 65 + b"\n"
)
EXPECTED_C = (
    b'{"format_version":1,'
    b'"levels":{"DEBUG":0,"ERROR":0,"FATAL":0,"INFO":1,"TRACE":0,"WARN":0},'
    b'"new":[],"rare":[1],'
    b'"templates":[{"count":1,"first_line":1,"first_ts":"2026-01-01T00:00:00.000Z",'
    b'"last_line":1,"last_ts":"2026-01-01T00:00:00.000Z","levels":{"INFO":1},'
    b'"template":"caf\\u00e9 \\"q\\" \\\\ \\udc80 end"}],'
    b'"templates_total":1,'
    b'"time":{"first":"2026-01-01T00:00:00.000Z","last":"2026-01-01T00:00:00.000Z"},'
    b'"totals":{"blank":0,"bytes":215,"lines":3,"parsed":1,"unparsed":2},'
    b'"unparsed_samples":[{"line":2,"text":"\\ufeff2026-01-01T00:00:01.000Z INFO x"},'
    b'{"line":3,"text":"a' + b"\\u00e9" * 59 + b'\\udcc3"}]}\n'
)

# High cardinality: one distinct template per line (a un-normalized word each).
FIXTURE_D = (
    b"2026-01-01T00:00:00.000Z INFO user alice\n"
    b"2026-01-01T00:00:01.000Z INFO user bob\n"
    b"2026-01-01T00:00:02.000Z INFO user carol\n"
)
EXPECTED_D = (
    b'{"format_version":1,'
    b'"levels":{"DEBUG":0,"ERROR":0,"FATAL":0,"INFO":3,"TRACE":0,"WARN":0},'
    b'"new":[3],"rare":[1,2,3],'
    b'"templates":['
    b'{"count":1,"first_line":1,"first_ts":"2026-01-01T00:00:00.000Z","last_line":1,'
    b'"last_ts":"2026-01-01T00:00:00.000Z","levels":{"INFO":1},"template":"user alice"},'
    b'{"count":1,"first_line":2,"first_ts":"2026-01-01T00:00:01.000Z","last_line":2,'
    b'"last_ts":"2026-01-01T00:00:01.000Z","levels":{"INFO":1},"template":"user bob"},'
    b'{"count":1,"first_line":3,"first_ts":"2026-01-01T00:00:02.000Z","last_line":3,'
    b'"last_ts":"2026-01-01T00:00:02.000Z","levels":{"INFO":1},"template":"user carol"}],'
    b'"templates_total":3,'
    b'"time":{"first":"2026-01-01T00:00:00.000Z","last":"2026-01-01T00:00:02.000Z"},'
    b'"totals":{"blank":0,"bytes":121,"lines":3,"parsed":3,"unparsed":0},'
    b'"unparsed_samples":[]}\n'
)


# Sort order and per-template levels.  Template "b" has the higher count but the
# later first line, so count-descending must win over first-line order, and
# template "a" occurs at two levels (keys come out sorted: INFO before WARN).
FIXTURE_E = (
    b"2026-01-01T00:00:00.000Z INFO a\n"
    b"2026-01-01T00:00:01.000Z WARN a\n"
    b"2026-01-01T00:00:02.000Z ERROR b\n"
    b"2026-01-01T00:00:03.000Z ERROR b\n"
    b"2026-01-01T00:00:04.000Z ERROR b\n"
)
EXPECTED_E = (
    b'{"format_version":1,'
    b'"levels":{"DEBUG":0,"ERROR":3,"FATAL":0,"INFO":1,"TRACE":0,"WARN":1},'
    b'"new":[],"rare":[],'
    b'"templates":['
    b'{"count":3,"first_line":3,"first_ts":"2026-01-01T00:00:02.000Z","last_line":5,'
    b'"last_ts":"2026-01-01T00:00:04.000Z","levels":{"ERROR":3},"template":"b"},'
    b'{"count":2,"first_line":1,"first_ts":"2026-01-01T00:00:00.000Z","last_line":2,'
    b'"last_ts":"2026-01-01T00:00:01.000Z","levels":{"INFO":1,"WARN":1},"template":"a"}],'
    b'"templates_total":2,'
    b'"time":{"first":"2026-01-01T00:00:00.000Z","last":"2026-01-01T00:00:04.000Z"},'
    b'"totals":{"blank":0,"bytes":163,"lines":5,"parsed":5,"unparsed":0},'
    b'"unparsed_samples":[]}\n'
)


# Whitespace is content: a message keeps leading and trailing spaces (the two
# templates " x" and "x " are different), the CR strip removes exactly one CR,
# and an unparsed sample keeps its trailing space and tab (the tab is escaped).
FIXTURE_F = (
    b"2026-01-01T00:00:00.000Z INFO  x\n"
    b"2026-01-01T00:00:01.000Z INFO x \r\n"
    b"junk \t\n"
)
EXPECTED_F = (
    b'{"format_version":1,'
    b'"levels":{"DEBUG":0,"ERROR":0,"FATAL":0,"INFO":2,"TRACE":0,"WARN":0},'
    b'"new":[],"rare":[1,2],'
    b'"templates":['
    b'{"count":1,"first_line":1,"first_ts":"2026-01-01T00:00:00.000Z","last_line":1,'
    b'"last_ts":"2026-01-01T00:00:00.000Z","levels":{"INFO":1},"template":" x"},'
    b'{"count":1,"first_line":2,"first_ts":"2026-01-01T00:00:01.000Z","last_line":2,'
    b'"last_ts":"2026-01-01T00:00:01.000Z","levels":{"INFO":1},"template":"x "}],'
    b'"templates_total":2,'
    b'"time":{"first":"2026-01-01T00:00:00.000Z","last":"2026-01-01T00:00:01.000Z"},'
    b'"totals":{"blank":0,"bytes":74,"lines":3,"parsed":2,"unparsed":1},'
    b'"unparsed_samples":[{"line":3,"text":"junk \\t"}]}\n'
)


# Tie-break: equal counts are ordered by first_line, not last_line or first_ts.
# Lines a, b, b, a with falling timestamps: first lines 1, 2 (a first), last
# lines 4, 3 (b first if wrongly keyed on last_line), first_ts 09, 08 (b first
# if wrongly keyed on timestamp).
FIXTURE_G = (
    b"2026-01-01T00:00:09.000Z INFO a\n"
    b"2026-01-01T00:00:08.000Z INFO b\n"
    b"2026-01-01T00:00:07.000Z INFO b\n"
    b"2026-01-01T00:00:06.000Z INFO a\n"
)
EXPECTED_G = (
    b'{"format_version":1,'
    b'"levels":{"DEBUG":0,"ERROR":0,"FATAL":0,"INFO":4,"TRACE":0,"WARN":0},'
    b'"new":[],"rare":[],'
    b'"templates":['
    b'{"count":2,"first_line":1,"first_ts":"2026-01-01T00:00:09.000Z","last_line":4,'
    b'"last_ts":"2026-01-01T00:00:06.000Z","levels":{"INFO":2},"template":"a"},'
    b'{"count":2,"first_line":2,"first_ts":"2026-01-01T00:00:08.000Z","last_line":3,'
    b'"last_ts":"2026-01-01T00:00:07.000Z","levels":{"INFO":2},"template":"b"}],'
    b'"templates_total":2,'
    b'"time":{"first":"2026-01-01T00:00:09.000Z","last":"2026-01-01T00:00:06.000Z"},'
    b'"totals":{"blank":0,"bytes":128,"lines":4,"parsed":4,"unparsed":0},'
    b'"unparsed_samples":[]}\n'
)

# A trailing tab stays in the template; of "\r\r\n" only one CR is stripped, so
# the sample keeps one CR.
FIXTURE_H = b"2026-01-01T00:00:00.000Z INFO t\t\njunk\r\r\n"
EXPECTED_H = (
    b'{"format_version":1,'
    b'"levels":{"DEBUG":0,"ERROR":0,"FATAL":0,"INFO":1,"TRACE":0,"WARN":0},'
    b'"new":[],"rare":[1],'
    b'"templates":[{"count":1,"first_line":1,"first_ts":"2026-01-01T00:00:00.000Z",'
    b'"last_line":1,"last_ts":"2026-01-01T00:00:00.000Z","levels":{"INFO":1},'
    b'"template":"t\\t"}],'
    b'"templates_total":1,'
    b'"time":{"first":"2026-01-01T00:00:00.000Z","last":"2026-01-01T00:00:00.000Z"},'
    b'"totals":{"blank":0,"bytes":40,"lines":2,"parsed":1,"unparsed":1},'
    b'"unparsed_samples":[{"line":2,"text":"junk\\r"}]}\n'
)


# All six levels are not needed, but TRACE and FATAL must be counted in the right
# slots, per-template level keys come out sorted (ERROR, FATAL, TRACE, WARN, not
# severity order), and time.first / time.last come from parsed lines only: the
# first and last lines have a valid timestamp but are unparsed (WARNING is not
# a level; INFO has no trailing space).
FIXTURE_I = (
    b"2026-01-01T00:00:00.000Z WARNING x\n"
    b"2026-01-01T00:00:01.000Z TRACE m\n"
    b"2026-01-01T00:00:02.000Z WARN m\n"
    b"2026-01-01T00:00:03.000Z ERROR m\n"
    b"2026-01-01T00:00:04.000Z FATAL m\n"
    b"2026-01-01T00:00:09.000Z INFO\n"
)
EXPECTED_I = (
    b'{"format_version":1,'
    b'"levels":{"DEBUG":0,"ERROR":1,"FATAL":1,"INFO":0,"TRACE":1,"WARN":1},'
    b'"new":[],"rare":[],'
    b'"templates":[{"count":4,"first_line":2,"first_ts":"2026-01-01T00:00:01.000Z",'
    b'"last_line":5,"last_ts":"2026-01-01T00:00:04.000Z",'
    b'"levels":{"ERROR":1,"FATAL":1,"TRACE":1,"WARN":1},"template":"m"}],'
    b'"templates_total":1,'
    b'"time":{"first":"2026-01-01T00:00:01.000Z","last":"2026-01-01T00:00:04.000Z"},'
    b'"totals":{"blank":0,"bytes":196,"lines":6,"parsed":4,"unparsed":2},'
    b'"unparsed_samples":[{"line":1,"text":"2026-01-01T00:00:00.000Z WARNING x"},'
    b'{"line":6,"text":"2026-01-01T00:00:09.000Z INFO"}]}\n'
)


def _log(templates, blanks=0):
    """One INFO line per entry, then blank lines.  Timestamps are not the point here."""
    return b"".join(
        b"2026-01-01T00:00:%02d.000Z INFO %s\n" % (i, t) for i, t in enumerate(templates)
    ) + b"\n" * blanks


class NewAndRare(unittest.TestCase):
    """`new` is first_line * 10 > lines * 9, integers, lines counting blanks."""

    def new(self, data):
        return analyzer.analyze(data)["new"]

    def test_exactly_ninety_percent_is_not_new(self):
        # 10 lines, "b" first at line 9: 90 > 90 is false.
        self.assertEqual(self.new(_log([b"a"] * 8 + [b"b", b"a"])), [])

    def test_just_past_ninety_percent_is_new(self):
        # "b" first at line 10: 100 > 90.
        self.assertEqual(self.new(_log([b"a"] * 9 + [b"b"])), [10])

    def test_blank_lines_count_in_the_denominator(self):
        # lines = 12, so line 10 gives 100 > 108, false.  Using non-blank
        # lines (10) as the denominator would wrongly say new.
        self.assertEqual(self.new(_log([b"a"] * 9 + [b"b"], blanks=2)), [])

    def test_unparsed_lines_count_in_the_denominator(self):
        data = _log([b"a"] * 9 + [b"b"]) + b"junk\njunk\n"
        self.assertEqual(self.new(data), [])

    def test_new_is_ascending_by_line_not_by_count(self):
        # 21 lines; x at 19 (count 1) and y at 20 (count 2) are both new
        # (190 > 189, 200 > 189).  In count order y would come before x.
        data = _log([b"a"] * 18 + [b"x", b"y", b"y"])
        for name in analyzer.NORMALIZERS:
            with self.subTest(normalizer=name):
                self.assertEqual(analyzer.analyze(data, name)["new"], [19, 20])

    def test_rare_is_count_one_only(self):
        r = analyzer.analyze(_log([b"a", b"a", b"b"]))
        self.assertEqual(r["rare"], [3])


class WholeFile(unittest.TestCase):
    def check(self, data, want):
        for name in analyzer.NORMALIZERS:
            with self.subTest(normalizer=name):
                self.assertEqual(analyzer.report_bytes(data, name), want)

    def test_fixture_a_size(self):
        self.assertEqual(len(FIXTURE_A), FIXTURE_A_BYTES)

    def test_a(self):
        self.check(FIXTURE_A, EXPECTED_A)

    def test_c_encoding(self):
        self.check(FIXTURE_C, EXPECTED_C)

    def test_d_high_cardinality(self):
        self.check(FIXTURE_D, EXPECTED_D)

    def test_f_whitespace_is_content(self):
        self.check(FIXTURE_F, EXPECTED_F)

    def test_template_cut_inside_placeholder_through_report(self):
        # 252 'g' + space + '/x': the first 256 bytes end with '<PA'.
        data = b"2026-01-01T00:00:00.000Z INFO " + b"g" * 252 + b" /x\n"
        for name in analyzer.NORMALIZERS:
            with self.subTest(normalizer=name):
                out = analyzer.report_bytes(data, name)
                self.assertIn(b'"template":"' + b"g" * 252 + b' <PA"}', out)

    def test_i_all_levels_key_order_and_time_from_parsed_lines(self):
        self.check(FIXTURE_I, EXPECTED_I)

    def test_g_tie_break_is_first_line(self):
        self.check(FIXTURE_G, EXPECTED_G)

    def test_h_leftover_cr_and_trailing_tab(self):
        self.check(FIXTURE_H, EXPECTED_H)

    def test_e_sort_by_count_and_multi_level(self):
        self.check(FIXTURE_E, EXPECTED_E)

    def test_out_of_order_timestamps_reported_in_file_order(self):
        data = (b"2026-01-01T00:00:09.000Z INFO a\n"
                b"2026-01-01T00:00:01.000Z INFO a\n")
        r = analyzer.analyze(data)
        self.assertEqual(r["time"]["first"], b"2026-01-01T00:00:09.000Z")
        self.assertEqual(r["time"]["last"], b"2026-01-01T00:00:01.000Z")

    def test_sample_limit_is_five(self):
        data = b"".join(b"junk %d\n" % i for i in range(8))
        r = analyzer.analyze(data)
        self.assertEqual([s["line"] for s in r["unparsed_samples"]], [1, 2, 3, 4, 5])
        self.assertEqual(r["totals"]["unparsed"], 8)

    def test_template_cut_is_applied_in_report(self):
        data = b"2026-01-01T00:00:00.000Z INFO " + b"g" * 300 + b"\n"
        for name in analyzer.NORMALIZERS:
            with self.subTest(normalizer=name):
                r = analyzer.analyze(data, name)
                self.assertEqual(r["templates"][0]["template"], b"g" * 256)

    def test_templates_are_grouped_by_the_cut_template(self):
        # Two messages that differ only after byte 256 are one template.
        data = (b"2026-01-01T00:00:00.000Z INFO " + b"g" * 256 + b"a\n"
                b"2026-01-01T00:00:01.000Z INFO " + b"g" * 256 + b"b\n")
        for name in analyzer.NORMALIZERS:
            with self.subTest(normalizer=name):
                r = analyzer.analyze(data, name)
                self.assertEqual(r["templates_total"], 1)
                self.assertEqual(r["templates"][0]["count"], 2)
                self.assertEqual(r["templates"][0]["template"], b"g" * 256)
                self.assertEqual(r["rare"], [])

    def test_normalize_in_full_before_cut_through_report(self):
        # A 300-byte path shrinks to <PATH>; cutting the message first would
        # drop the trailing number.
        data = b"2026-01-01T00:00:00.000Z INFO /" + b"a" * 300 + b" 7\n"
        for name in analyzer.NORMALIZERS:
            with self.subTest(normalizer=name):
                r = analyzer.analyze(data, name)
                self.assertEqual(r["templates"][0]["template"], b"<PATH> <NUM>")

    def test_template_cut_inside_emoji_through_report(self):
        data = b"2026-01-01T00:00:00.000Z INFO " + b"g" * 254 + "\U0001F600".encode() + b"\n"
        want_text = b'"' + b"g" * 254 + b'\\udcf0\\udc9f"'
        for name in analyzer.NORMALIZERS:
            with self.subTest(normalizer=name):
                out = analyzer.report_bytes(data, name)
                self.assertIn(b'"template":' + want_text + b"}", out)

    def test_sample_cut_inside_emoji(self):
        # 'x' + 40 emoji = 161 bytes.  The first 120 are 'x', 29 whole emoji
        # (116 bytes) and the first 3 bytes of the 30th: f0 9f 98.
        data = b"x" + "\U0001F600".encode() * 40 + b"\n"
        want = b'"text":"x' + b"\\ud83d\\ude00" * 29 + b'\\udcf0\\udc9f\\udc98"'
        self.assertIn(want, analyzer.report_bytes(data))


if __name__ == "__main__":
    unittest.main()
