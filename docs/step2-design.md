# Step 2 design: the answer comparison and the benchmark harness

Status: approved by the owner, who accepted the recommendation on all 11 open questions (section 10, relayed through the parent session). Nothing here is implemented yet.

This covers plan item 2 in `NOTES.md`. It rests on `docs/step1-oracle-design.md` (sections 7, 8 and 10 especially) and on the code as merged. Two tools come out of it:

- `compare`: runs two or more implementations on the same input and checks that they give the same report. Any mismatch is a bug before any speed number counts (proof method, item 2).
- `bench`: times implementations and reference tools on generated files, checks every timed run's answer, and records the result together with the machine it ran on.

Both are Python, stdlib only, and run on Python 3.10 or newer (CI runs 3.10 and 3.13). Both are POSIX only (Linux and macOS), because the harness uses `os.wait4` to get per-process CPU time and peak memory.

## 1. Goals and non-goals

Goals
- One command to check that every implementation agrees byte for byte on a set of inputs, with an explanation when it does not.
- One command to time implementations honestly: several runs, variance recorded, the answer checked on every run.
- Easy for the owner to run on their own machine, with output that says which kind of run it was and on what.
- Ready for Rust: the tools take any command that writes the canonical report, so step 3 plugs in without changing them.

Non-goals
- Implementing or tuning any engine.
- Cold-cache timings. Every timed run is on a warm page cache (one discarded warm-up run per file). Cold-cache numbers depend on the disk and cannot be compared across machines.
- Charts or a web page. The output is JSON for machines and a Markdown table for people. Charts belong to the write-up in step 7.
- Windows.

## 2. What an implementation is

An implementation is a name and a command template. The template contains `{input}`, which is replaced by the path of the input file. The command must write the canonical report (step 1 section 5) to stdout and exit 0. A template may use `{out}` instead of stdout: it is replaced by a temp file path and the tool reads the report from there. Commands run without a shell (the template is split with `shlex`), so a path with spaces or quotes is safe.

Built in now:

| Name | Command |
|---|---|
| `py-scan` | `python3 -m sawlog_ref.analyzer --normalizer scan --no-cache {input}` |
| `py-re` | `python3 -m sawlog_ref.analyzer --normalizer re --no-cache {input}` |

`--no-cache` is always passed, as the step 1 doc requires for a scan versus re check. (The cache itself is not built, see question 7.)

The Rust engine (step 3) is added on the command line as `--impl rust="target/release/sawlog report {input}"`. Its command line is defined in the step 3 spec, not here.

While Rust does not exist, the second implementation is the analyzer's other normalizer. That is a real check and not a placeholder: the step 1 fuzz compares the two normalizers on single messages, and the corpus and tiny files in the tests compare reports. Step 2 adds whole-report agreement on the small, medium and large generated files, which no test does today, and it proves the tool itself before Rust needs it. The tools' own tests use deliberately broken implementations (section 8).

The first implementation named is the reference. The default reference is `py-scan`, the semantic oracle.

## 3. The comparison check

```
python3 -m sawlog_bench.compare [--suite smoke|full] [--impl NAME=TEMPLATE ...] [--only NAME ...]
                                [--timeout SECONDS] [--max-diffs N] [--data-dir DIR] [INPUT ...]
python3 -m sawlog_bench.compare --reports A.json B.json
```

Inputs are either listed paths or a suite (section 3.1). `--impl` adds implementations to the built-in two. `--only` restricts to the named ones, the first being the reference. `--reports` compares two existing report files and runs nothing, which is also how a mismatch is re-examined later. `--timeout` is per run (default 3600). `--max-diffs` caps the explanation (default 20). `--data-dir` is where generated files live (default `data/`, gitignored).

Exit codes

| Code | Meaning |
|---|---|
| 0 | every implementation gave the same bytes as the reference on every input |
| 1 | at least one mismatch (the explanation is printed) |
| 2 | usage or I/O error (missing input, bad template, unreadable file) |
| 3 | an implementation failed to run: non-zero exit, crash, timeout, or empty output. This is reported apart from a mismatch because it is a different kind of bug |

