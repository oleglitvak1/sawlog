# Errata: what the AI got wrong, and which check caught it

This is the running record asked for in `NOTES.md` (proof method, item 5). Each entry says what was wrong, who or what caught it, and what changed. The drafts come from an AI model. Reviews, tests, the Python oracle and benchmarks decide what is right.

## 1. Step 1 design doc, first draft (reviewed by a different model)

An independent review by a different model, run read-only against the draft, found problems the drafting model did not. Four of the most serious were reproduced with throwaway Python before the doc was revised.

| Problem in the draft | How it was caught | Fix |
|---|---|---|
| The IP rule did not say whether the optional port may be given up, so a regex and a hand-written scanner would disagree on `10.0.3.17:123456` | Review, reproduced with Python `re` | Rule states the retry without the port, with both examples in the table |
| "Non-ASCII is escaped" left the JSON escape table open (DEL, ESC, case of hex, surrogate pairs) | Review, reproduced with `json.dumps` | Exact escape table in section 5 |
| The `\xNN` escape for invalid bytes collided with literal `\x80` text | Review, reproduced | Replaced by `surrogateescape` (`\udc80`), which is injective |
| An empty file counted as one blank line under one natural implementation and as zero under another | Review, reproduced | Spec says an empty file has zero lines, plus fixtures |
| `<HEX>` letter case and `0X` unstated | Review | Stated: either case, both `0x` and `0X` |
| Five passes can be wrongly fused into one scanner (about 0.5% of random strings differ) | Review, fuzzing | Passes declared normative, fusion allowed only if fuzz-proven equivalent |
| The tiny generator could not meet its own coverage contract (long line larger than the file, rare events absent from about 1,000 lines) | Review | Scheduled guaranteed events, scaled long line, manifest |
| Random invalid bytes and truncations would flood `rare` with generator noise | Review | Bad bytes and cut points drawn from small fixed sets |
| End-to-end tests checked only totals, which hold even for a wrong normalizer | Review | Generator manifest as an independent check |
| No analyzer command line, and a pure scanner would be a weak speed yardstick | Review | Section 7: interface, and a regex variant as the fair baseline |

Lesson: a spec written by one model has blind spots that a different model, plus a few lines of executable checking, finds quickly. Every claim in the revised doc that could be run was run.

## 2. Step 1 design doc, revised version (second review by a different model)

A second read-only review of the revised doc found no problem in the normalization, decoding or JSON rules (a scanner written only from the text matched a regex version on 950,000 fuzz cases). The remaining problems were in the generator and the harness, and a few ambiguous sentences.

| Problem in the revision | How it was caught | Fix |
|---|---|---|
| The report cache was keyed by input hash only, so an oracle fix would serve stale reports, and a `scan` versus `re` check would read the cached report and never run | Review | Key includes `format_version` and a hash of the analyzer source. `--no-cache` for the scan versus re check |
| The manifest assumed one template per shape and did not guarantee distinct expected templates or unique one-offs | Review | Expected template is a function of vocabulary choices, distinctness is asserted at startup, one-offs use a digit-free counter, manifest keyed by template |
| A message starting with a space (`INFO  x`) had two readings | Review | Grammar says the byte after the level is a space and the message is everything after it |
| The non-empty final segment rule was not tied to the CR strip (`\r` gave 1 line or 0) | Review | Checked on raw bytes, with expected totals for each fixture |
| `totals.bytes`, size units, what `--clean` keeps, event overlap, and the long line filler were unspecified | Review | Defined in sections 5 and 6 |
| The chunk-merge notes missed chunk boundaries, per-template levels, merge-time `rare`, and the full-normalize-before-cut rule | Review | Section 10 rewritten |
| The known-limitation note about URLs was wrong | Review | Reworded with an example |
| The fuzz alphabet lacked `+ @ % ~` and a non-hex letter, and cut-position fixtures were missing | Review | Alphabet extended, fixtures added |

Lesson: the first review found problems in the rules themselves, and the second found them in the surrounding machinery. Both times the findings were cheap to confirm by running a few lines of code, which is why the doc now says what to run.

