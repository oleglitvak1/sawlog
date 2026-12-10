"""Catalogue of mutants for tests/mutation_check.py: deliberate bugs the suite must catch.

Every entry is data: (id, file, old text, new text, reason).  Each old text must occur
exactly once in its file.  `reason` says what real mistake the mutant stands for, and
which kind of test is meant to catch it.  Add a mutant here whenever a new rule or edge
case gets a test, and every `sawlog_ref` mutant a reviewer finds.

EQUIVALENT lists mutants no test can tell from the original, each with the reason. The
check verifies that they still survive, so an entry that goes stale is noticed.
"""
from tests.mutation_check import Mutant

A = "sawlog_ref/analyzer.py"
M = Mutant


def both(name, scan, re_, reason):
    """One mutant for the scan normalizer and one for re (named name/scan and name/re)."""
    return [
        M(name + "/scan", A, scan[0], scan[1], reason + " (scan only)"),
        M(name + "/re", A, re_[0], re_[1], reason + " (re only)"),
    ]


# ---------------------------------------------------------------------------
# Normalizer (design doc section 4)
# ---------------------------------------------------------------------------

def _hex_len(name, lo, hi):
    scan_new = "if %d <= len(run) <= %d and _end_ok(s, k):" % (lo, hi)
    re_old = ("{7,64}\" + _NOT_WORD_AFTER + rb\")\"", "{7,64})\"")
    re_new = ("{%d,%d}\" + _NOT_WORD_AFTER + rb\")\"" % (lo, hi), "{%d,%d})\"" % (lo, hi))
    return [
        M(name + "/scan", A, "if 7 <= len(run) <= 64 and _end_ok(s, k):", scan_new,
          "bare hex length limit moved (the table row at the limit must notice)"),
        # The regex states the limit twice (lookahead and match); both move together,
        # since moving only one is an equivalent mutant.
        M(name + "/re", A, re_old, re_new, "bare hex length limit moved in the re pattern"),
    ]


_PATH_SCAN = (" and (i == 0 or s[i - 1] != SLASH)", "")
_PATH_RE = ('rb"(?<![" + _W + rb"/])(?:', 'rb"(?<![" + _W + rb"])(?:')

