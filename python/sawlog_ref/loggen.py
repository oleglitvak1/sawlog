"""The log generator (design doc section 6): seeded, deterministic, with an independent manifest.

    python -m sawlog_ref.loggen --seed 42 --size 10MB --out data/small.log [--clean] [--no-final-newline]

It writes the log and `<out>.manifest.json`.  The manifest is what the generator put in, counted
as it went, from the hand-written expected template of every message shape.  It never imports or
calls the analyzer, so comparing the two (tests/test_loggen_e2e.py) checks the analyzer.
All content is invented.  Only the standard library is used.
"""
import argparse
import datetime
import itertools
import json
import re
import sys
from pathlib import Path

MASK64 = (1 << 64) - 1


class SplitMix64:
    """The published SplitMix64 step.  Python's `random` does not promise stable output."""

    def __init__(self, seed):
        self.state = seed & MASK64

    def next64(self):
        self.state = (self.state + 0x9E3779B97F4A7C15) & MASK64
        z = self.state
        z = ((z ^ (z >> 30)) * 0xBF58476D1CE4E5B9) & MASK64
        z = ((z ^ (z >> 27)) * 0x94D049BB133111EB) & MASK64
        return z ^ (z >> 31)

    def below(self, n):
        """An integer in [0, n) for n >= 1, with integer arithmetic only."""
        return (self.next64() * n) >> 64


# ---------------------------------------------------------------------------
# Sizes
# ---------------------------------------------------------------------------

SIZE_NAMES = {"tiny": 100_000, "small": 10_000_000, "medium": 100_000_000, "large": 1_000_000_000}
MIN_SIZE = 100_000  # below this the guaranteed events do not fit between 5% and 97% of the file
_UNITS = {"": 1, "B": 1, "KB": 1000, "MB": 1000**2, "GB": 1000**3}


def parse_size(text):
    """`tiny`, `small`, `medium`, `large`, or digits with an optional B, KB, MB or GB (powers of 1000)."""
    if text in SIZE_NAMES:
        return SIZE_NAMES[text]
    m = re.fullmatch(r"([0-9]+)(B|KB|MB|GB)?", text)
    if not m:
        raise ValueError("bad size %r (use tiny, small, medium, large, or a number with B, KB, MB or GB)" % text)
    n = int(m.group(1)) * _UNITS[m.group(2) or ""]
    if n < MIN_SIZE:
        raise ValueError("size %r is below the minimum of 100KB" % text)
    return n


def check_seed(seed):
    if not 0 <= seed <= MASK64:
        raise ValueError("seed %d is outside 0 to 2**64 - 1" % seed)


def counter_word(n):
    """The digits of n with digit d written as the letter `g + d`: no digit, no hex letter."""
    return "".join(chr(ord("g") + int(d)) for d in str(n))


# ---------------------------------------------------------------------------
# Values.  Each takes the PRNG and returns text.  The comment says which section 4 rule
# rewrites it, which is what the expected template of a shape relies on.
# ---------------------------------------------------------------------------

_HEX = "0123456789abcdef"


def _num(lo, hi):  # rule 5
    return lambda r: str(lo + r.below(hi - lo + 1))


def _pick(*values):  # a fixed set of numbers: rule 5
    return lambda r: values[r.below(len(values))]


def _dec(r):  # rule 5, digits, a dot and digits are one match
    return "%d.%d" % (r.below(200), 1 + r.below(99))


def _hex(n, upper=False):
    """Rule 4: n hex digits (7 to 64) with a letter first and a digit second, so a letter and a digit both occur."""
    def f(r):
        s = _HEX[10 + r.below(6)] + _HEX[r.below(10)] + "".join(_HEX[r.below(16)] for _ in range(n - 2))
        return s.upper() if upper else s
    return f


def _hexn(*lengths):  # rule 4, a length drawn from the given ones (7 to 64)
    return lambda r: _hex(lengths[r.below(len(lengths))])(r)


def _addr(r):  # rule 4, the 0x form: either case of the prefix, one or more hex digits of any mix
    n = (1, 2, 8, 12, 16)[r.below(5)]
    return ("0x", "0X")[r.below(2)] + "".join(_HEX[r.below(16)] for _ in range(n))


def _uuid(r):  # rule 2
    return "-".join("".join(_HEX[r.below(16)] for _ in range(k)) for k in (8, 4, 4, 4, 12))


def _ip(r):  # rule 3
    return "%d.%d.%d.%d" % ((10, 172, 192)[r.below(3)], r.below(256), r.below(256), 1 + r.below(254))


def _port(r):  # rule 3 (after an IP), else rule 5
    return str(1024 + r.below(64512))


_RESOURCES = ("users", "orders", "items", "carts", "invoices", "sessions")
_SUBS = ("history", "items", "status")


def _api_path(r):  # rule 1: the whole path
    p = "/api/v%d/%s/%d" % (1 + r.below(2), _RESOURCES[r.below(len(_RESOURCES))], r.below(100000))
    return p + "/" + _SUBS[r.below(len(_SUBS))] if r.below(3) == 0 else p


