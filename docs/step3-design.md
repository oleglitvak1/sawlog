# Step 3 design: the Rust engine, single core

Status: the owner accepted all the recommendations and the lint choices on 2026-12-23. Section 12 records them as decisions. Implementation is under way, in the order of section 10; `NOTES.md` says how far it has got.

This covers plan item 3 in `NOTES.md`. It rests on `docs/step1-oracle-design.md` (the spec: sections 2 to 5 for behaviour, section 10 for notes on the port) and on `docs/step2-design.md` (the tools that decide whether the engine is right and how fast it is). It adds no behaviour. The Rust engine must give the same bytes as the Python oracle on every input, and where this document and step 1 disagree, step 1 wins and this document is wrong.

## 1. Goals and non-goals

Goals
- A Rust program that reads a log file and writes the canonical report of step 1 section 5, byte for byte identical to the oracle's, on every input including the messy and adversarial ones.
- Single core, with a plain and readable first version. Then measured, then optimized one step at a time, each step kept only if measurement shows a gain (proof method, items 2 and 3).
- A shape that step 4 (multi-core) can extend without a rewrite: the work on a block of bytes is separate from the final assembly of the report.
- Every claim of the form "faster" backed by a published benchmark run on the owner's machine, with the answer checked on every run.

Non-goals
- Multi-core, SIMD, agent mode, the Python package, the cache. Steps 4 to 6.
- Any change to the grammar, the rules or the report. Those go through step 1 first (step 1 section 10, last line).
- Cleverness before measurement. The first version follows the five passes literally.

## 2. Ground rules for the port

These come from step 1 section 10 and from the errata, and they decide the shape of the code.

- **Hand-written byte scanners, no regex engine.** The five passes are the definition. A fused scanner is allowed only as a measured optimization, proven against the five-pass version (section 8).
- **Raw bytes everywhere.** No `str`, no `String` on the input path. A line is `&[u8]`. Invalid UTF-8 is not an error and a Rust `from_utf8` call anywhere on input is a bug.
- **Split on `0x0A` only.** One trailing `0x0D` is stripped per line. The final segment counts only if non-empty on the raw bytes (step 1 section 2).
- **Normalize the whole message, then cut to 256 bytes.** Never normalize a prefix (step 1 section 10).
- **ASCII-only classification, locale-free.** Hand-written byte tables, not `char::is_alphanumeric`.
- **The report is written by our own writer.** `serde_json` defaults do not produce the section 5 escape table (step 1 section 5, item 3), and its map ordering is not our contract. The writer is a few dozen lines and is tested byte for byte.
- **No hidden nondeterminism.** The template table may be a hash map, but nothing in the output depends on its iteration order: the report is sorted by the total order of step 1 section 5 before it is written.
- **No `unsafe` in the engine** in step 3, with one possible exception: the mmap call, a measured step in 3b (decision 2). If it is used, it sits in one small function with a comment stating what it assumes.

Sharp points of the spec that the tests must hit one by one (each has a case in section 8): lone CR is content, CRLF strip, `\r` alone is one blank line, the BOM is not stripped, a level must be followed by a space, a message may start with spaces, the IP retry without the port, the HEX rule needing both a digit and a letter, `0X` in either case, `x 5.074204a` giving `x <NUM>.<HEX>` (passes are not fused), a template cut falling inside a UTF-8 sequence or inside a placeholder, invalid bytes written as `\udcXX` while the literal text `\udc80` is written `\\udc80`.

## 3. The command line

Decided in step 2 (question 6) and fixed here:

```
sawlog report [--out FILE] INPUT
```

- `INPUT` is a path, or `-` for stdin. The canonical report goes to stdout unless `--out` is given. Same options as the oracle where they exist. The oracle's `--normalizer` and `--no-cache` have no Rust counterpart (there is one normalizer, and no cache).
- Exit code 0 on success, including files full of unparsed lines. Exit code 2 for a usage or I/O error, with a one-line message on stderr. Nothing else is written to stdout, so `{input}` alone is enough for the harness: `--impl rust="target/release/sawlog report {input}"`.
- The subcommand is there because agent mode (step 5) will add siblings. `docs/step2-design.md` section 2 already shows `sawlog report {input}`. `python/README.md` shows `sawlog {input}`, and the skeleton pull request fixes that line (decision 1).

