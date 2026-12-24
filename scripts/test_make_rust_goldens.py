"""The golden files of the Rust tests are what Python writes now."""
import json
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

    def test_report_fixtures_written_by_hand(self):
        """Totals counted by hand from step 1 design, section 2."""
        built = goldens.build()
        want = {  # name: (bytes, lines, parsed, unparsed, blank)
            "plain-empty": (0, 0, 0, 0, 0),
            "plain-lf": (1, 1, 0, 0, 1),
            "plain-cr": (1, 1, 0, 0, 1),
            "plain-crlf": (2, 1, 0, 0, 1),
            "plain-lf-lf": (2, 2, 0, 0, 2),
            "plain-a-lf-cr": (3, 2, 0, 1, 1),
            "plain-no-final-newline": (3, 1, 0, 1, 0),
            "plain-bom": (35, 1, 0, 1, 0),
            "plain-lone-cr": (4, 1, 0, 1, 0),
            "plain-seven-unparsed": (38, 9, 0, 7, 2),  # 4+1+3+6+8+2+5+5+4 bytes
            "plain-cut-in-utf8": (124, 1, 0, 1, 0),  # 118 + 4 + 2
            "parsed-message-with-spaces": (33, 1, 1, 0, 0),  # 24 + 9
            "parsed-level-without-space": (62, 2, 1, 1, 0),  # 30 + 32
            "parsed-mixed": (171, 7, 3, 3, 1),  # 7+33+2+31+33+34+31
        }
        for name, (size, lines, parsed, unparsed, blank) in want.items():
            report = json.loads(built[name + ".json"])
            self.assertEqual(report["totals"], {"bytes": size, "lines": lines, "parsed": parsed,
                                                "unparsed": unparsed, "blank": blank}, name)
            self.assertEqual(len(built[name + ".log"]), size, name)

    def test_a_plain_fixture_has_no_parsed_line(self):
        for name, data in goldens.build().items():
            if name.endswith(".json"):
                parsed = json.loads(data)["totals"]["parsed"]
                self.assertEqual(parsed == 0, name.startswith("plain-"), name)


if __name__ == "__main__":
    unittest.main()
