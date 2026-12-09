"""Sawlog reference analyzer (the oracle).  Spec: docs/step1-oracle-design.md.

Clarity over speed.  Everything works on bytes; nothing is decoded until the
report is written.
"""

import argparse
import re
import sys

FORMAT_VERSION = 1
TEMPLATE_MAX = 256  # section 4: normalized templates are cut to this many bytes

# ---------------------------------------------------------------------------
# Byte classes (section 4 definitions).  ASCII only, locale free.
# ---------------------------------------------------------------------------


def _table(chars):
    t = [False] * 256
    for c in chars:
        t[c] = True
    return tuple(t)


_DIGITS = b"0123456789"
_HEXD = b"0123456789abcdefABCDEF"
_LETTERS = b"ABCDEFGHIJKLMNOPQRSTUVWXYZabcdefghijklmnopqrstuvwxyz"

IS_DIGIT = _table(_DIGITS)
IS_HEX = _table(_HEXD)
IS_WORD = _table(_LETTERS + _DIGITS + b"_")
IS_PATH = _table(_LETTERS + _DIGITS + b"_.-/+@%~")
IS_HEXLETTER = _table(b"abcdefABCDEF")

SLASH, DOT, DASH, COLON, ZERO, LT = 0x2F, 0x2E, 0x2D, 0x3A, 0x30, 0x3C


def _start_ok(s, i):
    """Boundary before position i: start of message or previous byte non-word."""
    return i == 0 or not IS_WORD[s[i - 1]]


def _end_ok(s, i):
    """Boundary at position i, looking at the byte at i: end or non-word."""
    return i >= len(s) or not IS_WORD[s[i]]


# ---------------------------------------------------------------------------
# The `scan` normalizer: five sequential passes.  Each pass reads the output of
# the previous one, left to right, replacing non-overlapping leftmost matches.
# Lookbehind always looks at the pass's own input, never at its output.
# ---------------------------------------------------------------------------


def _pass_path(s):
    out = bytearray()
    n = len(s)
    i = 0
    while i < n:
        c = s[i]
        if (c == SLASH or c == DOT) and _start_ok(s, i) and (i == 0 or s[i - 1] != SLASH):
            if c == SLASH:
                j = i + 1
            elif s.startswith(b"../", i):
                j = i + 3
            elif s.startswith(b"./", i):
                j = i + 2
            else:
                j = 0
            if j:
                k = j
                while k < n and IS_PATH[s[k]]:
                    k += 1
                if k > j:
                    out += b"<PATH>"
                    i = k
                    continue
        out.append(c)
        i += 1
    return bytes(out)


_UUID_SHAPE = (8, 4, 4, 4, 12)
_UUID_LEN = 36


def _uuid_at(s, i):
    if i + _UUID_LEN > len(s):
        return False
    p = i
    for gi, glen in enumerate(_UUID_SHAPE):
        if gi:
            if s[p] != DASH:
                return False
            p += 1
        for _ in range(glen):
            if not IS_HEX[s[p]]:
                return False
            p += 1
    return _end_ok(s, p)


def _pass_uuid(s):
    out = bytearray()
    n = len(s)
    i = 0
    while i < n:
        if IS_HEX[s[i]] and _start_ok(s, i) and _uuid_at(s, i):
            out += b"<UUID>"
            i += _UUID_LEN
            continue
        out.append(s[i])
        i += 1
    return bytes(out)


def _digit_run(s, i):
    k = i
    n = len(s)
    while k < n and IS_DIGIT[s[k]]:
        k += 1
    return k


def _ip_end(s, i):
    """If an IP matches at i (start boundary already checked), return its end."""
    p = i
    for g in range(4):
        if g:
            if p >= len(s) or s[p] != DOT:
                return -1
            p += 1
        k = _digit_run(s, p)
        # A group is 1 to 3 digits.  A longer run cannot be split, because the
        # next byte would be a digit, which is neither '.', ':' nor a boundary.
        if not 1 <= k - p <= 3:
            return -1
        p = k
    # Optional port: ':' and 1 to 5 digits, then boundary.  If that fails, the
    # match is retried without the port (boundary right after the fourth group).
    if p < len(s) and s[p] == COLON:
        k = _digit_run(s, p + 1)
        if 1 <= k - (p + 1) <= 5 and _end_ok(s, k):
            return k
    return p if _end_ok(s, p) else -1


