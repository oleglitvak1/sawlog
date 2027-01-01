# Step 1 design: the Python oracle and the log generator

Status: revised after two independent reviews by a different model (see `docs/errata.md`). Step 1a is implemented in `python/sawlog_ref/analyzer.py`: sections 2 to 5 and 7, except the report cache. Step 1b, the generator (section 6), is implemented in `python/sawlog_ref/loggen.py`. The report cache is not implemented yet.

This covers plan item 1 in `NOTES.md`: a plain Python log analyzer and a seeded generator of realistic logs. The analyzer is the speed yardstick and, more importantly, the correctness oracle. The Rust engine must give the same answers on the same bytes. So the rules below are a specification, and any behaviour not written here is a bug in this document, not a freedom for the implementer.

## 1. Goals and non-goals

Goals
- Define exactly what "analyze a log file" means, down to bytes.
- Be simple enough that each rule can be reimplemented in Rust without a regex library's quirks.
- Produce byte-identical output for identical input.
- Generate realistic, messy, repeatable test data at four sizes, with an independent record of what was put in.

Non-goals
- Speed of the reference scanner. It favours clarity. (A regex variant gives a fairer speed baseline, see section 7.)
- Streaming or memory frugality. The oracle may hold all template statistics in memory.
- Multiple log formats. One line grammar in v1 (section 3). Others come later as separate, versioned grammars.
- Multi-line record folding (stack traces as one event). Deferred.
- Token-bounded agent summaries. That is plan item 5. The oracle emits the full report.

## 2. Input model

- The input is a file read as raw bytes. No decoding happens during analysis.
- Lines are separated by `0x0A`. A final segment after the last `0x0A` counts as a line only if it is non-empty, judged on the raw bytes before the CR strip. So an empty file has zero lines, `\n` is one blank line, and `abc` with no final newline is one line. More cases: `\r` is one blank line (the raw segment is not empty), `\r\n` is one blank line, `\n\n` is two blank lines, and `a\n\r` is two lines, one unparsed and one blank.
- One trailing `0x0D` is stripped from each line (so CRLF files work). A lone `0x0D` elsewhere is ordinary content. Implementations must split on `0x0A` only. Python's `bytes.splitlines()` also splits on a lone `\r` and must not be used.
- Line numbers start at 1.
- A line that is empty after the strip is **blank**.
- All character classification is ASCII-only and locale-free. Bytes `0x80` and above are never letters, digits or whitespace. Invalid UTF-8 is not an error anywhere.
- A UTF-8 byte order mark at the start of the file is not special. It makes line 1 unparsed. Implementations must not strip it.
- There is no maximum line length. A 1 MB line is a line.
- Target Python is 3.10 or newer. Only 3.13 has been tested so far.

## 3. Line grammar (format v1)

A line is **parsed** if and only if it has this exact shape:

```
TTTTTTTTTTTTTTTTTTTTTTTT LEVEL MESSAGE
```

- `T` is a 24-byte timestamp of the form `YYYY-MM-DDTHH:MM:SS.mmmZ`: digits in the digit positions and the literal bytes `-`, `-`, `T`, `:`, `:`, `.`, `Z` in the others. Only the shape is checked. `2026-13-45T99:99:99.999Z` is accepted, because calendar validation is not this tool's job.
- Followed by exactly one space.
- `LEVEL` is one of `TRACE`, `DEBUG`, `INFO`, `WARN`, `ERROR`, `FATAL`, uppercase only.
- Followed by a space byte (`0x20`). A line that ends right after the level, with no space, is not parsed.
- `MESSAGE` is every byte after that one space, up to the end of the line (after the CR strip). It may be empty and may itself begin with spaces: `2026-01-01T00:00:00.000Z INFO  x` is parsed, with the message ` x`.

Every other non-blank line is **unparsed**. Unparsed lines are counted and sampled, never dropped silently, and never attributed to a template. Whitespace-only lines are unparsed, not blank.

Invariant: `lines = parsed + unparsed + blank`.

Service names and components are part of the message text (for example `[worker-3] job done`), not a separate field. v1 does not extract them.

