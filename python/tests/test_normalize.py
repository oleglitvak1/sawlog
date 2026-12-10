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
    ("a//b", "a//b"),                                        # neither / starts a path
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
    # near-miss UUIDs: one bad byte in each group, a bad separator, and 4 groups
    ("gaaaaaaa-1111-2222-3333-444444444444", "gaaaaaaa-<NUM>-<NUM>-<NUM>-<NUM>"),
    ("aaaaaaaa-g111-2222-3333-444444444444", "aaaaaaaa-g<NUM>-<NUM>-<NUM>-<NUM>"),
    ("aaaaaaaa-1111-g222-3333-444444444444", "aaaaaaaa-<NUM>-g<NUM>-<NUM>-<NUM>"),
    ("aaaaaaaa-1111-2222-g333-444444444444", "aaaaaaaa-<NUM>-<NUM>-g<NUM>-<NUM>"),
    ("aaaaaaaa-1111-2222-3333-g44444444444", "aaaaaaaa-<NUM>-<NUM>-<NUM>-g<NUM>"),
    ("aaaaaaaa-1111-2222-3333-44444444444Z", "aaaaaaaa-<NUM>-<NUM>-<NUM>-<NUM>Z"),
    ("aaaaaaaa_1111-2222-3333-444444444444", "aaaaaaaa_<NUM>-<NUM>-<NUM>-<NUM>"),
    ("aaaaaaaa-1111-2222-3333_444444444444", "aaaaaaaa-<NUM>-<NUM>-<NUM>_<NUM>"),
    ("deadbeef-1234-5678-123456789abc", "deadbeef-<NUM>-<NUM>-<HEX>"),
    ("aaaaaaaa-1111-2222-3333-4444-555555555555", "aaaaaaaa-<NUM>-<NUM>-<NUM>-<NUM>-<NUM>"),   # 6 groups
    ("a1b2c3dx", "a<NUM>b<NUM>c<NUM>dx"),      # x is not a hex digit outside the 0x prefix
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
    # --- placeholders are never re-matched inside (not idempotence: "/x" after
    # "<PATH>:<NUM>" is a fresh path on a second run, because ">" is a non-word byte) ---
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


class UuidSweep(unittest.TestCase):
    """Substitute every byte at every position of a valid UUID.

    The result is exactly <UUID> when the byte is a hex digit (group positions)
    or '-' (separator positions), and contains no <UUID> otherwise.  Written
    from section 4, so it pins the group classes and separators byte by byte.
    """

    BASE = b"aB3d5F7a-1b2C-3d4E-5f6A-7b8C9d0E1f2a"
    SEPARATORS = (8, 13, 18, 23)
    HEX = set(b"0123456789abcdefABCDEF")

    def test_every_byte_at_every_position(self):
        self.assertEqual(len(self.BASE), 36)
        for name, fn in NORMALIZERS.items():
            self.assertEqual(fn(self.BASE), b"<UUID>")
            for pos in range(36):
                good = {0x2D} if pos in self.SEPARATORS else self.HEX
                for b in range(256):
                    src = self.BASE[:pos] + bytes([b]) + self.BASE[pos + 1:]
                    got = fn(src)
                    with self.subTest(normalizer=name, position=pos, byte=b):
                        if b in good:
                            self.assertEqual(got, b"<UUID>")
                        else:
                            self.assertNotIn(b"<UUID>", got)

    def test_deleting_or_inserting_a_byte_breaks_the_uuid(self):
        # 35 or 37 bytes can never be 8-4-4-4-12.  Insertions are interior only:
        # a non-word byte before or after a whole UUID is still a UUID.
        for name, fn in NORMALIZERS.items():
            for pos in range(36):
                got = fn(self.BASE[:pos] + self.BASE[pos + 1:])
                with self.subTest(normalizer=name, deleted=pos):
                    self.assertNotIn(b"<UUID>", got)
            for pos in range(1, 36):
                for b in range(256):
                    got = fn(self.BASE[:pos] + bytes([b]) + self.BASE[pos:])
                    with self.subTest(normalizer=name, inserted_at=pos, byte=b):
                        self.assertNotIn(b"<UUID>", got)


class HexPrefixSweep(unittest.TestCase):
    def test_only_x_makes_a_hex_literal(self):
        for name, fn in NORMALIZERS.items():
            for b in range(256):
                got = fn(b"0" + bytes([b]) + b"1f")
                with self.subTest(normalizer=name, byte=b):
                    if b in b"xX":
                        self.assertEqual(got, b"<HEX>")
                    else:
                        self.assertNotIn(b"<HEX>", got)


class HexRunSweep(unittest.TestCase):
    """The digit and the letter that make a bare hex run must be inside the run (spec section 4, rule 4).

    A separator byte after a run of only letters, followed by a digit, does not make a hex token, and
    neither does a separator after a run of only digits followed by a letter.  Swept over every byte
    that is not a word byte (the word bytes would extend the run).
    """

    WORD = set(b"ABCDEFGHIJKLMNOPQRSTUVWXYZabcdefghijklmnopqrstuvwxyz0123456789_")

    def test_separator_then_the_missing_kind_does_not_complete_the_run(self):
        for name, fn in NORMALIZERS.items():
            for b in range(256):
                if b in self.WORD:
                    continue
                sep = bytes([b])
                with self.subTest(normalizer=name, byte=b):
                    self.assertEqual(fn(b"abcdefa" + sep + b"1"), b"abcdefa" + sep + b"<NUM>")
                    self.assertEqual(fn(b"1234567" + sep + b"a"), b"<NUM>" + sep + b"a")


