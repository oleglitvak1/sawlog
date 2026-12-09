"""Normalization rules (design doc section 4).

Expected values are typed by hand from the spec, never produced by the code
under test.  The table runs against every normalizer listed in NORMALIZERS.
"""
import unittest

from sawlog_ref import analyzer

NORMALIZERS = analyzer.NORMALIZERS
assert set(NORMALIZERS) == {"scan", "re"}

# (input, expected) as str for readability; non-ASCII handled in BYTE_TABLE.
TABLE = [
    # --- every example in section 4 ---
    ("open /var/log/a.txt failed", "open <PATH> failed"),
    ("job 3f2a9c10-0b1d-4e5f-8a77-1c2d3e4f5a6b", "job <UUID>"),
    ("connect 10.0.3.17:5432", "connect <IP>"),
    ("peer 10.0.3.17:123456", "peer <IP>:<NUM>"),
    ("1.2.3.4:80abc", "<IP>:<NUM>abc"),
    ("commit a1b2c3d4e5 ok", "commit <HEX> ok"),
    ("commit A1B2C3D4E5 ok", "commit <HEX> ok"),
    ("addr 0X1F", "addr <HEX>"),
    ("x 5.074204a", "x <NUM>.<HEX>"),
    ("worker-3 took 12.5ms", "worker-<NUM> took <NUM>ms"),
    ("sha256 ok", "sha<NUM> ok"),
    # --- section 11 examples ---
    ("http://example.com/a/1?x=2", "http:<PATH>?x=<NUM>"),
    ("src/main.rs:12:5", "src/main.rs:<NUM>:<NUM>"),
    ("facade1", "<HEX>"),
    (
        "span_3f2a9c10-0b1d-4e5f-8a77-1c2d3e4f5a6b",
        "span_<NUM>f<NUM>a<NUM>c<NUM>-<NUM>b<NUM>d-<NUM>e<NUM>f-<NUM>a<NUM>-<HEX>",
    ),
    # --- trivial ---
    ("", ""),
    ("abc", "abc"),
    # --- rule 1 PATH ---
    ("a/b", "a/b"),
    ("x=/foo/bar", "x=<PATH>"),
    ("./run.sh", "<PATH>"),
    ("../x", "<PATH>"),
    ("//a", "<PATH>"),
    ("/", "/"),
    ("/ x", "/ x"),
    ("./ x", "./ x"),
    ("a./b", "a.<PATH>"),
    ("a../b", "a.<PATH>"),
    (".../a", ".<PATH>"),
    ("file:///tmp/x", "file:<PATH>"),
    ("see /a/b/c.txt, ok", "see <PATH>, ok"),
    ("/a+b@c%d~e", "<PATH>"),
    ("/a:b", "<PATH>:b"),
    ("/3f2a9c10-0b1d-4e5f-8a77-1c2d3e4f5a6b", "<PATH>"),   # PATH before UUID
    ("/1.2.3.4", "<PATH>"),                                 # PATH before IP
    ("/10.0.0.1:80/x", "<PATH>:<NUM>/x"),
    ("(/a)", "(<PATH>)"),
    # --- rule 2 UUID ---
    ("uuid 3f2a9c10-0b1d-4e5f-8a77-1c2d3e4f5a6b.", "uuid <UUID>."),
    ("3F2A9C10-0B1D-4E5F-8A77-1C2D3E4F5A6B", "<UUID>"),
    ("[3f2a9c10-0b1d-4e5f-8a77-1c2d3e4f5a6b]", "[<UUID>]"),
    # trailing z: no UUID, no last-group HEX; first group is a bare hex run
    (
        "3f2a9c10-0b1d-4e5f-8a77-1c2d3e4f5a6bz",
        "<HEX>-<NUM>b<NUM>d-<NUM>e<NUM>f-<NUM>a<NUM>-<NUM>c<NUM>d<NUM>e<NUM>f<NUM>a<NUM>bz",
    ),
    # 13 hex digits in the last group: no UUID, last group is a bare hex run
    (
        "3f2a9c10-0b1d-4e5f-8a77-1c2d3e4f5a6bc",
        "<HEX>-<NUM>b<NUM>d-<NUM>e<NUM>f-<NUM>a<NUM>-<HEX>",
    ),
    # --- rule 3 IP ---
    ("1.2.3.4", "<IP>"),
    ("1.2.3.4.5", "<IP>.<NUM>"),
    ("1.2.3", "<NUM>.<NUM>"),
    ("a1.2.3.4", "a<NUM>.<NUM>"),
    ("1234.1.1.1", "<NUM>.<NUM>"),
    ("1.2.3.4:5", "<IP>"),
    ("1.2.3.4:", "<IP>:"),
    ("1.2.3.4:12345", "<IP>"),
    ("1.2.3.4:123456", "<IP>:<NUM>"),
    ("1.2.3.4:5:6", "<IP>:<NUM>"),
    ("999.999.999.999", "<IP>"),
    ("1.2.3.4a", "<NUM>.<NUM>a"),
    ("1.2.3.1234", "<NUM>.<NUM>"),
    ("ip=1.2.3.4,", "ip=<IP>,"),
    # --- rule 4 HEX ---
    ("0x1f", "<HEX>"),
    ("0X1F,", "<HEX>,"),
    ("0x1", "<HEX>"),
    ("0x", "<NUM>x"),
    ("0xg", "<NUM>xg"),
    ("0xdeadbeefg", "<NUM>xdeadbeefg"),
    ("x0x1", "x<NUM>x<NUM>"),
    ("deadbee", "deadbee"),         # 7 letters, no digit
    ("DEADBEEF", "DEADBEEF"),
    ("1234567", "<NUM>"),           # 7 digits, no letter
    ("abcdef1", "<HEX>"),
    ("abcde1", "abcde<NUM>"),       # 6 digits long: too short
    ("a" * 63 + "1", "<HEX>"),      # 64: longest
    ("a" * 64 + "1", "a" * 64 + "<NUM>"),   # 65: too long
    ("(deadbeef1)", "(<HEX>)"),
    # --- rule 5 NUM ---
    ("12.5.6", "<NUM>.<NUM>"),
    ("3.", "<NUM>."),
    (".5", ".<NUM>"),
    ("-5", "-<NUM>"),
    ("1..2", "<NUM>..<NUM>"),
    ("1e5", "<NUM>e<NUM>"),
    # --- placeholders are never re-matched ---
    ("<PATH> <UUID> <IP> <HEX> <NUM>", "<PATH> <UUID> <IP> <HEX> <NUM>"),
    ("<IP>deadbeef1", "<IP><HEX>"),
]