## 4. Template normalization

A **template** is the message with its variable parts replaced by placeholders, so that "the same kind of message" collapses to one key.

**The five passes are the definition.** The rules are applied as five sequential passes, in the order below. Each pass scans left to right over the output of the previous pass and replaces non-overlapping, leftmost matches. A scanner that tries all rules at each position in one pass gives different answers on real inputs (see `x 5.074204a` below), so it is not an implementation of this spec unless proven equivalent (section 10).

Definitions: a *word byte* is `A-Z a-z 0-9 _`. A *boundary* is the start or end of the message or a non-word byte. A *hex digit* is `0-9 a-f A-F`. A *path byte* is `A-Z a-z 0-9 _ . - / + @ % ~`.

| # | Placeholder | Matches | Examples |
|---|---|---|---|
| 1 | `<PATH>` | A boundary where the previous byte is not `/`, then `/`, `./` or `../`, then one or more path bytes (longest run). | `open /var/log/a.txt failed` becomes `open <PATH> failed` |
| 2 | `<UUID>` | Boundary, 8-4-4-4-12 hex digits separated by `-`, boundary. | `job 3f2a9c10-0b1d-4e5f-8a77-1c2d3e4f5a6b` becomes `job <UUID>` |
| 3 | `<IP>` | Boundary, four groups of 1 to 3 digits separated by `.`, then optionally `:` and 1 to 5 digits, then boundary. If the form with the port fails the end boundary, the match is retried without the port, and the end boundary is then checked after the fourth group. Octets are not range-checked. | `connect 10.0.3.17:5432` becomes `connect <IP>`; `peer 10.0.3.17:123456` becomes `peer <IP>:<NUM>`; `1.2.3.4:80abc` becomes `<IP>:<NUM>abc` |
| 4 | `<HEX>` | With boundaries on both sides, either `0x` or `0X` followed by one or more hex digits, or a bare run of 7 to 64 hex digits that contains at least one digit and at least one letter. Hex digits are either case. | `commit a1b2c3d4e5 ok` and `commit A1B2C3D4E5 ok` become `commit <HEX> ok`; `addr 0X1F` becomes `addr <HEX>`; `x 5.074204a` becomes `x <NUM>.<HEX>` |
| 5 | `<NUM>` | A maximal run of ASCII digits, optionally followed by `.` and another run of digits. No boundary needed, no sign handled. | `worker-3 took 12.5ms` becomes `worker-<NUM> took <NUM>ms`; `sha256 ok` becomes `sha<NUM> ok` |

Notes
- Placeholders contain only upper-case letters and angle brackets, so a later pass never matches inside an earlier placeholder. A test checks this.
- Rule 5 has no boundary requirement, so digits inside identifiers are replaced. That is intended and consistent.
- A normalized template longer than 256 bytes is cut to its first 256 bytes. The cut may fall inside a UTF-8 sequence. Templates are compared as bytes.
- How templates reach the report as text is defined in section 5 (text encoding).

## 5. Report schema (format_version 1)

One JSON object, written as canonical bytes: keys sorted, separators `,` and `:` with no spaces, ASCII only, one trailing newline. Equal reports are therefore equal as bytes. The listing below shows the key order that comes out.

```
{
  "format_version": 1,
  "levels": {"DEBUG": N, "ERROR": N, "FATAL": N, "INFO": N, "TRACE": N, "WARN": N},
  "new": [first_line, ...],
  "rare": [first_line, ...],
  "templates": [
    {"count": N, "first_line": N, "first_ts": "<ts>",
     "last_line": N, "last_ts": "<ts>",
     "levels": {"ERROR": N, ...}, "template": "..."}
  ],
  "templates_total": N,
  "time": {"first": "<ts>" | null, "last": "<ts>" | null},
  "totals": {"blank": N, "bytes": N, "lines": N, "parsed": N, "unparsed": N},
  "unparsed_samples": [{"line": N, "text": "..."}, ...]
}
```

