#!/usr/bin/env bash
# The Rust checks: format, lints, unused dependencies, tests, and the comparison with the oracle.
# CI and scripts/check_all.sh both run this file, so they cannot drift apart.
# Design: docs/step3-design.md, sections 8.3 and 8.4.
set -euo pipefail
cd "$(dirname "$0")/.."

MACHETE_VERSION=0.9.2   # newer releases do not compile on the pinned toolchain

step() { printf '\n== rust: %s\n' "$*"; }
stop() { echo "check_rust: $*" >&2; exit 2; }

step "tools"
command -v cargo >/dev/null || stop "cargo is not installed; install Rust with rustup (rust-toolchain.toml pins the version)"
want=$(sed -n 's/^channel = "\(.*\)"$/\1/p' rust-toolchain.toml)
have=$(rustc --version | awk '{print $2}')
[ "$have" = "$want" ] || stop "rustc $have found, rust-toolchain.toml pins $want: use the cargo that rustup installs"
have=$(cargo machete --version 2>/dev/null || true)
[ "$have" = "$MACHETE_VERSION" ] || stop "cargo-machete ${have:-(none)} found, $MACHETE_VERSION is pinned: cargo install cargo-machete --version $MACHETE_VERSION --locked"
echo "rustc $want, cargo-machete $MACHETE_VERSION"

step "format"
cargo fmt --all --check

step "clippy"
cargo clippy --workspace --all-targets --locked -- -D warnings

step "unused dependencies"
cargo machete rust   # not the root, which would also scan placeholder/

step "the placeholder crate is outside the workspace"
# Fails when Cargo.toml stops excluding it.  Not a build, which would write a Cargo.lock into placeholder/.
cargo metadata --no-deps --format-version 1 --manifest-path placeholder/crate/Cargo.toml >/dev/null

step "tests"
cargo test --workspace --locked

step "compare with the oracle"
# The files with no parsed line, the only ones the engine can report on.  This becomes the whole
# smoke suite when the engine is complete.
cargo build --release --locked
target=$(cargo metadata --no-deps --format-version 1 | python3 -c 'import json, sys; print(json.load(sys.stdin)["target_directory"])')
plain=("$PWD"/rust/sawlog-core/tests/golden/plain-*.log)
(cd python && python3 -m sawlog_bench.compare --impl "rust='$target/release/sawlog' report {input}" "${plain[@]}")