def _conf_path(r):  # rule 1: all of the path bytes `. - / + @ % ~` and letters, digits, `_` occur
    k = r.below(4)
    if k == 0:
        return "/home/svc/~%s/%s-%d.conf" % (("blue", "green")[r.below(2)], ("main", "limits")[r.below(2)], r.below(100))
    if k == 1:
        return "/opt/app+ext/%s@%d.conf" % (("proxy", "agent")[r.below(2)], r.below(100))
    if k == 2:
        return "/srv/uploads/%s%%20%d.conf" % (("site", "mail")[r.below(2)], r.below(100))
    return "/etc/%s/%s.conf" % (("sawd", "proxy", "agent")[r.below(3)], ("main", "limits", "routes")[r.below(3)])


def _data_path(r):  # rule 1
    return "/var/lib/%s/shard-%d" % (("blobs", "index", "queue")[r.below(3)], r.below(64))


class Shape:
    """A message shape: how to write it and, by hand, what template section 4 gives it.

    `fmt` is the message with `{name}` fields.  A vocabulary field takes one of a small fixed set of
    values (digit-free words), and `tpl` is the expected template with the same vocabulary fields
    and the section 4 placeholders written out.  A generated field (`fields`) is rewritten by a
    rule, so it never appears in `tpl`.  `levels` is "INFO:8,WARN:1" (level: weight).
    """

    def __init__(self, name, weight, levels, fmt, tpl, vocab=(), fields=()):
        self.name, self.weight, self.fmt, self.tpl = name, weight, fmt, tpl
        self.vocab, self.fields = tuple(vocab), tuple(fields)
        self.levels = tuple((a, int(b)) for a, b in (x.split(":") for x in levels.split(",")))
        self._level_total = sum(w for _, w in self.levels)

    def templates(self):
        """Every expected template, one per combination of the vocabulary."""
        names = [n for n, _ in self.vocab]
        return [self.tpl.format(**dict(zip(names, combo, strict=True)))
                for combo in itertools.product(*[v for _, v in self.vocab])]

    def _level(self, r):
        k = r.below(self._level_total)
        for level, w in self.levels:
            if k < w:
                return level
            k -= w

    def draw(self, r, **given):
        """(level, message, expected template) as str.  Invalid bytes are lone surrogates (surrogateescape).

        `given` fixes some fields (vocabulary or generated) to a value, so that two lines of an episode can share a test name.
        """
        level = self._level(r)
        chosen = {n: given[n] if n in given else v[r.below(len(v))] for n, v in self.vocab}
        values = dict(chosen)
        for n, f in self.fields:
            values[n] = given[n] if n in given else f(r)
        return level, self.fmt.format(**values), self.tpl.format(**chosen)


def _by_name(shapes):
    return {s.name: s for s in shapes}


# fields helpers for readability
_STATUS = ("status", _pick("200", "201", "204", "301", "404", "500"))
_MS = ("ms", _num(1, 900))
_N = ("n", _num(1, 9999))
_SVCS = ("api", "billing", "inventory", "search")
_TABLES = ("orders", "users", "items", "sessions")
_NAMES = ("parser::handles_empty_input", "parser::rejects_bad_bytes", "config::loads_defaults",
          "config::merges_overrides", "net::retries_on_reset", "net::times_out", "store::roundtrip",
          "store::compacts_old_segments", "cli::prints_usage", "cli::exit_code_on_error",
          "queue::preserves_order", "queue::drops_when_full")
_FILES = ("main.rs", "lib.rs", "parser.rs", "config.rs")

