"""The record and the Markdown table (design doc step 2, section 5).  Numbers are hand-computed."""
import json
import os
import unittest

from sawlog_bench import record, stats

from tests import mutation_check as mc

SKIP = unittest.skipIf(os.environ.get(mc.IN_MUTATION_RUN), "inside a mutation run")


def impl_entry(name, klass, times, checked=True, ok=True, rss=31_000_000, cpu=2.0, skipped=None, exact=True):
    if skipped:
        return {"name": name, "class": klass, "answer_checked": checked, "skipped": skipped}
    s = stats.summarize(times)
    return {"name": name, "class": klass, "answer_checked": checked, "runs": len(times), "wall_times": times,
            "stats": s, "cpu_seconds": cpu, "peak_rss_bytes": rss, "rss_floor_bytes": 20_000_000, "rss_exact": exact, "startup_seconds": 0.05,
            "report_sha256": "ab" * 32 if checked else None, "answer_ok": ok if checked else None,
            "mb_per_s": stats.mb_per_s(10_000_000, s["median"])}


def sample_record(kind="smoke", impls=None):
    machine = {"cpu_model": "Fancy CPU", "cores": 4, "platform": "Linux-6", "virtualization_markers": []}
    code = {"commit": "0123456789abcdef", "dirty": False}
    return {
        "schema_version": 1, "kind": kind, "started_utc": "2026-12-11T10:00:00Z", "finished_utc": "2026-12-11T10:05:00Z",
        "banner": record.banner(kind, machine, code), "code": code, "machine": machine,
        "params": {"sizes": ["small"], "seed": 42, "note": None},
        "failures": [],
        "inputs": [{"name": "gen-42-small.log", "bytes": 10_000_000, "sha256": "cd" * 32, "seed": 42, "size": "small",
                    "flags": {"clean": False, "no_final_newline": False}}],
        "results": [{"input": "gen-42-small.log", "impls": impls if impls is not None else [
            impl_entry("py-scan", "same-task", [2.0, 2.0, 2.0, 2.0, 2.0]),
            impl_entry("py-re", "same-task", [0.5, 0.5, 0.5, 0.5, 0.75]),
            impl_entry("wc-l", "floor", [0.01], checked=False),
            impl_entry("rg-count", "floor", [], skipped="not installed"),
        ]}],
    }


@SKIP
class BannerTests(unittest.TestCase):
    def test_smoke_banner_text(self):
        self.assertEqual(record.banner("smoke", {}, {}),
                         "SMOKE TEST: timings from an unverified environment, one-off numbers. Not a benchmark. Do not quote.")

    def test_published_banner_names_the_machine_and_commit(self):
        m = {"cpu_model": "Apple M3", "cores": 12, "platform": "macOS-15"}
        self.assertEqual(record.banner("published", m, {"commit": "0123456789abcdef"}),
                         "PUBLISHED BENCHMARK: Apple M3, 12 cores, macOS-15; commit 0123456789ab, clean tree, answers verified on every run.")

    def test_an_unknown_kind_is_an_error(self):
        with self.assertRaises(ValueError):
            record.banner("benchmark", {}, {})