NORMALIZER = [
    *both("hex-drop-0X", ('s[i + 1] in b"xX"', 's[i + 1] in b"x"'), ("0[xX]", "0x"),
          "uppercase 0X prefix no longer recognised"),
    *both("ip-port-max-6-digits", ("1 <= k - (p + 1) <= 5", "1 <= k - (p + 1) <= 6"),
          ("(?::[0-9]{1,5})?", "(?::[0-9]{1,6})?"), "IP port allowed up to 6 digits"),
    *both("ip-octet-max-4-digits", ("if not 1 <= k - p <= 3:", "if not 1 <= k - p <= 4:"),
          (r"[0-9]{1,3}(?:\.[0-9]{1,3}){3}", r"[0-9]{1,4}(?:\.[0-9]{1,4}){3}"),
          "IP octet allowed up to 4 digits"),
    M("uuid-last-group-11/scan", A, "_UUID_SHAPE = (8, 4, 4, 4, 12)\n_UUID_LEN = 36",
      "_UUID_SHAPE = (8, 4, 4, 4, 11)\n_UUID_LEN = 35", "UUID last group has 11 digits"),
    M("uuid-last-group-11/re", A, 'rb"]{12}"', 'rb"]{11}"', "UUID last group has 11 digits"),
    M("uuid-last-group-13/scan", A, "_UUID_SHAPE = (8, 4, 4, 4, 12)\n_UUID_LEN = 36",
      "_UUID_SHAPE = (8, 4, 4, 4, 13)\n_UUID_LEN = 37", "UUID last group has 13 digits"),
    M("uuid-last-group-13/re", A, 'rb"]{12}"', 'rb"]{13}"', "UUID last group has 13 digits"),
    *_hex_len("hex-min-6", 6, 64),
    *_hex_len("hex-min-8", 8, 64),
    *_hex_len("hex-max-63", 7, 63),
    *_hex_len("hex-max-65", 7, 65),
    *both("hex-0x-needs-2-digits", ("if k > i + 2 and _end_ok(s, k):", "if k > i + 3 and _end_ok(s, k):"),
          ('0[xX][" + _H + rb"]+"', '0[xX][" + _H + rb"]{2,}"'), "0x followed by one digit not matched"),
    *both("num-no-fraction", ("if k < n and s[k] == DOT:", "if k < n and s[k] == DOT and False:"),
          (r'rb"[0-9]+(?:\.[0-9]+)?"', 'rb"[0-9]+"'), "NUM loses its optional fraction"),
    M("path-no-slash-lookbehind/scan", A, *_PATH_SCAN, 'path may start right after "/" (scan only)'),
    M("path-no-slash-lookbehind/re", A, *_PATH_RE, 'path may start right after "/" (re only)'),
    M("path-no-slash-lookbehind/both", A, (_PATH_SCAN[0], _PATH_RE[0]), (_PATH_SCAN[1], _PATH_RE[1]),
      'path may start right after "/" in both normalizers; only the table row a//b can notice'),
    M("path-byte-add-equals/scan", A, '_LETTERS + _DIGITS + b"_.-/+@%~")', '_LETTERS + _DIGITS + b"_.-/+@%~=")',
      "'=' becomes a path byte"),
    M("path-byte-add-equals/re", A, r"[A-Za-z0-9_.\-/+@%~]+", r"[A-Za-z0-9_.\-/+@%~=]+", "'=' becomes a path byte"),
    M("path-byte-drop-tilde/scan", A, '_LETTERS + _DIGITS + b"_.-/+@%~")', '_LETTERS + _DIGITS + b"_.-/+@%")',
      "'~' stops being a path byte"),
    M("path-byte-drop-tilde/re", A, r"[A-Za-z0-9_.\-/+@%~]+", r"[A-Za-z0-9_.\-/+@%]+", "'~' stops being a path byte"),
    M("re-hex-class-accepts-x", A, '_H = rb"0-9a-fA-F"', '_H = rb"0-9a-fA-Fx"',
      "the re hex class (UUID and HEX) accepts x"),
    M("re-uuid-first-group-accepts-g", A, 'rb"]{8}(?:-[', 'rb"g]{8}(?:-[', "re UUID first group accepts g"),
    M("re-uuid-last-group-accepts-Z", A, 'rb"]{12}"', 'rb"Z]{12}"', "re UUID last group accepts Z"),
    M("re-uuid-middle-groups-2-or-3", A, 'rb"]{4}){3}-[', 'rb"]{4}){2,3}-[', "re UUID allows 2 or 3 middle groups"),
    M("re-uuid-group1-accepts-Z", A, 'rb"]{8}(?:-[', 'rb"Z]{8}(?:-[', "re UUID first group accepts Z"),
    M("re-uuid-group1-accepts-x", A, 'rb"]{8}(?:-[', 'rb"x]{8}(?:-[', "re UUID first group accepts x"),
    M("re-uuid-middle-groups-accept-x", A, 'rb"]{4}){3}-[', 'rb"x]{4}){3}-[', "re UUID middle groups accept x"),
    M("re-uuid-separator-dot", A, "(?:-[", "(?:[-.][", "re UUID inner separators accept ."),
    M("re-uuid-last-separator-dot", A, "){3}-[", "){3}[-.][", "re UUID last separator accepts ."),
    M("re-uuid-last-separator-optional", A, "){3}-[", "){3}-?[", "re UUID last separator optional"),
    M("re-uuid-group-count-3-or-4", A, 'rb"]{4}){3}-[', 'rb"]{4}){3,4}-[', "re UUID allows 3 or 4 middle groups"),
    M("scan-uuid-separator-accepts-dot", A, "            if s[p] != DASH:",
      "            if s[p] not in (DASH, DOT):", "scan UUID accepts . as a separator"),
    M("scan-uuid-group-accepts-g", A, "            if not IS_HEX[s[p]]:",
      "            if not (IS_HEX[s[p]] or s[p] == 0x67):", "scan UUID group accepts g"),
    M("hex-prefix-accepts-y/scan", A, 's[i + 1] in b"xX"', 's[i + 1] in b"xXy"', "0y accepted as a hex prefix"),
    M("hex-prefix-accepts-y/re", A, "0[xX]", "0[xXy]", "0y accepted as a hex prefix"),
    M("scan-uuid-separator-accepts-underscore", A, "            if s[p] != DASH:",
      "            if s[p] not in (DASH, 0x5F):", "scan UUID accepts _ as a separator"),
    M("word-byte-add-question/scan", A, 'IS_WORD = _table(_LETTERS + _DIGITS + b"_")',
      'IS_WORD = _table(_LETTERS + _DIGITS + b"_?")', "'?' becomes a word byte"),
    M("word-byte-add-question/re", A, '_W = rb"A-Za-z0-9_"', '_W = rb"A-Za-z0-9_?"', "'?' becomes a word byte"),
    M("word-byte-add-dash/scan", A, 'IS_WORD = _table(_LETTERS + _DIGITS + b"_")',
      'IS_WORD = _table(_LETTERS + _DIGITS + b"_-")', "'-' becomes a word byte"),
    M("word-byte-add-dash/re", A, '_W = rb"A-Za-z0-9_"', '_W = rb"-A-Za-z0-9_"', "'-' becomes a word byte"),
    M("word-byte-add-0x80/scan", A, 'IS_WORD = _table(_LETTERS + _DIGITS + b"_")',
      'IS_WORD = _table(_LETTERS + _DIGITS + b"_\\x80")', "byte 0x80 becomes a word byte"),
    M("word-byte-add-0x80/re", A, '_W = rb"A-Za-z0-9_"', '_W = rb"A-Za-z0-9_\\x80"', "byte 0x80 becomes a word byte"),
]