BACKGROUND = [
    Shape("web.request", 14, "INFO:9,DEBUG:2,WARN:1", "{method} {path} {status} {ms}ms", "{method} <PATH> <NUM> <NUM>ms",
          vocab=(("method", ("GET", "POST", "PUT", "DELETE")),), fields=(("path", _api_path), _STATUS, _MS)),
    Shape("web.slow", 1, "WARN:1", "slow request {method} {path} took {ms}ms", "slow request {method} <PATH> took <NUM>ms",
          vocab=(("method", ("GET", "POST")),), fields=(("path", _api_path), ("ms", _num(1000, 9999)))),
    Shape("web.accept", 5, "DEBUG:3,INFO:1", "request {id} from {ip} accepted", "request <UUID> from <IP> accepted",
          fields=(("id", _uuid), ("ip", _ip))),
    Shape("web.auth", 4, "DEBUG:3,TRACE:1", "auth token validated for user-{n}", "auth token validated for user-<NUM>",
          fields=(_N,)),
    Shape("web.ratelimit", 1, "WARN:1", "rate limit exceeded for {ip} on {path}", "rate limit exceeded for <IP> on <PATH>",
          fields=(("ip", _ip), ("path", _api_path))),
    Shape("web.response", 5, "INFO:4,DEBUG:1", "response {status} for {method} {path} ({n} bytes)",
          "response <NUM> for {method} <PATH> (<NUM> bytes)",
          vocab=(("method", ("GET", "POST")),), fields=(_STATUS, ("path", _api_path), ("n", _num(10, 99999)))),
    Shape("web.upstream", 1, "ERROR:1", "upstream error {status} from {svc} for {path}", "upstream error <NUM> from {svc} for <PATH>",
          vocab=(("svc", _SVCS),), fields=(("status", _pick("502", "503", "504")), ("path", _api_path))),
    Shape("web.requestid", 2, "DEBUG:1", "request id {rid} traced", "request id <HEX> traced", fields=(("rid", _hex(16, True)),)),
    Shape("db.query", 8, "DEBUG:6,INFO:2", "query {verb} on {table} rows={n} in {ms}ms", "query {verb} on {table} rows=<NUM> in <NUM>ms",
          vocab=(("verb", ("select", "update", "insert", "delete")), ("table", _TABLES)),
          fields=(("n", _num(0, 5000)), _MS)),
    Shape("db.slow", 1, "WARN:1", "slow query on {table} took {secs}s rows={n}", "slow query on {table} took <NUM>s rows=<NUM>",
          vocab=(("table", _TABLES),), fields=(("secs", _dec), ("n", _num(1000, 99999)))),
    Shape("db.pool", 3, "DEBUG:1", "connection pool {pool}: {active} active, {idle} idle", "connection pool {pool}: <NUM> active, <NUM> idle",
          vocab=(("pool", ("primary", "replica")),), fields=(("active", _num(0, 40)), ("idle", _num(0, 40)))),
    Shape("db.commit", 3, "DEBUG:1", "transaction {tx} committed in {ms}ms", "transaction <HEX> committed in <NUM>ms",
          fields=(("tx", _hex(12)), _MS)),
    Shape("db.deadlock", 1, "WARN:1", "deadlock detected on {table}, retrying attempt {n}", "deadlock detected on {table}, retrying attempt <NUM>",
          vocab=(("table", _TABLES),), fields=(("n", _num(1, 5)),)),
    Shape("db.lag", 1, "INFO:2,WARN:1", "replication lag {secs}s behind db-{n}", "replication lag <NUM>s behind db-<NUM>",
          fields=(("secs", _dec), ("n", _num(1, 9)))),
    Shape("job.start", 5, "INFO:1", "job {id} started on worker-{n}", "job <UUID> started on worker-<NUM>",
          fields=(("id", _uuid), ("n", _num(1, 16)))),
    Shape("job.done", 5, "INFO:1", "job {id} finished in {ms}ms", "job <UUID> finished in <NUM>ms",
          fields=(("id", _uuid), ("ms", _num(5, 60000)))),
    Shape("job.retry", 1, "WARN:1", "job {id} failed: {reason}, retry {n} of 3", "job <UUID> failed: {reason}, retry <NUM> of <NUM>",
          vocab=(("reason", ("timeout", "bad input", "upstream error")),), fields=(("id", _uuid), ("n", _num(1, 3)))),
    Shape("job.giveup", 1, "ERROR:1", "job {id} gave up after {n} retries", "job <UUID> gave up after <NUM> retries",
          fields=(("id", _uuid), ("n", _num(3, 9)))),
    Shape("job.queue", 4, "DEBUG:1", "queue {queue} depth {n}", "queue {queue} depth <NUM>",
          vocab=(("queue", ("default", "mail", "billing", "reports")),), fields=(("n", _num(0, 3000)),)),
    Shape("job.heartbeat", 3, "TRACE:1,DEBUG:2", "worker-{n} heartbeat ok", "worker-<NUM> heartbeat ok", fields=(("n", _num(1, 16)),)),
    Shape("job.task", 2, "INFO:1", "scheduled task {task} ran in {ms}ms", "scheduled task {task} ran in <NUM>ms",
          vocab=(("task", ("cleanup", "rollup", "reindex", "backup")),), fields=(("ms", _num(10, 90000)),)),
    Shape("health.ok", 4, "INFO:1,DEBUG:1", "health check {svc} ok in {ms}ms", "health check {svc} ok in <NUM>ms",
          vocab=(("svc", ("api", "db", "cache", "queue")),), fields=(("ms", _num(1, 80)),)),
    Shape("health.degraded", 1, "WARN:1", "health check {svc} degraded: {metric} at {v}", "health check {svc} degraded: {metric} at <NUM>",
          vocab=(("svc", ("api", "db", "cache")), ("metric", ("latency", "loadavg", "errors"))), fields=(("v", _dec),)),
    Shape("health.ready", 2, "DEBUG:1", "readiness probe from {ip} returned {status}", "readiness probe from <IP> returned <NUM>",
          fields=(("ip", _ip), ("status", _pick("200", "503")))),
    Shape("cache.hit", 6, "DEBUG:1", "cache hit key={key} ttl={n}s", "cache hit key=<HEX> ttl=<NUM>s",
          fields=(("key", _hexn(7, 8, 10, 16, 32, 64)), ("n", _num(1, 3600)))),
    Shape("cache.miss", 3, "DEBUG:1", "cache miss key={key}", "cache miss key=<HEX>", fields=(("key", _hex(10)),)),
    Shape("cache.evict", 1, "INFO:1", "cache evicted {n} entries from {cache}", "cache evicted <NUM> entries from {cache}",
          vocab=(("cache", ("sessions", "tokens", "pages")),), fields=(("n", _num(1, 5000)),)),
    Shape("sys.gc", 2, "DEBUG:1", "gc pause {ms}ms heap {n}MB", "gc pause <NUM>ms heap <NUM>MB", fields=(("ms", _num(1, 300)), ("n", _num(64, 4096)))),
    Shape("sys.config", 1, "INFO:1", "config reloaded from {path}", "config reloaded from <PATH>", fields=(("path", _conf_path),)),
    Shape("sys.conn", 3, "DEBUG:2,INFO:1", "connection from {ip}:{port} established", "connection from <IP> established",
          fields=(("ip", _ip), ("port", _port))),
    Shape("sys.disk", 1, "INFO:3,WARN:1", "disk usage on {path} at {n}%", "disk usage on <PATH> at <NUM>%",
          fields=(("path", _data_path), ("n", _num(1, 99)))),
    Shape("sys.tls", 2, "DEBUG:1", "tls handshake with {ip}:{port} took {ms}ms", "tls handshake with <IP> took <NUM>ms",
          fields=(("ip", _ip), ("port", _port), ("ms", _num(1, 400)))),
    Shape("sys.metrics", 2, "INFO:1", "metrics flushed {n} points to {sink}", "metrics flushed <NUM> points to {sink}",
          vocab=(("sink", ("statsd", "prometheus", "otlp")),), fields=(("n", _num(1, 5000)),)),
    Shape("sys.flag", 2, "DEBUG:1", "feature flag {flag} evaluated {val} for user-{n}", "feature flag {flag} evaluated {val} for user-<NUM>",
          vocab=(("flag", ("new_checkout", "dark_mode", "fast_search")), ("val", ("true", "false"))), fields=(_N,)),
    Shape("sys.session", 2, "INFO:1", "session {sid} expired after {n}s", "session <HEX> expired after <NUM>s",
          fields=(("sid", _hex(20)), ("n", _num(60, 86400)))),
    Shape("sys.arena", 1, "DEBUG:1", "allocator arena at {addr} grew to {n}KB", "allocator arena at <HEX> grew to <NUM>KB",
          fields=(("addr", _addr), ("n", _num(4, 8192)))),
]

