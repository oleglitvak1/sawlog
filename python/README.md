# sawlog_ref

The Python oracle for Sawlog. The specification is `docs/step1-oracle-design.md`.

```
python3 -m sawlog_ref.analyzer [--normalizer scan|re] [--no-cache] [--out FILE] INPUT   # INPUT may be -
python3 -m unittest discover -s tests -t .      # from this directory; stdlib only
SAWLOG_FUZZ_N=20000 python3 -m unittest tests.test_fuzz   # smaller fuzz for quick runs
python3 -m tests.make_corpus                    # regenerate tests/corpus/*.log
```

Status: step 1a built (analyzer, both normalizers, CLI), see the PR for review state. The report cache is not implemented yet (`--no-cache` is accepted and does nothing). The generator (`loggen.py`) is step 1b.