# ---------------------------------------------------------------------------
# Analysis (design doc section 5)
# ---------------------------------------------------------------------------

_SORT = "key=lambda kv: (-kv[1][0], kv[1][1]))"
_NEW = '"new": sorted(t[1] for t in templates.values() if t[1] * 10 > lines * 9),'
_TPL = "tpl = cut_template(norm(msg))"
_SEV = '{"TRACE": 0, "DEBUG": 1, "INFO": 2, "WARN": 3, "ERROR": 4, "FATAL": 5}'

ANALYSIS = [
    M("sort-first-line-only", A, _SORT, "key=lambda kv: kv[1][1])", "count ignored in the template sort"),
    M("sort-tiebreak-last-line", A, _SORT, "key=lambda kv: (-kv[1][0], kv[1][3]))",
      "equal counts ordered by last_line instead of first_line"),
    M("sort-tiebreak-first-ts", A, _SORT, "key=lambda kv: (-kv[1][0], kv[1][2]))",
      "equal counts ordered by first timestamp instead of first_line"),
    M("new-ge", A, "t[1] * 10 > lines * 9", "t[1] * 10 >= lines * 9", "`new` boundary includes exactly 90%"),
    M("new-nonblank-denominator", A, "t[1] * 10 > lines * 9", "t[1] * 10 > (parsed + unparsed) * 9",
      "`new` measured against non-blank lines instead of all lines"),
    M("new-reverse-order", A, _NEW,
      '"new": sorted((t[1] for t in templates.values() if t[1] * 10 > lines * 9), reverse=True),',
      "`new` listed descending"),
    M("new-from-count-order", A, _NEW, '"new": [t[1] for _, t in ordered if t[1] * 10 > lines * 9],',
      "`new` in template-sort order instead of ascending first_line"),
    M("levels-per-template-fixed-1", A, "t[5][lv] = t[5].get(lv, 0) + 1", "t[5][lv] = 1",
      "per-template level counts stuck at 1"),
    M("level-fatal-as-error", A, "        lv = level.decode()\n",
      '        lv = level.decode().replace("FATAL", "ERROR")\n', "FATAL lines counted as ERROR"),
    M("level-trace-as-debug", A, "        lv = level.decode()\n",
      '        lv = level.decode().replace("TRACE", "DEBUG")\n', "TRACE lines counted as DEBUG"),
    M("levels-per-template-severity-order", A, "        for i, k in enumerate(sorted(v)):\n",
      "        for i, k in enumerate(sorted(v, key=lambda k: (%s.get(k, -1), k) if len(v) < 6 else (-1, k))):\n" % _SEV,
      "per-template `levels` keys in severity order instead of sorted (the six-key global dict is left alone)"),
    M("time-first-from-unparsed", A, "            unparsed += 1\n",
      "            unparsed += 1\n            if time_first is None and len(line) >= _TS_LEN and _ts_ok(line):\n"
      "                time_first = line[:_TS_LEN]\n",
      "time.first taken from an unparsed line that starts with a valid timestamp"),
    M("time-last-from-unparsed", A, "            unparsed += 1\n",
      "            unparsed += 1\n            if len(line) >= _TS_LEN and _ts_ok(line):\n"
      "                time_last = line[:_TS_LEN]\n",
      "time.last taken from an unparsed line that starts with a valid timestamp"),
    M("time-first-is-min", A, "        if time_first is None:\n            time_first = ts\n",
      "        time_first = ts if time_first is None else min(time_first, ts)\n",
      "time.first sorted instead of taken in file order"),
    M("time-last-is-max", A, "        time_last = ts\n",
      "        time_last = ts if time_last is None else max(time_last, ts)\n",
      "time.last sorted instead of taken in file order"),
    M("template-max-255", A, "TEMPLATE_MAX = 256", "TEMPLATE_MAX = 255", "template cut at 255 bytes"),
    M("template-max-257", A, "TEMPLATE_MAX = 256", "TEMPLATE_MAX = 257", "template cut at 257 bytes"),
    M("cut-before-normalize", A, _TPL, "tpl = norm(cut_template(msg))",
      "message cut to 256 bytes before normalizing instead of after"),
    M("group-by-uncut-template", A, (_TPL, '"template": tpl,'), ("tpl = norm(msg)", '"template": cut_template(tpl),'),
      "templates grouped by the full text, only the output cut"),
    M("sample-lines-6", A, "SAMPLE_MAX_LINES = 5", "SAMPLE_MAX_LINES = 6", "six unparsed samples kept"),
    M("sample-bytes-119", A, "SAMPLE_MAX_BYTES = 120", "SAMPLE_MAX_BYTES = 119", "sample cut at 119 bytes"),
    M("sample-bytes-121", A, "SAMPLE_MAX_BYTES = 120", "SAMPLE_MAX_BYTES = 121", "sample cut at 121 bytes"),
    M("sample-rstrip", A, '"text": line[:SAMPLE_MAX_BYTES]', '"text": line[:SAMPLE_MAX_BYTES].rstrip()',
      "trailing whitespace stripped from sample text"),
    M("template-strip", A, _TPL, _TPL + ".strip()", "template stripped of surrounding whitespace"),
    M("template-lstrip", A, _TPL, _TPL + ".lstrip()", "template stripped of leading whitespace"),
    M("template-rstrip", A, _TPL, _TPL + ".rstrip()", "template stripped of trailing whitespace"),
    M("template-rstrip-tab", A, _TPL, _TPL + '.rstrip(b"\\t")', "template stripped of trailing tabs"),
    M("ts-space-check-removed", A, "or line[_TS_LEN] != 0x20 or", "or",
      "byte after the 24-byte timestamp not required to be a space"),
    M("level-space-not-required", A, "and end < len(line) and line[end] == 0x20:", "and end < len(line):",
      "byte after the level not required to be a space"),
    M("level-at-end-of-line-accepted", A, "and end < len(line) and line[end] == 0x20:",
      "and line[end:end + 1] in (b' ', b''):", "a line ending right after the level is parsed"),
    M("cr-final-segment-stripped-first", A, 'if segs[-1] == b"":', 'if segs[-1] in (b"", b"\\r"):',
      "a final lone CR segment judged empty after the CR strip (should be one blank line)"),
    M("cr-strip-all-trailing", A, 'seg = seg[:-1]', 'seg = seg.rstrip(b"\\r")',
      "all trailing CRs stripped, so a line of CRs counts as blank"),
]
# One mutant per byte of the 24-byte timestamp shape check (position by position).
ANALYSIS += [
    M("ts-shape-skip-pos-%02d" % p, A, "for i in range(_TS_LEN):",
      "for i in (j for j in range(_TS_LEN) if j != %d):" % p,
      "timestamp byte %d not checked against its shape" % p)
    for p in range(24)
]