stderr text is not part of the compared output. It is pinned only for the usage errors a user reads (exact-message tests, as the errata of step 2 recommend).

## 4. Layout

```
Cargo.toml                       workspace; members below; placeholder/ excluded
rust-toolchain.toml              pinned toolchain
rust/
  sawlog-core/                   library: bytes in, report out. No file or process I/O.
    src/lib.rs                   analyze(bytes) -> Report; write_report(&Report, out)
    src/lines.rs                 splitting, CR strip, blank rule
    src/grammar.rs               timestamp and level
    src/normalize.rs             the five passes (the reference formulation)
    src/table.rs                 the template table and per-template statistics
    src/report.rs                finalize: sort, rare, new, samples; the canonical writer
    tests/                       integration tests and golden files
    examples/stages.rs           stage timing, section 9
  sawlog-cli/                    binary `sawlog`: arguments, reading the input, exit codes
    tests/                       end-to-end tests of the binary
docs/step3-design.md             this document
```

- The root `Cargo.toml` lists the two members and `exclude = ["placeholder/crate"]`. `placeholder/` is not touched (CLAUDE.md), and Cargo refuses to build a package that sits under a workspace root without being a member or excluded, so the exclusion is required, not optional. The CI job checks it with `cargo metadata` on the placeholder crate, without building it, because a build would write a `Cargo.lock` into `placeholder/`.
- The library is separate from the binary because the three front ends of NOTES (CLI, Python package, agent mode) share one core, and because the core then has no `std::fs` in it, which keeps it easy to test with byte strings.
- Package names: the binary package is `sawlog-cli` with `[[bin]] name = "sawlog"`. The crates.io name `sawlog` is owned by the placeholder (0.0.1). Which crate publishes under that name, and when, is a step 6 decision. Nothing in step 3 publishes.
- `rust-toolchain.toml` pins an exact stable release (the sandbox has 1.97.0), so CI and the owner's Mac build with the same compiler (decision 3).

## 5. The engine

### 5.1 Data flow

```
bytes ──▶ lines ──▶ parse header ──▶ normalize message ──▶ template table
                         │ (unparsed / blank counted here)         │
                         ▼                                         ▼
                    ChunkResult { totals, levels, time, samples, table }
                                          │
                                          ▼
                       finalize(ChunkResult) ──▶ Report ──▶ canonical bytes
```

`analyze(bytes: &[u8]) -> Report` is `finalize(process(bytes))`. `process` returns a `ChunkResult` that holds everything the merge rules of step 1 section 10 need: counts, first and last line and timestamp per template, per-template level counts, the first 5 unparsed samples, first and last parsed timestamps. `finalize` does the sort, `templates_total`, `rare` and `new`, which step 1 section 10 says must come from merged data. In step 3 there is exactly one chunk and no merge. Step 4 adds splitting and the merge in its own design document and may change this seam. It is drawn here so that step 4 does not have to move the rules around, nothing more.

### 5.2 First version (3a)

Plain, literal, slow where that is the simple choice.

- **Lines**: find `0x0A` with `position` on the slice, strip one `0x0D`, count. Line numbers are `u64`.
- **Grammar**: check the 24-byte timestamp shape, one space, one of six levels, one space. Anything else non-blank is unparsed. The first 5 unparsed lines are kept, cut to 120 bytes (raw bytes; encoding happens in the writer).
- **Normalizer**: five functions, `fn pass_n(input: &[u8], out: &mut Vec<u8>)`, applied in order, ping-ponging between two scratch buffers that live for the whole run, so the steady state allocates nothing per line. The scanners follow the table in step 1 section 4 and nothing else. After pass 5 the result is cut to 256 bytes.
- **Template table**: `HashMap<Box<[u8]>, Stats>` with the standard hasher. A hit does not allocate (lookup by `&[u8]`), a miss copies the key once. `Stats` holds `count`, `first_line`, `first_ts: [u8; 24]`, `last_line`, `last_ts: [u8; 24]` and `levels: [u64; 6]`.
- **Report**: `finalize` sorts by `count` descending then `first_line` ascending, then derives `rare` and `new` with integer arithmetic (`first_line * 10 > lines * 9`, in `u128` or checked `u64` so it cannot overflow).
- **Writer**: appends to a `Vec<u8>` or a `BufWriter`, keys in the sorted order step 1 section 5 lists. Text goes through the one escape function: decode UTF-8 with the Python rule (shortest form, no surrogates, at most U+10FFFF; every other byte taken singly as `U+DC00 + byte`), then the escape table. A hand-written decoder, tested against Python (section 8).