def _pass_ip(s):
    out = bytearray()
    n = len(s)
    i = 0
    while i < n:
        if IS_DIGIT[s[i]] and _start_ok(s, i):
            e = _ip_end(s, i)
            if e > 0:
                out += b"<IP>"
                i = e
                continue
        out.append(s[i])
        i += 1
    return bytes(out)


def _hex_end(s, i):
    """If a HEX token matches at i (start boundary already checked), return its end."""
    n = len(s)
    # 0x / 0X followed by one or more hex digits, then boundary.
    if s[i] == ZERO and i + 1 < n and s[i + 1] in b"xX":
        k = i + 2
        while k < n and IS_HEX[s[k]]:
            k += 1
        if k > i + 2 and _end_ok(s, k):
            return k
    # Bare run of 7 to 64 hex digits with at least one digit and one letter.
    k = i
    while k < n and IS_HEX[s[k]]:
        k += 1
    run = s[i:k]
    if 7 <= len(run) <= 64 and _end_ok(s, k):
        has_digit = any(IS_DIGIT[b] for b in run)
        has_letter = any(IS_HEXLETTER[b] for b in run)
        if has_digit and has_letter:
            return k
    return -1


def _pass_hex(s):
    out = bytearray()
    n = len(s)
    i = 0
    while i < n:
        if IS_HEX[s[i]] and _start_ok(s, i):
            e = _hex_end(s, i)
            if e > 0:
                out += b"<HEX>"
                i = e
                continue
        out.append(s[i])
        i += 1
    return bytes(out)


def _pass_num(s):
    out = bytearray()
    n = len(s)
    i = 0
    while i < n:
        if IS_DIGIT[s[i]]:
            k = _digit_run(s, i)
            if k < n and s[k] == DOT:
                k2 = _digit_run(s, k + 1)
                if k2 > k + 1:
                    k = k2
            out += b"<NUM>"
            i = k
            continue
        out.append(s[i])
        i += 1
    return bytes(out)


def normalize_scan(msg):
    """Full normalization (no length cut) with the hand-written scanner."""
    return _pass_num(_pass_hex(_pass_ip(_pass_uuid(_pass_path(bytes(msg))))))


# ---------------------------------------------------------------------------
# The `re` normalizer: the same five rules as Python `re` patterns.  A second
# formulation of the spec, and the fairer speed baseline.  Byte patterns, with
# explicit ASCII classes so nothing depends on flags or locale.
# ---------------------------------------------------------------------------

_W = rb"A-Za-z0-9_"
_H = rb"0-9a-fA-F"
_NOT_WORD_BEFORE = rb"(?<![" + _W + rb"])"
_NOT_WORD_AFTER = rb"(?![" + _W + rb"])"

_RE_PATH = re.compile(
    rb"(?<![" + _W + rb"/])(?:\.\./|\./|/)[A-Za-z0-9_.\-/+@%~]+"
)
_RE_UUID = re.compile(
    _NOT_WORD_BEFORE
    + rb"[" + _H + rb"]{8}(?:-[" + _H + rb"]{4}){3}-[" + _H + rb"]{12}"
    + _NOT_WORD_AFTER
)
_RE_IP = re.compile(
    _NOT_WORD_BEFORE
    + rb"[0-9]{1,3}(?:\.[0-9]{1,3}){3}(?::[0-9]{1,5})?"
    + _NOT_WORD_AFTER
)
_RE_HEX = re.compile(
    _NOT_WORD_BEFORE
    + rb"(?:0[xX][" + _H + rb"]+"
    + rb"|(?=[" + _H + rb"]{7,64}" + _NOT_WORD_AFTER + rb")"
    + rb"(?=[" + _H + rb"]*[0-9])(?=[" + _H + rb"]*[a-fA-F])[" + _H + rb"]{7,64})"
    + _NOT_WORD_AFTER
)
_RE_NUM = re.compile(rb"[0-9]+(?:\.[0-9]+)?")


def normalize_re(msg):
    """Full normalization (no length cut) with Python `re`, five passes."""
    s = bytes(msg)
    s = _RE_PATH.sub(b"<PATH>", s)
    s = _RE_UUID.sub(b"<UUID>", s)
    s = _RE_IP.sub(b"<IP>", s)
    s = _RE_HEX.sub(b"<HEX>", s)
    return _RE_NUM.sub(b"<NUM>", s)


