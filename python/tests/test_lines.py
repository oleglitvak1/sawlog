"""Input model (section 2) and line grammar (section 3)."""
import unittest

from sawlog_ref import analyzer

TS = b"2026-01-01T00:00:00.000Z"


class SplitLines(unittest.TestCase):
    def split(self, data):
        return list(analyzer.split_lines(data))

    def test_cases(self):
        cases = [
            (b"", []),
            (b"\n", [(1, b"")]),
            (b"\r", [(1, b"")]),
            (b"\r\n", [(1, b"")]),
            (b"\n\n", [(1, b""), (2, b"")]),
            (b"a\n\r", [(1, b"a"), (2, b"")]),
            (b"abc", [(1, b"abc")]),
            (b"abc\n", [(1, b"abc")]),
            (b"abc\r\n", [(1, b"abc")]),
            (b"abc\r", [(1, b"abc")]),
            (b"a\rb\n", [(1, b"a\rb")]),          # lone CR is content
            (b"a\r\r\n", [(1, b"a\r")]),          # only one CR is stripped
            (b"\r\r\n", [(1, b"\r")]),
            (b"a\nb", [(1, b"a"), (2, b"b")]),
            (b"a\r\nb\r\n", [(1, b"a"), (2, b"b")]),
        ]
        for data, want in cases:
            with self.subTest(data=data):
                self.assertEqual(self.split(data), want)


class ParseLine(unittest.TestCase):
    def test_parsed(self):
        cases = [
            (TS + b" INFO hello", (TS, b"INFO", b"hello")),
            (TS + b" INFO  x", (TS, b"INFO", b" x")),            # message starts with a space
            (TS + b" INFO ", (TS, b"INFO", b"")),                # empty message
            (b"2026-13-45T99:99:99.999Z INFO x",
             (b"2026-13-45T99:99:99.999Z", b"INFO", b"x")),      # shape only
            (TS + b" TRACE a", (TS, b"TRACE", b"a")),
            (TS + b" DEBUG a", (TS, b"DEBUG", b"a")),
            (TS + b" WARN a", (TS, b"WARN", b"a")),
            (TS + b" ERROR a", (TS, b"ERROR", b"a")),
            (TS + b" FATAL a", (TS, b"FATAL", b"a")),
            (TS + b" INFO \xff\x80", (TS, b"INFO", b"\xff\x80")),
            (TS + b" INFO a\rb", (TS, b"INFO", b"a\rb")),
        ]
        for line, want in cases:
            with self.subTest(line=line):
                self.assertEqual(analyzer.parse_line(line), want)

    def test_unparsed(self):
        cases = [
            b"",
            b"   ",
            b"hello",
            TS,                                   # nothing after the timestamp
            TS + b" ",
            TS + b" INFO",                        # no space after level
            TS + b" INFOX x",
            TS + b" info x",                      # lower case
            TS + b" Info x",
            TS + b" WARNING x",
            TS + b"  INFO x",                     # two spaces before level
            TS + b"\tINFO x",
            TS + b" INFO\tx",                     # tab is not the space byte
            b" " + TS + b" INFO x",
            b"\xef\xbb\xbf" + TS + b" INFO x",    # BOM
            b"2026-01-01 00:00:00.000Z INFO x",
            b"2026-01-01T00:00:00.000 INFO x",    # missing Z
            b"2026-01-01T00:00:00.00Z INFO x",    # 23 bytes
            b"2026-01-01T00:00:00.0000Z INFO x",  # 25 bytes
            b"202a-01-01T00:00:00.000Z INFO x",   # letter in a digit position
            b"2026-01-01T00:00:00,000Z INFO x",
            b"2026-01-01t00:00:00.000Z INFO x",
            b"\xdf\xa6" + b"26-01-01T00:00:00.000Z INFO x",  # high bytes are not digits
            b"[worker-3] job done",
            b"    at foo (bar.js:1:2)",
        ]
        for line in cases:
            with self.subTest(line=line):
                self.assertIsNone(analyzer.parse_line(line))


class TimestampShape(unittest.TestCase):
    """Change exactly one of the 24 timestamp bytes: the line must be unparsed.

    Digit positions get a letter, a slash and a colon.  Literal positions get a
    digit, a letter and a neighbouring literal.
    """

    SHAPE = b"dddd-dd-ddTdd:dd:dd.dddZ"

    def test_every_position(self):
        for i, shape in enumerate(self.SHAPE):
            if shape == ord("d"):
                subs = b"a/:\x80"
            else:
                subs = b"0a" + bytes(c for c in b"-T:.Z " if c != shape)
            for sub in subs:
                bad = TS[:i] + bytes([sub]) + TS[i + 1:]
                with self.subTest(position=i, byte=sub):
                    self.assertIsNone(analyzer.parse_line(bad + b" INFO x"))


class SeparatorSweep(unittest.TestCase):
    """The two single-space separators of `TIMESTAMP SP LEVEL SP MESSAGE`, for all 256 bytes.

    Section 3: the byte after the timestamp and the byte after the level must be 0x20 and
    nothing else, so a line is parsed exactly when that byte is a space.
    """

    def test_byte_after_the_timestamp(self):
        for b in range(256):
            with self.subTest(byte=b):
                got = analyzer.parse_line(TS + bytes([b]) + b"INFO x")
                if b == 0x20:
                    self.assertEqual(got, (TS, b"INFO", b"x"))
                else:
                    self.assertIsNone(got)

    def test_byte_after_the_level(self):
        for b in range(256):
            with self.subTest(byte=b):
                got = analyzer.parse_line(TS + b" INFO" + bytes([b]) + b"x")
                if b == 0x20:
                    self.assertEqual(got, (TS, b"INFO", b"x"))
                else:
                    self.assertIsNone(got)


class EdgeTotals(unittest.TestCase):
    """Section 2 fixtures with the expected totals, written by hand."""

    def totals(self, data):
        t = analyzer.analyze(data)["totals"]
        return (t["lines"], t["parsed"], t["unparsed"], t["blank"], t["bytes"])

    def test_fixtures(self):
        valid = TS + b" INFO x"
        cases = [
            # data,                          (lines, parsed, unparsed, blank, bytes)
            (b"",                            (0, 0, 0, 0, 0)),
            (b"\n",                          (1, 0, 0, 1, 1)),
            (b"\r",                          (1, 0, 0, 1, 1)),
            (b"\r\n",                        (1, 0, 0, 1, 2)),
            (b"\n\n",                        (2, 0, 0, 2, 2)),
            (b"a\n\r",                       (2, 0, 1, 1, 3)),
            (b"abc",                         (1, 0, 1, 0, 3)),
            (b"abc\n",                       (1, 0, 1, 0, 4)),
            (b"\r\r\n",                      (1, 0, 1, 0, 3)),       # CR left after one strip
            (b"   \n",                       (1, 0, 1, 0, 4)),       # whitespace-only is unparsed
            (valid,                          (1, 1, 0, 0, 31)),
            (valid + b"\n",                  (1, 1, 0, 0, 32)),
            (valid + b"\r\n" + valid,        (2, 2, 0, 0, 64)),
            (b"\xef\xbb\xbf" + valid + b"\n", (1, 0, 1, 0, 35)),     # BOM makes it unparsed
            (TS + b" INFO a\rb\n",           (1, 1, 0, 0, 34)),      # lone CR inside a line
        ]
        for data, want in cases:
            with self.subTest(data=data):
                self.assertEqual(self.totals(data), want)


if __name__ == "__main__":
    unittest.main()