If both a mismatch and a failure occur, the exit code is 3 and both are printed.

### 3.1 Suites

- `smoke`: the committed corpus files in `python/tests/corpus/*.log`, plus generated `tiny` files for seeds 1, 2 and 3 (messy, `--clean`, and `--no-final-newline` each), plus `small` for seed 42. Takes under a minute for the Python pair.
- `full`: `smoke` plus `medium` for seed 42 and `large` (1 GB) for seed 42. The large file needs a few GB of free disk and several minutes per Python run, so it is for the owner's machine. The generated files are made with `sawlog_ref.loggen`, reused when present with a matching sha256 recorded next to them (the generator is deterministic, so a mismatch means the file is stale or damaged and it is regenerated).

### 3.2 What is compared and how

For each input, each implementation is run once. Its stdout (or `{out}`) bytes are hashed with SHA-256 while they stream in, and are kept only as needed:

1. **Fast path.** If an implementation's hash equals the reference's, the input passes for it. No parsing and no diff. This is what makes the large files cheap to compare.
2. **Slow path, only on a hash mismatch.** The two byte strings are parsed as JSON and compared structurally (3.3). If the structures are equal but the bytes differ, the difference is in the canonical form (key order, spacing, escapes, trailing newline), and the first differing byte offset is printed with 40 bytes of context on each side, escaped for display.
3. Output that is not valid JSON, is empty, or lacks a trailing newline is reported as such before any structural diff.

Nothing is "close enough". A single byte of difference fails.

### 3.3 The explanation of a mismatch

The structural diff is a list of findings, most useful first, capped at `--max-diffs` with a count of the rest. Paths use the report's own names. Findings:

- a top-level key present on one side only, or a differing scalar (`totals.lines: ref 1204 got 1203`);
- a differing level count (`levels.ERROR`);
- templates are matched by their `template` text, not by position, so that one extra template does not shift every later row. Reported: templates only in the reference, templates only in the other, and for matched templates each differing field (`count`, `first_line`, `first_ts`, `last_line`, `last_ts`, per-level counts). A row's position in the sort order is checked separately (`templates order: ref has X at index 3, got index 4`), since the sort is part of the spec;
- `rare`, `new` and `unparsed_samples`: elements present on one side only, and the first index at which they diverge;
- a note when `templates_total` disagrees with the list length on either side.

A finding always names the input and the implementation. The explanation is for people; the exit code and the first-line summary (`MISMATCH py-re vs py-scan on data/small.log: 3 differences`) are for scripts.

## 4. The benchmark harness

```
python3 -m sawlog_bench.bench [--sizes tiny,small,...] [--seed N] [--repeat N]
                              [--impl NAME=TEMPLATE ...] [--only NAME ...]
                              [--baseline NAME ...] [--no-baselines]
                              [--published] [--note TEXT] [--out DIR] [--data-dir DIR] [--timeout SECONDS]
```

Defaults: sizes `small`, seed 42, repeat 7 for `small`, 5 for `medium`, 3 for `large`. `--repeat N` overrides all. The Python implementations run once at `large` (see 4.3). `--out` defaults to `data/bench/`. `--note` is free text stored in the record (for example "plugged in, nothing else running").

Exit codes

| Code | Meaning |
|---|---|
| 0 | all runs finished and every answer matched the reference |
| 1 | a timed run gave an answer that differs from the reference: the timing is invalid and is printed as `WRONG ANSWER` instead of a number |
| 2 | usage or I/O error |
| 3 | an implementation or a required tool failed to run |
| 4 | `--published` was requested and refused (section 6) |

### 4.1 What is measured

For each input and each implementation, per run:
- **Wall time**: `time.perf_counter()` around spawning the process and waiting for it to exit. This includes interpreter or binary startup, because a user pays it. Startup is estimated separately by running the same implementation on the `tiny` file, and reported so it can be subtracted by a reader.
- **CPU time** (user and system) and **peak resident memory** of the child, from `os.wait4`, which gives the numbers per child process. (`resource.getrusage(RUSAGE_CHILDREN)` would give the maximum over all earlier children and is not used.) The kernel reports peak memory in KiB on Linux and in bytes on macOS, and the harness converts both to bytes.
- **Answer hash**: SHA-256 of the report, computed after the clock stops, and compared with the reference's. The reference hash comes from a first, untimed run of the reference on that input (this is also the warm-up for it).

