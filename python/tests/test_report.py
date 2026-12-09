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


def ref_decode(b):
    """Independent strict UTF-8 reader (Unicode table 3-7), one bad byte at a time."""
    ranges = [
        (0xC2, 0xDF, [(0x80, 0xBF)]),
        (0xE0, 0xE0, [(0xA0, 0xBF), (0x80, 0xBF)]),
        (0xE1, 0xEC, [(0x80, 0xBF)] * 2),
        (0xED, 0xED, [(0x80, 0x9F), (0x80, 0xBF)]),
        (0xEE, 0xEF, [(0x80, 0xBF)] * 2),
        (0xF0, 0xF0, [(0x90, 0xBF), (0x80, 0xBF), (0x80, 0xBF)]),
        (0xF1, 0xF3, [(0x80, 0xBF)] * 3),
        (0xF4, 0xF4, [(0x80, 0x8F), (0x80, 0xBF), (0x80, 0xBF)]),
    ]
    out, i = [], 0
    while i < len(b):
        c = b[i]
        if c < 0x80:
            out.append(c)
            i += 1
            continue
        for lo, hi, conts in ranges:
            if lo <= c <= hi:
                n = len(conts)
                if i + n < len(b) + 0 and all(
                    a <= b[i + 1 + k] <= z for k, (a, z) in enumerate(conts)
                ):
                    cp = c & (0x1F if n == 1 else 0x0F if n == 2 else 0x07)
                    for k in range(n):
                        cp = (cp << 6) | (b[i + 1 + k] & 0x3F)
                    out.append(cp)
                    i += n + 1
                    break
        else:
            out.append(0xDC00 + c)
            i += 1
            continue
        # break from the for loop above lands here only on success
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
        r = analyzer.analyze(data)
        self.assertEqual(r["templates"][0]["template"], b"g" * 256)


if __name__ == "__main__":
    unittest.main()
