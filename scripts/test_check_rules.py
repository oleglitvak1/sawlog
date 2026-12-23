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

    def test_the_mythos_family_is_flagged_in_every_form(self):
        # CLAUDE.md: no model names or model ids.  Spelled in pieces like the constants above.
        name = "My" + "thos"
        low = name.lower()
        for text in [name + " 5.2 wrote it", name.upper(), "claude-" + low + "-5-2",
                     'model: "%s"' % low]:
            with self.subTest(text=text):
                self.assertIsNotNone(check_rules.model_token(text))
        with self.subTest(text="lowercase word"):
            self.assertIsNone(check_rules.model_token("the %s of the lone debugger" % low))

    def test_every_family_is_flagged_and_named_in_the_rules_text(self):
        # One hand-written list, so the patterns and the script's own description stay in step.
        for parts in [("Op", "us"), ("Son", "net"), ("Hai", "ku"), ("Fab", "le"), ("My", "thos")]:
            name = "".join(parts)
            with self.subTest(family=name):
                self.assertIn(name, check_rules.__doc__)
                for text in [name, name.upper(), "claude-" + name.lower(), 'model: "%s"' % name.lower()]:
                    self.assertIsNotNone(check_rules.model_token(text), text)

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


class ChangedFiles(Repo):
    """How the changed set is built from git: statuses, renames, many files, odd names."""

    def test_a_rename_is_a_delete_plus_an_add_and_the_new_name_is_checked(self):
        self.git("mv", "README.md", "docs.md")
        self.write("docs.md", "hello %s\n" % EM)
        self.commit()
        self.assertEqual(self.rules(), [("em-dash", "docs.md", 1)])

    def test_a_pure_rename_of_a_file_with_an_em_dash_reports_the_new_name_only(self):
        self.git("checkout", "-q", "main")
        self.write("old.md", "dash %s\n" % EM)
        self.commit("old")
        self.git("checkout", "-q", "-b", "renamer")
        self.git("mv", "old.md", "new.md")
        self.commit()
        self.assertEqual(self.rules(), [("em-dash", "new.md", 1)])

    def test_several_changed_files_with_different_statuses_are_all_paired_with_their_status(self):
        self.write("README.md", "hello again\n")              # modified, clean
        self.write("a.md", "a %s\n" % EM)                      # added
        self.write("b.md", "fine\n")                           # added, clean
        self.write("c.md", "c %s\n" % EM)                      # added
        self.write("placeholder/crate/new.rs", "// n\n")       # a placeholder change
        self.commit()
        self.assertEqual(self.rules(), [("em-dash", "a.md", 1), ("em-dash", "c.md", 1),
                                        ("placeholder", "placeholder/crate/new.rs", 0)])

    def test_unchanged_files_named_like_git_status_letters_are_not_mistaken_for_changed_ones(self):
        self.git("checkout", "-q", "main")
        for name in ("A", "M", "D"):
            self.write(name, "mentions %s\n" % OPUS)
        self.commit("letters")
        self.git("checkout", "-q", "-b", "letters")
        for name in ("one.md", "two.md", "three.md", "four.md"):
            self.write(name, "fine\n")
        self.commit()
        self.assertEqual(self.check(), [])

    def test_a_path_starting_with_d_does_not_make_the_next_file_look_deleted(self):
        # git lists "Dfirst.md" before "two.md"; a status is the letter before each path, not the path's own first letter
        self.write("Dfirst.md", "fine\n")
        self.write("two.md", "bad %s\n" % EM)
        self.commit()
        self.assertEqual(self.rules(), [("em-dash", "two.md", 1)])

    def test_a_deleted_file_is_not_reported_even_if_its_old_content_had_an_em_dash(self):
        self.git("checkout", "-q", "main")
        self.write("old.md", "dash %s\n" % EM)
        self.commit("old")
        self.git("checkout", "-q", "-b", "deleter")
        self.git("rm", "-q", "old.md")
        self.commit()
        self.assertEqual(self.check(), [])

    def test_a_file_deleted_from_git_and_recreated_untracked_is_checked(self):
        self.git("rm", "-q", "README.md")
        self.commit()
        self.write("README.md", "back %s\n" % EM)  # untracked again, new content
        self.assertEqual(self.rules(), [("em-dash", "README.md", 1)])

    def test_file_names_that_are_not_utf8_are_reported_under_their_surrogate_escaped_name(self):
        name = b"bad\xff.md"
        try:
            with open(os.path.join(os.fsencode(self.dir), name), "wb") as f:
                f.write(EM.encode() + b"\n")
        except OSError:
            self.skipTest("this file system does not take non-UTF-8 names")
        self.assertEqual(self.rules(), [("em-dash", os.fsdecode(name), 1)])  # untracked
        self.commit()
        self.assertEqual(self.rules(), [("em-dash", os.fsdecode(name), 1)])  # committed


class RunMain:
    def run_main(self, *argv, repo=None):
        out = io.StringIO()
        with contextlib.redirect_stdout(out), contextlib.redirect_stderr(out):
            code = check_rules.main([*argv, "--repo", str(repo or self.dir)])
        return code, out.getvalue()


