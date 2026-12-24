#!/usr/bin/env python3
"""Write the golden files that the Rust tests read.

    python3 scripts/make_rust_goldens.py        # rewrites rust/sawlog-core/tests/golden/

No expected value comes from the Rust code.  decoder.txt comes from Python's own decoder and
`json.dumps`.  The report of each fixture (NAME.log, NAME.json) comes from the oracle.
scripts/test_make_rust_goldens.py fails when a committed file is stale.
Design: docs/step3-design.md, section 8.1.  Standard library only.
"""
import itertools
import json
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
GOLDEN = ROOT / "rust" / "sawlog-core" / "tests" / "golden"
CORPUS = ROOT / "python" / "tests" / "corpus"
sys.path.insert(0, str(ROOT / "python"))

from sawlog_ref.analyzer import report_bytes  # noqa: E402

TS = b"2026-01-02T03:04:05.006Z"
OTHER_TS = b"2025-12-31T23:59:59.999Z"

# The fixtures of step 1 design, section 8.  A "plain" one has no parsed line, so the Rust engine
# already writes its whole report.  A "parsed" one needs templates, which do not exist in Rust yet.
FIXTURES = {
    "plain-empty": b"",
    "plain-lf": b"\n",
    "plain-cr": b"\r",
    "plain-crlf": b"\r\n",
    "plain-lf-lf": b"\n\n",
    "plain-a-lf-cr": b"a\n\r",
    "plain-no-final-newline": b"abc",
    "plain-bom": b"\xef\xbb\xbf" + TS + b" INFO x\n",
    "plain-lone-cr": b"a\rb\n",
    # Seven unparsed lines among blank ones, so only five are sampled; a tab and a line of spaces.
    "plain-seven-unparsed": b"one\n\n  \n\ttwo\r\nthree\r\r\n\r\nfour\nfive\nsix\n",
    # The 120-byte cut falls inside a four-byte character.
    "plain-cut-in-utf8": b"x" * 118 + "\U0001f600".encode("utf-8") + b"\r\n",
    "parsed-message-with-spaces": TS + b" INFO  x\n",
    "parsed-level-without-space": TS + b" INFO\n" + TS + b" WARN y\n",
    "parsed-mixed": (b"noise\r\n" + TS + b" WARN a\r\n\r\n" + TS + b" DEBUG\n"
                     + OTHER_TS + b" FATAL b\n" + TS + b"x ERROR c\n" + OTHER_TS + b" TRACE "),
}

# Continuation bytes on both sides of every limit in the UTF-8 table.
EDGES = (0x7F, 0x80, 0x8F, 0x90, 0x9F, 0xA0, 0xBF, 0xC0)


def decoder_inputs():
    """Every string of 1 and 2 bytes, then 3 and 4 byte strings on the edges, then every
    byte from 80 to FF before three continuation bytes, in a fixed order."""
    every = range(256)
    for shape in ((every,), (every, every), (range(0xE0, 0xF0), EDGES, EDGES),
                  (range(0xF0, 0xF5), EDGES, EDGES, EDGES)):
        for t in itertools.product(*shape):
            yield bytes(t)
    for lead in range(0x80, 0x100):
        for fill in (0x80, 0x90, 0xBF):
            yield bytes((lead, fill, fill, fill))


def build():
    """{file name: content}.  decoder.txt has one JSON string a line, in the order of the inputs;
    each fixture gives its input and the oracle's report, and each corpus file of the oracle's
    tests gives a report only (the input stays where it is)."""
    lines = (json.dumps(b.decode("utf-8", "surrogateescape")) + "\n" for b in decoder_inputs())
    files = {"decoder.txt": "".join(lines).encode("ascii")}
    for name, data in FIXTURES.items():
        files[name + ".log"] = data
        files[name + ".json"] = report_bytes(data)
    for log in sorted(CORPUS.glob("*.log")):
        files["corpus-%s.json" % log.stem] = report_bytes(log.read_bytes())
    return files


def main():
    GOLDEN.mkdir(parents=True, exist_ok=True)
    for name, data in build().items():
        (GOLDEN / name).write_bytes(data)
        print("wrote %s (%d bytes)" % (GOLDEN / name, len(data)))


if __name__ == "__main__":
    main()