# Inputs with bytes >= 0x80: those are never word bytes, so they are boundaries.
BYTE_TABLE = [
    (b"\xc3\xa93", b"\xc3\xa9<NUM>"),
    (b"\xff1.2.3.4\xfe", b"\xff<IP>\xfe"),
    (b"\x80deadbeef1\x80", b"\x80<HEX>\x80"),
    (b"\xe2\x82/a", b"\xe2\x82<PATH>"),
    (b"a\x00" b"7", b"a\x00<NUM>"),
]


class NormalizeTable(unittest.TestCase):
    def test_table(self):
        for name, fn in NORMALIZERS.items():
            for src, want in TABLE:
                with self.subTest(normalizer=name, src=src):
                    self.assertEqual(fn(src.encode()), want.encode())

    def test_byte_table(self):
        for name, fn in NORMALIZERS.items():
            for src, want in BYTE_TABLE:
                with self.subTest(normalizer=name, src=src):
                    self.assertEqual(fn(src), want)

    def test_placeholders_not_rematched_inside(self):
        # The spec claims a later pass never matches *inside* an earlier
        # placeholder.  It does not claim idempotence: '/x' after '<PATH>:80'
        # is a fresh path on a second run, because '>' is a non-word byte.
        for name, fn in NORMALIZERS.items():
            for ph in (b"<PATH>", b"<UUID>", b"<IP>", b"<HEX>", b"<NUM>"):
                with self.subTest(normalizer=name, placeholder=ph):
                    self.assertEqual(fn(ph), ph)
                    self.assertEqual(fn(b"a " + ph + b" b"), b"a " + ph + b" b")


