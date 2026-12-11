# sawlog_ref

The Python oracle for Sawlog. The specification is `docs/step1-oracle-design.md`.

```
python3 -m sawlog_ref.analyzer [--normalizer scan|re] [--no-cache] [--out FILE] INPUT   # INPUT may be -
python3 -m unittest discover -s tests -t .      # from this directory; stdlib only
SAWLOG_FUZZ_N=200000 python3 -m unittest tests.test_fuzz # deep fuzz (default 20000; CI runs deep weekly)
python3 -m tests.mutation_check               # replay tests/mutant_catalogue.py; every mutant must fail the suite
python3 -m tests.generated_mutation_check     # generated mutants vs the ledger tests/mutation_equivalents.json (1347 mutants, about 9 min on 4 cores in a cloud sandbox; weekly in CI)
python3 -m tests.generated_mutation_check --sample 250 --seed N  # quick run (the pull request check uses the PR number as N)
python3 -m tests.generated_mutation_check --target scripts   # mutants of scripts/check_rules.py against its own tests (about 2 min on 4 cores in a cloud sandbox, a smoke test)
python3 -m tests.generated_mutation_check --shard 1/4   # one quarter of the mutants (the weekly CI run runs the four in parallel)
python3 -m tests.generated_mutation_check --rekey  # after a code change moved lines: carry ledger reasons to the moved mutants (never invents one)
python3 -m tests.generated_mutation_check --list   # mutants per operator, nothing is run
python3 -m tests.make_corpus                    # regenerate tests/corpus/*.log
```

Not built yet: the report cache (`--no-cache` is accepted and does nothing) and the generator (`loggen.py`, step 1b).

Generated mutants: `tests/mutant_generator.py` makes them, `tests/generated_mutation_check.py` runs them and enforces the ledger `tests/mutation_equivalents.json` (every survivor must be listed with a reason, and every entry must still survive). Entry ids hash the replacement text produced by `ast.unparse`, so run the check on Python 3.13, as CI does.

Targets: `--target oracle` (default), `scripts` (the repo rules check, ledger `mutation_equivalents_scripts.json`) and `tools` (the mutation runner `tests/mutation_check.py`, ledger `mutation_equivalents_tools.json`: 317 mutants, 17 equivalents, about 13 minutes on 4 cores in a cloud sandbox, so weekly in CI only). `tests/mutant_generator.py` and `tests/generated_mutation_check.py` are not generated-mutated yet: they need their own triage, and their tests would have to get much faster first.
