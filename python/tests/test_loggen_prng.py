"""SplitMix64 and the bounded draw (design doc section 6, Determinism).

Expected values: seed 0 is the spec text.  The other seeds and the bounded draws come from an
independent C program (the published SplitMix64 step, unsigned __int128 for the multiply), not
from loggen.py.
"""
import unittest

from sawlog_ref import loggen

# (seed, first four next64 values, first four below(1000) draws), all from the C program.
VECTORS = [
    (0, [0xe220a8397b1dcdaf, 0x6e789e6aa1b965f4, 0x06c45d188009454f, 0xf88bb8a8724c81ec], [883, 431, 26, 970]),
    (42, [0xbdd732262feb6e95, 0x28efe333b266f103, 0x47526757130f9f52, 0x581ce1ff0e4ae394], [741, 159, 278, 344]),
    (2**64 - 1, [0xe4d971771b652c20, 0xe99ff867dbf682c9, 0x382ff84cb27281e9, 0x6d1db36ccba982d2], [893, 912, 219, 426]),
]


class SplitMix64(unittest.TestCase):
    def test_spec_vectors_seed_0(self):
        r = loggen.SplitMix64(0)
        self.assertEqual([r.next64() for _ in range(3)],
                         [0xe220a8397b1dcdaf, 0x6e789e6aa1b965f4, 0x06c45d188009454f])

    def test_next64_against_c(self):
        for seed, want, _ in VECTORS:
            r = loggen.SplitMix64(seed)
            self.assertEqual([r.next64() for _ in range(4)], want, seed)

    def test_below_against_c(self):
        for seed, _, want in VECTORS:
            r = loggen.SplitMix64(seed)
            self.assertEqual([r.below(1000) for _ in range(4)], want, seed)

    def test_below_one_is_always_zero_but_still_draws(self):
        r = loggen.SplitMix64(0)
        self.assertEqual(r.below(1), 0)
        # The draw happened: the next value is the second one of the stream.
        self.assertEqual(r.next64(), 0x6e789e6aa1b965f4)

    def test_below_is_the_top_bits_product(self):
        # By hand: 0xe220... / 2**64 is about 0.883, so times 6 is about 5.3 and the floor is 5.
        # And (x * 2**63) >> 64 is x >> 1.
        self.assertEqual(loggen.SplitMix64(0).below(6), 5)
        self.assertEqual(loggen.SplitMix64(0).below(2**63), 0xe220a8397b1dcdaf >> 1)

    def test_seed_is_taken_modulo_2_64(self):
        self.assertEqual(loggen.SplitMix64(2**64 + 42).next64(), loggen.SplitMix64(42).next64())


if __name__ == "__main__":
    unittest.main()
