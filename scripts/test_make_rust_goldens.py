"""The golden files of the Rust tests are what Python writes now."""
import unittest

import make_rust_goldens as goldens


class Goldens(unittest.TestCase):
    def test_committed_goldens_are_current(self):
        built = goldens.build()
        self.assertEqual(sorted(p.name for p in goldens.GOLDEN.iterdir()), sorted(built))
        for name, data in built.items():
            # assertTrue, not assertEqual: a diff of 70,000 lines helps nobody.
            self.assertTrue((goldens.GOLDEN / name).read_bytes() == data,
                            "stale %s: run python3 scripts/make_rust_goldens.py" % name)

    def test_decoder_lines_written_by_hand(self):
        lines = goldens.build()["decoder.txt"].decode("ascii").splitlines()
        self.assertEqual(len(lines), 256 + 65536 + 16 * 8 * 8 + 5 * 8 * 8 * 8 + 128 * 3)
        self.assertEqual(lines[0x41], '"A"')
        self.assertEqual(lines[0x80], r'"\udc80"')
        self.assertEqual(lines[256 + 0xC3 * 256 + 0xA9], r'"\u00e9"')  # C3 A9 is U+00E9
        self.assertEqual(lines[256 + 65536 + 5 * 8 + 1], r'"\u0800"')  # E0 A0 80 is U+0800
        self.assertEqual(lines[-1 - 128 * 3], r'"\udcf4\udcc0\udcc0\udcc0"')
        self.assertEqual(lines[-1], r'"\udcff\udcbf\udcbf\udcbf"')


if __name__ == "__main__":
    unittest.main()
