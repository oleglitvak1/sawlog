# Sawlog: project handoff notes

Read this first in any new session. It captures decisions made so far so nothing has to be re-explained.

## Goal

Build a very fast log analyzer in Rust as a showcase of careful, effective AI-assisted engineering. Owner: Oleg (Engineering Manager). The result should be useful on its own, and the way it is built and proven should be easy to explain to hiring managers.

The plain-English paper (why and how) lives in Claude Docs: https://claude.ai/artifact/6U44T1cnFMPwtn3pN9onZ2

## Design in one paragraph

One reusable core engine with three front ends: a command-line tool, a Python package (PyO3 + maturin), and an "agent mode" that returns a short, token-bounded summary for AI assistants. The engine reads big files in large blocks (mmap), splits the work across cores (Rayon), groups similar lines into templates with counts, first/last occurrence and rare/new messages, then merges per-core results into one short report. Format support is swappable (logs first; later maybe robot recordings, audio, dataset shards).

## Proof method (non-negotiable)

1. Build the slow Python version first. It is the speed yardstick and the correctness oracle.
2. Differential testing: Python and Rust must give identical answers on the same files, including messy ones. Any mismatch is a bug before any speed number counts.
3. Benchmark step by step: single core, then multi-core, then SIMD only where measurement shows a gain.
4. Compare against good existing tools (for example ripgrep-style baselines), not just a naive script. Report honestly if we only tie.
5. Use AI for first drafts; tests, the Python oracle and benchmarks decide what is right. Keep a short record of what the AI got wrong and how the checks caught it.
6. Agent mode: pilot of a few dozen tasks comparing raw logs vs squeezed logs on tokens used and root-cause success. Needs paid API usage.
7. Benchmark on real hardware (Oleg's machine), not a shared cloud sandbox.

## Plan

1. Plain Python version plus a realistic log generator (include failing builds and test runs).
2. Benchmark harness and the answer-comparison check.
3. Rust engine, single core. Measure.
4. Multi-core. Measure again.
5. Pattern grouping, short report, agent mode.
6. Package as CLI and Python package.
7. Run the agent-mode pilot and write up results.
8. Review, talk to a few potential users, pick the next area.

## Lint checks for step 3 (unused and unreachable code)

To settle in the step 3 design document, then add to `scripts/check_all.sh` and CI with the first Rust code. Pin the tool versions, as for ruff.

- `cargo clippy --all-targets -- -D warnings`: together with the compiler's own lints it catches unused imports, variables, functions, structs and enums, and unreachable code. `-D warnings` makes any warning fail the check.
- Gap: a `pub` item in a library that nothing calls is not reported. Keep items private or `pub(crate)` unless another crate needs them, and consider the `unreachable_pub` lint (not tried yet).
- `cargo machete`: unused dependencies, which Clippy did not report. It runs on stable Rust but searches source text, so macros can mislead it. `cargo udeps` is the more precise alternative but needs a nightly toolchain.
- Tried so far: Clippy 0.1.97 on a throwaway crate (the first two points). Neither machete nor udeps has been run.
- Python side, not decided: ruff catches unused imports and local variables, but not unused functions or classes. A tool such as `vulture` would.

## Status

- Name: **Sawlog** (chosen over Bucksaw, which collides with KoffeinFlummi/bucksaw on GitHub).
- GitHub: https://github.com/oleglitvak1/sawlog (public, license `MIT OR Apache-2.0`).
- crates.io: `sawlog` 0.0.1 published (placeholder).
- PyPI: `sawlog` 0.0.1 published (placeholder).
- Domain: sawlog.org, registered at Cloudflare.
- `placeholder/` holds the two name-reservation packages. They have done their job and can be deleted once real code replaces them.
- Step 1a (the Python analyzer, both normalizers, CLI and tests) is merged, together with the mutation tooling (the catalogue, the generated-mutant check with its ledgers, `--rekey`, `--shard`) and `scripts/check_all.sh` (PRs 1 to 12). Step 1b, the log generator (`python/sawlog_ref/loggen.py`), is merged. Step 2 (design `docs/step2-design.md`, approved) is complete: the answer comparison and the benchmark harness are in `python/sawlog_bench/`, and their generated mutants are triaged (`--target bench`, 62 equivalents, weekly in CI). Next: step 3, the Rust engine, single core, which needs its own design document first. Process rules for every session are in `CLAUDE.md`.

## Working agreements

- Use only generated or public log data. Never commit logs from work or any real system.
- Oleg prefers fewer em dashes in writing.
- Never paste or ask for API tokens or credentials, and never commit them. Oleg handles all account logins and token steps himself.
- A time measured in a cloud sandbox is a labelled smoke test only, never a published benchmark.
- Commit and push only when asked, except for the end-of-session process in `CLAUDE.md`.
- Not legal advice: a trademark search for "Sawlog" has not been done; the earlier check covered GitHub and package names only.
