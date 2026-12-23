"""Implementation and baseline definitions, and the generated-input suites (design doc step 2, sections 2, 3.1, 4.3)."""
import dataclasses
import os
import shlex
import shutil
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path

from sawlog_bench import impls, runner, suite

from tests import mutation_check as mc

SKIP = unittest.skipIf(os.environ.get(mc.IN_MUTATION_RUN), "inside a mutation run")
PYDIR = Path(__file__).resolve().parent.parent


@SKIP
class ImplTests(unittest.TestCase):
    def test_parse_name_equals_template(self):
        i = impls.parse_impl("rust=target/release/sawlog report {input}")
        self.assertEqual((i.name, i.klass, i.answer_checked), ("rust", "same-task", True))
        self.assertEqual(i.template, ["target/release/sawlog", "report", "{input}"])

    def test_bad_specs(self):
        for bad in ("", "noequals", "=x {input}", "x=", "x=prog without placeholder", "bad name=p {input}", "x=unterminated 'q {input}"):
            with self.subTest(bad=bad), self.assertRaises(ValueError):
                impls.parse_impl(bad)

    def test_expand_replaces_placeholders_without_a_shell(self):
        i = impls.parse_impl("x=prog --in {input} --out {out}")
        self.assertEqual(impls.expand(i, "/a b/c'd.log", "/t/o"), ["prog", "--in", "/a b/c'd.log", "--out", "/t/o"])
        self.assertTrue(impls.uses_out_file(i))
        self.assertFalse(impls.uses_out_file(impls.parse_impl("y=prog {input}")))

    def test_quoted_template_arguments_stay_whole(self):
        i = impls.parse_impl("x=prog 'two words' {input}")
        self.assertEqual(impls.expand(i, "f", None), ["prog", "two words", "f"])

    def test_builtins(self):
        b = impls.builtin()
        self.assertEqual([i.name for i in b], ["py-scan", "py-re"])
        for i, norm in zip(b, ("scan", "re"), strict=True):
            self.assertEqual(impls.expand(i, "/x/in.log", None),
                             [sys.executable, "-m", "sawlog_ref.analyzer", "--normalizer", norm, "--no-cache", "/x/in.log"])
            self.assertEqual(i.cwd, str(PYDIR))
            self.assertTrue(i.answer_checked)

    def test_select_keeps_order_and_the_first_is_the_reference(self):
        allimpls = impls.builtin() + [impls.parse_impl("z=prog {input}")]
        self.assertEqual([i.name for i in impls.select(allimpls, ["py-re", "py-scan"])], ["py-re", "py-scan"])
        self.assertEqual([i.name for i in impls.select(allimpls, None)], ["py-scan", "py-re", "z"])
        with self.assertRaises(ValueError):
            impls.select(allimpls, ["nope"])

    def test_duplicate_names_are_rejected(self):
        with self.assertRaises(ValueError):
            impls.with_extra(impls.builtin(), [impls.parse_impl("py-re=prog {input}")])

    def test_baseline_table(self):
        names = {b.name: b for b in impls.baselines()}
        self.assertEqual(sorted(names), ["rg-count", "sed-sort-uniq", "wc-l"])
        self.assertEqual({n: b.klass for n, b in names.items()}, {"wc-l": "floor", "rg-count": "floor", "sed-sort-uniq": "rival"})
        self.assertTrue(all(not b.answer_checked for b in names.values()))
        self.assertEqual(names["wc-l"].template, ["wc", "-l", "{input}"])
        self.assertEqual(names["rg-count"].template, ["rg", "-c", " ERROR ", "{input}"])
        self.assertEqual(names["rg-count"].ok_codes, (0, 1))  # rg exits 1 when nothing matches
        self.assertEqual(names["sed-sort-uniq"].tools, ("sh", "sed", "sort", "uniq"))
        self.assertEqual(names["sed-sort-uniq"].template[0:2], ["sh", "-c"])
        self.assertEqual(names["sed-sort-uniq"].template[-1], "{input}")  # passed as $1, never spliced in the text

    def test_availability_follows_path(self):
        with tempfile.TemporaryDirectory() as d:
            self.assertEqual(impls.missing_tools(impls.baselines()[0], path=d), list(impls.baselines()[0].tools))
            exe = Path(d) / "wc"
            exe.write_text("#!/bin/sh\n")
            exe.chmod(0o755)
            wc = next(b for b in impls.baselines() if b.name == "wc-l")
            self.assertEqual(impls.missing_tools(wc, path=d), [])

    def test_a_baseline_that_prints_nothing_is_not_a_failure(self):
        # rg -c prints nothing and exits 1 when no line matches; a floor tool's output is never checked
        if shutil.which("rg") is None:
            self.skipTest("rg missing")
        b = next(b for b in impls.baselines() if b.name == "rg-count")
        with tempfile.TemporaryDirectory() as d:
            f = Path(d) / "in.log"
            f.write_bytes(b"nothing here\n")
            ex = impls.execute(b, str(f), str(Path(d) / "o"), 30)
            self.assertIsNone(ex.why)
            f.write_bytes(b"a  ERROR  b\n")
            self.assertIsNone(impls.execute(b, str(f), str(Path(d) / "o"), 30).why)
            self.assertEqual(Path(d, "o").read_text(), "1\n")

    def test_a_rival_that_prints_nothing_is_not_a_failure(self):
        # the same rule without rg, which a machine may not have (the CI runner does not)
        i = impls.parse_rival("quiet=true {input}")
        with tempfile.TemporaryDirectory() as d:
            ex = impls.execute(i, "x", str(Path(d) / "o"), 30)
            self.assertIsNone(ex.why)
            # sha256sum of no bytes at all
            self.assertEqual(ex.sha256, "e3b0c44298fc1c149afbf4c8996fb92427ae41e4649b934ca495991b7852b855")

    def test_an_out_file_implementation_runs_end_to_end(self):
        # writes its report to {out}; stdout stays empty
        code = "import sys; open(sys.argv[1], 'wb').write(b'{}\\n')"
        i = impls.parse_impl("o=" + shlex.join([sys.executable, "-c", code, "{out}", "{input}"]))
        with tempfile.TemporaryDirectory() as d:
            out = str(Path(d) / "o")
            ex = impls.execute(i, "x", out, 30)
            self.assertIsNone(ex.why)
            self.assertEqual(Path(out).read_bytes(), b"{}\n")

    def test_a_stale_output_file_is_not_taken_for_a_new_run(self):
        # an {out} program that writes only on its first call: the second call must not pass on the first one's file
        with tempfile.TemporaryDirectory() as d:
            marker = Path(d) / "marker"
            code = ("import sys, os\nif not os.path.exists(sys.argv[2]):\n"
                    "    open(sys.argv[2], 'w').close(); open(sys.argv[1], 'wb').write(b'{}\\n')\n")
            i = impls.parse_impl("o=" + shlex.join([sys.executable, "-c", code, "{out}", str(marker), "{input}"]))
            out = str(Path(d) / "o")
            self.assertIsNone(impls.execute(i, "x", out, 30).why)
            self.assertEqual(impls.execute(i, "x", out, 30).why, "empty output")  # it wrote nothing this time

    def test_an_out_file_implementation_that_never_creates_its_file_fails_cleanly(self):
        i = impls.parse_impl("o=" + shlex.join([sys.executable, "-c", "pass", "{out}", "{input}"]))
        with tempfile.TemporaryDirectory() as d:
            self.assertEqual(impls.execute(i, "x", str(Path(d) / "o"), 30).why, "empty output")

    def test_a_rival_that_never_creates_its_out_file_fails_cleanly(self):
        # a rival may print nothing, but a report file that is not there is a run that wrote nothing
        i = impls.parse_rival("quiet=true {input} {out}")
        with tempfile.TemporaryDirectory() as d:
            ex = impls.execute(i, "x", str(Path(d) / "o"), 30)
            self.assertEqual((ex.why, ex.sha256), ("empty output", None))

    def test_a_rival_may_leave_its_out_file_empty(self):
        i = impls.parse_rival("quiet=" + shlex.join([sys.executable, "-c", "import sys; open(sys.argv[1], 'w')", "{out}", "{input}"]))
        with tempfile.TemporaryDirectory() as d:
            self.assertIsNone(impls.execute(i, "x", str(Path(d) / "o"), 30).why)

    def test_sed_sort_uniq_orders_counts_as_numbers(self):
        # the design doc says `sort -rn`; a stub uniq gives an 8-digit count, which as text sorts below a 7-digit one
        if any(shutil.which(t) is None for t in ("sh", "sed", "sort")):
            self.skipTest("tools missing")
        b = next(b for b in impls.baselines() if b.name == "sed-sort-uniq")
        with tempfile.TemporaryDirectory() as d:
            stub = Path(d) / "uniq"
            stub.write_text("#!/bin/sh\ncat >/dev/null\nprintf '2000000 b\\n10000000 a\\n'\n")
            stub.chmod(0o755)
            b = dataclasses.replace(b, env=dict(b.env, PATH=d + os.pathsep + os.environ["PATH"]))
            f = Path(d) / "in.log"
            f.write_bytes(b"x\n")
            self.assertIsNone(impls.execute(b, str(f), str(Path(d) / "o"), 30).why)
            self.assertEqual(Path(d, "o").read_text(), "10000000 a\n2000000 b\n")

    def test_an_answer_checked_implementation_with_no_output_fails(self):
        i = impls.parse_impl("e=true {input}")
        with tempfile.TemporaryDirectory() as d:
            self.assertEqual(impls.execute(i, "x", str(Path(d) / "o"), 30).why, "empty output")

    def test_sed_sort_uniq_on_a_hand_written_file(self):
        if any(shutil.which(t) is None for t in ("sh", "sed", "sort", "uniq")):
            self.skipTest("tools missing")
        b = next(b for b in impls.baselines() if b.name == "sed-sort-uniq")
        with tempfile.TemporaryDirectory() as d:
            f = Path(d) / "in.log"
            f.write_bytes(b"job 1 done\njob 22 done\njob 0x1F done\nother 3\n")
            out = Path(d) / "out"
            r = runner.run(impls.expand(b, str(f), None), out, 30, env=b.env)
            self.assertEqual(r.returncode, 0)
            # digits and hex literals become placeholders; lines are counted and sorted by count
            lines = [" ".join(x.split()) for x in out.read_text().split("\n") if x]
            self.assertIn("2 job <NUM> done", lines)
            self.assertIn("1 job <HEX> done", lines)
            self.assertIn("1 other <NUM>", lines)
            self.assertEqual(len(lines), 3)
            self.assertEqual(lines[0], "2 job <NUM> done")  # most frequent first