class GitFailures(RunMain, Repo):
    def test_a_base_with_no_common_history_is_a_usage_error_with_the_fallback_message(self):
        # git merge-base exits 1 without a word on stderr for unrelated histories
        self.git("checkout", "-q", "--orphan", "other")
        self.write("o.md", "x\n")
        self.commit("orphan")
        self.git("checkout", "-q", "feature")
        self.assertEqual(self.run_main("other"), (2, "check_rules: git merge-base failed\n"))


class UnusualGitStates(RunMain, Repo):
    """States found by reviewing the mutation ledger: each one separates a mutant from the original."""

    def test_an_ignored_file_removed_from_the_index_is_not_checked(self):
        self.git("checkout", "-q", "main")
        self.write("a.md", "a %s\n" % EM)
        self.commit("a")
        self.git("checkout", "-q", "-b", "ignorer")
        self.git("rm", "-q", "--cached", "a.md")
        self.write(".gitignore", "a.md\n")  # still on disk, now ignored: it will not be committed
        self.assertEqual(self.check(), [])

    def test_an_unborn_head_reports_gits_own_error_not_the_fallback(self):
        self.git("checkout", "-q", "--orphan", "unborn")
        code, text = self.run_main("main")
        self.assertEqual(code, 2)
        self.assertTrue(text.startswith("check_rules: "), text)
        self.assertIn("HEAD", text)  # git's words, which name HEAD
        self.assertNotIn("merge-base failed", text)

    def test_a_tree_is_not_a_base(self):
        code, text = self.run_main("HEAD^{tree}")
        self.assertEqual((code, text), (2, "check_rules: unknown base ref 'HEAD^{tree}' (fetch it, or pass another base)\n"))

    def test_a_range_is_not_a_base(self):
        code, text = self.run_main("main..feature")
        self.assertEqual((code, text), (2, "check_rules: unknown base ref 'main..feature' (fetch it, or pass another base)\n"))

    def test_a_base_whose_name_is_not_utf8_is_still_a_usage_error(self):
        name = os.fsdecode(b"x\xff")
        try:
            self.git("tag", name, "HEAD^{tree}")
        except (subprocess.CalledProcessError, OSError, UnicodeError):
            self.skipTest("git or the file system does not take this tag name")
        code, text = self.run_main(name)
        self.assertEqual(code, 2)
        self.assertIn("unknown base ref", text)


class RealAllowList(Repo):
    """The entries of check_rules.ALLOW as they are written, not the ones the tests make up."""

    def test_the_rules_script_and_its_tests_may_name_models(self):
        self.write("scripts/check_rules.py", "# %s and %s\nnot a setting\n" % (OPUS, MODEL_ID))
        self.write("scripts/test_check_rules.py", "OPUS = %r\n" % OPUS)
        self.assertEqual(self.check(), [])

    def test_only_the_whole_setting_is_allowed_in_the_skill(self):
        self.write(SKILL, 'model: "opus-x"\n')  # not the setting `model: "opus"`
        self.assertEqual(self.rules(), [("model-name", SKILL, 1)])

    def test_the_skill_may_hold_the_setting_and_nothing_else(self):
        self.write(SKILL, 'model: "opus"\n')
        self.assertEqual(self.check(), [])
        self.write(SKILL, 'model: "opus"\nprose naming %s\n' % OPUS)
        self.assertEqual(self.rules(), [("model-name", SKILL, 2)])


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

    def test_the_output_format_is_pinned(self):
        # path:line: rule: message, then a summary; a rule about a whole file prints no line number
        self.write("a.md", "x\ny %s\n" % EM)
        self.write("placeholder/crate/new.rs", "// n\n")
        self.write("m.txt", "use %s\n" % OPUS)
        self.commit()
        code, text = self.run_main("main")
        self.assertEqual(code, 1)
        self.assertEqual(text.splitlines(), [
            "a.md:2: em-dash: em dash (U+2014) in markdown",
            "m.txt:1: model-name: model name or id %r" % OPUS,
            "placeholder/crate/new.rs: placeholder: placeholder/ must not be touched",
            "check_rules: 3 violation(s) against base main",
        ])

    def test_the_clean_and_error_lines_are_pinned(self):
        self.assertEqual(self.run_main("main"), (0, "check_rules: OK (base main)\n"))
        self.assertEqual(self.run_main("no-such-ref"), (
            2, "check_rules: unknown base ref 'no-such-ref' (fetch it, or pass another base)\n"))

    def test_the_default_base_is_origin_main_and_the_default_repo_is_the_current_directory(self):
        self.git("update-ref", "refs/remotes/origin/main", "main")
        self.write("a.md", "x %s\n" % EM)
        self.commit()
        old = os.getcwd()
        os.chdir(self.dir)
        self.addCleanup(os.chdir, old)
        out = io.StringIO()
        with contextlib.redirect_stdout(out):
            code = check_rules.main([])
        self.assertEqual(code, 1)
        self.assertIn("against base origin/main", out.getvalue())


if __name__ == "__main__":
    unittest.main()