@SKIP
class MarkdownTests(unittest.TestCase):
    def table(self, rec):
        return record.render_markdown(rec).split("\n")

    def test_banner_top_and_bottom(self):
        for kind in ("smoke", "published"):
            rec = sample_record(kind)
            lines = record.render_markdown(rec).rstrip("\n").split("\n")
            self.assertEqual(lines[0], "# " + rec["banner"])
            self.assertEqual(lines[-1], rec["banner"])

    def test_rows_with_hand_computed_ratios(self):
        lines = self.table(sample_record())
        self.assertIn("|---|---|---|---|---|---|---|---|---|---|---|---|", lines)
        scan = next(ln for ln in lines if ln.startswith("| py-scan "))
        re_ = next(ln for ln in lines if ln.startswith("| py-re "))
        wc = next(ln for ln in lines if ln.startswith("| wc-l "))
        # median 2.0, min 2.0, cv 0, 10 MB / 2 s = 5.0 MB/s, 31 MB, cpu 2.00, ref 1.00x, best (0.5 / 2.0) = 0.25x
        self.assertEqual(scan, "| py-scan | same-task | 5 | 2.000 | 2.000 | 0.0% | 5.0 | 31.0 | 2.00 | 1.00x | 0.25x |  |")
        # values 0.5 x4 and 0.75: mean 0.55, sum of squares 4*0.05**2 + 0.2**2 = 0.05, sample variance 0.0125,
        # cv = sqrt(0.0125) / 0.55 = 20.3%; median 0.5 gives 2.0 / 0.5 = 4.00x vs ref and 1.00x vs best
        self.assertEqual(stats.summarize([0.5, 0.5, 0.5, 0.5, 0.75])["median"], 0.5)
        self.assertEqual(re_, "| py-re | same-task | 5 | 0.500 | 0.500 | 20.3% | 20.0 | 31.0 | 2.00 | 4.00x | 1.00x | noisy |")
        # a floor: 2.0 / 0.01 = 200.00x ref, 50.00x best, one run, not answer-checked
        self.assertIn("| wc-l | floor | 1 | 0.010 | 0.010 | 0.0% | 1000.0 |", wc)
        self.assertTrue(wc.endswith("| 200.00x | 50.00x | runs: 1, not answer-checked |"), wc)

    def test_a_memory_reading_at_the_harness_floor_is_an_upper_bound(self):
        rec = sample_record(impls=[impl_entry("py-scan", "same-task", [2.0], rss=20_000_000, exact=False)])
        row = next(ln for ln in self.table(rec) if ln.startswith("| py-scan "))
        self.assertIn("| <=20.0 |", row)
        rec = sample_record(impls=[impl_entry("py-scan", "same-task", [2.0], rss=20_000_000)])
        self.assertIn("| 20.0 |", next(ln for ln in self.table(rec) if ln.startswith("| py-scan ")))

    def test_skipped_baselines_are_listed_not_tabled(self):
        lines = self.table(sample_record())
        self.assertFalse(any(ln.startswith("| rg-count") for ln in lines))
        self.assertIn("Skipped: rg-count (not installed)", lines)

    def test_a_wrong_answer_has_no_numbers(self):
        rec = sample_record(impls=[impl_entry("py-scan", "same-task", [2.0]), impl_entry("bad", "same-task", [1.0], ok=False)])
        bad = next(ln for ln in self.table(rec) if ln.startswith("| bad "))
        self.assertEqual(bad, "| bad | same-task | 1 | WRONG ANSWER | - | - | - | - | - | - | - | WRONG ANSWER |")

    def test_nothing_is_compared_with_a_reference_whose_own_answer_was_wrong(self):
        rec = sample_record(impls=[impl_entry("py-scan", "same-task", [2.0], ok=False), impl_entry("py-re", "same-task", [0.5])])
        re_ = next(ln for ln in self.table(rec) if ln.startswith("| py-re "))
        self.assertIn("| - | 1.00x |", re_)

    def test_a_reference_that_failed_leaves_no_reference_for_the_others(self):
        failed = {"name": "bad", "class": "same-task", "answer_checked": True, "skipped": "failed: exit code 7", "failed": True}
        rec = sample_record(impls=[failed, impl_entry("py-re", "same-task", [0.5])])
        re_ = next(ln for ln in self.table(rec) if ln.startswith("| py-re "))
        self.assertIn("| - | 1.00x |", re_)

    def test_a_wrong_answer_is_not_the_fastest(self):
        rec = sample_record(impls=[impl_entry("py-scan", "same-task", [2.0]), impl_entry("bad", "same-task", [0.001], ok=False)])
        scan = next(ln for ln in self.table(rec) if ln.startswith("| py-scan "))
        self.assertIn("| 1.00x | 1.00x |", scan)

    def test_the_header_line_and_machine_line(self):
        text = record.render_markdown(sample_record())
        self.assertIn("| implementation | class | runs | median s | min s | CV | MB/s | peak MB | CPU s | speed vs ref | speed vs best same-task | flags |", text)
        self.assertIn("Machine: Fancy CPU, 4 cores, Linux-6", text)
        self.assertIn("Commit: 0123456789ab", text)
        self.assertIn("## gen-42-small.log (10000000 bytes)", text)