No promise is made about speed here. The only goal of 3a is a correct engine and a first honest number.

### 5.3 Reading the input

Step 3 needs the input as one `&[u8]`, which is also what step 4's chunking wants. Two ways to get it: `std::fs::read` (simple, a full copy in memory, no new dependency), or a memory map (`memmap2`, no copy, one dependency, a small `unsafe`, and a SIGBUS if the file is truncated while it is being read). Stdin is always read to the end into a `Vec`. 3a uses `std::fs::read` (decision 2), because the benchmark can then show whether reading is a cost at all, and the mmap version is a measured step in 3b.

Memory for the large file under `std::fs::read` is the file size plus the template table. The harness records peak memory, so this is visible, not guessed.

### 5.4 Dependencies

Zero for 3a, standard library only, so there is nothing to audit and nothing that can differ from the spec. Candidates that 3b may add, each only on measured evidence, one at a time (decision 9): `memchr` (line search), `memmap2` (reading), a faster hasher such as `ahash` or `rustc-hash` (template table). The test and CI tooling may use dev-dependencies, and the lockfile is committed.

## 6. Optimization, in steps that are measured (3b)

Nothing in this section is built until the first published run of 3a exists. The order of work is fixed by the plan: measure first, then change one thing at a time.

1. **Stage timing.** `examples/stages.rs` runs, in one process on one file, the stages separately: read, split lines only, split and parse headers, plus normalize, plus table update, plus write. The differences show where the time goes. It prints the same smoke or published banner discipline as the harness: on the owner's machine it is evidence, in the sandbox it is a smoke test.
2. **Candidates**, each a separate pull request: `memchr`-style line search, a mmap input, a faster hasher, avoiding the second scratch buffer, a fused scanner for the five passes, early rejection of lines that cannot contain a placeholder. No SIMD of our own: if a library's vectorized search helps, that is measured like any other step, and step 4's order in `NOTES.md` ("SIMD only where measurement shows a gain") stands.
3. **Keep rule.** A step is kept only if, on the owner's machine, the median wall time of the whole engine on `medium` improves by more than the larger of 5% and twice the coefficient of variation of the two runs compared (decision 5), the answers still match on every run, and the differential suite and the mutation checks pass. A step that does not clear it is not merged. Its measurement still goes into the pull request description, because a negative result is a result.
4. **Fused scanner rule.** If a fused scanner is built, it is fuzzed against the five-pass version on the adversarial alphabets of step 1 section 8 with zero differences, over at least as many cases as the weekly deep fuzz. The five-pass version stays in the tree, behind a test-only feature, as the reference the fused one is checked against, so the proof does not rot.

The yardstick is the faster Python implementation (`py-re`) and the published comparison against the baselines of step 2 section 4.3. If the engine is not clearly faster than `py-re`, or only ties a rival, the write-up says so (proof method, item 4).

## 7. Memory

The oracle accepts one template per line in the worst case (step 1 section 11) and so does the engine in step 3: no cap. The consequence is that a high-cardinality input holds every template in memory, about the key length plus 100 bytes of statistics each. The harness records peak memory on `large`, and 3a adds a high-cardinality generated input to the smoke runs (decision 10) so the number exists before anyone is surprised by it. A cap belongs to step 5 (the short report), as step 1 says.

## 8. Test plan

Rules from `CLAUDE.md` apply: test first in small steps, failing run then passing run, expected values only from the spec text or an independent tool, a deliberate break of every new rule before the pull request opens.

### 8.1 Layers

