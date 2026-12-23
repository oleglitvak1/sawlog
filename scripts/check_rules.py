#!/usr/bin/env python3
"""Enforce the mechanical repo rules from CLAUDE.md and NOTES.md on the files that changed.

    python3 scripts/check_rules.py [BASE]        # BASE defaults to origin/main

"Changed" means different from the merge base of BASE and HEAD, including uncommitted
and untracked files, so the check also works before committing.  In CI, BASE is the
pull request base, or the previous commit on a push.  Exit 0 clean, 1 violations,
2 usage error.  Standard library only.

Rules
  em-dash      no U+2014 in a changed markdown file (the owner prefers few; for now a hard
               failure).  The offending line numbers are printed.
  model-name   no model family names (Opus, Sonnet, Haiku, Fable, Mythos) or model ids (claude-<model>)
               in the contents of a changed file.  Product names such as "Claude Code",
               "CLAUDE.md" and "claude.ai" are fine.  Commit messages are not checked (the
               harness requires trailers there).  See ALLOW for the unavoidable cases.
  placeholder  nothing under placeholder/ may change (added, edited, deleted or moved).

Not duplicated here: "a derived file is fresh" is already enforced by
python/tests/test_fuzz.py::test_committed_corpus_is_current, which runs in the normal suite.
"""
import argparse
import re
import subprocess
import sys
from pathlib import Path
from typing import NamedTuple

EM_DASH = "\u2014"

# Model ids and a model setting such as `model: "x"` match in any letter case.
_ID_OR_SETTING = re.compile(
    r"claude-(?:opus|sonnet|haiku|fable|mythos|instant|\d)[\w.\-\[\]]*"
    r"|\bmodel\b\W{0,6}(?:opus|sonnet|haiku|fable|mythos)\b",
    re.IGNORECASE | re.ASCII,
)
# Family names in prose are case-sensitive, so ordinary lowercase words stay out.
_PROSE = re.compile(r"\b(?:Opus|OPUS|Sonnet|SONNET|Haiku|HAIKU|Fable|FABLE|Mythos|MYTHOS)\b")


def model_token(line):
    """The first model name or id on the line, or None."""
    m = _ID_OR_SETTING.search(line) or _PROSE.search(line)
    return m.group(0) if m else None


class Allow(NamedTuple):
    path: str
    line: "re.Pattern | None"  # None allows the whole file
    why: str


# Explicit and minimal.  Each entry needs a reason.
ALLOW = [
    Allow(".claude/skills/pr-review-loop/SKILL.md", re.compile(r'model: "opus"'),
          "the sub-agent model setting for the review loop has to be written somewhere"),
    Allow("scripts/check_rules.py", None, "this file defines what is forbidden"),
    Allow("scripts/test_check_rules.py", None, "tests of this check need examples of it"),
]


class Violation(NamedTuple):
    rule: str
    path: str
    line: int  # 0 when the rule is about the file as a whole
    message: str


class UsageError(Exception):
    pass


def _git(repo, *args):
    p = subprocess.run(["git", "-c", "core.quotepath=off", *args], cwd=repo, capture_output=True)
    if p.returncode:
        raise UsageError(p.stderr.decode("utf-8", "replace").strip() or "git %s failed" % args[0])
    return p.stdout


def changed_files(repo, base):
    """Return {path: status} for files that differ from the merge base (status D = deleted)."""
    try:
        _git(repo, "rev-parse", "--verify", "--quiet", base + "^{commit}")
    except UsageError:
        raise UsageError("unknown base ref %r (fetch it, or pass another base)" % base) from None
    merge_base = _git(repo, "merge-base", base, "HEAD").decode().strip()
    out = {}
    fields = _git(repo, "diff", "--name-status", "--no-renames", "-z", merge_base).split(b"\0")
    for status, path in zip(fields[0::2], fields[1::2], strict=False):
        out[path.decode("utf-8", "surrogateescape")] = status.decode()[0]
    for path in _git(repo, "ls-files", "--others", "--exclude-standard", "-z").split(b"\0"):
        if path:
            out[path.decode("utf-8", "surrogateescape")] = "A"  # on disk and untracked: also over a "D" from the diff
    return out


def _allowed(path, line):
    return any(a.path == path and (a.line is None or a.line.search(line)) for a in ALLOW)


def check(repo, base):
    repo = Path(repo)
    found = []
    for path, status in sorted(changed_files(repo, base).items()):
        if path.startswith("placeholder/"):
            found.append(Violation("placeholder", path, 0, "placeholder/ must not be touched"))
        if status == "D":
            continue
        if not (repo / path).is_file():
            continue  # dangling symlink, symlink to a directory, nested repo
        data = (repo / path).read_bytes()
        if b"\0" in data:
            continue  # binary
        for n, line in enumerate(data.decode("utf-8", "replace").split("\n"), 1):
            if path.endswith(".md") and EM_DASH in line:
                found.append(Violation("em-dash", path, n, "em dash (U+2014) in markdown"))
            token = model_token(line)
            if token and not _allowed(path, line):
                found.append(Violation("model-name", path, n, "model name or id %r" % token))
    return found


def main(argv=None):
    ap = argparse.ArgumentParser(description="Check the mechanical repo rules on changed files.")
    ap.add_argument("base", nargs="?", default="origin/main", help="base ref (default origin/main)")
    ap.add_argument("--repo", default=".", help="repository directory (default: current)")
    args = ap.parse_args(argv)
    try:
        found = check(args.repo, args.base)
    except UsageError as e:
        print("check_rules: %s" % e, file=sys.stderr)
        return 2
    for v in found:
        where = "%s:%d" % (v.path, v.line) if v.line else v.path
        print("%s: %s: %s" % (where, v.rule, v.message))
    if found:
        print("check_rules: %d violation(s) against base %s" % (len(found), args.base))
        return 1
    print("check_rules: OK (base %s)" % args.base)
    return 0


if __name__ == "__main__":
    sys.exit(main())
