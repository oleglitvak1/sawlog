"""scan versus re: two formulations of the same five rules must agree
(design doc section 8).  Deterministic: fixed seeds, no wall clock."""
import os
import random
import unittest
from pathlib import Path

from sawlog_ref import analyzer

# Cases per fuzz test.  CI runs 200000 once a week.  The fuzz can miss a mutant at any depth
# (the generators never put a bad byte inside a UUID group, for example), so pin each
# rule with table rows or a byte sweep, and use the fuzz as a second line of defence.
N = int(os.environ.get("SAWLOG_FUZZ_N", "20000"))

ALPHABET = (b"0123456789abcdefABCDEF" b"xX./-:_+@%~gZ<> " b"\x80\xc3\xff\xe2")

FRAGMENTS = [
    b"/", b"./", b"../", b"//", b"0x", b"0X", b"1.2.3.4", b"10.0.3.17", b":", b"80", b"12345",
    b"123456", b"3f2a9c10-0b1d-4e5f-8a77-1c2d3e4f5a6b", b"3F2A9C10-0B1D-4E5F-8A77-1C2D3E4F5A6B",
    b"deadbeef", b"abcdef1", b"abcdef", b"1234567", b" ", b"-", b".", b"g", b"Z", b"_", b"\x80",
    b"<NUM>", b"<PATH>", b"<IP>", b"a", b"A", b"f", b"9", b"5.074204a", b"+", b"@", b"%", b"~",
    b"a" * 63, b"a" * 64, b"1", b"0", b"x",
]


def random_alphabet_cases(n, seed):
    rng = random.Random(seed)
    for _ in range(n):
        yield bytes(rng.choice(ALPHABET) for _ in range(rng.randrange(0, 41)))


def random_fragment_cases(n, seed):
    rng = random.Random(seed)
    for _ in range(n):
        yield b"".join(rng.choice(FRAGMENTS) for _ in range(rng.randrange(0, 9)))


def random_structured_cases(n, seed):
    """Token shapes with perturbed lengths: the length boundaries of every rule."""
    rng = random.Random(seed)
    digits, hexd = b"0123456789", b"0123456789abcdefABCDEF"
    seps = [b" ", b"", b"/", b"-", b"_", b":", b".", b"\xc3", b"<", b"g"]

    def run(alpha, lo, hi):
        return bytes(rng.choice(alpha) for _ in range(rng.randrange(lo, hi + 1)))

    def token():
        k = rng.randrange(6)
        if k == 0:    # IP with octet and port lengths 0..4 and 0..7
            octets = b".".join(run(digits, 0, 4) for _ in range(rng.choice((3, 4, 4, 4, 5))))
            port = b":" + run(digits, 0, 7) if rng.randrange(2) else b""
            return octets + port
        if k == 1:    # UUID with group lengths off by one or two
            sizes = [max(0, g + rng.choice((0, 0, 0, -1, 1, 2))) for g in (8, 4, 4, 4, 12)]
            return b"-".join(run(hexd, g, g) for g in sizes)
        if k == 2:    # bare hex run, lengths 0..70, optional 0x prefix, optional non-hex tail
            return rng.choice((b"", b"0x", b"0X", b"x")) + run(hexd, 0, 70) + rng.choice((b"", b"g", b"_", b"-"))
        if k == 3:    # decimal with dots
            return run(digits, 0, 4) + rng.choice((b".", b"..", b"")) + run(digits, 0, 4)
        if k == 4:    # path-ish
            return rng.choice((b"/", b"./", b"../", b"//", b".", b"")) + run(b"ab1./-_+@%~:", 0, 8)
        return run(b"aA9fxZ_", 0, 3)

    for _ in range(n):
        yield b"".join(token() + rng.choice(seps) for _ in range(rng.randrange(1, 5)))


class ScanVersusRe(unittest.TestCase):
    def agree(self, cases):
        count = 0
        for s in cases:
            a, b = analyzer.normalize_scan(s), analyzer.normalize_re(s)
            if a != b:
                self.fail("scan and re differ on %r:\n scan=%r\n re  =%r" % (s, a, b))
            count += 1
        return count

    def test_adversarial_alphabet(self):
        self.assertEqual(self.agree(random_alphabet_cases(N, 20260101)), N)

    def test_fragments(self):
        self.assertEqual(self.agree(random_fragment_cases(N // 2, 77)), N // 2)

    def test_structured_length_boundaries(self):
        self.assertEqual(self.agree(random_structured_cases(N, 31337)), N)

    def test_short_exhaustive(self):
        # Every string up to length 4 over a small boundary-heavy alphabet.
        alpha = b"0a/.: x-"
        cases = [b""]
        frontier = [b""]
        for _ in range(4):
            frontier = [p + bytes([c]) for p in frontier for c in alpha]
            cases += frontier
        self.agree(cases)

    def test_committed_corpus_is_current(self):
        from tests import make_corpus
        corpus = Path(__file__).parent / "corpus"
        built = make_corpus.build()
        self.assertEqual(sorted(p.name for p in corpus.glob("*.log")), sorted(built))
        for name, data in built.items():
            with self.subTest(file=name):
                self.assertEqual((corpus / name).read_bytes(), data,
                                 "stale corpus: run python3 -m tests.make_corpus")

    def test_whole_report_agrees_on_fixtures_and_corpus(self):
        corpus = Path(__file__).parent / "corpus"
        files = sorted(corpus.glob("*.log"))
        self.assertTrue(files, "corpus is empty")
        for f in files:
            data = f.read_bytes()
            with self.subTest(file=f.name):
                self.assertEqual(
                    analyzer.report_bytes(data, "scan"), analyzer.report_bytes(data, "re")
                )


if __name__ == "__main__":
    unittest.main()