@SKIP
class SuiteTests(unittest.TestCase):
    def test_file_names(self):
        self.assertEqual(suite.gen_name(42, "small", False, False), "gen-42-small.log")
        self.assertEqual(suite.gen_name(1, "tiny", True, False), "gen-1-tiny-clean.log")
        self.assertEqual(suite.gen_name(1, "tiny", False, True), "gen-1-tiny-nofinalnl.log")
        self.assertEqual(suite.gen_name(3, "tiny", True, True), "gen-3-tiny-clean-nofinalnl.log")

    def test_suite_contents(self):
        smoke = suite.suite_specs("smoke")
        gen = [s for s in smoke if isinstance(s, suite.GenSpec)]
        tiny = {(s.seed, s.clean, s.no_final_newline) for s in gen if s.size == "tiny"}
        self.assertEqual(tiny, {(sd, c, n) for sd in (1, 2, 3) for c, n in ((False, False), (True, False), (False, True))})
        self.assertEqual([(s.seed, s.size) for s in gen if s.size != "tiny"], [(42, "small")])
        corpus = [s for s in smoke if isinstance(s, suite.PathSpec)]
        self.assertEqual([Path(s.path).name for s in corpus], ["adversarial.log", "table.log"])
        full = suite.suite_specs("full")
        self.assertEqual([(s.seed, s.size) for s in full if isinstance(s, suite.GenSpec) and s.size in ("medium", "large")],
                         [(42, "medium"), (42, "large")])
        self.assertEqual(full[:len(smoke)], smoke)
        with self.assertRaises(ValueError):
            suite.suite_specs("huge")

    def test_every_generated_file_of_the_suites_is_as_the_design_doc_lists_it(self):
        # section 3.1: tiny for seeds 1, 2, 3 (messy, --clean, --no-final-newline each) and small for seed 42;
        # full adds medium and large for seed 42.  A file the doc gives no flag for is messy, with a final newline.
        tiny = [suite.GenSpec(seed, "tiny", clean, nofinal) for seed in (1, 2, 3)
                for clean, nofinal in ((False, False), (True, False), (False, True))]
        smoke = tiny + [suite.GenSpec(42, "small", False, False)]
        full = smoke + [suite.GenSpec(42, "medium", False, False), suite.GenSpec(42, "large", False, False)]
        for name, want in (("smoke", smoke), ("full", full)):
            self.assertEqual([s for s in suite.suite_specs(name) if isinstance(s, suite.GenSpec)], want, name)

    def test_the_data_directory_is_made_with_its_parents(self):
        with tempfile.TemporaryDirectory() as d:
            path = suite.ensure(suite.GenSpec(1, "tiny", False, False), Path(d) / "a" / "b")
            self.assertTrue(path.is_file())

    def test_a_generator_failure_shows_its_message_as_text(self):
        with tempfile.TemporaryDirectory() as d:
            with self.assertRaisesRegex(suite.SuiteError, r"\): sawlog_ref\.loggen: bad size 'nosuchsize'"):
                suite.ensure(suite.GenSpec(1, "nosuchsize", False, False), d)

    def test_generate_then_reuse_then_regenerate_when_damaged(self):
        with tempfile.TemporaryDirectory() as d:
            spec = suite.GenSpec(7, "tiny", False, False)
            p1 = suite.ensure(spec, d)
            self.assertEqual(p1, Path(d) / "gen-7-tiny.log")
            self.assertTrue(p1.is_file())
            side = Path(str(p1) + ".sha256")
            self.assertEqual(side.read_text().split()[0], runner.hash_file(p1))
            ref = subprocess.run(["sha256sum", str(p1)], capture_output=True, text=True, check=True).stdout.split()[0]
            self.assertEqual(side.read_text().split()[0], ref)  # an independent tool agrees
            good = p1.read_bytes()
            mtime = p1.stat().st_mtime_ns
            suite.ensure(spec, d)
            self.assertEqual(p1.stat().st_mtime_ns, mtime)  # reused, not rewritten
            p1.write_bytes(good[:-5] + b"XXXXX")  # damaged
            suite.ensure(spec, d)
            self.assertEqual(p1.read_bytes(), good)  # regenerated
            p1.unlink()  # a record without its file is not trusted either
            suite.ensure(spec, d)
            self.assertEqual(p1.read_bytes(), good)
            side.write_text("")  # nor an empty record
            p1.write_bytes(b"x")
            suite.ensure(spec, d)
            self.assertEqual(p1.read_bytes(), good)
            side.unlink()  # a file without its record is not trusted either
            p1.write_bytes(b"x")
            suite.ensure(spec, d)
            self.assertEqual(p1.read_bytes(), good)

    def test_generator_flags_reach_the_generator(self):
        with tempfile.TemporaryDirectory() as d:
            clean = suite.ensure(suite.GenSpec(7, "tiny", True, True), d).read_bytes()
            self.assertFalse(clean.endswith(b"\n"))      # --no-final-newline
            self.assertNotIn(b"\r\n", clean)             # --clean
            plain = suite.ensure(suite.GenSpec(7, "tiny", False, False), d).read_bytes()
            self.assertTrue(plain.endswith(b"\n"))
            self.assertIn(b"\r\n", plain)

    def test_a_failing_generator_is_an_error(self):
        with tempfile.TemporaryDirectory() as d, self.assertRaises(suite.SuiteError):
            suite.ensure(suite.GenSpec(1, "nonsense", False, False), d)
