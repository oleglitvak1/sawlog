"""The generator (design doc section 6) checked against the spec text, not against itself.

Everything the generator claims (the manifest) is re-counted here from the bytes of the file with
a few lines of independent code (split on LF, the grammar regex of section 3).  The comparison of
the manifest with the analyzer's report is in test_loggen_e2e.py.
"""
import hashlib
import io
import json
import os
import re
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path

from sawlog_ref import loggen

PYDIR = Path(__file__).resolve().parent.parent
TINY = 100_000

# Section 3, written out again here as a regex on bytes.
PARSED = re.compile(rb"\A\d{4}-\d\d-\d\dT\d\d:\d\d:\d\d\.\d{3}Z (TRACE|DEBUG|INFO|WARN|ERROR|FATAL) ")
STAMP = re.compile(rb"\A\d{4}-\d\d-\d\dT\d\d:\d\d:\d\d\.\d{3}Z")
LEVELS = ("TRACE", "DEBUG", "INFO", "WARN", "ERROR", "FATAL")


def gen(seed=42, size=TINY, **flags):
    out = io.BytesIO()
    manifest = loggen.generate(seed, size, out, **flags)
    return out.getvalue(), manifest


def lines_of(data):
    """Section 2, by hand: split on LF only, a non-empty final segment is a line, strip one CR."""
    parts = data.split(b"\n")
    if parts[-1] == b"":
        parts.pop()
    return [p[:-1] if p.endswith(b"\r") else p for p in parts]


def classify(line):
    if not line:
        return "blank"
    return "parsed" if PARSED.match(line) else "unparsed"


class ParseSize(unittest.TestCase):
    def test_names_and_units_are_powers_of_1000(self):
        for text, want in [("tiny", 100_000), ("small", 10_000_000), ("medium", 100_000_000),
                           ("large", 1_000_000_000), ("10MB", 10_000_000), ("100KB", 100_000),
                           ("1GB", 1_000_000_000), ("250000", 250_000), ("250000B", 250_000),
                           ("2MB", 2_000_000)]:
            self.assertEqual(loggen.parse_size(text), want, text)

    def test_bad_sizes(self):
        for text in ["", "MB", "10 MB", "10mb", "1.5MB", "-1MB", "10TB", "huge", "99999", "99KB"]:
            with self.assertRaises(ValueError, msg=text):
                loggen.parse_size(text)


class Counter(unittest.TestCase):
    def test_digits_become_letters_g_to_p(self):
        # Section 6: digit d becomes the letter g + d.
        for n, want in [(0, "g"), (1, "h"), (7, "n"), (9, "p"), (10, "hg"), (123, "hij"), (4096, "kgpm")]:
            self.assertEqual(loggen.counter_word(n), want, n)


class Shapes(unittest.TestCase):
    def test_about_forty_to_sixty_shapes(self):
        self.assertTrue(40 <= len(loggen.ALL_SHAPES) <= 60, len(loggen.ALL_SHAPES))

    def test_all_expected_templates_are_distinct(self):
        seen = {}
        for s in loggen.ALL_SHAPES:
            for t in s.templates():
                self.assertNotIn(t, seen, "%s and %s" % (s.name, seen.get(t)))
                seen[t] = s.name

    def test_duplicate_templates_are_refused_at_startup(self):
        a = loggen.Shape("a", 1, "INFO:1", "same {x}", "same", vocab=(("x", ("1", "2")),))
        b = loggen.Shape("b", 1, "INFO:1", "other", "same")
        with self.assertRaises(ValueError):
            loggen.check_templates([a, b])
        # ... and a vocabulary that makes two combinations collapse is refused too.
        c = loggen.Shape("c", 1, "INFO:1", "x {v}", "x", vocab=(("v", ("p", "q")),))
        with self.assertRaises(ValueError):
            loggen.check_templates([c])

    def test_hand_written_templates(self):
        # Written from section 4 by hand.
        r = loggen.SplitMix64(1)
        s = loggen.SHAPE_BY_NAME["web.request"]
        level, msg, tpl = s.draw(r)
        self.assertIn(level, ("INFO", "DEBUG", "WARN"))
        self.assertRegex(msg, r"\A(GET|POST|PUT|DELETE) /api/v[12]/[a-z]+/\d+(/[a-z]+)? \d{3} \d+ms\Z")
        self.assertRegex(tpl, r"\A(GET|POST|PUT|DELETE) <PATH> <NUM> <NUM>ms\Z")
        self.assertEqual(tpl.split(" ")[0], msg.split(" ")[0])

    def test_vocabulary_has_no_digits(self):
        # A digit in a vocabulary word would be rewritten and make the template depend on the draw.
        for s in loggen.ALL_SHAPES:
            for _, values in s.vocab:
                for v in values:
                    self.assertFalse(re.search(r"[0-9]", v), (s.name, v))

    def test_bad_utf8_shape_has_exactly_the_four_bytes(self):
        s = loggen.SHAPE_BY_NAME["bad.utf8"]
        got = sorted(t.encode("utf-8", "surrogateescape") for t in s.templates())
        self.assertEqual(len(got), 4)
        self.assertEqual(sorted(t[t.index(b"byte ") + 5] for t in got), [0x80, 0xC3, 0xFE, 0xFF])