class ByteClassSweep(unittest.TestCase):
    """Pin the path and word byte classes for all 256 byte values.

    The sets are written out here from section 4, not taken from the code.
    """

    PATH = set(b"ABCDEFGHIJKLMNOPQRSTUVWXYZabcdefghijklmnopqrstuvwxyz0123456789_.-/+@%~")

    def test_path_byte_class(self):
        for name, fn in NORMALIZERS.items():
            for b in range(256):
                got = fn(b"/a" + bytes([b]) + b"c")
                want = b"<PATH>" if b in self.PATH else b"<PATH>" + bytes([b]) + b"c"
                with self.subTest(normalizer=name, byte=b):
                    self.assertEqual(got, want)

    def test_non_path_bytes_are_boundaries(self):
        # Not path bytes, so not word bytes: an IP between two of them matches.
        for name, fn in NORMALIZERS.items():
            for b in range(256):
                if b in self.PATH:
                    continue
                got = fn(bytes([b]) + b"1.2.3.4" + bytes([b]))
                with self.subTest(normalizer=name, byte=b):
                    self.assertEqual(got, bytes([b]) + b"<IP>" + bytes([b]))

    def test_letters_and_underscore_are_word_bytes(self):
        # Word bytes next to the number block the IP (and leave NUM to rewrite it).
        word = b"ABCDEFGHIJKLMNOPQRSTUVWXYZabcdefghijklmnopqrstuvwxyz_"
        for name, fn in NORMALIZERS.items():
            for b in word:
                got = fn(bytes([b]) + b"1.2.3.4" + bytes([b]))
                want = bytes([b]) + b"<NUM>.<NUM>" + bytes([b])
                with self.subTest(normalizer=name, byte=b):
                    self.assertEqual(got, want)


class TemplateCut(unittest.TestCase):
    def test_constant(self):
        self.assertEqual(analyzer.TEMPLATE_MAX, 256)

    def test_short_unchanged(self):
        self.assertEqual(analyzer.cut_template(b"g" * 256), b"g" * 256)

    def test_long_cut(self):
        self.assertEqual(analyzer.cut_template(b"g" * 257), b"g" * 256)

    def test_cut_inside_placeholder(self):
        # 252 'g' + space = 253 bytes; '<PATH>' starts at index 253.
        # The first 256 bytes end with '<PA'.
        msg = b"g" * 252 + b" /x"
        full = analyzer.normalize_scan(msg)
        self.assertEqual(full, b"g" * 252 + b" <PATH>")
        self.assertEqual(analyzer.cut_template(full), b"g" * 252 + b" <PA")

    def test_cut_inside_utf8(self):
        # U+1F600 is f0 9f 98 80; 254 + 2 bytes lands inside it.
        msg = b"g" * 254 + "\U0001F600".encode()
        self.assertEqual(
            analyzer.cut_template(analyzer.normalize_scan(msg)),
            b"g" * 254 + b"\xf0\x9f",
        )

    def test_normalize_before_cut(self):
        # A 1 MB path shrinks to <PATH>: cutting first would be wrong.
        msg = b"/" + b"a" * 1_000_000 + b" tail 7"
        t = analyzer.cut_template(analyzer.normalize_scan(msg))
        self.assertEqual(t, b"<PATH> tail <NUM>")
        # And growth: 200 digits-separated numbers grow past 256 after normalizing.
        msg = b"1 " * 100  # 200 bytes -> 100 * len("<NUM> ") = 600 bytes
        t = analyzer.cut_template(analyzer.normalize_scan(msg))
        self.assertEqual(len(t), 256)
        self.assertEqual(t, (b"<NUM> " * 100)[:256])

    def test_template_helper_uses_cut(self):
        for name in analyzer.NORMALIZERS:
            with self.subTest(normalizer=name):
                self.assertEqual(
                    analyzer.make_template(b"g" * 300 + b" 1", name), b"g" * 256
                )
                # Shrinks below the cut only if normalized in full first.
                self.assertEqual(
                    analyzer.make_template(b"/" + b"a" * 300 + b" 7", name),
                    b"<PATH> <NUM>",
                )


if __name__ == "__main__":
    unittest.main()