| Layer | Proves | How |
|---|---|---|
| Rule tables | Each rule, each boundary case, rule order | Rust tests with a table of input and expected template, written by hand from step 1 section 4: every example in the doc, plus the sharp points listed in section 2. Not copied from the Python code |
| Line and grammar fixtures | Section 2 and 3 of step 1 | The fixture list of step 1 section 8 (empty file, `\n`, `\r`, `\r\n`, `\n\n`, `a\n\r`, no final newline, BOM, lone CR, message starting with spaces, level without a following space), with the expected totals written by hand |
| Length cuts | 256 and 120 byte cuts | Cuts inside a UTF-8 sequence, inside a placeholder, inside an emoji; a long message that shrinks and one that grows under normalization |
| JSON writer | The escape table and the decoder | Byte-level assertions for every row of the step 1 section 5 table. Then the decoder is checked against Python's: all byte strings of length 1 and 2, every three-byte string with the lead byte `E0` to `EF` and continuation bytes from the boundary set `{7F, 80, 8F, 90, 9F, A0, BF, C0}`, and four-byte strings from `F0` to `F4` over the same boundaries. The expected output comes from `json.dumps(b.decode('utf-8', 'surrogateescape'))` run by a script, an independent tool, and is stored as a golden file |
| Golden reports | Whole-file behaviour without Python at test time | The two committed corpus files (`python/tests/corpus/*.log`, 284 KB) and the hand-written fixtures, each with the oracle's report committed beside it under `rust/sawlog-core/tests/golden/`. A Python test fails if a golden file is not what the oracle writes now (the same freshness rule as `test_committed_corpus_is_current`), so the goldens cannot go stale. The Rust tests need no Python, which keeps `cargo test` and the Rust mutation run fast |
| Differential, live | Rust equals Python on real shapes | `python3 -m sawlog_bench.compare --suite smoke --impl rust=...` in CI, which covers the corpus, tiny files for seeds 1 to 3 in all three flag variants, and `small`. The `full` suite runs on the owner's machine |
| Differential, fuzz | Rust equals Python on adversarial text | Seeded logs, one adversarial message per line behind a fixed timestamp (the corpus layout), from the step 1 fuzz generators, compared by `compare`. A mismatch is localized by the template diff of step 2 section 3.3 |
| Unit and property | Internal invariants | `lines = parsed + unparsed + blank`, template counts sum to `parsed`, `rare` is exactly the `count == 1` templates, `new` obeys the integer rule, the sort is the total order |
| Binary | The command line | End-to-end tests of `sawlog report`: stdin and file give the same bytes, `--out` writes the same bytes, usage errors give exit 2 and the exact message, a missing file gives exit 2 |

### 8.2 Mutation checks

CLAUDE.md asks for a deliberate break of every new rule and for generated mutants with a ledger. The existing tooling mutates Python, so Rust needs its own:

- **Hand mutants.** Before each pull request, every new rule and edge case is broken on purpose (boundary check removed, `>` for `>=` in `new`, CR strip skipped, retry without the port dropped, passes fused, cut before normalizing, and so on) and a test must fail. The mutants and their killers are listed in the pull request. A replayable catalogue for Rust is built only if repeated hand mutants show it would pay (decision 7).
- **Generated mutants.** `cargo-mutants` against `sawlog-core` with the golden and unit tests, and a ledger `rust/mutation_equivalents.json` of equivalents with one-line reasons, every reason backed by a probe, as for the Python targets (errata entries 6 and 9). It is not installed in the sandbox and needs network access to crates.io, which this design assumes is available on the owner's machine and in CI (decision 7). A mutant is killed by the golden, rule-table, fixture and unit tests. The live differential is not a cargo test and does not count, which is why the goldens exist.
- **The fuzz generator is not trusted until a mutation check shows it catches its bug class** (CLAUDE.md). The Rust differential fuzz is checked by taking the hand mutants of the normalizer, building each into a binary, and requiring that the fuzz logs alone, without the corpus and the tables, expose it. A bug class the fuzz does not expose is a gap in the fuzz alphabet, to be fixed before the fuzz counts.

### 8.3 Process tests