## 3. Step 1a, the Python analyzer and its tests (approved by the owner)

Mistakes made by the AI drafting model while building the analyzer. None were in the spec. The first three were caught by running the tests, the rest by the independent review of the pull request (a second model, several rounds).

| Mistake | How it was caught | Fix |
|---|---|---|
| A test asserted that normalizing the output of the normalizer again changes nothing. The spec never says that. `/10.0.0.1:80/x` becomes `<PATH>:<NUM>/x`, and on a second run `/x` is a fresh path because `>` is a non-word byte | The test failed against the (correct) scanner | Replaced by the claim the spec does make: a placeholder is never re-matched on its own |
| A whole-file fixture expected `bytes` of 63 for two 31-byte lines joined by CRLF. 31 + 2 + 31 is 64 | The test failed. The analyzer's number was checked by hand and was right | Fixed the expected value |
| The first scan versus `re` fuzz drew random strings from the adversarial alphabet and mixed fragments. A deliberately broken `re` pattern (IP port allowed 6 digits instead of 5) survived 300,000 cases, because that shape is rare in random text | A mutation check: break one `re` rule on purpose and see whether the fuzz notices. The table test caught it, the fuzz did not | Added a structured generator that perturbs the length of each part (octets, ports, UUID groups, hex runs). It catches all six mutations tried |
| The CLI test took its expected report from `analyzer.report_bytes`, the code under test, which breaks the rule in design doc section 8 | PR review, round 1 | Literal hand-written expected report |
| Every whole-file fixture had counts that sorted the same way as first lines, one level per template, and no template near the 90% mark, so the count-descending sort, per-template level counting and the `new` boundary and denominator were untested | PR review, round 1, by mutation: the reviewer changed each rule and the suite still passed | Added a sort and multi-level fixture and boundary tests for `new` (exactly 90%, blank and unparsed lines in the denominator). All four mutants are now killed |
| No test showed that a template or a sample keeps leading and trailing whitespace, so a `strip()` in the wrong place survived | PR review, round 2, by mutation | Added a whitespace fixture with its report written by hand |
| The 24-byte timestamp shape check was effective at only 4 of its 24 positions (the other negative cases were rejected earlier by the space check, or were bad at two positions at once). The equal-count tie-break could not be told from last-line or first-timestamp order. The CLI log was pure ASCII with LF endings, so reading the input in text mode would have gone unnoticed | PR review, round 3, by mutation | One case per timestamp byte, a tie-break fixture with reversed last lines and timestamps, a CRLF line and an invalid byte in the CLI log, a leftover-CR and trailing-tab fixture, and an `--out` overwrite test |
| `new` was only ever tested with one entry, so its ascending order could not be told from count order. Grouping by the cut template and the rule "normalize in full, then cut" were tested on helpers only, never through the report | PR review, round 4, by mutation | Tests through the report for both normalizers: two entries in `new`, two messages differing after byte 256 forming one template, and a 300-byte path followed by a number |
| TRACE and FATAL were never counted in any report fixture. Per-template `levels` were only tested with INFO and WARN, where alphabetical and severity order agree. `time.first` and `time.last` were never tested with unparsed lines that carry a valid timestamp | PR review, round 5, by mutation | One fixture with TRACE, WARN, ERROR and FATAL on one template and unparsed lines with valid timestamps at both ends. Also an empty-stdin test and a test that the committed corpus is current |
| One stray byte added to the path or word byte class survived the suite, because only the bytes that appear in tests were pinned. Also, the rule "a path does not start right after `/`" could be broken in both normalizers at once without any failure, since only scan-versus-`re` agreement checked it | PR review, round 6 and the bloat pass, by mutation | A sweep over all 256 byte values for both classes, and the table row `a//b` |

A final pass looked for bloat instead of bugs. It removed dead code (an unused constant, a helper only its own test used, unreachable JSON branches) and about 17 tests that the other tests already covered, each removal checked by mutation to lose no detection power.

Lesson: a fuzz or a fixture that has never failed has not been shown to work. Break the thing on purpose and see. Independent review found gaps that the author's own tests missed, each by mutation.

