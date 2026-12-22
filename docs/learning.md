# Python

## Basics: values, types, `if`, loops, functions
- Date: 2026-12-17
- Covered: the byte lookup tables in `analyzer.py` (`_table`, `IS_DIGIT`, `IS_WORD`), why a table beats a chain of comparisons, indexing (negative and out of range), `or` short-circuit in `_start_ok` / `_end_ok`, dynamic vs static typing. Syntax quiz (if/elif/else and indentation, `for`, `while`, `return`, `len` and indexing, list vs tuple): all correct.
- Slips: gave "b is not defined" as the reason for an IndexError (it was defined; slot 300 does not exist in a 256-slot table); needed the `or` short-circuit and negative-index rule walked through before seeing why `_start_ok` needs its `i == 0` guard.

## Dicts (part of lists, tuples, dicts and sets)
- Date: 2026-12-18
- Covered: the `templates` and `levels` dicts in `analyze`; add/replace with `d[k] = v`, `.get` vs `d[k]` (None vs KeyError), the `d.get(k, 0) + 1` counting pattern, `.items()`, one value per key (the value can be a container), mixed key types, keys must be unchangeable.
- Slips: thought a list key failed because of "changing the type" (it fails because a list can change); needed the key-assignment syntax walked through. Lists and sets not yet covered.

## Sets (rest of lists, tuples, dicts and sets)
- Date: 2026-12-22
- Covered: `_diff_dict` in `python/sawlog_bench/diff.py`; `set(a)` of a dict gives its keys, `|` union, `&` overlap, `-` difference (order matters), `in`, duplicates collapse, sets have no order so `sorted` makes output deterministic, `out.append` collecting findings, what the ref/got comparison is for. Lists only touched in passing (indexing, `.append`, `[x] * n`); no dedicated lesson yet.
- Slips: none on the quiz. The owner asked twice for the full code and the purpose of the comparison before the last question made sense; show the whole function up front next time.
