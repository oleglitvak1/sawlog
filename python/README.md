# sawlog_ref

The Python oracle for Sawlog. The specification is `docs/step1-oracle-design.md`.

```
python3 -m sawlog_ref.analyzer [--normalizer scan|re] [--no-cache] [--out FILE] INPUT   # INPUT may be -
python3 -m unittest discover -s tests -t .      # from this directory; stdlib only
SAWLOG_FUZZ_N=200000 python3 -m unittest tests.test_fuzz # deep fuzz (default 20000; CI runs deep weekly)
python3 -m tests.mutation_check               # replay tests/mutant_catalogue.py; every mutant must fail the suite
python3 -m tests.generated_mutation_check     # generated mutants vs the ledger tests/mutation_equivalents.json (1355 mutants, about 9 min on 4 cores in a cloud sandbox; weekly in CI)
python3 -m tests.generated_mutation_check --sample 250 --seed N  # quick run (the pull request check uses the PR number as N)
python3 -m tests.generated_mutation_check --target scripts   # mutants of scripts/check_rules.py against its own tests (about 2 min on 4 cores in a cloud sandbox, a smoke test)
python3 -m tests.generated_mutation_check --shard 1/4   # one quarter of the mutants (the weekly CI run runs the four in parallel)
python3 -m tests.generated_mutation_check --rekey  # after a code change moved lines: carry ledger reasons to the moved mutants (never invents one)
python3 -m tests.generated_mutation_check --list   # mutants per operator, nothing is run
python3 -m tests.make_corpus                    # regenerate tests/corpus/*.log
python3 -m sawlog_ref.loggen --seed 42 --size tiny --out ../data/tiny.log [--clean] [--no-final-newline]   # the log generator, run from this directory (output is gitignored)
```

The comparison check and the benchmark harness (`sawlog_bench`, design doc `docs/step2-design.md`), run from this directory:

```
python3 -m sawlog_bench.compare [--suite smoke|full] [--impl NAME=TEMPLATE ...] [--only NAME ...] [INPUT ...]   # exit 0 same bytes, 1 mismatch, 2 usage, 3 an implementation failed
python3 -m sawlog_bench.compare --reports A.json B.json                                                          # compare two saved reports
python3 -m sawlog_bench.bench [--sizes small,medium] [--repeat N] [--impl NAME=TEMPLATE ...] [--baseline NAME ...] [--note TEXT] [--published]
```

`--impl rust="$PWD/../target/release/sawlog report {input}"` adds an implementation (a command that prints the canonical report; `{out}` is also understood). Put INPUT paths before `--only`, which takes a list. `bench` is a smoke test unless `--published` is given on the owner's own machine and every gate in design doc section 6 holds; smoke records go to `../data/bench/`. Peak memory has a floor: a child's reading never goes below the harness's own peak, so the table shows such a reading as `<=N`. These tools are stdlib only, POSIX only.

Not built yet: the report cache (`--no-cache` is accepted and does nothing).

The generator (`sawlog_ref/loggen.py`, design doc section 6) writes the log and `<out>.manifest.json`, which is what it put in, counted from the hand-written expected template of each message shape. It never calls the analyzer. `--size` is `tiny` (100 KB), `small` (10 MB), `medium` (100 MB), `large` (1 GB) or a number with `KB`, `MB` or `GB` (powers of 1000, at least 100 KB). `tests/test_loggen_e2e.py` requires the analyzer's report to equal the manifest. The generator's own rules are broken by hand in the catalogue (`loggen-*` mutants); the generated-mutant check does not cover it.

Generated mutants: `tests/mutant_generator.py` makes them, `tests/generated_mutation_check.py` runs them and enforces the ledger `tests/mutation_equivalents.json` (every survivor must be listed with a reason, and every entry must still survive). Entry ids hash the replacement text produced by `ast.unparse`, so run the check on Python 3.13, as CI does.

Targets: `--target oracle` (default), `scripts` (the repo rules check, ledger `mutation_equivalents_scripts.json`) and `tools` (the mutation runner `tests/mutation_check.py`, ledger `mutation_equivalents_tools.json`: 326 mutants, 18 equivalents, about 13 minutes on 4 cores in a cloud sandbox, so weekly in CI only). `--target bench` (the comparison and benchmark tools in `sawlog_bench/`, ledger `mutation_equivalents_bench.json`: 2305 mutants, 62 equivalents, about 80 minutes on 4 cores in a cloud sandbox, so four shards weekly in CI only). `tests/mutant_generator.py` and `tests/generated_mutation_check.py` are not generated-mutated yet: they need their own triage, and their tests would have to get much faster first.