class Determinism(unittest.TestCase):
    def test_same_arguments_same_bytes(self):
        a, ma = gen(7)
        b, mb = gen(7)
        self.assertEqual((a, ma), (b, mb))

    def test_different_seed_differs(self):
        self.assertNotEqual(gen(1)[0], gen(2)[0])

    def test_flags_change_the_output(self):
        base = gen(5)[0]
        self.assertNotEqual(base, gen(5, clean=True)[0])
        self.assertNotEqual(base, gen(5, no_final_newline=True)[0])

    def test_pinned_hashes(self):
        # A regression pin only (the generator wrote these): any accidental change is noticed.
        self.assertEqual(hashlib.sha256(gen(42)[0]).hexdigest(), PIN_TINY)
        self.assertEqual(hashlib.sha256(gen(42, 10_000_000)[0]).hexdigest(), PIN_SMALL)

    def test_no_dependence_on_hash_seed_or_time_zone(self):
        digests = set()
        for hashseed, tz in [("0", "UTC"), ("1", "Asia/Tokyo"), ("12345", "America/Los_Angeles")]:
            env = dict(os.environ, PYTHONPATH=str(PYDIR), PYTHONHASHSEED=hashseed, TZ=tz)
            code = ("import io,hashlib;from sawlog_ref import loggen;o=io.BytesIO();"
                    "loggen.generate(42,100000,o);print(hashlib.sha256(o.getvalue()).hexdigest())")
            r = subprocess.run([sys.executable, "-c", code], capture_output=True, env=env, text=True)
            self.assertEqual(r.returncode, 0, r.stderr)
            digests.add(r.stdout.strip())
        self.assertEqual(digests, {PIN_TINY})


class ClockTest(unittest.TestCase):
    def test_stamp_and_rollover(self):
        # By hand: 3,723,004 ms is 1 h, 2 min, 3 s and 4 ms.
        c = loggen.Clock()
        self.assertEqual(c.stamp(), "2026-03-01T00:00:00.000Z")
        c.advance(3_723_004)
        self.assertEqual(c.stamp(), "2026-03-01T01:02:03.004Z")
        c.advance(86_400_000 - 3_723_004 - 1)  # one millisecond before midnight
        self.assertEqual(c.stamp(), "2026-03-01T23:59:59.999Z")
        c.advance(1)
        self.assertEqual(c.stamp(), "2026-03-02T00:00:00.000Z")
        c.advance(2 * 86_400_000 + 5)  # two days and 5 ms: past the end of the month's 31 days later
        self.assertEqual(c.stamp(), "2026-03-04T00:00:00.005Z")
        c = loggen.Clock()
        c.advance(31 * 86_400_000)
        self.assertEqual(c.stamp(), "2026-04-01T00:00:00.000Z")
        c.advance(365 * 86_400_000)
        self.assertEqual(c.stamp(), "2027-04-01T00:00:00.000Z")