## 4. Mutation catalogue and repo rules check (approved by the owner)

Mistakes made by the AI drafting model while writing the two checks that came out of entry 3. The first three rows were caught by running the checks on themselves, the last by the PR review (rounds 1 to 3).

| Mistake | How it was caught | Fix |
|---|---|---|
| The first tests for `scripts/check_rules.py` left three deliberate bugs alive: the `placeholder/` test also passed when the prefix lost its slash, diffing against the base tip instead of the merge base went unnoticed, and an ordinary lowercase word that is also a model family name could have been flagged | Mutation check of the new script: 16 mutants, 3 survived | Three tests, with expected values taken from the rule text. All 16 killed. These mutants were run by hand and are not in the catalogue, which only replays mutants of `sawlog_ref` |
| The first tests for the mutation runner did not cover an entry whose old and new text are identical, overlapping edits, or a suite that hangs. A fourth survivor was a redundant branch, which was deleted instead of tested | Mutation check of the runner: 11 mutants, 3 survived plus the dead branch | Three tests, dead branch removed. All 11 are now killed |
| One catalogue entry (`new-reverse-order`) was a syntax error, so a naive runner would have counted it as killed | The runner compiles each mutant before running the suite and reports a broken one as an error | Entry rewritten. The compile check stays |
| Even after that, three PR review rounds found more survivors in the tools: most of the model-name regex untested, "uncommitted" changes untested, edit order and the length guard in the runner untested, a binary file that could stop the check (`break` instead of `continue`), non-UTF-8 files, allow-list matching, a stale equivalent that errors, and `--no-cachex` wrongly listed as equivalent (the usage text in the spec shows it) | PR review, rounds 1 to 3, by mutation | A table test for the regex, a test for each other gap, a usage-text test, and the mutant moved out of the equivalent list |

Lesson: this is entry 3 again, one level up. The checking tools needed the same treatment as the code they check.

## 5. Generated mutants and the review loop (approved by the owner)

Mistakes made by the AI drafting model while building the generator and the ratchet, and gaps in older tests that the generator found on its first full run.

| Mistake | How it was caught | Fix |
|---|---|---|
| Three gaps in the oracle's own tests that five review rounds had not found: the byte after the timestamp was only tested with a few values (`line[24] < 0x20` survived), the IP port class could be widened with `x` or `Z`, and an input path sorting before `-` (such as `+in.log`) could be taken for stdin. The spec's usage line (`INPUT`, the program name) was checked only as a substring | First full generated run, 170 survivors triaged by hand and by a differential probe over random logs | A sweep over all 256 bytes for each separator, an IP boundary sweep (before, after the groups, after the port), a CLI test with such paths, a stricter usage test |
| The new IP sweep expected `1.2.3.4` to normalize to four `<NUM>`. The NUM rule takes `1.2` as one token, so the answer is `<NUM>.<NUM>` | The test failed against the (correct) scanner | Expected value corrected by hand from section 4 |
| The first generator proposed probes that were already members (`g`, `x`, `Z`, `_` into `[A-Za-z0-9_]`, `_` into a table that has it), so 48 of the first 170 survivors were noise | Triage of the first full run | The generator skips a probe when the class, or every table the literal feeds, already has it. A test on the tiny project |
| The generator mutated the pieces of an f-string, which gives code that does not compile | Running the generator over stdlib modules, not a test | Pieces of an f-string are skipped, and an edit that does not compile is dropped (both tested) |
| A mutant that grows a buffer in a loop used all the memory of the sandbox and the kernel killed processes | A warning during the first sample run | The runner caps the address space of each suite run, with a test |
| `-k` without `--sample` crashed in the report line, which no test reached | Running the command by hand | A test for the filter path |
| The first tests of the generator and the ratchet left 14 of 51 hand mutants alive: no `while`, comprehension, conditional expression, chained comparison, `in` or `is`, single-number quantifier or lazy `??` in the tiny project, no test of `--list`, of a failing baseline, of the order of a sample, or of the minimal context of an edit | Mutating the new tools by hand, as the rules ask (the tools are not replayable by the catalogue) | Tiny project extended and a test per gap. Eight mutants remain, all equivalent (the PR review then found seven more gaps in the same tools, all with a test now): `>=` against `>` on a full-size sample, a redundant baseline check in `exit_code`, ids that carry file, line and operator in the clear as well as in the hash (three), the guarded empty-literal truncation, an unreachable second `and` token, and the default timeout value |