Output goes to a file in the output directory, not a pipe, so that the cost of a reader does not enter the timing, and a 1 GB file's multi-megabyte report is not held in this process's memory.

### 4.2 How the runs are arranged

1. Generate the input (or reuse it, with the same sha256 rule as section 3.1).
2. One warm-up run of every implementation and baseline, discarded (except the hash of the reference).
3. `repeat` rounds. In each round every implementation runs once, in an order that is rotated from round to round. So slow drift (thermal throttling, background load) affects all of them equally instead of favouring whichever ran first.
4. Statistics per implementation from its wall times: minimum, median, mean, standard deviation, maximum, and the coefficient of variation (stdev divided by mean). The headline number is the **median**, and the minimum is shown beside it. A coefficient of variation over 5% marks the row `noisy`. Throughput is input bytes divided by the median, in MB/s with MB = 1,000,000 bytes.
5. The machine's load average is read before and after, and recorded.

No timing is ever discarded because it is slow. Outliers stay in the raw list; the statistics are the standard ones, computed with the stdlib.

### 4.3 Baselines

NOTES says to compare against good existing tools and to report honestly if we only tie. Two points make the honest version careful:

- No existing tool computes the same report. So the baselines come in two classes and the output says which is which.
- A baseline that does less work is a floor, not a competitor. Reporting "slower than `wc -l`" is true and unhelpful. Reporting "faster than a `sed | sort | uniq -c` pipeline that approximates the grouping" is the comparison a user cares about, and only that one is a rival.

| Class | Name | What it does | Answer-checked |
|---|---|---|---|
| Same task | `py-scan`, `py-re` | the oracle's two normalizers | yes |
| Same task | `rust` (step 3) | the engine | yes |
| Floor | `wc-l` | `wc -l`, the cost of reading the file and counting lines | no |
| Floor | `rg-count` | `rg -c ' ERROR '`, a ripgrep count of one level | no |
| Rival, approximate | `sed-sort-uniq` | `sed -E` rewriting digits and hex to placeholders, then `sort \| uniq -c \| sort -rn`. A user's usual way to group lines. It does not follow our rules (no paths, no UUIDs, no first and last line numbers), so it is not answer-checked | no |

A baseline runs only if its program is found on `PATH`. A missing one is recorded as `skipped: not installed` with the reason, and nothing is installed. The `sed-sort-uniq` pipeline runs through `sh -c` with the input path passed as an argument, not spliced into the command text. For a pipeline the peak memory is the largest of its stages, and its CPU time covers all of them.

The Python implementations run once, not `repeat` times, at `large`: the scanner takes minutes per 1 GB file (about 4 MB/s measured in the sandbox, see section 9). The single timed run is the one that is also hash-checked, and the record says `runs: 1` so nobody reads a variance into it.

## 5. The record

Each run writes two files to `--out`: `<UTC date>-<kind>-<id>.json` (the complete record) and a `.md` with the same table the harness prints. `<id>` is the first 8 hex digits of the SHA-256 of the record's `machine` and `params` blocks, so two runs on one machine and setup sort together.

The JSON has these top-level keys (the exact schema is pinned by a test):

- `schema_version`, `kind` (`"smoke"` or `"published"`, section 6), `started_utc`, `finished_utc`.
- `banner`: the exact sentence printed at the top and bottom of the run (below).
- `code`: git commit, whether the tree was dirty, and a SHA-256 of the harness source files. A published run needs a clean tree.
- `machine`: `platform.platform()`, machine architecture, CPU model (`/proc/cpuinfo` or `sysctl machdep.cpu.brand_string`), logical core count, total RAM, Python version and implementation, and these environment facts: the CPU frequency governor on Linux when readable, whether the power source is AC when readable, load average before and after, container or virtual machine markers found (section 6), and the versions of every baseline tool (`rg --version`, `sed` if it reports one). Fields that cannot be read are `null`, never guessed.
- `params`: sizes, seed, repeat counts, the implementation templates, `--note`.
- `inputs`: per input its size, sha256, seed, and flags.
- `results`: per input and implementation: `class`, `runs`, the raw wall times, the statistics, CPU time, peak memory, startup estimate, report sha256, `answer_ok`, or `skipped` with a reason.

