# Working agreement for Claude sessions on Sawlog

Read `NOTES.md` first, then the spec for the step you are on (`docs/step1-oracle-design.md` for step 1). Read `docs/errata.md` so you do not repeat a recorded mistake.

## Ground rules
The working agreements in `NOTES.md` apply (generated or public data only, no credentials, benchmarks from the owner's Mac, few em dashes). In addition:
- The design doc is the spec. Never change it silently. If you find an ambiguity or a mistake, stop and tell the owner.
- Do not touch `placeholder/`.
- Test first, in small steps. Show the failing run, then the passing run. Run things and show real output.
- If the same bug survives two attempts, stop and ask.
- Record your own mistakes and which check caught them in `docs/errata.md` as a proposed entry.

## End-of-session process (automatic, for every coding session)

When the work for the session is finished and the tests pass, do all of this without waiting to be asked. This standing instruction replaces the older "commit and push only when asked" rule, but only for this process, and only on the session's `claude/...` branch. Never push to `main`, never merge, never force-push.

1. Run the full test suite and show the result.
2. Commit on the session branch and push it.
3. Open a pull request against `main`. Fill in a summary, how it was tested, and any spec questions or errata proposals.
4. Run the review loop below.
5. Report to the owner: the PR link, how many review rounds ran, what was fixed, anything the reviewer raised that you chose not to act on and why, and anything that needs an owner decision.

### Review loop
Run the `pr-review-loop` skill (`.claude/skills/pr-review-loop/SKILL.md`). It holds the steps, the reviewer prompt and the stop conditions.