- `scripts/check_all.sh` gets a Rust section (`cargo fmt --check`, the lint checks of section 8.4, `cargo test`, then the smoke `compare` with `rust`), mirrored in `tests.yml`. If `cargo` is missing the script stops with a clear message, as it does for the wrong `ruff` version, instead of passing quietly.
- `scripts/check_rules.py` already forbids model names and em dashes in changed files, and the Rust sources and `Cargo.toml` fall under it. No rule is added.
- CI caches the cargo registry and `target/`, and the Rust job is a separate job from the Python one, so a Python-only change does not wait for a Rust build.

### 8.4 Lint checks (unused and unreachable code)

This settles the lint section of `NOTES.md` for Rust. All of it arrives with the skeleton pull request, in `scripts/check_all.sh` and in CI.

- **`cargo clippy --workspace --all-targets -- -D warnings`.** Any warning fails. `--all-targets` covers the tests and `examples/stages.rs` too. Clippy comes with the pinned toolchain, so its version is pinned by `rust-toolchain.toml`.
- **`unreachable_pub` is on**, set once under `[workspace.lints.rust]` in the root `Cargo.toml`, and each member has `[lints] workspace = true` (without that line a member does not inherit it). It flags a `pub` item that other crates cannot reach.
- **`cargo machete rust`, version 0.9.2**, for unused dependencies. The path keeps it out of `placeholder/`. `check_all.sh` checks the version, as it does for `ruff`. It searches source text, so a false alarm is possible: that dependency goes in the `ignored` list of `[package.metadata.cargo-machete]` with a one-line reason. `cargo udeps` is more precise but needs a nightly toolchain, so it is not used.
- **What stays uncovered.** An item that `sawlog-core` really exports and that nobody calls is reported by none of these. So `lib.rs` exports only what the binary or the tests need, everything else is `pub(crate)` or private, and the review checks the export list.

Tried on a throwaway two-crate workspace with 1.97.0 in the sandbox: `unreachable_pub` flagged `pub` functions in a private module, an exported and uncalled function was not reported, and machete 0.9.2 failed on an unused dependency and passed once it was used. Machete 0.10.1, the newest release, does not compile on 1.97.0 (it uses the unstable `path_is_empty`), which is why 0.9.2 is pinned. A toolchain bump is the time to look at it again.

A check for unused Python functions (`vulture` or similar) is not part of step 3 and stays undecided in `NOTES.md`.

## 9. Measurement

- The harness of step 2 is the only source of timings that go in a document: `bench` with `--impl rust=...`, `--published`, on the owner's machine, with the answer checked on every run. A time from this sandbox is a smoke test and says so.
- 3a ends with one published run of `rust` against `py-scan`, `py-re` and the baselines of step 2 section 4.3, at `small`, `medium` and `large`, committed under `benchmarks/` by the owner. It is the starting point that every later step is compared with.
- Every 3b pull request quotes two published numbers, before and after, from the same machine and note, and the answer-match flag.
- Build settings are fixed in the repository, not on the command line, so a benchmark can be reproduced: `[profile.release]` with `opt-level = 3`, `lto = "fat"`, `codegen-units = 1`, `panic = "abort"`. `-C target-cpu=native` is not set, because it makes a binary that only runs on that CPU. It can come in only as a documented, optional build flag, after a measured gain (decision 4). No setting enters the tree without a before and after.
- The `stages` example is for finding where time goes, not for publication.

## 10. Plan of pull requests

