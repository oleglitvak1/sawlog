"""Tests for scripts/check_rules.py, using throwaway git repos in a temp dir.

Run: python3 -m unittest discover -s scripts
"""
import contextlib
import io
import os
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
import check_rules  # noqa: E402

EM = "\u2014"
SKILL = ".claude/skills/pr-review-loop/SKILL.md"
# Spelled in pieces so this file does not trip the rule it tests (it is allow-listed anyway).
OPUS = "Op" + "us"
MODEL_ID = "claude-" + "son" + "net-5-5"


class Repo(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.dir = Path(tmp.name)
        self.git("init", "-q", "-b", "main")
        self.write("README.md", "hello\n")
        self.write("placeholder/crate/lib.rs", "// reserved\n")
        self.commit("base")
        self.git("checkout", "-q", "-b", "feature")

    def git(self, *args):
        env = dict(os.environ, GIT_AUTHOR_NAME="t", GIT_AUTHOR_EMAIL="t@example.com",
                   GIT_COMMITTER_NAME="t", GIT_COMMITTER_EMAIL="t@example.com")
        subprocess.run(["git", *args], cwd=self.dir, env=env, check=True, capture_output=True)

    def write(self, rel, text):
        p = self.dir / rel
        p.parent.mkdir(parents=True, exist_ok=True)
        p.write_text(text, encoding="utf-8")

    def commit(self, msg="change"):
        self.git("add", "-A")
        self.git("commit", "-q", "-m", msg)

    def check(self, base="main"):
        return check_rules.check(self.dir, base)

    def rules(self, base="main"):
        return sorted((v.rule, v.path, v.line) for v in self.check(base))


class EmDashes(Repo):
    def test_clean_change_passes(self):
        self.write("docs/a.md", "plain text, a comma - and a hyphen\n")
        self.commit()
        self.assertEqual(self.check(), [])

    def test_em_dash_in_changed_markdown_is_reported_with_line_numbers(self):
        self.write("docs/a.md", "ok\nbad %s here\nok\nand %s again\n" % (EM, EM))
        self.commit()
        self.assertEqual(self.rules(), [("em-dash", "docs/a.md", 2), ("em-dash", "docs/a.md", 4)])

    def test_em_dash_outside_markdown_or_in_unchanged_markdown_is_ignored(self):
        self.write("notes.py", "# a %s b\n" % EM)
        self.commit()
        self.assertEqual(self.check(), [])
        self.git("checkout", "-q", "main")
        self.write("old.md", "pre-existing %s\n" % EM)
        self.commit("old")
        self.git("checkout", "-q", "-b", "feature2")
        self.write("other.md", "fine\n")
        self.commit()
        self.assertEqual(self.check(), [])

    def test_en_dash_is_not_an_em_dash(self):
        self.write("a.md", "pages 1–3\n")
        self.commit()
        self.assertEqual(self.check(), [])


class ModelNames(Repo):
    def test_family_name_and_model_id_are_reported(self):
        self.write("docs/b.md", "fine\nreviewed by %s\n" % OPUS)
        self.write("src/c.py", "# uses %s\nx = 1\n" % MODEL_ID)
        self.commit()
        self.assertEqual(self.rules(), [("model-name", "docs/b.md", 2), ("model-name", "src/c.py", 1)])

    def test_product_names_are_not_model_names(self):
        self.write("a.md", "Claude Code reads CLAUDE.md and .claude/skills; see claude.ai and claude/branch\n")
        self.commit()
        self.assertEqual(self.check(), [])

    def test_model_setting_in_the_skill_is_allowed_but_prose_there_is_not(self):
        self.write(SKILL, 'Spawn with `model: "opus"`, run in the foreground.\n')
        self.commit()
        self.assertEqual(self.check(), [])
        self.write(SKILL, 'Spawn with `model: "opus"`.\nA fresh %s reviewer.\n' % OPUS)
        self.commit()
        self.assertEqual(self.rules(), [("model-name", SKILL, 2)])

    def test_each_form_of_model_name_is_flagged(self):
        # (line, must be flagged), written from the rule text: ids, family names, settings.
        lines = [
            "Model: opus", 'model: "opus"', '"model": "opus"', "model = 'sonnet'", '"model" : "opus"', 'model:     opus', "claude-instant-1.2",
            "claude-3-5-haiku-20241022", "claude-" + "opus-5", "Claude-" + "Fable-5",
            "a Sonnet", "a Haiku", "a Fable", "SONNET", "HAIKU", "FABLE", "OPUS",
        ]
        for text in lines:
            with self.subTest(line=text):
                self.assertIsNotNone(check_rules.model_token(text))
        for text in ["Claude Code", "CLAUDE.md", "claude-code", "the model is large", "model: gpt",
                     "subagent_model: opus", "MagnumOpus", "model:      opus"]:
            with self.subTest(line=text):
                self.assertIsNone(check_rules.model_token(text))

    def test_ordinary_lowercase_words_are_not_model_names(self):
        self.write("a.md", "a magnum opus, a haiku, a sonnet and a fable\n")
        self.commit()
        self.assertEqual(self.check(), [])

    def test_the_same_setting_elsewhere_is_not_allowed(self):
        self.write("docs/other.md", 'use `model: "opus"`\n')
        self.commit()
        self.assertEqual(self.rules(), [("model-name", "docs/other.md", 1)])

    def test_unchanged_file_is_not_checked(self):
        self.git("checkout", "-q", "main")
        self.write("old.md", "mentions %s\n" % OPUS)
        self.commit("old")
        self.git("checkout", "-q", "-b", "feature2")
        self.write("new.md", "clean\n")
        self.commit()
        self.assertEqual(self.check(), [])


class Placeholder(Repo):
    def test_any_change_under_placeholder_is_reported(self):
        self.write("placeholder/crate/lib.rs", "// changed\n")
        self.write("placeholder/new.txt", "x\n")
        self.commit()
        self.assertEqual(self.rules(), [("placeholder", "placeholder/crate/lib.rs", 0),
                                        ("placeholder", "placeholder/new.txt", 0)])

    def test_deleting_or_moving_out_of_placeholder_is_reported(self):
        self.git("mv", "placeholder/crate/lib.rs", "moved.rs")
        self.commit()
        self.assertEqual(self.rules(), [("placeholder", "placeholder/crate/lib.rs", 0)])

    def test_names_that_merely_start_with_placeholder_are_fine(self):
        self.write("placeholder-notes.md", "x\n")
        self.write("placeholders/a.txt", "x\n")
        self.commit()
        self.assertEqual(self.check(), [])

    def test_text_mentioning_placeholder_elsewhere_is_fine(self):
        self.write("NOTES.md", "placeholder/ holds the reservations\n")
        self.commit()
        self.assertEqual(self.check(), [])


class Scope(Repo):
    def test_uncommitted_and_untracked_files_are_checked(self):
        self.write("new.md", "untracked %s\n" % EM)
        self.assertEqual(self.rules(), [("em-dash", "new.md", 1)])

    def test_uncommitted_edit_of_a_tracked_file_is_checked(self):
        self.write("README.md", "hello %s\n" % EM)  # tracked, not committed
        self.assertEqual(self.rules(), [("em-dash", "README.md", 1)])

    def test_deleted_file_is_not_read(self):
        self.git("rm", "-q", "README.md")
        self.commit()
        self.assertEqual(self.check(), [])

    def test_base_that_diverged_uses_the_merge_base(self):
        self.write("a.md", "fine\n")
        self.commit()
        self.git("checkout", "-q", "main")
        self.write("main-only.md", "main moved on %s\n" % EM)
        self.commit("main moves")
        self.git("checkout", "-q", "feature")
        self.assertEqual(self.check(), [])

    def test_a_fix_made_on_main_after_the_branch_point_is_not_blamed_on_the_branch(self):
        self.git("checkout", "-q", "main")
        self.write("old.md", "pre-existing %s\n" % EM)
        self.commit("old")
        self.git("checkout", "-q", "-b", "feature2")
        self.write("branch.md", "branch work\n")
        self.commit()
        self.git("checkout", "-q", "main")
        self.write("old.md", "fixed\n")
        self.write("placeholder/crate/lib.rs", "// main edited this\n")
        self.commit("main fixes it")
        self.git("checkout", "-q", "feature2")
        self.assertEqual(self.check(), [])

    def test_binary_file_is_skipped(self):
        (self.dir / "blob.bin").write_bytes(OPUS.encode() + b"\x00\x01\xff")
        self.assertEqual(self.check(), [])

    def test_a_binary_file_does_not_stop_the_check_of_later_files(self):
        (self.dir / "a.bin").write_bytes(b"\x00\x01")
        self.write("z.md", "bad %s\n" % EM)  # sorts after a.bin
        self.assertEqual(self.rules(), [("em-dash", "z.md", 1)])

    def test_a_file_that_is_not_utf8_is_still_checked(self):
        (self.dir / "latin.md").write_bytes(b"caf\xe9 " + EM.encode() + b"\n")
        (self.dir / "ids.txt").write_bytes(b"caf\xe9 " + OPUS.encode() + b"\n")
        self.assertEqual(self.rules(), [("em-dash", "latin.md", 1), ("model-name", "ids.txt", 1)])

    def test_dangling_symlink_and_directory_symlink_are_skipped(self):
        os.symlink("/nonexistent-target", self.dir / "dangling")
        os.symlink(".", self.dir / "dirlink")
        self.assertEqual(self.check(), [])

    def test_only_markdown_suffix_counts(self):
        self.write("a.md.bak", "x %s\n" % EM)
        self.write("a.mdx", "x %s\n" % EM)
        self.assertEqual(self.check(), [])

    def test_allow_list_matches_the_exact_path_and_the_setting_only(self):
        self.write("docs/scripts/check_rules.py", "# %s\n" % OPUS)  # path merely ends with an allowed path
        self.write(SKILL, 'ok `model: "opus"`\nuse %s here\n' % ("claude-" + "opus-5-5"))
        self.assertEqual(self.rules(), [("model-name", SKILL, 2),
                                        ("model-name", "docs/scripts/check_rules.py", 1)])

    def test_words_that_merely_start_with_a_model_name_are_not_settings(self):
        self.write("a.md", "model: opuses and modelopus\n")
        self.assertEqual(self.check(), [])


class Cli(Repo):
    def run_main(self, *argv):
        out = io.StringIO()
        with contextlib.redirect_stdout(out), contextlib.redirect_stderr(out):
            code = check_rules.main([*argv, "--repo", str(self.dir)])
        return code, out.getvalue()

    def test_exit_codes_and_report_text(self):
        code, text = self.run_main("main")
        self.assertEqual(code, 0)
        self.write("a.md", "x\ny %s\n" % EM)
        self.commit()
        code, text = self.run_main("main")
        self.assertEqual(code, 1)
        self.assertIn("a.md:2: em-dash", text)

    def test_unknown_base_is_a_usage_error(self):
        code, text = self.run_main("no-such-ref")
        self.assertEqual(code, 2)
        self.assertIn("no-such-ref", text)


if __name__ == "__main__":
    unittest.main()
