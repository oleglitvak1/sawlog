# Working agreement for Claude sessions on Sawlog

Read `NOTES.md` first, then the spec for the step you are on (`docs/step1-oracle-design.md` for step 1). Read `docs/errata.md` so you do not repeat a recorded mistake.

## Ground rules
The working agreements and the proof method in `NOTES.md` apply. In addition:
- The design doc is the spec. Never change it silently. If you find an ambiguity or a mistake, stop and tell the owner.
- Do not touch `placeholder/`.
- No model names or model ids in committed files. The one allowed setting is listed in `scripts/check_rules.py`.
- Test first, in small steps. Show the failing run, then the passing run. Run things and show real output.
- Run `scripts/check_all.sh [BASE]` before pushing: it runs everything CI runs (ruff with `ruff.toml`, the suites, the rules check, both mutation checks). `--quick` skips the slow mutation checks while iterating. CI is the judge; the script saves a round trip.
- Expected values in tests come only from the spec text or an independent tool (`wc -c`, a hand calculation), never from the code under test.
- Before opening a PR, break each new rule or edge case on purpose and see a test fail. Record the mutant in `python/tests/mutant_catalogue.py` (it replays hand-written mutants of `sawlog_ref`) when the generated check below cannot express it: as a mutant (a new test kills it), or as equivalent with a one-line reason. The tools themselves (`scripts/`, `python/tests/mutation_check.py`) are not replayable that way: mutate them by hand and keep the tests that kill the mutants. A survivor that is not equivalent is a test gap, so fix it.
- Generated mutants: `python/tests/generated_mutation_check.py` explores the mutant space of `sawlog_ref` by machine. Every survivor is either killed by a test or listed in `python/tests/mutation_equivalents.json` with a one-line reason; never hide a real gap in that ledger. How to fix and review survivors is in the `pr-review-loop` skill.
- A fuzz generator is not trusted until a mutation check shows it catches the bug class it exists for.
- CI runs `python3 -m tests.mutation_check` (from `python/`, replays the catalogue), `python3 -m tests.generated_mutation_check --sample N --seed S` (generated mutants against the ledger; the full run is weekly and on demand) and `scripts/check_rules.py` (em dashes in changed markdown, model names in files, `placeholder/`). Run all three before opening the PR; run the generated check in full when the code or tests changed.
- If the same bug survives two attempts, stop and ask.
- Record your own mistakes and which check caught them in `docs/errata.md` as a proposed entry.

## End-of-session process (automatic, for every coding session)

When the work for the session is finished and the tests pass, do all of this without waiting to be asked. This standing instruction replaces the older "commit and push only when asked" rule, but only for this process, and only on the session's `claude/...` branch. Never push to `main`, never force-push, and never merge on your own initiative.

0. Before anything else, fetch `origin`. If the branch your work is stacked on has been merged or deleted, merge `origin/main` into the session branch and plan to retarget the PR to `main`.
1. Run `scripts/check_all.sh` (with the base branch as its argument) and the full generated check when code or tests changed, and show the result.
2. Commit on the session branch and push it.
3. Open a pull request against `main` (or the branch the owner names, for a stacked PR). Fill in a summary, how it was tested, and any spec questions or errata proposals.
4. Run the review loop below.
5. Merge only when the owner says so in the session. Then check that every CI check has finished and passed (say so plainly if one is still running and the owner still wants the merge), use a merge commit, and report what was merged. Errata approvals and other edits to `main` also go through a PR.
6. Report to the owner: the PR link, how many reviewer runs and rounds ran (and their token use), what was fixed, anything the reviewer raised that you chose not to act on and why, and anything that needs an owner decision.

### Review loop
Run the `pr-review-loop` skill (`.claude/skills/pr-review-loop/SKILL.md`). It holds the rules, the reviewer prompts and the stop conditions; they are not repeated here.