1. **This document.** Docs only. The review is the deterministic checks and one light read.
2. **Skeleton (3a-1).** Workspace, toolchain pin, empty `sawlog report` that reads input and writes the report for an empty file, the canonical writer and its escape tests (including the decoder and its Python-derived golden), the Rust job in CI, the Rust section of `check_all.sh` with the lint checks of section 8.4, README text.
3. **Lines and grammar (3a-2).** Splitting, CR rule, blank rule, parsed or unparsed, totals, `time`, samples. Golden reports for the fixture list. At this point templates are not built, so the template list is not yet compared. The tests say so, they do not hide it.
4. **Normalizer (3a-3).** The five passes, the 256 cut. Rule tables. The corpus files compare equal as reports on the template text, once the table exists.
5. **Table and report (3a-4).** Statistics, finalize, `rare`, `new`, sort. The whole smoke `compare` suite goes green, and the fuzz differential is added and its mutation check is run. The high-cardinality suite entry is added to `sawlog_bench` (decision 10).
6. **Hardening (3a-5).** Hand mutants, `cargo-mutants` run and ledger, the first review of the survivors. The first published run (owner's machine), recorded in `benchmarks/`.
7. **3b**, as many pull requests as the measurements justify, each as in section 6. This part waits for the owner's published numbers.

Pull requests 2 to 6 may merge as a smaller number if a step turns out too small to review alone. Each opens with the end-of-session process in `CLAUDE.md` and the review loop in the skill.

## 11. Risks

- **The spec is ambiguous in a place the oracle code resolves one way.** The rule is to stop and tell the owner, not to pick (CLAUDE.md). The first reading of the oracle's `analyzer.py` against step 1 happens in PR 3, and each difference found is listed in that pull request and in `docs/errata.md`.
- **Decoder mismatch with Python on invalid UTF-8.** The least obvious rule in the spec. The exhaustive-boundary golden of section 8 is aimed at it, and a hand mutant (a decoder that accepts surrogates or overlong forms) is required to be killed.
- **Hash-map order leaking into output.** Prevented by the sort being a total order, and tested by running with a table that iterates in reverse (a test-only hasher) and requiring identical bytes.
- **Large reports and slow output.** A high-cardinality input produces a report as big as the input. The writer buffers, and the benchmark records the output time as part of the run.
- **Memory at `large`.** Section 7.
- **The cloud sandbox misleads.** Four shared cores and a virtualized CPU. Sandbox numbers are smoke tests only, and the published-run gates of step 2 section 6 enforce it.
- **No crates.io access in some environments.** 3a has no dependencies, so it builds offline. Only the mutation tooling and optional dependencies need the network.

## 12. Decisions

Accepted by the owner on 2026-12-23. The numbers are those of the open questions in the draft.

1. **The command line.** `sawlog report INPUT`, since agent mode needs siblings. The line in `python/README.md` is corrected in the skeleton pull request.
2. **Reading the input in 3a.** `std::fs::read`, with mmap as a measured step in 3b. It keeps 3a free of dependencies and `unsafe`, and it shows what reading costs.
3. **Toolchain.** The exact stable version is pinned in `rust-toolchain.toml` (1.97.0), and a bump is its own pull request. No minimum supported Rust version is promised in step 3.
4. **Release profile and CPU target.** `lto = "fat"`, `codegen-units = 1`, `panic = "abort"` from the start. No `target-cpu=native`, unless a measurement on the owner's machine shows a gain. Then it goes in only as a documented, optional build flag, not in the default profile that a published binary would use.
5. **The keep rule for optimizations.** More than the larger of 5% and twice the coefficient of variation, on `medium`, on the owner's machine.
6. **Goldens.** The oracle's reports for the corpus and fixtures are committed under `rust/sawlog-core/tests/golden/`, with a Python freshness test (section 8). This keeps `cargo test` independent of Python and fast, which the mutation run needs. The alternative, a cargo test that spawns Python, is slower and can be skipped by mistake.
7. **Rust mutation tooling.** `cargo-mutants` and a ledger. The owner accepts a third-party tool in the proof method. Hand mutants are kept in the pull request text, not in a replay catalogue, until a pattern of repeated hand mutants shows a catalogue would pay.
8. **Layout.** Library plus binary as two crates in a workspace under `rust/` (section 4), with the placeholder crate excluded. A single crate is simpler, but the library boundary is what the Python package and agent mode will need.
9. **Dependencies in 3b.** `memchr`, `memmap2` and a fast hasher are allowed, one at a time, each justified by its own numbers, and no others.
10. **High-cardinality smoke input.** A suite entry in `sawlog_bench` that gives about one template per line, so the memory risk of section 7 is measured in 3a. It goes in the table pull request. The owner approves this change to step 2 code.
11. **Lint checks.** Clippy on all targets with warnings as errors, `unreachable_pub` on, and `cargo machete` 0.9.2 (section 8.4).