# ---------------------------------------------------------------------------
# Template construction
# ---------------------------------------------------------------------------


def cut_template(normalized):
    """Cut an already fully normalized template to TEMPLATE_MAX bytes."""
    return normalized[:TEMPLATE_MAX]


NORMALIZERS = {"scan": normalize_scan, "re": normalize_re}


def make_template(msg, normalizer="scan"):
    """Normalize in full first, then cut (section 10)."""
    return cut_template(NORMALIZERS[normalizer](msg))


# ---------------------------------------------------------------------------
# Input model and line grammar (sections 2 and 3)
# ---------------------------------------------------------------------------


def split_lines(data):
    """Yield (line_number, line) with line numbers from 1.

    Split on 0x0A only.  A final segment counts only if it is non-empty on the
    raw bytes (before the CR strip).  One trailing 0x0D is stripped per line.
    """
    segs = data.split(b"\n")
    if segs[-1] == b"":
        segs.pop()
    for n, seg in enumerate(segs, 1):
        if seg.endswith(b"\r"):
            seg = seg[:-1]
        yield n, seg


LEVELS = (b"TRACE", b"DEBUG", b"INFO", b"WARN", b"ERROR", b"FATAL")
_TS_SHAPE = b"dddd-dd-ddTdd:dd:dd.dddZ"  # 'd' = ASCII digit, anything else literal
_TS_LEN = len(_TS_SHAPE)  # 24
assert _TS_LEN == 24


def _ts_ok(line):
    for i in range(_TS_LEN):
        shape, c = _TS_SHAPE[i], line[i]
        if shape == 0x64:  # 'd'
            if not IS_DIGIT[c]:
                return False
        elif c != shape:
            return False
    return True


def parse_line(line):
    """Return (timestamp, level, message) for a parsed line, else None."""
    if len(line) < _TS_LEN + 1 or line[_TS_LEN] != 0x20 or not _ts_ok(line):
        return None
    start = _TS_LEN + 1
    for level in LEVELS:
        end = start + len(level)
        if line.startswith(level, start) and end < len(line) and line[end] == 0x20:
            return line[:_TS_LEN], level, line[end + 1:]
    return None


# ---------------------------------------------------------------------------
# Analysis (section 5 semantics)
# ---------------------------------------------------------------------------

SAMPLE_MAX_LINES = 5
SAMPLE_MAX_BYTES = 120


def analyze(data, normalizer="scan"):
    """Build the report as a dict.  Text values stay as bytes until encoding."""
    norm = NORMALIZERS[normalizer]
    levels = {lv.decode(): 0 for lv in LEVELS}
    templates = {}  # template bytes -> [count, first_line, first_ts, last_line, last_ts, levels]
    samples = []
    parsed = unparsed = blank = lines = 0
    time_first = time_last = None

    for n, line in split_lines(data):
        lines = n
        if not line:
            blank += 1
            continue
        rec = parse_line(line)
        if rec is None:
            unparsed += 1
            if len(samples) < SAMPLE_MAX_LINES:
                samples.append({"line": n, "text": line[:SAMPLE_MAX_BYTES]})
            continue
        ts, level, msg = rec
        parsed += 1
        lv = level.decode()
        levels[lv] += 1
        if time_first is None:
            time_first = ts
        time_last = ts
        tpl = cut_template(norm(msg))
        t = templates.get(tpl)
        if t is None:
            templates[tpl] = [1, n, ts, n, ts, {lv: 1}]
        else:
            t[0] += 1
            t[3], t[4] = n, ts
            t[5][lv] = t[5].get(lv, 0) + 1

    ordered = sorted(templates.items(), key=lambda kv: (-kv[1][0], kv[1][1]))
    return {
        "format_version": FORMAT_VERSION,
        "levels": levels,
        "new": sorted(t[1] for t in templates.values() if t[1] * 10 > lines * 9),
        "rare": sorted(t[1] for t in templates.values() if t[0] == 1),
        "templates": [
            {
                "count": t[0], "first_line": t[1], "first_ts": t[2],
                "last_line": t[3], "last_ts": t[4], "levels": t[5], "template": tpl,
            }
            for tpl, t in ordered
        ],
        "templates_total": len(ordered),
        "time": {"first": time_first, "last": time_last},
        "totals": {
            "blank": blank, "bytes": len(data), "lines": lines,
            "parsed": parsed, "unparsed": unparsed,
        },
        "unparsed_samples": samples,
    }