Banner text:

- smoke: `SMOKE TEST: timings from an unverified environment, one-off numbers. Not a benchmark. Do not quote.`
- published: `PUBLISHED BENCHMARK: <machine summary>, <commit>, clean tree, answers verified on every run.`

The Markdown table has one row per implementation per input: median, minimum, coefficient of variation, MB/s, peak memory, ratio to the reference and to the fastest same-task implementation, and a flag column (`noisy`, `WRONG ANSWER`, `runs: 1`). A baseline's ratio is shown with its class, so a floor never looks like a loss and a rival never looks like a win it has not earned.

Smoke records are written to the gitignored `data/bench/`. Published records are meant to be committed by the owner, under `benchmarks/`, in a pull request of their own (question 5).

## 6. Smoke test versus published benchmark

| | Smoke test | Published benchmark |
|---|---|---|
| Purpose | does the harness run; rough shape of the numbers; catch a regression early | numbers that go in the write-up |
| Where | anywhere, including this cloud sandbox and CI | the owner's own machine |
| How requested | default | `--published` |
| Label | the smoke banner, in stdout, the `.md` and the JSON | the published banner |
| Requirements | none | all of the following, otherwise exit code 4 and a message naming the failed gate |

Gates for `--published`:
1. The git tree is clean and the commit is recorded.
2. No container or virtual machine marker is found: `/.dockerenv`, `container` in `/proc/1/environ` or `/proc/1/cgroup`, a hypervisor flag in `/proc/cpuinfo`, or a known sandbox variable in the environment. On macOS, `sysctl kern.hv_vmm_present` reports 1. (Question 4 asks how strict this should be.)
3. The repeat count is at least 5 for every input where more than one run is possible.
4. The comparison check passed for every input in this run, which `bench` ensures itself by checking every answer.
5. A `--note` is given. It is the owner's statement of the conditions (power, other load), which the tool cannot know.

The gates are heuristics that stop the obvious mistake (publishing a sandbox number), not a proof that a machine is quiet. The record always carries the facts, so a reader can judge.

## 7. Layout

```
python/
  sawlog_bench/
    __init__.py
    runner.py      spawn a command, per-child CPU and peak memory, timeout, hash of output
    impls.py       implementation and baseline definitions, template expansion, tool detection
    suite.py       input suites and generated-file reuse
    compare.py     the comparison check (command line)
    diff.py        the structural diff and its explanation
    stats.py       median, mean, stdev, coefficient of variation
    machine.py     machine and code facts, sandbox markers (reads are injectable for tests)
    bench.py       the harness (command line)
    record.py      the JSON record and the Markdown table
  tests/
    test_bench_*.py
benchmarks/        published records, committed by the owner (created with the first one)
data/              generated files and smoke records, gitignored
docs/step2-design.md   this document
```

`python/README.md` gets the new commands. `NOTES.md` status is updated in the implementation PR.

## 8. Test plan

Rules from `CLAUDE.md` apply: test first in small steps, expected values from the spec text, a hand calculation or an independent tool, and a mutation check of the new tools.

**Comparison.** Tests use stub implementations written as `python3 -c` commands that print fixed bytes, so the expected result is known by construction:
- identical bytes: exit 0. Not a single JSON parse happens on the fast path (a spy on the diff module).
- one report differing in each way section 3.3 lists, one case per way, each with the explanation written by hand in the test: extra and missing template, each template field, each of `totals`, `levels`, `time`, `rare`, `new`, `unparsed_samples` (element on one side only and divergence index), order of templates, `templates_total` disagreeing with the list length.
- same structure, different bytes: key order, one space, `é` versus the raw byte, no trailing newline, CRLF. Each must exit 1 and name an offset that is checked against a hand count.
- invalid JSON, empty output, non-zero exit, a crash, a timeout, a missing input, a bad template: exit codes 3 and 2 as in the table. Mismatch plus failure: exit 3 with both printed.
- a property test: take a real report from `analyzer.report_bytes` on a corpus file, apply every single-field edit from a list built by hand with `json` (not by the diff code), and require exit 1 and the edited path in the explanation. Zero false positives on the unedited report.
- end to end: `py-scan` against `py-re` on the corpus and on the tiny files, exit 0. Also `py-re` against a wrapper that flips one count in the output, exit 1.
- `--reports` mode on two files.
- the large-file path: a generated multi-megabyte report is hashed in streaming chunks, checked by hashing it with `sha256sum` (independent tool).

