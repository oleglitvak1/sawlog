# Python

## Basics: values, types, `if`, loops, functions
- Date: 2026-12-17
- Covered: the byte lookup tables in `analyzer.py` (`_table`, `IS_DIGIT`, `IS_WORD`), why a table beats a chain of comparisons, indexing (negative and out of range), `or` short-circuit in `_start_ok` / `_end_ok`, dynamic vs static typing. Syntax quiz (if/elif/else and indentation, `for`, `while`, `return`, `len` and indexing, list vs tuple): all correct.
- Slips: gave "b is not defined" as the reason for an IndexError (it was defined; slot 300 does not exist in a 256-slot table); needed the `or` short-circuit and negative-index rule walked through before seeing why `_start_ok` needs its `i == 0` guard.
