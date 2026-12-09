"""Regenerate tests/corpus/*.log.  Run from python/:  python3 -m tests.make_corpus

Each corpus file is an ordinary valid log: one test message per line behind a
fixed timestamp and "INFO ".  Step 2's whole-report diff against Rust then
covers normalization with no extra interface.  Content is invented.
"""
from pathlib import Path

from tests import test_fuzz, test_normalize

PREFIX = b"2026-01-01T00:00:00.000Z INFO "
OUT = Path(__file__).parent / "corpus"


def main():
    OUT.mkdir(exist_ok=True)
    table = [s.encode() for s, _ in test_normalize.TABLE]
    table += [s for s, _ in test_normalize.BYTE_TABLE]
    (OUT / "table.log").write_bytes(b"".join(PREFIX + m + b"\n" for m in table))
    adv = list(test_fuzz.random_alphabet_cases(1500, 4242))
    adv += list(test_fuzz.random_fragment_cases(1500, 4243))
    adv += list(test_fuzz.random_structured_cases(1500, 4244))
    (OUT / "adversarial.log").write_bytes(b"".join(PREFIX + m + b"\n" for m in adv))


if __name__ == "__main__":
    main()