class Size(unittest.TestCase):
    def test_target_hit_exactly_stops(self):
        g = loggen.Generator(1, TINY, io.BytesIO())
        g.bytes = TINY - 5
        with self.assertRaises(loggen.Stop):
            g._write(b"abcd")  # 4 bytes and the LF end exactly on the target
        g = loggen.Generator(1, TINY, io.BytesIO())
        g.bytes = TINY - 6
        g._write(b"abcd")  # one byte short: carry on
        self.assertEqual(g.bytes, TINY - 1)

    def test_seed_must_fit_64_bits(self):
        loggen.generate(2**64 - 1, TINY, io.BytesIO())
        loggen.generate(0, TINY, io.BytesIO())
        for seed in (-1, 2**64):
            with self.assertRaises(ValueError):
                loggen.generate(seed, TINY, io.BytesIO())

    def test_too_small_is_refused(self):
        with self.assertRaises(ValueError):
            loggen.generate(1, TINY - 1, io.BytesIO())

    def test_crlf_counts_both_bytes(self):
        g = loggen.Generator(1, TINY, io.BytesIO())
        g.force_cr = True
        g._write(b"abc")
        self.assertEqual((g.bytes, g.messy["crlf"], bytes(g.buf)), (5, 1, b"abc\r\n"))
        self.assertFalse(g.force_cr)

    def test_long_line_never_takes_a_cr(self):
        g = loggen.Generator(1, TINY, io.BytesIO())
        g.force_cr = True
        g.make_long_line()
        self.assertTrue(bytes(g.buf).endswith(b"\n") and not bytes(g.buf).endswith(b"\r\n"))
        self.assertTrue(g.force_cr)  # still waiting for a line that may carry it

    def test_scheduled_events_run_at_the_first_line_boundary_at_or_after_their_offset(self):
        # No ordinary line (background or extra) may start at or after an offset and before its event.
        class Watch(loggen.Generator):
            def __init__(self, *a, **k):
                super().__init__(*a, **k)
                self.in_event = False
                self.late_ordinary = []

            def note(self):
                if not self.in_event and self.schedule and self.bytes >= self.schedule[0][0]:
                    self.late_ordinary.append((self.bytes, self.schedule[0]))

            def run_event(self, kind):
                self.in_event = True
                try:
                    super().run_event(kind)
                finally:
                    self.in_event = False

        for name in ("background", "blank", "truncated", "invalid_utf8", "one_off", "episode"):
            def wrap(f):
                def w(self, *a, **k):
                    self.note()
                    return f(self, *a, **k)
                return w
            setattr(Watch, name, wrap(getattr(loggen.Generator, name)))
        bad = []
        for size, seeds in ((TINY, range(1, 25)), (1_000_000, range(1, 4))):
            for seed in seeds:
                g = Watch(seed, size, io.BytesIO())
                g.run()
                bad += [(seed, size, x) for x in g.late_ordinary]
        self.assertEqual(bad, [])

    def test_step_ends_when_an_extra_crosses_a_scheduled_offset(self):
        # Force each kind of extra to fire in the same step (a stub PRNG: draws equal to the "one in N" of the extra give
        # 0, all others give n - 1), put the file one byte before an offset, and require the step to stop after the first extra.
        class Stub:
            def __init__(self, zero):
                self.zero = zero

            def below(self, n):
                return 0 if n in self.zero or n == 1 else n - 1

        def stepped(zero, clean):
            g = loggen.Generator(1, TINY, io.BytesIO(), clean=clean)
            g.rng = Stub(zero)
            g.schedule = [(TINY // 2, "crlf")]
            g.bytes = TINY // 2 - 1
            g.step()
            return g
        g = stepped({loggen.ONE_IN["blank"], loggen.ONE_IN["truncated"], loggen.ONE_IN["invalid_utf8"], loggen.ONE_IN["one_off"],
                     loggen.ONE_IN["episode"]}, clean=False)
        self.assertEqual((g.line, g.messy["blank"], g.schedule), (1, 1, [(TINY // 2, "crlf")]))
        g = stepped({loggen.ONE_IN["one_off"], loggen.ONE_IN["episode"]}, clean=True)
        self.assertEqual((g.line, len(g.one_offs)), (1, 1))
        g = stepped({loggen.ONE_IN["episode"]}, clean=True)
        self.assertEqual(sum(g.episodes.values()), 1)
        self.assertEqual(g.messy["blank"] + len(g.one_offs), 0)
        # With nothing crossing the offset the event runs first.
        g = loggen.Generator(1, TINY, io.BytesIO())
        g.schedule = [(TINY // 2, "crlf")]
        g.bytes = TINY // 2
        g.step()
        self.assertEqual((g.schedule, g.force_cr, g.line), ([], True, 0))

    def test_schedule_offsets(self):
        for size in (TINY, 123_457, 5_000_000):
            for seed in (1, 2, 3, 4):
                sched = loggen.Generator(seed, size, io.BytesIO()).schedule
                offs = [o for o, _ in sched]
                self.assertEqual(offs, sorted(offs))
                kinds = [k for _, k in sched]
                self.assertEqual(kinds.count("late"), 1)
                self.assertEqual(sched[-1], (size * 97 // 100, "late"))
                self.assertEqual(kinds.count("long_line"), 1)
                long_at = offs[kinds.index("long_line")]
                self.assertTrue(size * 20 // 100 <= long_at < size * 40 // 100, (size, seed, long_at))
                rest = [o for o, k in sched if k not in ("late", "long_line")]
                self.assertEqual(len(rest), 6 + 3 + 4)  # six episodes, three one-offs, four messy kinds
                self.assertGreaterEqual(rest[0], size * 5 // 100)
                self.assertLessEqual(rest[-1], size * 90 // 100)
                gaps = [b - a for a, b in zip(rest, rest[1:], strict=False)]
                self.assertLessEqual(max(gaps) - min(gaps), 1)  # evenly spread (integer rounding)
                # Thirteen events share the 85% from 5% to 90%, so one gap is a thirteenth of it.
                self.assertLessEqual(abs(gaps[0] * 13 - size * 85 // 100), 13)
                self.assertEqual(sorted(k for k in kinds if k not in ("late", "long_line")),
                                 sorted(["build_failure", "test_failure", "refused", "timeout", "out_of_memory", "crash",
                                         "one_off", "one_off", "one_off", "blank", "truncated", "crlf", "invalid_utf8"]))
                clean = loggen.Generator(seed, size, io.BytesIO(), clean=True).schedule
                self.assertEqual(sorted(k for _, k in clean),
                                 sorted(["build_failure", "test_failure", "refused", "timeout", "out_of_memory", "crash",
                                         "one_off", "one_off", "one_off", "late"]))

    def test_order_of_the_scheduled_kinds_depends_on_the_seed(self):
        orders = {tuple(k for _, k in loggen.Generator(seed, TINY, io.BytesIO()).schedule) for seed in range(1, 9)}
        self.assertGreaterEqual(len(orders), 6)

    def test_long_line_has_the_exact_length_for_any_seed_and_size(self):
        # Not every seed trips an off-by-one at the end of the last word, so try many.
        for size, seeds in ((TINY, 30), (150_001, 30), (777_777, 30), (13_107_199, 3), (13_107_200, 3), (90_000_000, 3)):
            want = min(max(size // 100, 4096), 131072)  # 13,107,200 is where size / 100 reaches 131072
            for seed in range(seeds):
                g = loggen.Generator(seed, size, io.BytesIO())
                g.make_long_line()
                line = bytes(g.buf)[:-1]
                self.assertEqual(len(line), want, (size, seed))
                self.assertEqual(g.long_line["length"], want)

    def test_long_line_is_placed_over_the_whole_20_to_40_range(self):
        starts = []
        for seed in range(1, 41):
            data, m = gen(seed)
            n = m["long_line"]["line"]
            starts.append(sum(len(p) + 1 for p in data.split(b"\n")[: n - 1]))
        self.assertGreaterEqual(min(starts), TINY * 20 // 100)
        self.assertLess(max(starts), TINY * 40 // 100 + 3000)
        self.assertLess(min(starts), TINY * 25 // 100)
        self.assertGreater(max(starts), TINY * 35 // 100)


    def test_stops_at_the_first_line_boundary_at_or_after_the_target(self):
        for seed in (1, 2, 3):
            for size in (TINY, 123_457):
                data, m = gen(seed, size)
                last = data[:-1].rsplit(b"\n", 1)[-1] + b"\n"
                self.assertGreaterEqual(len(data), size)
                self.assertLess(len(data) - len(last), size)
                self.assertEqual(m["totals"]["bytes"], len(data))

    def test_no_final_newline_measures_before_the_drop(self):
        data, m = gen(5, no_final_newline=True)
        full, _ = gen(5)
        self.assertFalse(data.endswith(b"\n"))
        self.assertEqual(data, full[:-1])
        self.assertEqual(m["totals"]["bytes"], len(full) - 1)

    def test_blank_is_never_the_last_line_without_final_newline(self):
        # Dropping the LF of a last blank line would delete the line from the file.
        g = loggen.Generator(1, TINY, io.BytesIO(), clean=False, no_final_newline=True)
        g.bytes = TINY - 1
        g.blank()
        self.assertEqual(g.line, 0)
        g = loggen.Generator(1, TINY, io.BytesIO(), clean=False, no_final_newline=False)
        g.bytes = TINY - 1
        with self.assertRaises(loggen.Stop):
            g.blank()
        self.assertEqual(g.line, 1)


class Flush(unittest.TestCase):
    def test_output_does_not_depend_on_the_flush_size(self):
        want = gen(11)[0]
        for at in (1, 1000, 4096):
            old, loggen.FLUSH_AT = loggen.FLUSH_AT, at
            try:
                self.assertEqual(gen(11)[0], want, at)
                self.assertEqual(gen(11, no_final_newline=True)[0], want[:-1], at)
            finally:
                loggen.FLUSH_AT = old


class Weights(unittest.TestCase):
    def test_levels_follow_their_weights(self):
        r = loggen.SplitMix64(5)
        s = loggen.Shape("w", 1, "INFO:3,WARN:1,ERROR:0", "x", "x")
        got = {}
        for _ in range(8000):
            lv = s.draw(r)[0]
            got[lv] = got.get(lv, 0) + 1
        self.assertEqual(sorted(got), ["INFO", "WARN"])
        self.assertTrue(5700 <= got["INFO"] <= 6300, got)  # 3/4 of 8000, more than 5 sigma either way

    def test_background_shapes_follow_their_weights(self):
        # Share of each background shape among the background lines of a 3 MB file, against weight / total weight.
        data, m = gen(21, 3_000_000)
        owner = {t: s for s in loggen.BACKGROUND for t in s.templates()}
        counts = {}
        for t in m["templates"]:
            s = owner.get(t["template"])
            if s:
                counts[s.name] = counts.get(s.name, 0) + t["count"]
        total, wsum = sum(counts.values()), sum(s.weight for s in loggen.BACKGROUND)
        for s in loggen.BACKGROUND:
            want = total * s.weight / wsum
            if want >= 300:
                self.assertTrue(0.8 * want <= counts[s.name] <= 1.2 * want, (s.name, want, counts[s.name]))
        self.assertEqual(set(counts), {s.name for s in loggen.BACKGROUND})


class Structure(unittest.TestCase):
    def setUp(self):
        self.data, self.m = gen(42)
        self.lines = lines_of(self.data)

    def test_unparsed_samples_are_the_first_five_unparsed_lines(self):
        want = [{"line": n + 1, "text": x.decode()} for n, x in enumerate(self.lines) if classify(x) == "unparsed"][:5]
        self.assertEqual(len(want), 5)
        self.assertEqual(self.m["unparsed_samples"], want)

    def test_totals_recounted_from_the_bytes(self):
        kinds = [classify(x) for x in self.lines]
        t = self.m["totals"]
        self.assertEqual(t["lines"], len(self.lines))
        self.assertEqual(t["blank"], kinds.count("blank"))
        self.assertEqual(t["unparsed"], kinds.count("unparsed"))
        self.assertEqual(t["parsed"], kinds.count("parsed"))
        self.assertEqual(t["lines"], t["parsed"] + t["unparsed"] + t["blank"])
        self.assertEqual(t["bytes"], len(self.data))

    def test_only_the_four_bad_bytes_are_non_ascii(self):
        self.assertEqual(set(b for b in self.data if b >= 0x80) - {0x80, 0xC3, 0xFE, 0xFF}, set())
        self.assertTrue(set(b for b in self.data if b >= 0x80))

    def test_unparsed_lines_are_cut_stamps_or_indented_continuations(self):
        cuts, cont = [], 0
        for x in self.lines:
            if classify(x) != "unparsed":
                continue
            if x.startswith(b"    "):
                cont += 1
            else:
                cuts.append(x)
        # A cut line is the start of a line, always inside its 24-byte timestamp (section 6).
        for x in cuts:
            self.assertIn(len(x), (5, 17, 23, 24))
            self.assertRegex(x.decode(), r"\A[0-9T:.Z-]+\Z")
        self.assertEqual(self.m["messy"]["truncated"], len(cuts))
        self.assertEqual(self.m["totals"]["unparsed"], len(cuts) + cont)

    def test_every_cut_offset_and_every_bad_byte_is_drawn(self):
        cuts, bad = set(), set()
        for seed in range(1, 13):
            for x in lines_of(gen(seed)[0]):
                if classify(x) == "unparsed" and not x.startswith(b" "):
                    cuts.add(len(x))
                bad.update(re.findall(rb"[\x80\xc3\xfe\xff]", x))
        self.assertEqual(sorted(cuts), [5, 17, 23, 24])
        self.assertEqual(sorted(bad), [b"\x80", b"\xc3", b"\xfe", b"\xff"])

    def test_ip_addresses_look_like_ip_addresses(self):
        found = re.findall(rb"(?<![0-9.])([0-9]+)\.([0-9]+)\.([0-9]+)\.([0-9]+)(?![0-9.])", self.data)
        self.assertGreater(len(found), 50)
        for octets in found:
            self.assertTrue(all(int(o) <= 255 for o in octets), octets)

    def test_manifest_records_its_parameters(self):
        _, m = gen(9, 150_001, clean=True, no_final_newline=True)
        self.assertEqual(m["params"], {"clean": True, "no_final_newline": True, "seed": 9, "size": 150_001})
        self.assertEqual(self.m["params"], {"clean": False, "no_final_newline": False, "seed": 42, "size": TINY})
        self.assertEqual(m["format_version"], 1)

    def test_messy_counts_recounted(self):
        raw = self.data.split(b"\n")
        crlf = sum(1 for p in raw if p.endswith(b"\r"))
        self.assertEqual(self.m["messy"]["crlf"], crlf)
        self.assertEqual(self.m["messy"]["blank"], sum(1 for x in self.lines if not x))
        bad = sum(1 for x in self.lines if re.search(rb"[\x80\xc3\xfe\xff]", x))
        self.assertEqual(self.m["messy"]["invalid_utf8"], bad)

    def test_crlf_is_about_one_percent(self):
        crlf = lines = 0
        for seed in range(1, 9):
            data, m = gen(seed)
            crlf += m["messy"]["crlf"]
            lines += m["totals"]["lines"]
        self.assertTrue(0.004 <= crlf / lines <= 0.02, crlf / lines)

    def test_timestamps_start_fixed_and_never_go_back(self):
        stamps = [PARSED.match(x) and x[:24] for x in self.lines]
        stamps = [s for s in stamps if s]
        self.assertEqual(stamps, sorted(stamps))
        self.assertEqual(stamps[0][:11], b"2026-03-01T")
        for seed in (1, 2):
            first = [x for x in lines_of(gen(seed)[0]) if PARSED.match(x)][0][:24]
            self.assertEqual(first[:11], b"2026-03-01T")
        # Small random steps: 1275 lines span a few tens of seconds, and time does move.
        self.assertGreater(stamps[-1], stamps[0])
        self.assertLess(stamps[-1], b"2026-03-01T00:01:00.000Z")
        self.assertGreater(stamps[-1], b"2026-03-01T00:00:10.000Z")
        self.assertGreater(len(set(stamps)), len(stamps) * 9 // 10)

    def test_level_mix_is_mostly_info_and_debug(self):
        levels = {lv: 0 for lv in LEVELS}
        for t in self.m["templates"]:
            for lv, n in t["levels"].items():
                levels[lv] += n
        total = sum(levels.values())
        self.assertEqual(total, self.m["totals"]["parsed"])
        self.assertGreater((levels["INFO"] + levels["DEBUG"]) * 10, total * 7)
        self.assertGreater(levels["WARN"] + levels["ERROR"], 0)
        self.assertLess((levels["WARN"] + levels["ERROR"]) * 4, total)
        self.assertGreater(levels["FATAL"], 0)  # the crash and out-of-memory episodes


class Coverage(unittest.TestCase):
    """Even the tiny file contains every kind of event, for any seed (section 6)."""

    def test_every_event_kind_appears(self):
        for seed in range(1, 9):
            data, m = gen(seed)
            for k, n in m["episodes"].items():
                self.assertGreaterEqual(n, 1, (seed, k))
            self.assertEqual(sorted(m["episodes"]), ["build_failure", "crash", "out_of_memory",
                                                    "refused", "test_failure", "timeout"])
            for k, n in m["messy"].items():
                self.assertGreaterEqual(n, 1, (seed, k))
            self.assertEqual(sorted(m["messy"]), ["blank", "crlf", "invalid_utf8", "long_line", "truncated"])
            self.assertGreaterEqual(len(m["one_offs"]), 3, seed)
            self.assertGreaterEqual(m["late_phase"]["count"], 3, seed)

    def test_episode_markers_in_the_bytes(self):
        data, m = gen(3)
        ep = m["episodes"]
        self.assertEqual(data.count(b"build failed with exit code"), ep["build_failure"])
        self.assertEqual(data.count(b"test result: FAILED"), ep["test_failure"])
        # Two to five lines per refused or timeout episode.
        self.assertTrue(2 * ep["refused"] <= data.count(b"connection refused to") <= 5 * ep["refused"])
        self.assertTrue(2 * ep["timeout"] <= data.count(b"timeout after") <= 5 * ep["timeout"])
        self.assertEqual(data.count(b"out of memory"), ep["out_of_memory"])
        self.assertEqual(data.count(b"crash in thread"), ep["crash"])
        # The stack trace lines are indented, so they are unparsed, and a crash has several.
        self.assertGreaterEqual(data.count(b"\n    at "), 3 * ep["crash"])

    def test_episode_content_in_the_bytes(self):
        # Section 6: compiler errors with file, line and column, a flaky test that fails then passes on
        # retry, assertion failures with expected and actual values, a summary, an exit code.
        for seed in (3, 4, 5):
            data, m = gen(seed)
            ls = lines_of(data)
            ep = m["episodes"]
            msgs = [x[PARSED.match(x).end():].decode("utf-8", "surrogateescape") for x in ls if PARSED.match(x)]
            errors = [i for i, x in enumerate(msgs) if re.match(r"src/\w+\.rs:\d+:\d+: error: ", x)]
            self.assertTrue(2 * ep["build_failure"] <= len(errors) <= 4 * ep["build_failure"])
            for i in errors:  # each error points at its place
                self.assertRegex(msgs[i + 1], r"\A  --> src/\w+\.rs:\d+:\d+\Z")
            fails = [i for i, x in enumerate(msgs) if x.endswith(" ... FAILED")]
            self.assertTrue(ep["test_failure"] <= len(fails) <= 3 * ep["test_failure"])
            for i in fails:  # the failing test, then its assertion with expected and actual
                name = msgs[i].split(" ")[1]
                self.assertRegex(msgs[i + 1], r"\Aassertion failed in %s: expected \d+, actual \d+\Z" % re.escape(name))
            flaky = [i for i, x in enumerate(msgs) if " failed on attempt " in x and x.endswith(", retrying")]
            self.assertEqual(len(flaky), ep["test_failure"])
            for i in flaky:
                a = re.fullmatch(r"test (\S+) failed on attempt (\d+), retrying", msgs[i])
                b = re.fullmatch(r"test (\S+) passed on attempt (\d+)", msgs[i + 1])
                self.assertEqual((b.group(1), int(b.group(2))), (a.group(1), int(a.group(2)) + 1))
            self.assertEqual(sum(1 for x in msgs if x.startswith("running ") and x.endswith(" tests")), ep["test_failure"])
            recovered = sum(1 for x in msgs if re.fullmatch(r"service \w+ recovered after \d+ms", x))
            self.assertEqual(recovered, ep["refused"] + ep["timeout"] + ep["out_of_memory"] + ep["crash"])

    def test_scheduled_crlf_happens_without_the_random_rate(self):
        old = dict(loggen.ONE_IN)
        loggen.ONE_IN["crlf"] = 10**12
        try:
            data, m = gen(3)
        finally:
            loggen.ONE_IN.clear()
            loggen.ONE_IN.update(old)
        self.assertEqual(m["messy"]["crlf"], 1)
        self.assertEqual(data.count(b"\r\n"), 1)

    def test_clean_removes_exactly_the_messy_kinds(self):
        for seed in (1, 2, 3):
            data, m = gen(seed, clean=True)
            self.assertEqual(m["messy"], {"blank": 0, "crlf": 0, "invalid_utf8": 0, "long_line": 0, "truncated": 0})
            self.assertEqual(m["totals"]["blank"], 0)
            self.assertNotIn(b"\r", data)
            self.assertEqual([b for b in data if b >= 0x80], [])
            self.assertLess(max(len(x) for x in lines_of(data)), 1000)
            # Episodes, with the stack trace continuation lines, stay.
            for k, n in m["episodes"].items():
                self.assertGreaterEqual(n, 1, (seed, k))
            self.assertGreaterEqual(m["totals"]["unparsed"], 3)
            self.assertEqual(m["totals"]["unparsed"], sum(1 for x in lines_of(data) if classify(x) == "unparsed"))

    def test_long_line_length_and_place(self):
        for size in (TINY, 1_000_000):
            data, m = gen(4, size)
            want = min(max(size // 100, 4096), 131072)
            self.assertEqual(m["long_line"]["length"], want, size)
            ls = lines_of(data)
            n = m["long_line"]["line"]
            self.assertEqual(len(ls[n - 1]), want)
            self.assertEqual(max(len(x) for x in ls), want)
            self.assertEqual(sum(1 for x in ls if len(x) >= 4096), 1)
            start = sum(len(p) + 1 for p in data.split(b"\n")[: n - 1])
            self.assertGreaterEqual(start, size * 20 // 100)
            self.assertLess(start, size * 40 // 100 + 3000)
            # The body is letters g to p and spaces, behind a fixed prefix.
            self.assertTrue(PARSED.match(ls[n - 1]))
            self.assertRegex(ls[n - 1][ls[n - 1].index(b": ") + 2:].decode(), r"\A[g-p ]+\Z")

    def test_late_phase_starts_at_97_percent_and_never_before(self):
        for seed in (1, 2, 3):
            data, m = gen(seed)
            first = m["late_phase"]["first_line"]
            raw = data.split(b"\n")
            start = sum(len(p) + 1 for p in raw[: first - 1])
            # At the first line boundary at or after 97%, unless a random episode that began earlier is still running
            # (section 6: an event waits for the multi-line event it falls inside); test_scheduled_events_run_at_the_first_... covers that.
            self.assertGreaterEqual(start, TINY * 97 // 100)
            hits = [i + 1 for i, x in enumerate(lines_of(data)) if b"canary regression" in x]
            self.assertEqual(hits[0], first)
            self.assertEqual(len(hits), m["late_phase"]["count"])

    def test_late_phase_is_never_squeezed_out_by_random_episodes(self):
        # Random episodes may start anywhere, the late phase included, and a late event then waits for the episode to end.
        for seed in range(30):
            _, m = gen(seed)
            self.assertGreaterEqual(m["late_phase"]["count"], 3, seed)
            self.assertIn(m["late_phase"]["first_line"], m["new"], seed)

    def test_one_offs_are_letter_counters(self):
        phrases = [r"replay buffer holds unrecognised opcode word ([g-p]+)", r"maintenance hook recorded operator note ([g-p]+)",
                   r"legacy handler ([g-p]+) was invoked unexpectedly"]
        data, m = gen(6)
        ls = lines_of(data)
        self.assertEqual(m["one_offs"], sorted(m["one_offs"]))
        for i, n in enumerate(m["one_offs"]):
            x = ls[n - 1]
            self.assertTrue(PARSED.match(x), x)
            msg = x[30:].decode()  # after the timestamp, the space, WARN and the space
            hits = [re.fullmatch(p, msg) for p in phrases]
            hits = [h for h in hits if h]
            self.assertEqual(len(hits), 1, msg)
            self.assertEqual(hits[0].group(1), loggen.counter_word(i))  # the i-th one-off carries counter i
            self.assertEqual(re.findall(r"[0-9]", msg), [])
        # No other line has such a phrase.
        total = sum(1 for x in ls if any(re.search(p.encode(), x) for p in phrases))
        self.assertEqual(total, len(m["one_offs"]))


class Manifest(unittest.TestCase):
    def test_new_and_rare_boundaries(self):
        # `new`: first_line * 10 > lines * 9 (section 5), `rare`: count == 1.
        def manifest(lines, recs):
            g = loggen.Generator(1, TINY, io.BytesIO())
            g.line = lines
            g.templates = {b"t%d" % i: [c, f, "ts", f, "ts", {"INFO": c}] for i, (c, f) in enumerate(recs)}
            g.templates[loggen.LATE_TEMPLATE_BYTES] = [3, 1, "ts", 2, "ts", {"WARN": 3}]
            return g.manifest()
        m = manifest(10, [(1, 9), (2, 10), (1, 8), (3, 3), (2, 2)])
        self.assertEqual(m["new"], [10])  # 9 * 10 == 10 * 9 is not new
        self.assertEqual(m["rare"], [8, 9])
        m = manifest(20, [(1, 18), (1, 19), (2, 20)])
        self.assertEqual(m["new"], [19, 20])
        self.assertEqual(m["rare"], [18, 19])
        self.assertEqual([t["first_line"] for t in m["templates"]], [1, 20, 18, 19])  # count descending, then first line

    def test_random_extras_happen_on_top_of_the_schedule(self):
        # The schedule gives each messy kind and each episode once; more come from the per-line chances.
        tot = {"blank": 0, "truncated": 0, "invalid_utf8": 0}
        eps = 0
        for seed in range(1, 9):
            m = gen(seed)[1]
            for k in tot:
                tot[k] += m["messy"][k]
            eps += sum(m["episodes"].values())
        for k, v in tot.items():
            self.assertGreater(v, 8 + 3, k)
        self.assertGreater(eps, 6 * 8 + 8)
        # About 1 in 10,000 lines is a further one-off (3 are scheduled).
        extra = sum(len(gen(seed, 2_000_000)[1]["one_offs"]) - 3 for seed in (1, 2, 3))
        self.assertGreater(extra, 0)
        self.assertLess(extra, 3 * 4 * 5)


    def test_templates_sorted_like_the_report_and_consistent(self):
        _, m = gen(8)
        ts = m["templates"]
        self.assertEqual([(-t["count"], t["first_line"]) for t in ts],
                         sorted((-t["count"], t["first_line"]) for t in ts))
        self.assertEqual(m["templates_total"], len(ts))
        for t in ts:
            self.assertEqual(sum(t["levels"].values()), t["count"])
            self.assertLessEqual(t["first_line"], t["last_line"])
            self.assertLessEqual(t["first_ts"], t["last_ts"])
        n = m["totals"]["lines"]
        self.assertEqual(m["rare"], sorted(t["first_line"] for t in ts if t["count"] == 1))
        self.assertEqual(m["new"], sorted(t["first_line"] for t in ts if t["first_line"] * 10 > n * 9))
        self.assertEqual(sum(t["count"] for t in ts), m["totals"]["parsed"])

    def test_long_line_template_is_cut_at_256_bytes(self):
        _, m = gen(8)
        t = [x for x in m["templates"] if x["first_line"] == m["long_line"]["line"]][0]
        self.assertEqual(len(t["template"].encode("ascii")), 256)
        # It keeps its trailing space (section 5: a template is not stripped), a case no other shape has.
        self.assertTrue(t["template"].endswith(" ") and not t["template"].endswith("  "))

    def test_bytes_text_is_json_escaped_like_the_report(self):
        raw = loggen.manifest_bytes(gen(8)[1])
        self.assertTrue(raw.endswith(b"}\n"))
        self.assertTrue(all(b < 0x80 for b in raw))
        self.assertEqual(raw, (json.dumps(json.loads(raw), sort_keys=True, separators=(",", ":"),
                                          ensure_ascii=True) + "\n").encode())
        # The invalid bytes of the bad shape are written like the report writes them (section 5, point 4).
        self.assertRegex(raw.decode(), r"bad byte \\udc(80|c3|fe|ff) near offset")


class Cli(unittest.TestCase):
    def run_cli(self, *args):
        env = dict(os.environ, PYTHONPATH=str(PYDIR))
        return subprocess.run([sys.executable, "-m", "sawlog_ref.loggen", *args], capture_output=True, env=env)

    def test_writes_log_and_manifest_next_to_it(self):
        with tempfile.TemporaryDirectory() as d:
            out = Path(d) / "sub" / "t.log"
            r = self.run_cli("--seed", "42", "--size", "tiny", "--out", str(out))
            self.assertEqual((r.returncode, r.stdout, r.stderr), (0, b"", b""))
            self.assertEqual(out.read_bytes(), gen(42)[0])
            man = Path(str(out) + ".manifest.json")
            self.assertEqual(man.read_bytes(), loggen.manifest_bytes(gen(42)[1]))

    def test_flags(self):
        with tempfile.TemporaryDirectory() as d:
            out = Path(d) / "t.log"
            r = self.run_cli("--seed", "5", "--size", "100KB", "--out", str(out), "--clean", "--no-final-newline")
            self.assertEqual(r.returncode, 0, r.stderr)
            self.assertEqual(out.read_bytes(), gen(5, clean=True, no_final_newline=True)[0])

    def test_usage_errors_exit_2(self):
        with tempfile.TemporaryDirectory() as d:
            out = str(Path(d) / "t.log")
            for args in [("--seed", "1", "--size", "9", "--out", out), ("--seed", "x", "--size", "tiny", "--out", out), ("--seed", "-1", "--size", "tiny", "--out", out),
                         ("--size", "tiny", "--out", out), ("--seed", "1", "--size", "tiny"),
                         ("--seed", "1", "--size", "tiny", "--out", d)]:
                r = self.run_cli(*args)
                self.assertEqual(r.returncode, 2, args)
                self.assertEqual(r.stdout, b"")
                self.assertTrue(r.stderr, args)
            self.assertFalse(Path(out).exists())


PIN_TINY = "88ab1ebcd63a3127b3e92233c29bc24011daca1c411a81800eeac6eee43d3f3b"
PIN_SMALL = "6245379c3bd79d150d28e04d9fadc47979a066d25e093159738be2838cdd4876"

if __name__ == "__main__":
    unittest.main()