BUILD = [
    Shape("build.start", 1, "INFO:1", "build started for {target} at commit {sha}", "build started for {target} at commit <HEX>",
          vocab=(("target", ("api", "web", "worker")),), fields=(("sha", _hex(40)),)),
    Shape("build.compile", 1, "INFO:1", "compiling {crate}", "compiling {crate}",
          vocab=(("crate", ("sawcore", "sawnet", "sawcli", "sawfmt")),)),
    Shape("build.error", 1, "ERROR:1", "src/{file}:{line}:{col}: error: {what}", "src/{file}:<NUM>:<NUM>: error: {what}",
          vocab=(("file", _FILES), ("what", ("mismatched types", "unresolved import", "value does not live long enough"))),
          fields=(("line", _num(1, 900)), ("col", _num(1, 80)))),
    Shape("build.where", 1, "ERROR:1", "  --> src/{file}:{line}:{col}", "  --> src/{file}:<NUM>:<NUM>",
          vocab=(("file", _FILES),), fields=(("line", _num(1, 900)), ("col", _num(1, 80)))),
    Shape("build.warn", 1, "WARN:1", "src/{file}:{line}:{col}: warning: unused variable", "src/{file}:<NUM>:<NUM>: warning: unused variable",
          vocab=(("file", _FILES),), fields=(("line", _num(1, 900)), ("col", _num(1, 80)))),
    Shape("build.summary", 1, "ERROR:1", "could not compile {crate} due to {n} previous errors; {w} warnings emitted",
          "could not compile {crate} due to <NUM> previous errors; <NUM> warnings emitted",
          vocab=(("crate", ("sawcore", "sawnet", "sawcli", "sawfmt")),), fields=(("n", _num(2, 9)), ("w", _num(0, 12)))),
    Shape("build.exit", 1, "ERROR:1", "build failed with exit code {code}", "build failed with exit code <NUM>",
          fields=(("code", _pick("1", "2", "101")),)),
]

TESTRUN = [
    Shape("test.start", 1, "INFO:1", "running {n} tests", "running <NUM> tests", fields=(("n", _num(8, 400)),)),
    Shape("test.ok", 1, "DEBUG:1", "test {name} ... ok", "test {name} ... ok", vocab=(("name", _NAMES),)),
    Shape("test.fail", 1, "ERROR:1", "test {name} ... FAILED", "test {name} ... FAILED", vocab=(("name", _NAMES),)),
    Shape("test.assert", 1, "ERROR:1", "assertion failed in {name}: expected {a}, actual {b}",
          "assertion failed in {name}: expected <NUM>, actual <NUM>",
          vocab=(("name", _NAMES),), fields=(("a", _num(0, 999)), ("b", _num(0, 999)))),
    Shape("test.flaky", 1, "WARN:1", "test {name} failed on attempt {n}, retrying", "test {name} failed on attempt <NUM>, retrying",
          vocab=(("name", _NAMES),), fields=(("n", _num(1, 2)),)),
    Shape("test.flakyok", 1, "INFO:1", "test {name} passed on attempt {n}", "test {name} passed on attempt <NUM>",
          vocab=(("name", _NAMES),), fields=(("n", _num(2, 3)),)),
    Shape("test.summary", 1, "ERROR:1", "test result: FAILED. {p} passed; {f} failed; {s} skipped",
          "test result: FAILED. <NUM> passed; <NUM> failed; <NUM> skipped",
          fields=(("p", _num(5, 390)), ("f", _num(1, 9)), ("s", _num(0, 9)))),
]

