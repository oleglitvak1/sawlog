#!/usr/bin/env python3
"""Write the golden files that the Rust tests read.

    python3 scripts/make_rust_goldens.py        # rewrites rust/sawlog-core/tests/golden/

The expected values come from Python's own decoder and `json.dumps`, never from the Rust code or
from the oracle's writer.  scripts/test_make_rust_goldens.py fails when a committed file is stale.
Design: docs/step3-design.md, section 8.1.  Standard library only.
"""
import itertools
import json
from pathlib import Path

GOLDEN = Path(__file__).resolve().parent.parent / "rust" / "sawlog-core" / "tests" / "golden"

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
    """{file name: content}.  decoder.txt has one JSON string a line, in the order of the inputs."""
    lines = (json.dumps(b.decode("utf-8", "surrogateescape")) + "\n" for b in decoder_inputs())
    return {"decoder.txt": "".join(lines).encode("ascii")}


def main():
    GOLDEN.mkdir(parents=True, exist_ok=True)
    for name, data in build().items():
        (GOLDEN / name).write_bytes(data)
        print("wrote %s (%d bytes)" % (GOLDEN / name, len(data)))


if __name__ == "__main__":
    main()