# ---------------------------------------------------------------------------
# Canonical JSON with the exact text-encoding rules of section 5.
# Written by hand: serde_json and json.dumps defaults are not the contract.
# ---------------------------------------------------------------------------

_SIMPLE_ESCAPES = {0x22: '\\"', 0x5C: "\\\\", 0x08: "\\b", 0x0C: "\\f", 0x0A: "\\n", 0x0D: "\\r", 0x09: "\\t"}


def decode_text(raw):
    """Bytes to str: valid UTF-8 as is, every other byte as U+DC00 + byte."""
    return raw.decode("utf-8", "surrogateescape")


def encode_text(raw):
    """JSON string literal (ASCII str) for raw bytes, per the section 5 table."""
    out = ['"']
    for ch in decode_text(raw):
        cp = ord(ch)
        if cp in _SIMPLE_ESCAPES:
            out.append(_SIMPLE_ESCAPES[cp])
        elif cp < 0x20 or cp == 0x7F or 0x80 <= cp <= 0xFFFF:
            out.append("\\u%04x" % cp)
        elif cp > 0xFFFF:
            v = cp - 0x10000
            out.append("\\u%04x\\u%04x" % (0xD800 + (v >> 10), 0xDC00 + (v & 0x3FF)))
        else:
            out.append(ch)
    out.append('"')
    return "".join(out)


def _dump(v, out):
    if v is None:
        out.append("null")
    elif v is True:
        out.append("true")
    elif v is False:
        out.append("false")
    elif isinstance(v, int):
        out.append(str(v))
    elif isinstance(v, bytes):
        out.append(encode_text(v))
    elif isinstance(v, str):
        out.append(encode_text(v.encode("utf-8")))
    elif isinstance(v, (list, tuple)):
        out.append("[")
        for i, x in enumerate(v):
            if i:
                out.append(",")
            _dump(x, out)
        out.append("]")
    elif isinstance(v, dict):
        out.append("{")
        for i, k in enumerate(sorted(v)):
            if i:
                out.append(",")
            _dump(k, out)
            out.append(":")
            _dump(v[k], out)
        out.append("}")
    else:
        raise TypeError("cannot encode %r" % (type(v),))


def canonical_json(obj):
    """Keys sorted, no spaces, ASCII only, one trailing newline."""
    out = []
    _dump(obj, out)
    out.append("\n")
    return "".join(out).encode("ascii")


def report_bytes(data, normalizer="scan"):
    return canonical_json(analyze(data, normalizer))


# ---------------------------------------------------------------------------
# Command line (section 7).  The report cache is not implemented yet;
# --no-cache is accepted so the interface is already the final one.
# ---------------------------------------------------------------------------


def _build_parser():
    p = argparse.ArgumentParser(
        prog="python -m sawlog_ref.analyzer",
        description="Sawlog reference analyzer (the correctness oracle).",
    )
    p.add_argument("--normalizer", choices=sorted(NORMALIZERS), default="scan")
    p.add_argument("--no-cache", action="store_true",
                   help="bypass the report cache (there is no cache yet, so this is a no-op)")
    p.add_argument("--out", metavar="FILE", help="write the report here instead of stdout")
    p.add_argument("input", metavar="INPUT", help="path to a log file, or - for stdin")
    return p


def main(argv=None):
    args = _build_parser().parse_args(argv)  # usage errors exit 2
    try:
        if args.input == "-":
            data = sys.stdin.buffer.read()
        else:
            with open(args.input, "rb") as f:
                data = f.read()
        out = report_bytes(data, args.normalizer)
        if args.out:
            with open(args.out, "wb") as f:
                f.write(out)
        else:
            sys.stdout.buffer.write(out)
            sys.stdout.buffer.flush()
    except OSError as e:
        print("sawlog_ref.analyzer: %s" % e, file=sys.stderr)
        return 2
    return 0


if __name__ == "__main__":
    sys.exit(main())
