# Working agreement for Claude sessions on Sawlog

Read `NOTES.md` first, then the spec for the step you are on (`docs/step1-oracle-design.md` for step 1). Read `docs/errata.md` so you do not repeat a recorded mistake.

## Ground rules
The working agreements and the proof method in `NOTES.md` apply. In addition:
- The design doc is the spec. Never change it silently. If you find an ambiguity or a mistake, stop and tell the owner.
- Do not touch `placeholder/`.
- No model names or model ids in committed files. The one allowed setting is listed in `scripts/check_rules.py`.
- Test first, in small steps. Show the failing run, then the passing run. Run things and show real output.
- Expected values in tests come only from the spec text or an independent tool (`wc -c`, a hand calculation), never from the code under test.
- Before opening a PR, break each new rule or edge case on purpose and see a test fail. Record the mutant in `python/tests/mutant_catalogue.py` (it replays mutants of `sawlog_ref`): as a mutant (a new test kills it), or as equivalent with a one-line reason. The tools themselves (`scripts/`, `python/tests/mutation_check.py`) are not replayable that way: mutate them by hand and keep the tests that kill the mutants. A survivor that is not equivalent is a test gap, so fix it, with a test for the whole family (a sweep or table rows), not just the instance.
- A fuzz generator is not trusted until a mutation check shows it catches the bug class it exists for.
- Generated mutants of `sawlog_ref` (`python3 -m tests.mutation_generate`, from `python/`) must all be killed, or listed in `python/tests/mutation_ledger.json` with a reason (equivalent: no test can tell it apart). A change that creates a new survivor either gets a test that kills it or a ledger entry. Never add an entry to make a run pass without checking it is really equivalent.
- CI runs three checks: `python3 -m tests.mutation_check` (from `python/`, replays the catalogue), `python3 -m tests.mutation_generate` (the generated mutants: a sample on a PR, every mutant when the PR changes `python/sawlog_ref/` and on the weekly run) and `scripts/check_rules.py` (em dashes in changed markdown, model names in files, `placeholder/`). Run all three before opening the PR, and run the generated mutants in full if you changed `sawlog_ref`.
- If the same bug survives two attempts, stop and ask.
- Record your own mistakes and which check caught them in `docs/errata.md` as a proposed entry.

## End-of-session process (automatic, for every coding session)

When the work for the session is finished and the tests pass, do all of this without waiting to be asked. This standing instruction replaces the older "commit and push only when asked" rule, but only for this process, and only on the session's `claude/...` branch. Never push to `main`, never merge, never force-push.

1. Run the full test suite (`python/` and `python3 -m unittest discover -s scripts`) and the three checks above, and show the result.
2. Commit on the session branch and push it.
3. Open a pull request against `main` (or the branch the owner names, for a stacked PR). Fill in a summary, how it was tested, and any spec questions or errata proposals.
4. Run the review loop below.
5. Report to the owner: the PR link, how many review rounds ran, what was fixed, anything the reviewer raised that you chose not to act on and why, and anything that needs an owner decision.

### Review loop
Run the `pr-review-loop` skill (`.claude/skills/pr-review-loop/SKILL.md`). It holds the steps, the reviewer prompt and the stop conditions.
