# sawlog
Fast log analyzer in Rust with a Python package and an agent mode.

## Development

The Python oracle and the comparison tools are described in [python/README.md](python/README.md). The Rust engine is in `rust/` and is being built (design: [docs/step3-design.md](docs/step3-design.md)). So far it splits and classifies lines, but has no templates, so `sawlog report` refuses any file with a parsed line.

```
cargo build --release                              # target/release/sawlog; rustup picks the version in rust-toolchain.toml
cargo test
python3 scripts/make_rust_goldens.py               # rewrite the golden files of the Rust tests, expected values from Python
cargo install cargo-machete --version 0.9.2 --locked
scripts/check_rust.sh                              # every Rust check CI runs
scripts/check_all.sh                               # every check CI runs
```

## License

Licensed under either of

- Apache License, Version 2.0 ([LICENSE-APACHE](LICENSE-APACHE))
- MIT license ([LICENSE-MIT](LICENSE-MIT))

at your option.

Unless you explicitly state otherwise, any contribution intentionally submitted for inclusion in this project, as defined in the Apache-2.0 license, shall be dual licensed as above, without any additional terms or conditions.