Semantics
- `totals.bytes` is the number of bytes read from the input, including every CR and LF byte. For stdin it is the number of bytes read up to end of input.
- `levels` always lists all six levels, with zeros. In a template, `levels` lists only levels that occur.
- `time.first` and `time.last` are the timestamps of the first and last parsed lines in file order. They are not sorted, so out-of-order logs are reported as they are. Both are `null` when nothing parsed.
- `templates` is sorted by `count` descending, then `first_line` ascending. `first_line` is unique per template, so this is a total order. `templates_total` equals the length of the list. It is there so a later cap can be added without changing the schema.
- `first_ts` and `last_ts` belong to the first and last occurrence in file order.
- `rare` lists the `first_line` of every template with `count == 1`, ascending. `new` lists the `first_line` of every template with `first_line * 10 > totals.lines * 9` (first seen in the last tenth of the file), ascending. Integer arithmetic only. Using `first_line` as the key avoids repeating template text, and it identifies a template uniquely.
- `unparsed_samples` holds the first 5 unparsed lines. The text is the line after the CR strip, cut to its first 120 bytes, then written as below.
- There is no cap on the number of templates (section 11).

Text encoding (templates and sample text)
1. Decode the bytes as UTF-8. A valid sequence (shortest form, no surrogates, at most U+10FFFF) becomes its code point. Every other byte, taken one at a time, becomes the code point `U+DC00 + byte` (Python's `surrogateescape`).
2. Write the string as a JSON string with this exact escape table, and nothing else escaped:
   - `"` as `\"` and `\` as `\\`
   - `\b`, `\f`, `\n`, `\r`, `\t` for 0x08, 0x0C, 0x0A, 0x0D, 0x09
   - every other code point below 0x20, and 0x7F, as `\u00xx` with lower-case hex
   - every code point from 0x80 up as `\uxxxx` with lower-case hex, using a surrogate pair for code points above U+FFFF
   - `/` and all other ASCII are written as they are
3. This is the output of Python's `json.dumps(s, ensure_ascii=True)`. Step 1 verifies it with a byte-level test. A Rust writer must produce the same bytes, which serde_json's defaults do not.
4. The mapping is injective: a raw invalid byte `0x80` is written `\udc80`, while the literal text `\udc80` in the input is written `\\udc80`.

## 6. Generator contract

Command:

```
python -m sawlog_ref.loggen --seed 42 --size 10MB --out data/small.log [--clean] [--no-final-newline]
```

It writes the log and a manifest, `data/small.log.manifest.json` (below).

Determinism
- The same seed, size and flags give byte-identical files on any machine and any Python 3.10 or newer.
- The generator uses its own PRNG, SplitMix64, instead of `random`, whose output Python does not promise to keep stable. `next64()` is the usual SplitMix64 step. A bounded integer in `[0, n)`, for `n >= 1`, is `(next64() * n) >> 64` (exact with Python ints, and `u128` arithmetic in Rust). No floats anywhere: fractions are integer arithmetic.
- The PRNG is checked against reference outputs that do not come from our code. For seed 0 the first three values are `0xe220a8397b1dcdaf`, `0x6e789e6aa1b965f4`, `0x06c45d188009454f`. They were reproduced with an independent C implementation of the published algorithm.
- No wall-clock time, no environment, no hash-order dependence (no iterating sets or relying on dict hash order).
- A test pins the SHA-256 of the tiny and the small output for a fixed seed, so any accidental change is noticed.

Sizes
- `tiny` ~100 KB (used by tests), `small` ~10 MB, `medium` ~100 MB, `large` ~1 GB (only on request). KB, MB and GB are powers of 1000, so `--size 10MB` is 10,000,000 bytes.
- The generator stops at the first line boundary at or after the target. With `--no-final-newline` the final `0x0A` is then dropped, so the size is measured before the drop.
- Generated files live in `data/`, which is gitignored. Only the generator and the pinned hashes are committed.

Content (all invented, no real systems)
- Timestamps start at a fixed date and advance by small random steps, in file order.
- Each **message shape** is declared in code with its format and a function from its vocabulary choices to its expected template, written by hand next to it. A shape with a vocabulary field (for example a method drawn from GET and POST) has one expected template per combination. The generator asserts at startup that every expected template, across all shapes and combinations, is distinct, so counts in the report can be attributed unambiguously. Shapes come from: web requests (method, path with ids, status, latency), database queries with occasional slow ones, worker jobs with UUIDs and retries, health checks, cache hits and misses. About 40 to 60 shapes in total.
- **Bounded vocabulary rule:** every variable field in a shape must either be normalized by the section 4 rules or be drawn from a small fixed vocabulary (for example a list of 20 file names). This keeps the template count in the tens to hundreds and the expected templates predictable. Id shapes the v1 rules do not collapse (for example `span_<uuid>`) are not generated. That is a known limitation (section 11). The one exception is the one-offs below.
- Level mix is mostly INFO and DEBUG, with WARN and ERROR in the minority.
- **Episodes**, which are bursts that interrupt the background:
  - Failing build: compiler errors with file names, line and column numbers, warning counts, a final non-zero exit code.
  - Failing test run: test names, assertion failures with expected and actual values, a flaky test that fails then passes on retry, a summary line with pass and fail counts.
  - Incidents: connection refused to an IP and port, timeouts, out-of-memory, a crash whose stack trace spans several continuation lines. The continuation lines are indented, so the grammar leaves them unparsed, and they stay under `--clean`.
- **One-offs:** messages that appear exactly once. Each carries a counter spelled as a word of letters `g` to `p` (digit `d` becomes the letter `g + d`). It has no digits and no hex letters, so no rule rewrites it and every one-off is a distinct template. This is the one exception to the bounded vocabulary rule.
- **Late phase:** a message shape that never occurred before appears several times from 97% of the target bytes onward, so `new` has something real to find. The 97% point plus the long line below keeps it past 90% of lines, and a test checks that it is in `new`.

Guaranteed and probabilistic events
- From the seed the generator builds a schedule. Every episode type, every messy kind below (unless `--clean`), at least three one-offs and the late-phase shape each get a byte offset: the late phase at 97% of the target bytes, the long line between 20% and 40%, and everything else spread evenly between 5% and 90%. Each event is emitted at the first line boundary at or after its offset. Events are emitted in offset order, and an event whose offset falls inside an earlier multi-line event waits until that event ends. Nothing but the late phase is scheduled at or after 97%. So even the tiny file contains every kind of event.
- On top of that, extras are added probabilistically: about 1 in 10,000 lines is a further one-off, and episodes and messy kinds have fixed per-line probabilities, the same in every part of the file. A random episode can therefore still be running when a scheduled event's offset passes, the late phase's included. That event then waits until the episode ends, as above, so the late shape may start a few lines after 97% of the target bytes. It still appears at least three times, and a test checks that.

Messy input (on by default). `--clean` removes exactly the kinds in this list. Episodes, including the crash stack trace, stay.
- Blank lines.
- Truncated lines, cut at an offset drawn from the fixed set {5, 17, 23, 24}. All of these are at or before the end of the 24-byte timestamp, so a truncated line is always unparsed and adds no templates.
- CRLF line endings on about 1% of lines.
- Invalid UTF-8: only inside one dedicated message shape, with the bad byte drawn from the fixed set {0x80, 0xC3, 0xFE, 0xFF}. That adds at most four noise templates.
- One very long line, of length `clamp(size / 100, 4096, 131072)` bytes, placed between 20% and 40% of the target bytes. The length is that of the whole line, timestamp and level included, without the line terminator. It is a parsed line of a dedicated shape whose body is letters `g` to `p` and spaces, which no rule rewrites, so the template stays over 256 bytes and the cut is exercised.
- A missing final newline, only with `--no-final-newline`.
- No byte order mark is generated. That case is covered by a fixture.

Manifest (independent record of what was injected)
- Written next to the log as canonical JSON (the same rules as the report). It holds the totals (lines, blank, unparsed, bytes), and for every expected template its count, first line, last line and per-level counts. It also holds the line number of every one-off, the late-phase template, and the count of each messy kind.
- It comes from the generator, not the analyzer, so it is a check on the analyzer that does not depend on the analyzer being right. The end-to-end test compares the whole `templates` list, `rare`, `new` and `totals` of the report against it.

## 7. Analyzer interface

```
python -m sawlog_ref.analyzer [--normalizer scan|re] [--no-cache] [--out FILE] INPUT
```

- `INPUT` is a path, or `-` for stdin. The report goes to stdout unless `--out` is given. Exit code 0 on success, including files full of unparsed lines. Exit code 2 for a usage or I/O error.
- Two interchangeable implementations of the normalizer:
  - `scan`: a hand-written byte scanner, five passes. It is the semantic reference and the shape the Rust port will take.
  - `re`: the same five rules written as Python `re` patterns with lookbehind and lookahead. It is a second formulation of the spec, and the fairer speed baseline.
- Both must give byte-identical reports. The tests fuzz them against each other (section 8).
- Timing: the benchmark step reports both. The faster one is the headline yardstick, so we do not compare against a straw man.
- Caching: reports for the medium and large files are slow to produce, so they are cached under `data/cache/`. The key is the SHA-256 of the input, the `format_version`, and a SHA-256 of the analyzer's source files, so a fix to the oracle invalidates old reports. The normalizer is not in the key, since both must agree. `--no-cache` bypasses the cache and is always used when checking `scan` against `re`.

## 8. Test strategy

| Layer | Proves | How |
|---|---|---|
| Normalization rules | Each rule, each boundary case, rule order | Table of input and expected template pairs, including every example in section 4 |
| Two formulations | The scanner and the regex version agree | Fuzz both on adversarial alphabets (`0-9 a-f A-F x X . / - : _ + @ % ~ g Z < >` and space, plus bytes 0x80 and above) and on a boundary-focused corpus |
| Line grammar | Parsed versus unparsed versus blank | Hand-written byte strings with known classification, including a message that begins with spaces |
| Input edge cases | Section 2 rules | Fixtures: 0 bytes, `\n`, `\r`, `\r\n`, `\n\n`, `a\n\r`, no final newline, UTF-8 BOM, lone `\r` in a line, each with the expected totals from section 2 |
| Length cuts | The 256-byte template cut and the 120-byte sample cut | Fixtures where the cut lands inside a UTF-8 sequence, inside a placeholder (`<PA`), and inside an emoji |
| Whole-file fixtures | Totals, counts, rare, new, ordering, samples | Small hand-written files with the full expected report written out by hand, not produced by the code under test |
| JSON text encoding | The escape table in section 5 | Byte-level assertions for quote, backslash, controls, DEL, ESC, non-ASCII, emoji, invalid bytes, and a literal `\udc80` |
| High cardinality | Behaviour with one template per line | A small fixture with a unique un-normalized word on every line |
| PRNG | Cross-version and independent correctness | The reference vectors in section 6 |
| Generator determinism | Same seed gives the same bytes | Pinned SHA-256 for tiny and small; a different seed differs; size within tolerance |
| Generator coverage | Every episode and messy kind appears | The manifest, plus counts of markers in the tiny output |
| End to end | The analyzer finds what was injected | Generate tiny, analyze, compare against the manifest: line count, count per shape, one-offs in `rare`, the late shape in `new`, and the line invariant |

Tests use `unittest` from the standard library, so nothing needs installing. Whole-file expected values are written by a human so the oracle is checked against an independent source. The adversarial and boundary corpus is also kept in the repository (`python/tests/corpus/`). Its files are ordinary valid logs: one test message per line behind a fixed timestamp and `INFO `. So step 2's whole-report diff covers normalization against Rust with no extra interface.

## 9. Layout

```
python/
  README.md              how to run the tools and the tests
  sawlog_ref/
    analyzer.py          the oracle (scan and re normalizers)
    loggen.py            the generator
  tests/
    corpus/              adversarial and boundary inputs
    ...                  unit tests, the mutation tooling and its ledgers
scripts/                 repo rules check and scripts/check_all.sh
data/                    generated, gitignored
docs/
  step1-oracle-design.md this document
  errata.md              what the AI got wrong, and which check caught it
```

## 10. Notes for step 2 and for the Rust port

- The comparison check diffs the canonical report bytes first, then falls back to a structural diff to explain a mismatch. For the large files it compares a SHA-256 of the bytes first and runs the full diff only on a mismatch.
- The Rust side must not use a general regex engine for normalization unless it can be shown to match these rules on every fixture and on generated files. Hand-written byte scanners are the expected route.
- A scanner that fuses the five passes into one is a legitimate optimization only if it is fuzzed against the five-pass reference on the adversarial alphabets and the corpus, with zero differences.
- Chunked parallel processing must give the same report. Rules for the merge:
  - Chunk boundaries fall immediately after a `0x0A`, which also keeps a CR with its LF. The non-empty final segment rule applies only to the last chunk.
  - Global line numbers come from a prefix sum of per-chunk newline counts.
  - Counts and per-template `levels` are sums. `first_line` and `first_ts` come from the chunk with the lowest line, `last_line` and `last_ts` from the highest.
  - `time.first` and `time.last` come from the first and last chunk that has a parsed line.
  - Each chunk keeps its own first 5 unparsed lines, and the merge takes the first 5 overall.
  - The template sort, `templates_total`, `rare` and `new` are computed after the merge, from the merged data.
- A long message must be normalized in full before the 256-byte cut. A pass can shrink the text (a 1 MB path becomes `<PATH>`) or grow it (`1` becomes `<NUM>`), so normalizing only a prefix is not safe.
- Any change to these rules bumps `format_version` and is made here first.

## 11. Known limitations

- **Id shapes the rules do not collapse.** `span_3f2a9c10-...` keeps its letters because `_` is a word byte and UUIDs need a boundary. Hex runs longer than 64 digits and shorter than 7 are not replaced. Relative file names such as `src/main.rs:12:5` keep the file name and only the numbers collapse. URLs keep their scheme and their query string is not collapsed: `http://example.com/a/1?x=2` becomes `http:<PATH>?x=<NUM>`. Words that look like hex, such as `facade1`, become `<HEX>`. The generator avoids these shapes, and a later format version may cover them.
- **IPv6 addresses have no rule.** `<IP>` is IPv4 only, so the other passes see an IPv6 address and letters can stay: `2001:db8::1` becomes `<NUM>:db<NUM>::<NUM>` and `fe80::abcd:beef` becomes `fe<NUM>::abcd:beef`. Different addresses can therefore give different templates. An IPv4 address inside one still collapses: `::ffff:10.0.0.1` becomes `::ffff:<IP>`.
- **No cap on templates.** Un-normalized variable words can give about one template per line. On a large file that means millions of templates, a large memory footprint and a report as big as the input. The oracle accepts this. A cap belongs to the short report in plan item 5, and `templates_total` is already in the schema.
- **Multi-line events** are not folded. A stack trace is a run of unparsed lines.
- **One timestamp format.**

## 12. Decisions on the review questions

All seven were settled in review, taking the recommended default each time.

1. **Timestamp format: one format in v1.** Real logs use many styles, and supporting several before the core idea is proven multiplies the work. Other formats arrive later as separate, versioned grammars.
2. **Multi-line events: deferred.** Folding continuation lines adds rules that Python and Rust could disagree on and changes how every count is defined. Get the simple version right and measured first. Format versions let folding be added later without breaking anything.
3. **`new`: first seen in the last 10% of lines.** A fixed rule gives the same answer every time and is easy to explain. A baseline-file comparison needs two inputs and belongs in a later version.
4. **`rare`: `count == 1`.** It is exact, needs no tuning and is easy to reimplement identically in Rust. A relative threshold can be added if real use calls for it.
5. **Template length cap: 256 bytes.** It only affects unusually long messages and protects memory on pathological lines. It is one constant and can change if a problem shows up.
6. **Sizes: 100 KB, 10 MB, 100 MB, 1 GB.** The 1 GB file is generated only on request. Confirm the Mac has a few GB free before the benchmarks.
7. **Own PRNG (SplitMix64).** The same seed must give the same file everywhere, and Python's `random` does not promise that across versions.
