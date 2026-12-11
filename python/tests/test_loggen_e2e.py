"""The generator's manifest against the analyzer's report (design doc sections 6 and 8, end to end).

The manifest was counted by the generator from hand-written expected templates, and never calls the
analyzer.  So when the two agree on the whole `templates` list, `rare`, `new` and `totals`, a wrong
normalizer rule, counter, sort or boundary shows up as a difference, and a wrong expected template
or counter in the generator does too.  A difference means one of the two is wrong: check which one
against the spec text by hand before changing either.
"""
import io
import json
import unittest

from sawlog_ref import analyzer, loggen

CONFIGS = [
    ("default", dict(seed=42, size=100_000)),
    ("clean", dict(seed=1, size=100_000, clean=True)),
    ("no final newline", dict(seed=2, size=100_000, no_final_newline=True)),
    ("clean, no final newline", dict(seed=5, size=100_000, clean=True, no_final_newline=True)),
    ("larger", dict(seed=3, size=400_000)),
]


def run(cfg, normalizer="scan"):
    cfg = dict(cfg)
    out = io.BytesIO()
    manifest = loggen.generate(cfg.pop("seed"), cfg.pop("size"), out, **cfg)
    data = out.getvalue()
    # Through the JSON text, as every consumer of the report sees it.
    report = json.loads(analyzer.report_bytes(data, normalizer))
    return data, manifest, report


class EndToEnd(unittest.TestCase):
    def check(self, name, cfg, normalizer="scan"):
        data, m, rep = run(cfg, normalizer)
        with self.subTest(name, normalizer=normalizer):
            self.assertEqual(rep["totals"], m["totals"])
            self.assertEqual(rep["templates_total"], m["templates_total"])
            self.assertEqual(rep["rare"], m["rare"])
            self.assertEqual(rep["new"], m["new"])
            self.assertEqual(len(rep["templates"]), len(m["templates"]))
            for got, want in zip(rep["templates"], m["templates"], strict=True):
                self.assertEqual(got, want)
            self.assertEqual(rep["levels"], self.levels(m))
            self.assertEqual(rep["unparsed_samples"], m["unparsed_samples"])
            # Timestamps never go back in a generated file, so first and last in file order are the min and the max.
            self.assertEqual(rep["time"], {"first": min(t["first_ts"] for t in m["templates"]),
                                           "last": max(t["last_ts"] for t in m["templates"])})
            self.assertEqual(rep["totals"]["bytes"], len(data))
            t = rep["totals"]
            self.assertEqual(t["lines"], t["parsed"] + t["unparsed"] + t["blank"])
            # What was injected is found.
            by_line = {x["first_line"]: x for x in rep["templates"]}
            for n in m["one_offs"]:
                self.assertIn(n, rep["rare"])
                self.assertEqual(by_line[n]["count"], 1)
            self.assertIn(m["late_phase"]["first_line"], rep["new"])
            late = [x for x in rep["templates"] if x["template"] == m["late_phase"]["template"]]
            self.assertEqual([x["count"] for x in late], [m["late_phase"]["count"]])
            self.assertEqual(late[0]["first_line"], m["late_phase"]["first_line"])
            if m["long_line"]:
                self.assertEqual(len(by_line[m["long_line"]["line"]]["template"]), 256)

    @staticmethod
    def levels(m):
        out = dict.fromkeys(("DEBUG", "ERROR", "FATAL", "INFO", "TRACE", "WARN"), 0)
        for t in m["templates"]:
            for lv, n in t["levels"].items():
                out[lv] += n
        return out

    def test_report_equals_manifest_scan(self):
        for name, cfg in CONFIGS:
            self.check(name, cfg)

    def test_report_equals_manifest_re(self):
        for name, cfg in CONFIGS[:2]:
            self.check(name, cfg, "re")

    def test_many_seeds(self):
        for seed in range(100, 112):
            self.check("seed %d" % seed, dict(seed=seed, size=100_000))


class EveryShape(unittest.TestCase):
    """Each shape's message, with many draws of its variable fields, normalizes to its template."""

    def test_messages_normalize_to_the_expected_template(self):
        r = loggen.SplitMix64(2024)
        for shape in loggen.ALL_SHAPES:
            for _ in range(150):
                _, msg, tpl = shape.draw(r)
                raw = msg.encode("utf-8", "surrogateescape")
                want = tpl.encode("utf-8", "surrogateescape")
                for name, norm in analyzer.NORMALIZERS.items():
                    self.assertEqual(analyzer.cut_template(norm(raw)), want, (shape.name, name, msg))

    def test_every_vocabulary_combination_is_reached(self):
        r = loggen.SplitMix64(7)
        for shape in loggen.ALL_SHAPES:
            seen = set()
            for _ in range(1500):
                seen.add(shape.draw(r)[2])
            self.assertEqual(seen, set(shape.templates()), shape.name)


if __name__ == "__main__":
    unittest.main()