@SKIP
class RecordTests(unittest.TestCase):
    def test_json_is_canonical_and_round_trips(self):
        rec = sample_record()
        data = record.to_json_bytes(rec)
        self.assertEqual(json.loads(data), rec)
        self.assertTrue(data.endswith(b"\n"))
        self.assertEqual(data, json.dumps(rec, sort_keys=True, indent=1).encode() + b"\n")

    def test_schema_keys_and_types(self):
        rec = sample_record()
        self.assertEqual(record.validate(rec), [])
        for key in list(rec):
            broken = {k: v for k, v in rec.items() if k != key}
            self.assertEqual(record.validate(broken), ["missing key %s" % key])
        self.assertEqual(record.validate(dict(rec, kind="fast")), ["kind must be smoke or published"])
        self.assertEqual(record.validate(dict(rec, schema_version=2)), ["schema_version must be 1"])
        self.assertIn("banner does not match the kind", record.validate(dict(rec, banner="x")))

    def test_schema_types_and_entry_keys_are_pinned(self):
        rec = sample_record()
        self.assertEqual(record.validate(rec), [])
        for key, bad in (("inputs", {}), ("results", "x"), ("params", []), ("machine", None), ("failures", {})):
            with self.subTest(key=key):
                self.assertEqual(record.validate(dict(rec, **{key: bad})), ["%s has the wrong type" % key])
        broken = json.loads(json.dumps(rec))
        del broken["results"][0]["impls"][0]["wall_times"]
        self.assertEqual(record.validate(broken), ["result gen-42-small.log, py-scan: missing wall_times"])
        broken = json.loads(json.dumps(rec))
        del broken["results"][0]["impls"][3]["skipped"]
        self.assertEqual(record.validate(broken), ["result gen-42-small.log, rg-count: missing runs"])
        broken = json.loads(json.dumps(rec))
        del broken["inputs"][0]["flags"]
        self.assertEqual(record.validate(broken), ["input gen-42-small.log: missing flags"])

    def test_file_stem_uses_utc_time_kind_and_machine_params_id(self):
        rec = sample_record()
        stem = record.file_stem(rec)
        ident = record.run_id(rec)
        self.assertEqual(stem, "20261211T100000Z-smoke-" + ident)
        self.assertEqual(len(ident), 8)
        import hashlib
        want = hashlib.sha256(json.dumps({"machine": rec["machine"], "params": rec["params"]}, sort_keys=True,
                                         separators=(",", ":")).encode()).hexdigest()[:8]
        self.assertEqual(ident, want)
        rec2 = sample_record()
        rec2["params"]["seed"] = 43
        self.assertNotEqual(record.run_id(rec2), ident)
        rec3 = sample_record()
        rec3["machine"].update(cores=8)
        self.assertNotEqual(record.run_id(rec3), ident)
        # two runs of the same setup differ in load, and must still sort together
        rec4 = sample_record()
        rec4["machine"].update(load_before=[0.1, 0.1, 0.1], load_after=[2.0, 2.0, 2.0])
        rec5 = sample_record()
        rec5["machine"].update(load_before=[5.0, 5.0, 5.0], load_after=None)
        self.assertEqual(record.run_id(rec4), ident)
        self.assertEqual(record.run_id(rec5), ident)