**Harness.**
- statistics against `statistics.median`, `statistics.stdev` and hand-computed values on fixed lists (including 1, 2 and an even number of values, and a zero mean guard for the coefficient of variation).
- timing with a stub that sleeps a known time: the median is within stated bounds, and the order of runs follows the rotation rule (checked on a recorded execution log, not on timings).
- the warm-up run is excluded from the statistics and its hash is used as the reference.
- peak memory: a stub allocating a known 64 MB buffer reports at least that, and a second stub allocating 8 MB reports less than the first, in the same run (this catches the `RUSAGE_CHILDREN` mistake: with it the second would report the first's peak).
- CPU time: a stub that spins reports CPU time close to wall time, one that sleeps reports near zero.
- a timed run with a wrong answer gives exit 1 and prints `WRONG ANSWER` with no number; a non-zero exit gives exit 3.
- a baseline tool missing from `PATH` (the test points `PATH` at an empty directory) is recorded as skipped with a reason and does not fail the run.
- `sed-sort-uniq` on a five-line file whose expected output is written by hand.
- every `--published` gate, each failing alone with its own message and exit 4, and the passing case with all gates satisfied by injected facts. The machine module takes its file reads and environment as arguments, so the tests feed it fixture `/proc` text for a Docker case, a VM flag case and a bare metal case.
- the record: JSON schema pinned (keys, types), banner present in stdout, `.md` and JSON for both kinds, `null` and not a guess for an unreadable field.
- a real run: `bench --sizes tiny --repeat 2` completes and its record validates. CI runs it, and the timing it records is never looked at.

**The tools' own mutation check.** The new package is a tool, so the catalogue cannot replay it. Before the pull request opens: (1) mutate it by hand in at least the following ways and keep a test that kills each: the fast-path hash check inverted or removed, a diff finding dropped for each section 3.3 kind, matching templates by position instead of text, `RUSAGE_CHILDREN` in place of `wait4`, a round-robin that never rotates, the warm-up kept in the statistics, median replaced by mean or by minimum, sample stdev replaced by population stdev, the KiB and byte conversion swapped, each published gate removed, the banner missing from one of the three outputs, exit codes swapped, the skip of a missing baseline turned into a failure; (2) point the generated-mutant check at the package as a new target (`--target bench`, its own ledger) and triage every survivor, as for the other targets. Question 9 asks whether that target goes into CI. Every ledger reason is backed by a probe, and the probe battery is first validated on mutants that are known to be killed (errata entry 6).

**Review.** The implementation PR gets the full review loop. This design PR is docs only: the deterministic checks and one light read.

## 9. A first look (sandbox, smoke, not a benchmark)

Taken once while writing this document, in the cloud sandbox: 4 cores, Python 3.13, ripgrep 14.1.0 present. One run each, no warm-up, no variance, `time` in the shell. They are here only to show what the tools will be dealing with, and to justify two choices in this document.

On the generated 10 MB file (seed 42, messy):

| Command | Wall time |
|---|---|
| generator (`loggen`) | 1.8 s |
| `py-scan` | 2.4 s (about 4 MB/s) |
| `py-re` | 0.7 s (about 15 MB/s) |
| `rg -c ERROR` | 0.008 s |

The two Python reports had the same SHA-256, which is the comparison check in miniature. It also shows that `re` is about three and a half times faster than `scan`, so `re` is the yardstick Rust must beat, as step 1 section 7 says. And `rg -c` shows why a floor is not a rival: a counting tool over a warm file will always be far ahead of a tool that groups lines, and the write-up has to say what each one does.

## 10. Open questions

**Decided: the owner accepted the recommendation on every question below.** The one addition to 2 is that other tools (`lnav`, `angle-grinder` and similar) are run on the owner's machine through `--impl`, not built in. Where the text above or below says "recommended", read "decided".

1. **Where does the code live?** Options: `python/sawlog_bench/` (next to `sawlog_ref`, same test discovery, the mutation tooling already works from `python/`), or a top-level `bench/` directory. *Recommended: `python/sawlog_bench/`.* The Rust benchmark will later call it, which is no reason for it to live outside the Python tree.
2. **Which baselines?** The set in 4.3: `wc -l` and `rg -c` as floors, `sed | sort | uniq -c` as the one approximate rival, only if on `PATH`. Others considered: `grep -c`, `awk` counting, `lnav`, `angle-grinder`, `klp`. *Recommended: the three above only.* The tools that actually group log lines (`lnav`, `angle-grinder`, and similar) are the fair rivals for step 3 on, but they are not installed here and nothing may be installed. The owner can add them on their own machine with `--impl` as a template, and they would be listed as rivals that are not answer-checked. The write-up must state that no tool produces our exact report.
3. **Sizes, seeds and repeats.** `small` is the default smoke size. `medium` and `large` are for the owner's machine. Headline timings use seed 42 with the default messy mix. Other seeds (1, 2, 3) are for answer comparison on `tiny` only, because the file contents differ slightly by seed and timing variance from content would be confused with run variance. Repeats 7, 5 and 3, minimum 5 for a published run where more than one run is possible. *Recommended as stated.* Does the owner want a `--clean` timing as well, to show the cost of the messy inputs? Recommended: not in v1.
4. **How strict are the published gates?** The gates in section 6 refuse any run that looks virtualized. A Linux container on a Mac would be refused, which is right for a published number, but the owner may want to publish a run from a Linux box they own that happens to be a VM. *Recommended: no override flag. A refused run is recorded as smoke.* The owner can say if they want a `--published-anyway` that stamps the fact into the banner instead.
5. **Where do published results go?** Recommended: `benchmarks/<date>-<machine>.json` and `.md`, committed in a PR by the owner, so every published number has a commit, a machine description and the raw timings next to it. Smoke records stay in the gitignored `data/bench/`.
6. **The Rust command line.** The harness takes any command template. The step 3 spec has to say what it is. *Recommended: the Rust binary accepts the same `INPUT` argument and writes the canonical report to stdout, so `{input}` alone is enough.*
7. **Build the report cache?** The step 1 doc describes a cache of reports for the large files, not yet built. The comparison check runs each implementation once per file, so the cost is one Python run per input per check. At the rates in section 9 that is about 1 minute for `py-re` and 4 minutes for `py-scan` per 1 GB file. *Recommended: do not build it in step 2.* It only pays when the same 1 GB report is re-checked many times, and it adds a place for staleness bugs (errata entry 2). Revisit when the large check hurts.
8. **Memory and CPU time.** Recommended to record both, as above, even though the plan names only speed. Peak memory matters for step 3 (the template table has no cap, step 1 section 11) and CPU time becomes necessary to read step 4 (multi-core) results honestly.
9. **Generated-mutant target for the new package, and CI.** *Recommended: add `--target bench`, measure its time, triage every survivor, and put it in the weekly CI run only if a full run takes more than about 5 minutes, or in the pull request sample if less.* The `tools` target took 13 minutes and is not in the PR check; this one should be smaller. Is the owner happy with the effort this adds to the implementation PR?
10. **Platforms.** POSIX only (Linux and macOS, the owner's Mac included). Windows is out. The machine module reads Linux `/proc` and macOS `sysctl` and returns `null` for anything else. *Recommended as stated.*
11. **Should `compare` also check the manifest?** The step 1 end-to-end test already compares the report with the generator's manifest on `tiny`. *Recommended: no, keep `compare` to implementation against implementation.* A manifest check on `small` and larger is cheap to add later if wanted.
