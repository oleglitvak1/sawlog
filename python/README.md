# sawlog_ref

The Python oracle for Sawlog. The specification is `docs/step1-oracle-design.md`.

```
python3 -m sawlog_ref.analyzer [--normalizer scan|re] [--no-cache] [--out FILE] INPUT   # INPUT may be -
python3 -m unittest discover -s tests -t .      # from this directory; stdlib only
SAWLOG_FUZZ_N=200000 python3 -m unittest tests.test_fuzz # deep fuzz (default 20000; CI runs deep weekly)
python3 -m tests.mutation_generate [--sample N --seed S]   # generated mutants vs tests/mutation_ledger.json (full run is slow)
python3 -m tests.mutation_check               # replay tests/mutant_catalogue.py; every mutant must fail the suite
python3 -m tests.make_corpus                    # regenerate tests/corpus/*.log
```

Not built yet: the report cache (`--no-cache` is accepted and does nothing) and the generator (`loggen.py`, step 1b).
