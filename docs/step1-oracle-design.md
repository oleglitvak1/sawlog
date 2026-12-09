# Step 1 design: the Python oracle and the log generator

Status: reviewed and agreed. Nothing in this document is implemented yet.

This covers plan item 1 in `NOTES.md`: a plain Python log analyzer and a seeded generator of realistic logs. The analyzer is the speed yardstick and, more importantly, the correctness oracle. The Rust engine must give the same answers on the same bytes. So the rules below are a specification, and any behaviour not written here is a bug in this document, not a freedom for the implementer.

## 1. Goals and non-goals

Goals
- Define exactly what "analyze a log file" means, down to bytes.
- Be simple enough that each rule can be reimplemented in Rust without a regex library's quirks.
- Produce byte-identical output for identical input.
- Generate realistic, messy, repeatable test data at four sizes.

Non-goals
- Speed. The oracle favours clarity. It may be slow.
- Streaming or memory frugality. The oracle may hold all template statistics in memory.
- Multiple log formats. One line grammar in v1 (section 3). Others come later as separate, versioned grammars.
- Multi-line record folding (stack traces as one event). Deferred; see open questions.
- Token-bounded agent summaries. That is plan item 5. The oracle emits the full report.

## 2. Input model

- The input is a file read as raw bytes. No decoding happens during analysis.
- Lines are separated by `0x0A`. If the file ends with `0x0A`, there is no extra empty final line. If it does not, the last segment is still a line.
- One trailing `0x0D` is stripped from each line (so CRLF files work). A lone `0x0D` elsewhere is ordinary content.
- Line numbers start at 1.
- A line that is empty after the strip is **blank**.
- All character classification is ASCII-only and locale-free. Bytes `0x80` and above are never letters, digits or whitespace. Invalid UTF-8 is not an error anywhere.
- There is no maximum line length. A 1 MB line is a line.

## 3. Line grammar (format v1)

A line is **parsed** if and only if it has this exact shape:

```
TTTTTTTTTTTTTTTTTTTTTTTT LEVEL MESSAGE
```

- `T` is a 24-byte timestamp of the form `YYYY-MM-DDTHH:MM:SS.mmmZ`: digits in the digit positions and the literal bytes `-`, `-`, `T`, `:`, `:`, `.`, `Z` in the others. Only the shape is checked. `2026-13-45T99:99:99.999Z` is accepted, because calendar validation is not this tool's job.
- Followed by exactly one space.
- `LEVEL` is one of `TRACE`, `DEBUG`, `INFO`, `WARN`, `ERROR`, `FATAL`, uppercase only.
- Followed by exactly one space. A line that ends right after the level, with no space, is not parsed.
- `MESSAGE` is everything after that space, up to the end of the line. It may be empty.

Every other non-blank line is **unparsed**. Unparsed lines are counted and sampled, never dropped silently, and never attributed to a template. Whitespace-only lines are unparsed, not blank.

Invariant: `lines = parsed + unparsed + blank`.

Service names and components are part of the message text (for example `[worker-3] job done`), not a separate field. v1 does not extract them.

## 4. Template normalization

A **template** is the message with its variable parts replaced by placeholders, so that "the same kind of message" collapses to one key. The rules apply in this order. Each rule scans left to right over the output of the previous rule and replaces non-overlapping matches.

Definitions: a *word byte* is `A-Z a-z 0-9 _`. A *boundary* is the start or end of the message or a non-word byte. A *path byte* is `A-Z a-z 0-9 _ . - / + @ % ~`.

| # | Placeholder | Matches | Example |
|---|---|---|---|
| 1 | `<PATH>` | A boundary where the previous byte is not `/`, then `/`, `./` or `../`, then one or more path bytes, taking the longest run. | `open /var/log/a.txt failed` becomes `open <PATH> failed` |
| 2 | `<UUID>` | Boundary, then 8-4-4-4-12 hex digits (either case) separated by `-`, then boundary. | `job 3f2a9c10-0b1d-4e5f-8a77-1c2d3e4f5a6b` becomes `job <UUID>` |
| 3 | `<IP>` | Boundary, then four groups of 1 to 3 digits separated by `.`, then an optional `:` and 1 to 5 digits, then boundary. Octets are not range-checked. | `connect 10.0.3.17:5432` becomes `connect <IP>` |
| 4 | `<HEX>` | Either `0x` followed by one or more hex digits, with boundaries on both sides, or a bare run of 7 to 64 hex digits with boundaries on both sides that contains at least one digit and at least one letter. | `commit a1b2c3d4e5 ok` becomes `commit <HEX> ok` |
| 5 | `<NUM>` | A maximal run of ASCII digits, optionally followed by `.` and another run of digits. No boundary needed, no sign handled. | `worker-3 took 12.5ms` becomes `worker-<NUM> took <NUM>ms` |