Lesson: a machine that explores the mutant space found in one run what rounds of reviewers had been finding one at a time, and the generator itself needed the same treatment (hand mutation of the tool) as the code it checks.

## 6. Generated mutants for the tools (approved by the owner)

Mistakes made by the AI drafting model while pointing the generator at `scripts/check_rules.py`, and what that run found in older code.

| Mistake | How it was caught | Fix |
|---|---|---|
| A bug that had been in `check_rules.py` since it was written: a file deleted from git and recreated (untracked, with an em dash or a model name) was never checked, because the diff's `D` status was not overridden by the untracked pass. Its tests had never created that state | First generated run of the scripts target, then a differential probe over real git repos | Fixed in the script, with a test that fails on the old code |
| Eight ledger reasons for the scripts target were false (for example "a deleted file is not on disk"; "rev-parse already fails without these flags"). The probe I used to back the reasons had no scenario for an ignored file removed from the index, an unborn `HEAD`, a tree or range as base, or a non-UTF-8 name | PR review, round 1: the reviewer rebuilt the mutants and found inputs where they differ | The probe battery was widened, a test per scenario kills the mutants, the nine entries left the ledger, the other 22 were re-checked |
| A generated run could not start: the 1 GiB address-space cap made `git commit` fail inside the scripts tests, and nested runs of the tools could not raise their limit above the parent's | First runs, `BASELINE FAILED` | The limit is a per-target setting (2 GiB for scripts, 4 GiB for tools) with tests |
| The first tools command copied only `python/`, but the tools' tests look at the whole repo | Baseline failure again | The tools target copies the repo root and runs from `python/` |
| I planned to cover all three tool files and the whole scripts target in CI. A 40-mutant sample of the tools had 15 survivors and took 8 minutes, and `mutation_check.py` alone took 78 minutes with 184 survivors of 317 | Measuring before wiring it into CI | The tools target is defined and measured but not triaged and not in CI, and the PR says so |
| A first probe battery committed on `main` and compared against `main`, so most diffs were empty and it flagged 43 of 60 killed mutants instead of 60 | Validating the probe on mutants known to be killed, before trusting it on survivors | The base is a tag, and the probe is validated the same way every time the battery grows |

Lesson: a ledger reason is a claim about every input, and a reviewer who rebuilds the mutants can test it. State what was run next to each reason, and validate the probe on mutants that are known to be killed before believing "no difference".

## 7. The log generator (step 1b) (approved by the owner)

Mistakes made by the AI drafting model while writing `loggen.py` and its tests. The first three were caught by running the tests, the fourth by reading them, the next three by mutation, and the last by the PR review.