INCIDENT = [
    Shape("inc.refused", 1, "ERROR:1", "connection refused to {ip}:{port}", "connection refused to <IP>", fields=(("ip", _ip), ("port", _port))),
    Shape("inc.timeout", 1, "ERROR:1", "timeout after {ms}ms calling {svc} at {ip}", "timeout after <NUM>ms calling {svc} at <IP>",
          vocab=(("svc", _SVCS),), fields=(("ms", _num(1000, 60000)), ("ip", _ip))),
    Shape("inc.oom", 1, "FATAL:1", "out of memory: killed process {pid} ({svc}) rss {mb}MB", "out of memory: killed process <NUM> ({svc}) rss <NUM>MB",
          vocab=(("svc", _SVCS),), fields=(("pid", _num(100, 99999)), ("mb", _num(512, 65536)))),
    Shape("inc.crash", 1, "FATAL:1", "crash in thread {thread}: {why}", "crash in thread {thread}: {why}",
          vocab=(("thread", ("main", "worker", "io")), ("why", ("index out of bounds", "called unwrap on a none value")))),
    Shape("inc.recover", 1, "INFO:1", "service {svc} recovered after {ms}ms", "service {svc} recovered after <NUM>ms",
          vocab=(("svc", _SVCS),), fields=(("ms", _num(1000, 90000)),)),
]

# The one dedicated shape that carries invalid UTF-8.  The bad byte is one of four fixed ones, so
# it adds at most four templates.  "\udcNN" is the lone surrogate that surrogateescape turns into the byte.
BAD_UTF8 = Shape("bad.utf8", 1, "WARN:1", "decode error: bad byte {bad} near offset {n}", "decode error: bad byte {bad} near offset <NUM>",
                 vocab=(("bad", ("\udc80", "\udcc3", "\udcfe", "\udcff")),), fields=(("n", _num(0, 99999)),))

# A shape that never occurs before the late phase.
LATE = Shape("late.canary", 1, "WARN:1", "canary regression detected, rollout paused on {n} hosts",
             "canary regression detected, rollout paused on <NUM> hosts", fields=(("n", _num(2, 40)),))


class OneOffShape:
    """A message that appears once.  The counter is a word of letters g to p: no rule rewrites it."""

    def __init__(self, name, fmt):
        self.name, self.fmt = name, fmt

    def draw(self, n):
        text = self.fmt.format(w=counter_word(n))
        return "WARN", text, text


ONE_OFFS = [
    OneOffShape("oneoff.opcode", "replay buffer holds unrecognised opcode word {w}"),
    OneOffShape("oneoff.note", "maintenance hook recorded operator note {w}"),
    OneOffShape("oneoff.legacy", "legacy handler {w} was invoked unexpectedly"),
]

LONG_PREFIX = "oversized payload: "
LONG_MIN, LONG_MAX = 4096, 131072
TEMPLATE_MAX = 256  # section 4

ALL_SHAPES = BACKGROUND + BUILD + TESTRUN + INCIDENT + [BAD_UTF8, LATE]
SHAPE_BY_NAME = _by_name(ALL_SHAPES)


def check_templates(shapes):
    """Every expected template of every combination must differ, or counts cannot be attributed."""
    seen = {}
    for s in shapes:
        for t in s.templates():
            if t in seen:
                raise ValueError("shapes %s and %s both expect the template %r" % (seen[t], s.name, t))
            seen[t] = s.name


check_templates(ALL_SHAPES)
_BG_WEIGHT = sum(s.weight for s in BACKGROUND)

# ---------------------------------------------------------------------------
# Time
# ---------------------------------------------------------------------------

START_DATE = datetime.date(2026, 3, 1)
DAY_MS = 86_400_000


class Clock:
    """Fixed start, integer millisecond steps.  No wall clock."""

    def __init__(self):
        self.date = START_DATE
        self.day = self.date.isoformat()
        self.ms = 0

    def advance(self, step):
        self.ms += step
        while self.ms >= DAY_MS:
            self.ms -= DAY_MS
            self.date += datetime.timedelta(days=1)
            self.day = self.date.isoformat()

    def stamp(self):
        s, ms = divmod(self.ms, 1000)
        m, s = divmod(s, 60)
        h, m = divmod(m, 60)
        return "%sT%02d:%02d:%02d.%03dZ" % (self.day, h, m, s, ms)


# ---------------------------------------------------------------------------
# The generator
# ---------------------------------------------------------------------------