Notes
- Placeholders contain only upper-case letters and angle brackets, so a later rule never matches inside an earlier placeholder. This is checked by a test.
- Because rule 5 has no boundary requirement, digits inside identifiers are replaced: `sha256` becomes `sha<NUM>`. That is intended and consistent.
- A normalized template longer than 256 bytes is cut to its first 256 bytes. The cut may fall inside a UTF-8 sequence. Templates are compared as bytes.
- Output encoding: a template is written to JSON by decoding as UTF-8 with invalid bytes escaped as `\xNN`, and the JSON itself is ASCII-only (section 5). The Rust side must reproduce this.

## 5. Report schema (format_version 1)

One JSON object. Keys are sorted, separators are `,` and `:` with no spaces, non-ASCII is escaped, and the output ends with a single newline. So equal reports are equal as bytes.

```
{
  "format_version": 1,
  "totals":   {"bytes": N, "lines": N, "parsed": N, "unparsed": N, "blank": N},
  "levels":   {"TRACE": N, "DEBUG": N, "INFO": N, "WARN": N, "ERROR": N, "FATAL": N},
  "time":     {"first": "<ts>" | null, "last": "<ts>" | null},
  "templates": [
    {"template": "...", "count": N,
     "first_line": N, "last_line": N,
     "first_ts": "<ts>", "last_ts": "<ts>",
     "levels": {"ERROR": N, ...}}
  ],
  "rare":     ["<template>", ...],
  "new":      ["<template>", ...],
  "unparsed_samples": [{"line": N, "text": "..."}, ...]
}
```

- `levels` always lists all six levels, with zeros. In a template, `levels` lists only levels that occur.
- `time.first` and `time.last` are the timestamps of the first and last parsed lines in file order. They are not sorted, so out-of-order logs are reported as they are. They are `null` when nothing parsed.
- `templates` is sorted by `count` descending, then `first_line` ascending. Ties cannot remain, because `first_line` is unique per template.
- `first_ts` and `last_ts` belong to the first and last occurrence in file order.
- `rare` is every template with `count == 1`, ordered by `first_line`.
- `new` is every template whose `first_line * 10 > totals.lines * 9`, so it first appeared in the last tenth of the file. Ordered by `first_line`. Integer arithmetic only.
- `unparsed_samples` holds the first 5 unparsed lines, with the text cut to 120 bytes and written the same way as templates.
- The oracle emits all templates with no cap. Capping is the job of the short report in plan item 5.

## 6. Generator contract

Command (planned):

```
python -m sawlog_ref.loggen --seed 42 --size 10MB --out data/small.log [--clean]
```

Determinism
- The same seed and size give byte-identical files on any machine and any Python 3 version.
- To guarantee that, the generator uses its own small PRNG (SplitMix64, about ten lines) instead of `random`, whose output Python does not promise to keep stable. This also lets the Rust side reuse the generator logic later if wanted.
- No wall-clock time, no environment, no hash-order dependence (no iterating sets or relying on dict hash order).
- A test pins the SHA-256 of the tiny file, so any accidental change to the generator is noticed.

Sizes
- `tiny` ~100 KB (used by tests), `small` ~10 MB, `medium` ~100 MB, `large` ~1 GB (only on request).
- The generator stops at the first line boundary at or after the target, so the file is between `size` and `size` plus one line.
- Generated files live in `data/`, which is gitignored. Only the generator and a pinned hash are committed.

