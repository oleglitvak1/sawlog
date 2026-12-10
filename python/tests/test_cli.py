"""Command line (design doc section 7)."""
import os
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path

PYDIR = Path(__file__).resolve().parent.parent
# Contains a CRLF line and a non-UTF-8 byte: text-mode reading would change both.
LOG = (b"2026-01-01T00:00:00.000Z INFO job 1 done\r\n"
       b"junk\n"
       b"2026-01-01T00:00:01.000Z ERROR job 2 failed \x80\n")


# Hand-written expected report for LOG (not produced by the analyzer).
WANT_LOG = (
    b'{"format_version":1,'
    b'"levels":{"DEBUG":0,"ERROR":1,"FATAL":0,"INFO":1,"TRACE":0,"WARN":0},'
    b'"new":[3],"rare":[1,3],"templates":['
    b'{"count":1,"first_line":1,"first_ts":"2026-01-01T00:00:00.000Z","last_line":1,'
    b'"last_ts":"2026-01-01T00:00:00.000Z","levels":{"INFO":1},"template":"job <NUM> done"},'
    b'{"count":1,"first_line":3,"first_ts":"2026-01-01T00:00:01.000Z","last_line":3,'
    b'"last_ts":"2026-01-01T00:00:01.000Z","levels":{"ERROR":1},"template":"job <NUM> failed \\udc80"}],'
    b'"templates_total":2,'
    b'"time":{"first":"2026-01-01T00:00:00.000Z","last":"2026-01-01T00:00:01.000Z"},'
    b'"totals":{"blank":0,"bytes":93,"lines":3,"parsed":2,"unparsed":1},'
    b'"unparsed_samples":[{"line":2,"text":"junk"}]}\n'
)


def run(*args, stdin=None, cwd=None):
    env = dict(os.environ, PYTHONPATH=str(PYDIR))
    return subprocess.run(
        [sys.executable, "-m", "sawlog_ref.analyzer", *args],
        input=stdin, capture_output=True, cwd=cwd or tempfile.gettempdir(), env=env,
    )


class Cli(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.path = Path(self.tmp.name) / "in.log"
        self.path.write_bytes(LOG)
        self.want = WANT_LOG

    def test_file_to_stdout(self):
        r = run(str(self.path))
        self.assertEqual((r.returncode, r.stdout, r.stderr), (0, self.want, b""))

    def test_stdin(self):
        r = run("--normalizer", "scan", "-", stdin=LOG)
        self.assertEqual((r.returncode, r.stdout), (0, self.want))

    def test_out_overwrites_existing_file(self):
        out = Path(self.tmp.name) / "report.json"
        out.write_bytes(b"x" * 5000)
        r = run("--out", str(out), str(self.path))
        self.assertEqual((r.returncode, r.stdout), (0, b""))
        self.assertEqual(out.read_bytes(), self.want)

    def test_normalizer_re_same_bytes(self):
        r = run("--normalizer", "re", "--no-cache", str(self.path))
        self.assertEqual((r.returncode, r.stdout), (0, self.want))

    def test_all_unparsed_is_success(self):
        self.path.write_bytes(b"junk\nmore junk\n")
        r = run(str(self.path))
        self.assertEqual(r.returncode, 0)

    def test_usage_line_names_the_options_of_section_7(self):
        # Design doc section 7: [--normalizer scan|re] [--no-cache] [--out FILE] INPUT
        r = run("--help")
        self.assertEqual(r.returncode, 0)
        text = " ".join(r.stdout.decode().split())
        for part in ("[--normalizer", "re", "scan", "[--no-cache]", "[--out FILE]"):
            self.assertIn(part, text)
        self.assertTrue(text.startswith("usage: python -m sawlog_ref.analyzer "), text)
        self.assertIn("INPUT", text.split())  # the whole word, not a longer one

    def test_only_a_lone_dash_means_stdin(self):
        # Paths that sort before "-" (a leading "+" or space, or nothing at all) are still paths.
        for name in ("+in.log", " in.log"):
            (Path(self.tmp.name) / name).write_bytes(LOG)
            r = run(name, stdin=b"", cwd=self.tmp.name)
            with self.subTest(path=name):
                self.assertEqual((r.returncode, r.stdout), (0, self.want))
        self.assertEqual(run("", stdin=b"", cwd=self.tmp.name).returncode, 2)

    def test_missing_input_exit_2(self):
        r = run(str(Path(self.tmp.name) / "nope.log"))
        self.assertEqual(r.returncode, 2)
        self.assertEqual(r.stdout, b"")
        self.assertTrue(r.stderr)

    def test_unwritable_out_exit_2(self):
        r = run("--out", str(Path(self.tmp.name) / "no" / "dir" / "r.json"), str(self.path))
        self.assertEqual(r.returncode, 2)

    def test_usage_errors_exit_2(self):
        self.assertEqual(run().returncode, 2)
        self.assertEqual(run("--normalizer", "bogus", str(self.path)).returncode, 2)

    def test_empty_stdin_is_the_empty_report(self):
        r = run("-", stdin=b"")
        self.assertEqual(r.returncode, 0)
        self.assertIn(b'"totals":{"blank":0,"bytes":0,"lines":0,"parsed":0,"unparsed":0}', r.stdout)
        self.assertIn(b'"templates":[]', r.stdout)


if __name__ == "__main__":
    unittest.main()