# ---------------------------------------------------------------------------
# Command line (design doc section 7)
# ---------------------------------------------------------------------------

CLI = [
    M("cli-out-append", A, 'with open(args.out, "wb") as f:', 'with open(args.out, "ab") as f:',
      "--out appends instead of overwriting"),
    M("cli-empty-stdin-rejected", A, "            data = sys.stdin.buffer.read()\n",
      "            data = sys.stdin.buffer.read()\n            if not data:\n                return 2\n",
      "empty stdin is an error instead of the empty report"),
    M("cli-file-text-mode", A, '            with open(args.input, "rb") as f:\n                data = f.read()\n',
      '            with open(args.input, "r", encoding="utf-8", errors="surrogateescape") as f:\n'
      '                data = f.read().encode("utf-8", "surrogateescape")\n',
      "input file read in text mode: CRLF becomes LF and the byte count changes"),
    M("cli-option-renamed-no-cachex", A, '"--no-cache"', '"--no-cachex"',
      "option renamed; argparse prefix matching still accepts --no-cache, only the usage text shows it"),
    M("cli-stdin-readline", A, "data = sys.stdin.buffer.read()", "data = sys.stdin.buffer.readline()",
      "stdin read one line only"),
]

MUTANTS = NORMALIZER + ANALYSIS + CLI