class IpSweep(unittest.TestCase):
    """Substitute every byte at every position of a valid IP with a port (spec section 4, rule 3).

    The whole string is exactly <IP> when the byte is a digit at a digit position, '.' at a dot
    position or ':' at the port colon.  Any other byte leaves something other than a bare <IP>.
    Octets are not range-checked, so 9 at the first position is fine.
    """

    BASE = b"255.20.30.40:56789"
    DOTS = (3, 6, 9)
    COLON = 12
    DIGITS = set(b"0123456789")
    WORD = set(b"ABCDEFGHIJKLMNOPQRSTUVWXYZabcdefghijklmnopqrstuvwxyz0123456789_")

    def test_every_byte_at_every_position(self):
        for name, fn in NORMALIZERS.items():
            self.assertEqual(fn(self.BASE), b"<IP>")
            for pos in range(len(self.BASE)):
                good = {0x2E} if pos in self.DOTS else {0x3A} if pos == self.COLON else self.DIGITS
                for b in range(256):
                    got = fn(self.BASE[:pos] + bytes([b]) + self.BASE[pos + 1:])
                    with self.subTest(normalizer=name, position=pos, byte=b):
                        if b in good:
                            self.assertEqual(got, b"<IP>")
                        else:
                            self.assertNotEqual(got, b"<IP>")

    def test_the_byte_before_and_after_must_not_be_a_word_byte(self):
        ip = b"255.20.30.255"
        for name, fn in NORMALIZERS.items():
            for b in range(256):
                before, after = fn(bytes([b]) + ip), fn(ip + bytes([b]))
                with self.subTest(normalizer=name, byte=b):
                    if b in self.WORD:
                        self.assertNotIn(b"<IP>", before)
                        self.assertNotIn(b"<IP>", after)
                    else:
                        self.assertEqual(after, b"<IP>" + bytes([b]))
                        # a '/' right before makes the whole thing a path (rule 1 runs first)
                        self.assertEqual(before, b"<PATH>" if b == 0x2F else bytes([b]) + b"<IP>")


class BoundarySweep(unittest.TestCase):
    """The byte before and after a PATH, UUID or HEX token, over all 256 values (spec section 4).

    A boundary is the start or end of the text or a non-word byte, so a word byte next to a token
    stops it matching.  Exceptions that come from the other rules: a path byte after a path extends
    it, '/' or '.' right before a path make it start earlier, a hex digit next to a bare hex run
    extends the run, and '/' before anything that is not a path makes a path of it.
    """

    WORD = set(b"ABCDEFGHIJKLMNOPQRSTUVWXYZabcdefghijklmnopqrstuvwxyz0123456789_")
    PATH_BYTES = WORD | set(b"./-+@%~")
    HEX_DIGITS = set(b"0123456789abcdefABCDEF")
    UUID = b"3f2a9c10-0b1d-4e5f-8a77-1c2d3e4f5a6b"

    def test_path(self):
        for name, fn in NORMALIZERS.items():
            for b in range(256):
                c = bytes([b])
                with self.subTest(normalizer=name, byte=b):
                    after = fn(b"/var/x" + c)
                    self.assertEqual(after, b"<PATH>" if b in self.PATH_BYTES else b"<PATH>" + c)
                    before = fn(c + b"/var/x")
                    if b in self.WORD:
                        self.assertNotIn(b"<PATH>", before)
                    elif b in b"./":          # "./var/x" and "//var/x" are one path
                        self.assertEqual(before, b"<PATH>")
                    else:
                        self.assertEqual(before, c + b"<PATH>")

    def test_uuid(self):
        for name, fn in NORMALIZERS.items():
            for b in range(256):
                c = bytes([b])
                with self.subTest(normalizer=name, byte=b):
                    before, after = fn(c + self.UUID), fn(self.UUID + c)
                    if b in self.WORD:
                        self.assertNotIn(b"<UUID>", before)
                        self.assertNotIn(b"<UUID>", after)
                    else:
                        self.assertEqual(after, b"<UUID>" + c)
                        self.assertEqual(before, b"<PATH>" if b == 0x2F else c + b"<UUID>")

    def check_hex(self, token):
        for name, fn in NORMALIZERS.items():
            for b in range(256):
                c = bytes([b])
                with self.subTest(normalizer=name, byte=b, token=token):
                    before, after = fn(c + token), fn(token + c)
                    if b in self.WORD:
                        if b in self.HEX_DIGITS and token[:2] != b"0x":   # the bare run just gets longer
                            self.assertEqual(before, b"<HEX>")
                            self.assertEqual(after, b"<HEX>")
                        elif b in self.HEX_DIGITS:                         # 0x1f3 is a longer literal
                            self.assertNotIn(b"<HEX>", before)
                            self.assertEqual(after, b"<HEX>")
                        else:
                            self.assertNotIn(b"<HEX>", before)
                            self.assertNotIn(b"<HEX>", after)
                    else:
                        self.assertEqual(after, b"<HEX>" + c)
                        self.assertEqual(before, b"<PATH>" if b == 0x2F else c + b"<HEX>")

    def test_bare_hex(self):
        self.check_hex(b"deadbeef12")

    def test_prefixed_hex(self):
        self.check_hex(b"0x1f")


if __name__ == "__main__":
    unittest.main()