EPISODES = ("build_failure", "test_failure", "refused", "timeout", "out_of_memory", "crash")
MESSY = ("blank", "truncated", "crlf", "invalid_utf8", "long_line")
CUT_OFFSETS = (5, 17, 23, 24)  # all within the 24-byte timestamp: a truncated line is never parsed
FLUSH_AT = 1 << 20
SAMPLE_LINES, SAMPLE_BYTES = 5, 120  # section 5: the first 5 unparsed lines, cut to 120 bytes
_FRAMES = ("sawcore::scan_block", "sawnet::read_frame", "sawfmt::render", "sawcli::main", "store::flush")

# Per-line probabilities on top of the schedule: one in N.
ONE_IN = {"blank": 200, "truncated": 400, "crlf": 100, "invalid_utf8": 500, "one_off": 10_000, "episode": 1500}


class Stop(Exception):
    """The target size was reached at a line boundary."""


class Generator:
    def __init__(self, seed, size, out, clean=False, no_final_newline=False):
        if size < MIN_SIZE:
            raise ValueError("size %d is below the minimum of %d bytes" % (size, MIN_SIZE))
        check_seed(seed)
        self.seed, self.target, self.out = seed, size, out
        self.clean, self.no_final_newline = clean, no_final_newline
        self.rng = SplitMix64(seed)
        self.clock = Clock()
        self.buf = bytearray()
        self.bytes = 0  # written so far, counting every line terminator
        self.line = 0
        self.parsed = self.unparsed = self.blank_lines = 0
        self.templates = {}  # template bytes -> [count, first_line, first_ts, last_line, last_ts, levels]
        self.messy = dict.fromkeys(MESSY, 0)
        self.episodes = dict.fromkeys(EPISODES, 0)
        self.one_offs = []
        self.samples = []  # the first five unparsed lines, as the report lists them
        self.oneoff_counter = 0
        self.long_line = None
        self.late_on = False
        self.late_wait = 0
        self.force_cr = False
        self.schedule = self._make_schedule()

    # -- schedule ----------------------------------------------------------

    def _make_schedule(self):
        """Offsets in bytes: late phase at 97%, long line in 20..40%, the rest evenly in 5..90%."""
        r, t = self.rng, self.target
        others = list(EPISODES) + ["one_off"] * 3
        if not self.clean:
            others += ["blank", "truncated", "crlf", "invalid_utf8"]
        for i in range(len(others) - 1, 0, -1):  # Fisher-Yates
            j = r.below(i + 1)
            others[i], others[j] = others[j], others[i]
        lo, hi, k = t * 5 // 100, t * 90 // 100, len(others)
        events = [(lo + (hi - lo) * (2 * i + 1) // (2 * k), kind) for i, kind in enumerate(others)]
        if not self.clean:
            a = t * 20 // 100
            events.append((a + r.below(t * 40 // 100 - a), "long_line"))
        events.append((t * 97 // 100, "late"))
        events.sort(key=lambda e: e[0])  # stable: equal offsets keep their order
        return events

    # -- writing -----------------------------------------------------------

    def _write(self, raw, cr_ok=True):
        """Write one line (without terminator), count it, and stop at the target."""
        term = b"\n"
        if not self.clean and cr_ok and (self.force_cr or self.rng.below(ONE_IN["crlf"]) == 0):
            term = b"\r\n"
            self.messy["crlf"] += 1
            self.force_cr = False
        if len(self.buf) >= FLUSH_AT:
            self.out.write(self.buf)
            self.buf.clear()
        self.buf += raw + term
        self.bytes += len(raw) + len(term)
        self.line += 1
        if self.bytes >= self.target:
            raise Stop

    def _parsed_line(self, level, msg, tpl, cr_ok=True):
        """Write a parsed line and count it under its expected template."""
        self.clock.advance(1 + self.rng.below(40))
        ts = self.clock.stamp()
        raw = ("%s %s " % (ts, level)).encode("ascii") + msg.encode("utf-8", "surrogateescape")
        tpl_b = tpl.encode("utf-8", "surrogateescape")
        self.parsed += 1
        rec = self.templates.get(tpl_b)
        n = self.line + 1
        if rec is None:
            self.templates[tpl_b] = [1, n, ts, n, ts, {level: 1}]
        else:
            rec[0] += 1
            rec[3], rec[4] = n, ts
            rec[5][level] = rec[5].get(level, 0) + 1
        self._write(raw, cr_ok)
        return n

    def shape_line(self, shape, /, **given):
        level, msg, tpl = shape.draw(self.rng, **given)
        return self._parsed_line(level, msg, tpl)

    def named(self, shape_name, /, **given):
        return self.shape_line(SHAPE_BY_NAME[shape_name], **given)

    def background(self):
        k = self.rng.below(_BG_WEIGHT)
        for s in BACKGROUND:
            if k < s.weight:
                return self.shape_line(s)
            k -= s.weight

    def blank(self):
        """An empty line.  Never the last line without a final newline: dropping its LF would delete it."""
        if self.no_final_newline and self.bytes + 1 >= self.target:
            return
        self.messy["blank"] += 1
        self.blank_lines += 1
        self._write(b"")

    def truncated(self):
        """A background line cut inside its timestamp: always unparsed, adds no template."""
        level, msg, _ = BACKGROUND[self.rng.below(len(BACKGROUND))].draw(self.rng)
        self.clock.advance(1 + self.rng.below(40))
        raw = ("%s %s " % (self.clock.stamp(), level)).encode("ascii") + msg.encode("ascii")
        self.messy["truncated"] += 1
        self._unparsed(raw[: CUT_OFFSETS[self.rng.below(len(CUT_OFFSETS))]])

    def invalid_utf8(self):
        self.messy["invalid_utf8"] += 1
        self.shape_line(BAD_UTF8)

    def one_off(self):
        shape = ONE_OFFS[self.rng.below(len(ONE_OFFS))]
        level, msg, tpl = shape.draw(self.oneoff_counter)
        self.oneoff_counter += 1
        self.one_offs.append(self._parsed_line(level, msg, tpl))

    def _unparsed(self, raw):
        self.unparsed += 1
        if len(self.samples) < SAMPLE_LINES:
            self.samples.append({"line": self.line + 1, "text": raw[:SAMPLE_BYTES].decode("utf-8", "surrogateescape")})
        self._write(raw)

    def continuation(self, text):
        self._unparsed(text.encode("ascii"))

    def make_long_line(self):
        """One parsed line of clamp(size / 100, 4096, 131072) bytes: letters g to p and spaces, so no rule rewrites it."""
        length = min(max(self.target // 100, LONG_MIN), LONG_MAX)
        self.clock.advance(1 + self.rng.below(40))
        head = "%s WARN " % self.clock.stamp()
        want = length - len(head) - len(LONG_PREFIX)
        words, size = [], 0
        while size <= want:  # size counts a separator after every word, the join has one less
            w = "".join(chr(ord("g") + self.rng.below(10)) for _ in range(3 + self.rng.below(7)))
            words.append(w)
            size += len(w) + 1
        body = " ".join(words)[:want]
        # A space at the last byte the template keeps, so the expected template ends in whitespace and a
        # trailing-whitespace bug in the analyzer shows.
        k = TEMPLATE_MAX - 1 - len(LONG_PREFIX)
        body = body[:k] + " " + body[k + 1:]
        msg = LONG_PREFIX + body
        n = self.line + 1
        tpl = msg[:TEMPLATE_MAX].encode("ascii")  # nothing is rewritten; section 4 cuts it at 256 bytes
        self.templates[tpl] = [1, n, head[:24], n, head[:24], {"WARN": 1}]
        self.parsed += 1
        self.messy["long_line"] += 1
        self.long_line = {"line": n, "length": length}
        self._write((head + msg).encode("ascii"), cr_ok=False)

    # -- episodes ----------------------------------------------------------

    def episode(self, kind):
        self.episodes[kind] += 1
        getattr(self, "_ep_" + kind)()

    def _ep_build_failure(self):
        r = self.rng
        self.named("build.start")
        for _ in range(1 + r.below(3)):
            self.named("build.compile")
        for _ in range(2 + r.below(3)):
            self.named("build.error")
            self.named("build.where")
        for _ in range(r.below(3)):
            self.named("build.warn")
        self.named("build.summary")
        self.named("build.exit")

    def _ep_test_failure(self):
        r = self.rng
        self.named("test.start")
        for _ in range(3 + r.below(5)):
            self.named("test.ok")
        flaky = _NAMES[r.below(len(_NAMES))]  # fails on attempt n, then passes on attempt n + 1
        n = 1 + r.below(2)
        self.named("test.flaky", name=flaky, n=str(n))
        self.named("test.flakyok", name=flaky, n=str(n + 1))
        for _ in range(1 + r.below(3)):
            failing = _NAMES[r.below(len(_NAMES))]
            self.named("test.fail", name=failing)
            self.named("test.assert", name=failing)
        self.named("test.summary")

    def _ep_refused(self):
        for _ in range(2 + self.rng.below(4)):
            self.named("inc.refused")
        self.named("inc.recover")

    def _ep_timeout(self):
        for _ in range(2 + self.rng.below(4)):
            self.named("inc.timeout")
        self.named("inc.recover")

    def _ep_out_of_memory(self):
        self.named("inc.oom")
        self.named("inc.recover")

    def _ep_crash(self):
        r = self.rng
        self.named("inc.crash")
        for _ in range(3 + r.below(5)):
            f = _FRAMES[r.below(len(_FRAMES))]
            self.continuation("    at %s (src/%s:%d:%d)" % (f, _FILES[r.below(len(_FILES))], 1 + r.below(900), 1 + r.below(80)))
        self.named("inc.recover")

    # -- the loop ----------------------------------------------------------

    def late_line(self):
        self.shape_line(LATE)
        self.late_wait = 1 + self.rng.below(4)

    def run_event(self, kind):
        if kind in EPISODES:
            self.episode(kind)
        elif kind == "one_off":
            self.one_off()
        elif kind == "blank":
            self.blank()
        elif kind == "truncated":
            self.truncated()
        elif kind == "crlf":
            self.force_cr = True
        elif kind == "invalid_utf8":
            self.invalid_utf8()
        elif kind == "long_line":
            self.make_long_line()
        elif kind == "late":
            self.late_on = True  # the first late line is the very next one: late_wait starts at 0

    def episodes_allowed(self):
        """No random episode in the last tenth, so one cannot push the late phase past the target."""
        return self.bytes < self.target * 90 // 100

    def due(self):
        return bool(self.schedule) and self.bytes >= self.schedule[0][0]

    def step(self):
        r = self.rng
        if self.due():
            self.run_event(self.schedule.pop(0)[1])
            return
        if self.late_on:
            if self.late_wait == 0:
                self.late_line()
                return
            self.late_wait -= 1
        # Extras on top of the schedule.  A scheduled event goes at the first line boundary at or after its
        # offset, so as soon as an extra crosses the offset the step ends and the next one runs the event.
        if not self.clean:
            for kind in ("blank", "truncated", "invalid_utf8"):
                if r.below(ONE_IN[kind]) == 0:
                    self.run_event(kind)
                    if self.due():
                        return
        if r.below(ONE_IN["one_off"]) == 0:
            self.one_off()
            if self.due():
                return
        if self.episodes_allowed():
            for kind in EPISODES:
                if r.below(ONE_IN["episode"]) == 0:
                    self.episode(kind)
                    if self.due():
                        return
        self.background()

    def run(self):
        try:
            while True:
                self.step()
        except Stop:
            pass
        if self.no_final_newline:
            del self.buf[-1]  # the LF; the last line is never empty (see blank)
        self.out.write(self.buf)
        self.buf.clear()
        return self.manifest()

    def manifest(self):
        ordered = sorted(self.templates.items(), key=lambda kv: (-kv[1][0], kv[1][1]))
        lines = self.line
        late = self.templates[LATE_TEMPLATE_BYTES]
        return {
            "format_version": 1,
            "params": {"clean": self.clean, "no_final_newline": self.no_final_newline, "seed": self.seed, "size": self.target},
            "totals": {"blank": self.blank_lines, "bytes": self.bytes - (1 if self.no_final_newline else 0),
                       "lines": lines, "parsed": self.parsed, "unparsed": self.unparsed},
            "templates": [
                {"count": t[0], "first_line": t[1], "first_ts": t[2], "last_line": t[3], "last_ts": t[4],
                 "levels": t[5], "template": k.decode("utf-8", "surrogateescape")}
                for k, t in ordered
            ],
            "templates_total": len(ordered),
            "rare": sorted(t[1] for t in self.templates.values() if t[0] == 1),
            "new": sorted(t[1] for t in self.templates.values() if t[1] * 10 > lines * 9),
            "one_offs": self.one_offs,
            "unparsed_samples": self.samples,
            "late_phase": {"template": LATE_TEMPLATE_BYTES.decode(), "first_line": late[1], "count": late[0]},
            "long_line": self.long_line,
            "messy": self.messy,
            "episodes": self.episodes,
        }


LATE_TEMPLATE_BYTES = LATE.templates()[0].encode()


def generate(seed, size, out, clean=False, no_final_newline=False):
    """Write the log to the binary file `out` and return the manifest (a dict)."""
    return Generator(seed, size, out, clean, no_final_newline).run()


def manifest_bytes(manifest):
    """Canonical JSON, the same rules as the report: sorted keys, no spaces, ASCII only, one trailing newline."""
    return (json.dumps(manifest, sort_keys=True, separators=(",", ":"), ensure_ascii=True) + "\n").encode("ascii")


def _build_parser():
    p = argparse.ArgumentParser(
        prog="python -m sawlog_ref.loggen",
        description="Sawlog log generator: a seeded log and, next to it, a manifest of what was put in.",
    )
    p.add_argument("--seed", type=int, required=True)
    p.add_argument("--size", required=True, help="tiny, small, medium, large, or a number with KB, MB, GB (powers of 1000); at least 100KB")
    p.add_argument("--out", required=True, metavar="FILE", help="the log; the manifest goes to FILE.manifest.json")
    p.add_argument("--clean", action="store_true", help="no blank, truncated, CRLF, invalid UTF-8 or very long lines")
    p.add_argument("--no-final-newline", action="store_true", help="drop the last line feed")
    return p


def main(argv=None):
    args = _build_parser().parse_args(argv)  # usage errors exit 2
    try:
        size = parse_size(args.size)
        check_seed(args.seed)  # before the output file is created
        out = Path(args.out)
        out.parent.mkdir(parents=True, exist_ok=True)
        with open(out, "wb") as f:
            manifest = generate(args.seed, size, f, args.clean, args.no_final_newline)
        Path(str(out) + ".manifest.json").write_bytes(manifest_bytes(manifest))
    except (ValueError, OSError) as e:
        print("sawlog_ref.loggen: %s" % e, file=sys.stderr)
        return 2
    return 0


if __name__ == "__main__":
    sys.exit(main())