Content (all invented, no real systems)
- Timestamps start at a fixed date and advance by small random steps, in file order.
- Steady background: web requests (method, path with ids, status, latency), database queries with occasional slow ones, worker jobs with UUIDs and retries, health checks, cache hits and misses. Roughly 40 to 60 distinct message shapes, giving a few dozen to a few hundred templates once ids and numbers are normalized.
- Level mix is mostly INFO and DEBUG, with WARN and ERROR in the minority.
- Episodes, which are bursts that interrupt the background:
  - Failing build: compiler errors with file paths, line and column numbers, warning counts, a final non-zero exit code.
  - Failing test run: test names, assertion failures with expected and actual values, a flaky test that fails then passes on retry, a summary line with pass and fail counts.
  - Incidents: connection refused to an IP and port, timeouts, out-of-memory, a crash with a multi-line stack trace.
- Rare one-offs: about 1 in 10,000 lines is a message that appears only once.
- A late phase: in the final 5% of the file a message shape appears that never occurred before, so the `new` list has something real to find.

Messy input (on by default, off with `--clean`), at fixed per-line probabilities
- blank lines, truncated lines (cut at a random byte), CRLF line endings on some lines
- invalid UTF-8 bytes inside a message
- stack-trace continuation lines, and tab- or space-indented lines, which are unparsed by the grammar
- one very long line (over 100 KB)
- a missing final newline, on some seeds

## 7. Test strategy

| Layer | Proves | How |
|---|---|---|
| Normalization rules | Each rule, each boundary case, rule order | Table of input and expected template pairs, including the examples in section 4 |
| Line grammar | Parsed versus unparsed versus blank for each edge case | Hand-written byte strings with known classification |
| Whole-file fixtures | Totals, counts, rare, new, ordering, sample cut-offs | Small hand-written files with the full expected report written out by hand, not produced by the code under test |
| Messy bytes | No crash, correct counts on CRLF, invalid UTF-8, missing final newline, a long line | Fixture files |
| Report format | Canonical JSON: sorted keys, ASCII only, trailing newline | Byte-level assertions |
| Generator determinism | Same seed gives the same hash, different seed differs, size within tolerance | Run on the tiny size, compare to a pinned SHA-256 |
| Generator coverage | Each episode type and each messy case actually appears | Count markers in the tiny output |
| End to end | The counts reconcile with the line count | Generate tiny, analyze, check `lines = parsed + unparsed + blank` and that template counts sum to `parsed` |

Tests use `unittest` from the standard library, so nothing needs installing. The expected values in the whole-file fixtures are written by a human (or reviewed by one) so the oracle is checked against an independent source, not against itself.

## 8. Planned layout

```
python/
  README.md              short pointer to this document
  sawlog_ref/
    analyzer.py          the oracle
    loggen.py            the generator
  tests/
data/                    generated, gitignored
docs/
  step1-oracle-design.md this document
```

## 9. Notes for step 2 and for the Rust port

- The comparison check will diff the canonical report bytes first, then fall back to a structural diff to explain a mismatch.
- The Rust side must not use a general regex engine for normalization unless it can be shown to match these rules on every fixture and on generated files. Hand-written byte scanners are the expected route, and the generated-file comparison is the proof.
- Any change to these rules bumps `format_version` and is made here first.

## 10. Decisions on the review questions

All seven were settled in review, taking the recommended default each time.

1. **Timestamp format: one format in v1.** Real logs use many styles, and supporting several before the core idea is proven multiplies the work. Other formats arrive later as separate, versioned grammars.
2. **Multi-line events: deferred.** Folding continuation lines adds rules that Python and Rust could disagree on and changes how every count is defined. Get the simple version right and measured first. Format versions let folding be added later without breaking anything.
3. **`new`: first seen in the last 10% of lines.** A fixed rule gives the same answer every time and is easy to explain. A baseline-file comparison needs two inputs and belongs in a later version.
4. **`rare`: `count == 1`.** It is exact, needs no tuning and is easy to reimplement identically in Rust. A relative threshold can be added if real use calls for it.
5. **Template length cap: 256 bytes.** It only affects unusually long messages and protects memory on pathological lines. It is one constant and can change if a problem shows up.
6. **Sizes: 100 KB, 10 MB, 100 MB, 1 GB.** The 1 GB file is generated only on request. Confirm the Mac has a few GB free before the benchmarks.
7. **Own PRNG (SplitMix64).** The same seed must give the same file everywhere, and Python's `random` does not promise that across versions.