# ---------------------------------------------------------------------------
# Known equivalent mutants: no test can tell them apart, and each stays on this list
# only while it keeps surviving.
# ---------------------------------------------------------------------------

EQUIVALENT = [
    M("eq-cli-stdin-text-mode", A, "data = sys.stdin.buffer.read()",
      'sys.stdin.reconfigure(encoding="utf-8", errors="surrogateescape")\n'
      '            data = sys.stdin.read().encode("utf-8", "surrogateescape")',
      "on POSIX, text-mode stdin with utf-8 and surrogateescape gives the same bytes (no newline translation)"),
    M("eq-re-hex-first-lookahead-dropped", A, '    + rb"|(?=[" + _H + rb"]{7,64}" + _NOT_WORD_AFTER + rb")"\n',
      '    + rb"|"\n',
      "the first lookahead repeats what the match and the trailing boundary already require"),
    M("eq-scan-path-dotdot-dot-swapped", A,
      '            elif s.startswith(b"../", i):\n                j = i + 3\n'
      '            elif s.startswith(b"./", i):\n                j = i + 2\n',
      '            elif s.startswith(b"./", i):\n                j = i + 2\n'
      '            elif s.startswith(b"../", i):\n                j = i + 3\n',
      "a string cannot start with both './' and '../', so the check order does not matter"),
    M("eq-timestamp-line-25-rstrip", A, "return line[:_TS_LEN], level, line[end + 1:]",
      "return line[:25].rstrip(), level, line[end + 1:]",
      "byte 24 is already known to be a space and byte 23 is 'Z', so rstrip removes exactly that space"),
    M("eq-scan-hex-before-ip", A, "_pass_num(_pass_hex(_pass_ip(_pass_uuid(_pass_path(bytes(msg))))))",
      "_pass_num(_pass_ip(_pass_hex(_pass_uuid(_pass_path(bytes(msg))))))",
      "an IP is digits and dots only, a bare HEX needs a letter and a 0x form has no dots, so neither can match what the other would"),
    M("eq-scan-ip-before-uuid", A, "_pass_num(_pass_hex(_pass_ip(_pass_uuid(_pass_path(bytes(msg))))))",
      "_pass_num(_pass_hex(_pass_uuid(_pass_ip(_pass_path(bytes(msg))))))",
      "a UUID has hex letters or dashes where an IP has dots, and a UUID cannot hold an IP, so the passes never claim the same bytes"),
    M("eq-rare-in-template-order", A, '"rare": sorted(t[1] for t in templates.values() if t[0] == 1),',
      '"rare": [t[1] for _, t in ordered if t[0] == 1],',
      "all rare templates have count 1, so the template sort orders them by first_line, which is ascending"),
    M("eq-re-hex-consume-class-accepts-x", A,
      'rb"(?=[" + _H + rb"]*[0-9])(?=[" + _H + rb"]*[a-fA-F])[" + _H + rb"]{7,64})"',
      'rb"(?=[" + _H + rb"]*[0-9])(?=[" + _H + rb"]*[a-fA-F])[" + _H + rb"x]{7,64})"',
      "the first lookahead already demands a run of only hex digits then a non-word byte, so an x is never consumed"),
]