| Mistake | How it was caught | Fix |
|---|---|---|
| The long line came out at 4095 bytes instead of 4096: the loop counted a separator after every word, so the joined text was one byte short whenever the last word ended exactly on the length | The length test failed for seed 4. Later a mutant that put the bug back survived the three-seed version of that test (the bug shows in about one file in seven) | A test over 30 seeds at each of several sizes, calling the long-line builder directly |
| A test expected one `connection refused` line per episode. An episode has two to five | The test failed on first run | The test now states the range |
| A vocabulary word contained a digit (`rejects_bad_utf8`), which the normalizer would have rewritten, so the template would have depended on the draw | A test that checks every vocabulary word for digits, written before the shapes | Word renamed |
| First drafts of three tests had placeholder assertions (`or True`, a bound that tested nothing about the data) | Reading the tests before mutating | Replaced by real checks (the cut-line lengths, the timestamp span) |
| About a third of the mutants were killed only by the two pinned-hash tests. A hash says that something changed, not what, so it hid weak tests: with the pins switched off, eight hand mutants survived (the long-line length, the 5% to 90% span of the schedule, the seeded order of events, the flush of the output buffer, level weights, shape weights, the manifest's `params`, IP octets over 255) | Running the generator mutants with the pin tests excluded | One test for each, with expected values from the spec text or by hand. The pins stay as a regression net and the catalogue says which entries only they kill |
| `late_count` was kept and never read (the manifest takes the count from the template record), and a duplicate call that wrote the first late line twice over | Two surviving mutants | Both removed |
| Three entries I first listed as equivalent were killed by the pins, because they change the bytes of the output. One mutant I wrote removed a line and left a dangling indent, and another named a method that did not exist (the trap of entry 4) | Replaying the catalogue; the runner reports a syntax error as an error, and I read the mutants before trusting a kill | The three moved to the killed list with a note, the other two rewritten |
| The generator proved weak against analyzer bugs outside the typical shapes: of 112 hand-written analyzer mutants only 18 were killed by the end-to-end test alone (CLI and edge-of-spec mutants cannot be, by design). Eleven more were within reach of realistic data | Running the analyzer catalogue against `test_loggen_e2e.py` only | Hex ids of 7 to 64 digits, `0x` and `0X` addresses of 1 to 16 digits, paths with `~ + @ %`, a diagnostic line that starts with spaces, `unparsed_samples` in the manifest. 31 of 112 are now killed; the rest are listed in the pull request |
| The flaky test pair drew its test name and attempt number independently, so it rarely failed and then passed on retry as section 6 says. A scheduled event could be preceded by a background line written after its offset, because an extra could cross the offset inside the step. Six pieces of the episode content (flaky test, assertions, failing test lines, compiler errors, the scheduled CRLF, a refused-connection recovery) were noticed only by the pinned hashes | PR review, round 1 (a second model), by experiment and by hand mutation | The pair shares its test name and passes on the next attempt, the step ends as soon as an extra crosses an offset, content and schedule tests, and 14 more catalogue mutants |

Lesson: the independent record only helps if its inputs are varied enough to reach the rules. Measure how many analyzer mutants it kills, and widen the data where that is realistic. And a pinned hash must never be the only thing that notices a change.


## 8. The comparison check and the benchmark harness (step 2) (approved by the owner)

Mistakes made by the AI drafting model while writing `python/sawlog_bench/` and its tests. The first four were caught by running the tests, the rest by the hand-mutation pass and the first generated sample.

| Mistake | How it was caught | Fix |
|---|---|---|
| The design doc says `wait4` gives the peak memory per child. It does, but the child's peak never reads below the parent's own peak: the kernel keeps the old address space's high-water mark across exec. With a 100 MB parent, a 60 MB child read 123 MB | Probing a `wc -l` baseline that showed 22 MB, then an experiment | Each run records the harness's own peak (the floor), a reading within 1 MiB of it is shown as `<=N`, and tests run the floor cases in a separate process. The design doc was not edited: this is reported to the owner as a spec deviation |
| `--only NAME ...` takes a list, so it swallows an `INPUT` path written after it | The first run of the compare tests | Paths go first (or after `--`), the help text says so. The spec's command line is unchanged |
| Counting stubs in the harness tests also counted the startup-estimate runs, so the test of "the reference must agree with its own warm-up" passed for the wrong reason, and the warm-up test never saw its slow first call | Reading the test failures of the new tests, and a hand mutant ("no warm-up") that was killed by only one test | The stubs count only calls on the benchmark input |
| A test "isolated" a memory check by running it in a fresh interpreter. The fresh interpreter inherits the test process's peak, so the assertion on its size failed in the full suite and passed alone | `scripts/check_all.sh` | The assertion now states what is true whatever the parent's size |
| Placeholder assertions again (`or`, `if False`) in three first drafts, and a wrong hand calculation of a coefficient of variation (22.7% instead of 20.3%) | Reading the tests before implementing | Replaced by real checks and a calculation written out next to the test |
| Eleven of 68 hand-written mutants of the new package survived (and one did not apply): stdin not closed, the environment replaced instead of extended, the context width of a byte diff, the container marker as a substring, an unsorted directory listing, only the last run's answer checked, the reference hash not taken from the warm-up, CPU time taken from wall time, minimum instead of maximum memory | Hand mutation before the PR | A test for each. Three more are equivalent (the `template` key in a matched pair is always equal, a stale sidecar next to an incomplete file is never trusted anyway, a single run has no spread) |
| Two tests assumed a quiet, small test process. The per-child memory test asserted that a small child reads far below a big one; on the CI runner the test process itself had peaked at 119 MB, so the small child read that floor, 6 MiB short of the threshold (python 3.10 failed, 3.13 was cancelled). The CPU test spun for 0.4 s of wall time, so under load the child got 0.12 s of CPU | The owner's report of the CI failure, then a rerun under 6 busy loops | The memory test states its claim against the floor ("not above max(floor, 64 MiB) + 2 MiB") and fails loudly if the floor is too big to mean anything. The spinner spins for CPU time. The affected tests pass repeatedly on 3.11, 3.12 and 3.13 and under parallel load; 3.10 is only run in CI |
| The run id hashed the machine facts including the load average, so two runs of one setup did not sort together | A test that read "the latest record" and got the wrong one | The load readings are left out of the id |
| A first generated sample of the new package (40 mutants) had 12 survivors, 30%, so the full set of 2134 would leave several hundred to triage | Measuring before wiring it in | The target is defined and measured, a first batch of gaps is closed, and the rest is listed in the pull request. It is not in CI yet |

Lesson: a measurement that comes from the operating system needs an experiment on its edge cases (a small child under a big parent) before it goes into a table, and a stub that counts calls must say which calls it counts.

## 9. Triage of the generated mutants of the benchmark tools (approved by the owner)

Mistakes and findings from triaging the 441 survivors of `--target bench` (2281 mutants then), made by the AI drafting model. The ledger now has 53 equivalents of 2236 mutants.

| Mistake | How it was caught | Fix |
|---|---|---|
| A real bug in `diff._structure`: when the `templates` key was missing from one report, nothing was reported, and the pair showed up as "same content, different bytes". My tests always had both keys | A survivor on the line that handled the key (a guard that could be removed without any test noticing) | The function was rewritten key by key. A test for a missing `templates` key on each side |
| A test of "a program that writes its report to `{out}` ignores its own stdout" printed the noise before writing the report, so sending stdout to the same file made no difference. The mutant (stdout to the report file) survived | A survivor, then an experiment with the noise printed after the write: the file came out as `noise` over the start of the report | The stub prints after writing |
| Dead code that no test could reach: a WRONG ANSWER flag in a function that is never called for a wrong row, and a path prefix conditional that I called always true. The second was not: it differed for a top-level key named by the empty string (`{"": {"a": 1}}`), where the old output looked like a top-level key `a`. I described the removal as dead-code cleanup, but it was a behaviour change | Survivors that no input reached; the review of the PR found the empty-key case with a repro | The first removed. The second is kept as the new behaviour (`.a`) with a test, and this entry says so |
| The interrupt tests started a harness in a subprocess and sent it SIGINT. A job started in the background of a non-interactive shell has SIGINT ignored, so the harness never got a KeyboardInterrupt and the baseline of the generated check failed, but only when it was started in the background | The baseline failed for every mutant in a loop run from the shell tool, and not when run directly. Debugging by writing the failing output to a file | The harness restores Python's default SIGINT handler first, so the test no longer depends on how the run was started |
| Two reruns of the generated check at the same time starved each other, and their baselines failed on timeouts. I first read it as a flaky suite | The failure went away when only one ran | Run one at a time |
| Six ledger reasons were false or too strong: "matched templates have equal `template` fields" (matching used Python equality, so 1, 1.0 and true matched while the diff called the content different), "the scratch name is never visible" (a program that uses `{out}` is given the path and can read it), and "the harness exits right after re-raising" for a library function. The probe had no scenario for any of them | The PR review, round 1, by experiments that showed the original and the mutant differing | Matching now uses the JSON text of the template, which was a real fix. The other reasons say what is true: visible to `{out}` programs but unspecified by the spec, and a timing race that no test can make deterministic. This is entry 6 again: a probe is only as good as its scenarios |
| A test failed only when the run was started with `nohup`: a signal ignored by the parent stays ignored in the child, so a child that sent itself SIGHUP survived | The PR review | The child resets the handler first. Tests that rely on a signal do so explicitly |
| The rewritten diff function put its findings in a new order (the findings for a non-list `templates` value moved among the others), and no test pinned the order | The PR review, by hand mutation | A test with a difference in each kind of field, with the exact order, and a comment in the code |
| About a third of the 441 survivors were wording: error and progress messages, option help, metavars. None of the first tests pinned them, because assertions used `assertIn` on part of a message | A survivor list sorted by line | Exact-message tests for what a user reads (usage errors, progress lines, output lines), the metavars checked against the design doc's own command lines, and a ledger entry for the rest only where the text is a scratch name or an alias |

The ledger reasons were checked with a probe: one battery of compare, bench and function scenarios (957 lines of transcript, normalized for timings, paths and ids) run on the original and on each mutant. The battery was validated first on 45 mutants that are known to be killed: it saw 44 of them. All 53 equivalents give the same transcript, except one that changes only the text of a stored shell command (`sort -r` against `sort -rn`), whose output is identical, as its reason says.

Lesson: when a tool is mutated by machine, the survivors that look boring (messages, defaults, option text) are where a gap in the tests hides most often, and a survivor on a branch no test reaches is sometimes a branch that should not exist.

## 10. The weekly run failed on a test that needs ripgrep (approved by the owner)

| Mistake | How it was caught | Fix |
|---|---|---|
| The only test that a floor or rival tool may print nothing ran `rg` and skipped itself without it. The CI runner has no `rg`, so the generated mutant that drops the `empty_ok` check survived there, while it was killed in the sandbox, which has `rg`. The pull request checks do not mutate `sawlog_bench`, so only the weekly run showed it | The weekly generated check failed twice (bench shard 2/4) | A test with a stub rival (`true`) that needs no `rg`, and an assertion that `rg-count` has `empty_ok` |

Lesson: a test that skips on a missing tool leaves its rule untested wherever the tool is missing. Pin each rule with a stub as well, and read the skip count in the CI log.

## 11. A wrong ledger reason, a crash and a missing operator (approved by the owner)

| Mistake | How it was caught | Fix |
|---|---|---|
| The reason for the `sort -rn` mutant in `impls.py` (entry 9) said `sort -r` gives the same order, because `uniq -c` right-aligns counts. It pads to 7 columns only, so from 10,000,000 the two differ | The review of the pull request of entry 10 | A test with a stub `uniq` that gives an 8-digit count. The ledger entry is gone, so entry 9's count of 53 equivalents and its `sort` remark no longer hold |
| An implementation that may print nothing, used `{out}` and never created the file aborted the whole run with exit 2 and no record | Found while reading `execute` for entry 10 | A missing file is "empty output" for every implementation |
| The generator never flipped `True` and `False`, so a dropped-to-default flag such as `empty_ok` had no mutant | The review of the pull request of entry 10 | The `bool-flip` operator. It found 23 survivors: tests for the real gaps (key order in diffed lists, the suite's flags, nested directories, the generator's error text, a scratch directory already gone) and ledger reasons for the rest |
| The first `bool-flip` rule said a literal `if` test was already covered by the guard operators. They skip literal tests, so it had no mutant at all, and no test held the rule to loop tests only | The review of the pull request of this entry (hand mutants of the rule) | Only a `while` test is excluded, with tests for `if`, both ternary positions and `while` |
| A new ledger reason for the timer flag in `runner.py` left out that a backgrounded grandchild keeps the process group alive | The same review (a widened timer race) | The reason now says so, as its sibling entry does |

Lesson: a reason that says "another operator covers this" or "nothing is left to kill" is a claim about behaviour. Run it before writing it down.

## 12. Two waiting commands that could not see the work finish (approved by the owner)

| Mistake | How it was caught | Fix |
|---|---|---|
| A loop waited with `pgrep -f` for a process whose command line held a given text. The loop's own command line held the same text, so it matched itself and ran to its time limit, about 9 minutes after the checks had finished | The owner asked why the quick checks took so long | Wait for the notice a background task sends when it finishes, or for one process id |
| The next waiting loop, on the checks of a pull request, had a `jq` filter that failed on every turn, so it could never have seen them finish | Reading its output while it ran | The filter was run once by itself before the loop used it |

Lesson: run the condition of a wait loop once, by itself, before looping on it. A loop whose condition is wrong looks the same as slow work.

## 13. The Rust skeleton (step 3) (approved by the owner)

Mistakes made by the AI drafting model while writing the Rust writer, the command line and `scripts/check_rust.sh`.

| Mistake | How it was caught | Fix |
|---|---|---|
| The report test used "all numbers different" values and none of them was 1, so a writer that drops a level that occurs exactly once passed | Reading the list of 57 hand mutants for a boundary that was not on it (`n > 1` for `n > 0`) | One of the level counts in the test is 1 |
| Three of eight deliberate breaks of `scripts/check_rust.sh` were stopped by an earlier check than the one they were meant for (the format check, or the dead-code lint instead of `unreachable_pub`), so they proved nothing about it | Printing which step stopped each run, not only the exit code | The three were redone so that only the intended check could fail |

Lesson: a deliberate break counts only when the check it was written for is the one that fails. Record where the run stopped, not that it stopped.

## 14. A model-name list that left out a family (proposed)

| Mistake | How it was caught | Fix |
|---|---|---|
| The repo rules check listed four model family names and left out a fifth, so a name or id from that family could have been committed | A review of the rule files after a model release, then a few calls of `model_token` | The family is in all three patterns of `check_rules.py`, with a test that failed first |

Lesson: a list of names goes out of date at a release. Check it against the current list of models then.

## 15. Tests of the line grammar that used one kind of wrong byte (proposed)

Gaps in the tests the AI drafting model wrote for the functions the owner then implemented in the chat. The functions passed them, and were right.

| Mistake | How it was caught | Fix |
|---|---|---|
| The timestamp test spoiled each position with one byte, `x`, so a check that accepts hex digits in a digit position, or that only rejects `x` in a literal position, passed | Hand mutants before the pull request: 2 of 30 survived | A sweep of all 256 bytes at every position and at both required spaces |
| The first test of the CR strip had no line that is only `\r`, which the spec names. A version that cuts two bytes would crash on it | Reading the owner's second attempt, which cut two bytes | The case was added |

Lesson: this is entry 3 again. One wrong value per position shows that the position is looked at, not what it accepts.

## 16. Pairing tests with one number on each line (proposed)

Gaps in the tests the AI drafting model wrote for pass 5, which the owner implemented in the chat.

| Mistake | How it was caught | Fix |
|---|---|---|
| No input had two numbers, so a version that never reset its "inside a number" flag passed and dropped every number after the first | Tracing the owner's third attempt, which passed the tests | `worker-3 took 12ms` was added |
| No input had two decimals, so a flag for "this number has its dot" that was never reset passed | Tracing the owner's two-flag attempt | `from 1.5s to 2.5s` was added |

Lesson: state that lives across a loop needs an input that reaches it twice.

## 17. Pass 4 tests without short inputs or runs of separators (proposed)

Gaps in the tests the AI drafting model wrote for pass 4, which the owner then implemented. The finished function handled both.

| Mistake | How it was caught | Fix |
|---|---|---|
| No test had the shortest match, `0x1`, as a whole input, so a length shortcut that copies it unchanged passed the tests for short text | The owner asked about lines shorter than the shortest match, and the added test failed on the owner's draft | `pass_4_short_inputs` |
| No match had two boundary bytes in a row next to it | The owner asked whether a delimiter can be several characters | `pass_4_runs_of_separators` |

Lesson: list the shortest input, the shortest match and repeated separators before writing a scanner's tests.
