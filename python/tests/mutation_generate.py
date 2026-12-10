"""Generated mutants: a machine, not a reviewer, explores the mutant space of sawlog_ref/analyzer.py.

    cd python && python3 -m tests.mutation_generate [--sample N --seed S] [-j N] [--list]

Operators (ast plus text edits on the analyzer source):
  int+1 int-1   integer literals
  cmp           comparison operators moved to the neighbouring boundary or negated (in, is too)
  bool          and/or swapped, or one operand dropped
  guard         each if/while/ternary condition forced True or False
  table- table+ byte-class tables (IS_*): each member removed, probe bytes added
  re-quant      regex quantifier numbers plus and minus one
  re-class      regex character classes widened by each probe byte
  re-look       each lookaround removed
  re-opt        optional "?" removed, or added after a class or group
  re-narrow     regex character classes narrowed: a range end, a singleton or the middle byte removed
  const         string and bytes constants in the code changed (docstrings and the argparse setup in
                _build_parser excluded: its help text and option names are interface, not logic)

Each mutant runs in a temp copy through tests/mutation_check.py (failfast, parallel, default
fuzz N).  A survivor must be listed in tests/mutation_ledger.json with a reason (equivalent: no
test can tell it from the original), otherwise the run fails.  The ledger is a ratchet: it also
fails on an entry that is now killed, or (full runs only) one that no longer exists.  A survivor
that is a real gap gets a test that kills the whole family (a sweep or table rows), not just the
instance.  Mutant ids hash the file, the enclosing function, the operator and the changed text
(not the line number), plus the position among identical mutants in that function, so edits
elsewhere in the file do not invalidate the ledger.  Adding another identical change in the same function
(a fourth `return -1` among three) can shift which one an id names; that shows up as an unknown survivor
or a stale entry, never as a silent pass.
"""
import argparse
import ast
import dataclasses
import hashlib
import json
import random
import re
import sys
import time
from pathlib import Path

from tests import mutation_check as mc

DEFAULT_FILE = "sawlog_ref/analyzer.py"
DEFAULT_LEDGER = Path(__file__).resolve().parent / "mutation_ledger.json"
PROBES = b"gxZ_.:-/ \x80"
# Module-level names whose values only feed other generated operators.
_SKIP_ASSIGN = {"_W", "_H", "_NOT_WORD_BEFORE", "_NOT_WORD_AFTER", "_DIGITS", "_HEXD", "_LETTERS"}
_SKIP_CONST_SCOPES = {"_build_parser"}
_WRAP = (ast.BoolOp, ast.IfExp, ast.Lambda, ast.NamedExpr)  # need parens inside another expression


@dataclasses.dataclass(frozen=True)
class GenMutant:
    id: str
    file: str
    line: int
    op: str
    original: str
    replacement: str
    scope: str
    edits: tuple  # ((start_byte, end_byte, new_bytes), ...)

    @property
    def reason(self):
        return "%s: %s -> %s" % (self.op, self.original, self.replacement)

    def mutate(self, source):
        data = source.encode("utf-8")
        for start, end, new in sorted(self.edits, reverse=True):
            data = data[:start] + new + data[end:]
        return data.decode("utf-8")


class _Generator(ast.NodeVisitor):
    def __init__(self, source, file):
        self.src = source.encode("utf-8")
        self.file = file
        self.starts = [0]
        for line in self.src.splitlines(keepends=True):
            self.starts.append(self.starts[-1] + len(line))
        self.scope = ["<module>"]
        self.raw = []  # (line, op, original, replacement, scope, edits)
        self.docstrings = set()
        self.ns = self._namespace(source)

    # -- helpers ---------------------------------------------------------
    @staticmethod
    def _namespace(source):
        """Evaluate module statements one at a time, ignoring failures (for table and regex values)."""
        ns = {"__name__": "generated"}
        for stmt in ast.parse(source).body:
            try:
                exec(compile(ast.Module([stmt], []), "<gen>", "exec"), ns)
            except Exception:
                pass
        return ns

    def span(self, node):
        return (self.starts[node.lineno - 1] + node.col_offset,
                self.starts[node.end_lineno - 1] + node.end_col_offset)

    def text(self, node):
        a, b = self.span(node)
        return self.src[a:b].decode("utf-8")

    def wrapped(self, node, compare=False):
        need = isinstance(node, _WRAP) or (compare and isinstance(node, ast.Compare))
        return "(%s)" % self.text(node) if need else self.text(node)

    def add(self, node, op, replacement, original=None, edits=None):
        a, b = self.span(node)
        original = self.text(node) if original is None else original
        edits = edits or ((a, b, replacement.encode("utf-8")),)
        self.raw.append((node.lineno, op, original, replacement, self.scope[-1], edits))

    def eval_node(self, node):
        return eval(compile(ast.Expression(node), "<gen>", "eval"), self.ns)

    # -- traversal -------------------------------------------------------
    def _mark_docstring(self, node):
        body = getattr(node, "body", None)
        if body and isinstance(body[0], ast.Expr) and isinstance(body[0].value, ast.Constant) \
                and isinstance(body[0].value.value, str):
            self.docstrings.add(id(body[0].value))

    def visit_Module(self, node):
        self._mark_docstring(node)
        self.generic_visit(node)

    def visit_FunctionDef(self, node):
        self._mark_docstring(node)
        self.scope.append(node.name if len(self.scope) == 1 else self.scope[-1] + "." + node.name)
        self.generic_visit(node)
        self.scope.pop()

    visit_AsyncFunctionDef = visit_FunctionDef

    def visit_ClassDef(self, node):
        self._mark_docstring(node)
        self.scope.append(node.name)
        self.generic_visit(node)
        self.scope.pop()

    def visit_Assign(self, node):
        targets = [t.id for t in node.targets if isinstance(t, ast.Name)]
        if len(self.scope) == 1 and targets:
            if any(t in _SKIP_ASSIGN for t in targets):
                return
            call = node.value
            if (isinstance(call, ast.Call) and isinstance(call.func, ast.Name) and call.func.id == "_table"
                    and any(t.startswith("IS_") for t in targets) and call.args):
                self.table(call.args[0])
                return
        self.generic_visit(node)

    def visit_Call(self, node):
        f = node.func
        if isinstance(f, ast.Attribute) and f.attr == "compile" and isinstance(f.value, ast.Name) \
                and f.value.id == "re" and node.args:
            self.regex(node.args[0])
            return
        self.generic_visit(node)

    def visit_JoinedStr(self, node):
        return

    def visit_Constant(self, node):
        v = node.value
        if isinstance(v, bool) or v is None or v is Ellipsis:
            return
        if isinstance(v, int):
            self.add(node, "int+1", self.num(v + 1))
            self.add(node, "int-1", self.num(v - 1))
        elif isinstance(v, (str, bytes)) and id(node) not in self.docstrings \
                and not any(s in _SKIP_CONST_SCOPES for s in self.scope):
            self.add(node, "const", repr(v + ("X" if isinstance(v, str) else b"X")))

    @staticmethod
    def num(n):
        return "(%d)" % n if n < 0 else str(n)

    def visit_Compare(self, node):
        flips = {ast.Lt: ("<=", ">="), ast.LtE: ("<", ">"), ast.Gt: (">=", "<="), ast.GtE: (">", "<"),
                 ast.Eq: ("!=",), ast.NotEq: ("==",), ast.In: ("not in",), ast.NotIn: ("in",),
                 ast.Is: ("is not",), ast.IsNot: ("is",)}
        names = {ast.Lt: "<", ast.LtE: "<=", ast.Gt: ">", ast.GtE: ">=", ast.Eq: "==", ast.NotEq: "!=",
                 ast.In: "in", ast.NotIn: "not in", ast.Is: "is", ast.IsNot: "is not"}
        operands = [node.left] + node.comparators
        for i, op in enumerate(node.ops):
            for new in flips.get(type(op), ()):
                ops = [names[type(o)] for o in node.ops]
                ops[i] = new
                parts = [self.wrapped(operands[0], True)]
                for o, operand in zip(ops, operands[1:]):
                    parts += [o, self.wrapped(operand, True)]
                self.add(node, "cmp", "(%s)" % " ".join(parts))
        self.generic_visit(node)

    def visit_BoolOp(self, node):
        word = "and" if isinstance(node.op, ast.And) else "or"
        other = "or" if word == "and" else "and"
        texts = [self.wrapped(v) for v in node.values]
        self.add(node, "bool", "(%s)" % (" %s " % other).join(texts))
        for i in range(len(texts)):
            rest = texts[:i] + texts[i + 1:]
            self.add(node, "bool", "(%s)" % (" %s " % word).join(rest))
        self.generic_visit(node)

    def guard(self, node, allow_true=True):
        if isinstance(node.test, ast.Constant):
            return
        self.add(node.test, "guard", "False")
        if allow_true:
            self.add(node.test, "guard", "True")

    def visit_If(self, node):
        self.guard(node)
        self.generic_visit(node)

    def visit_IfExp(self, node):
        self.guard(node)
        self.generic_visit(node)

    def visit_While(self, node):
        self.guard(node, allow_true=False)  # forcing True would hang, not fail
        self.generic_visit(node)

    # -- byte-class tables -----------------------------------------------
    def table(self, arg):
        members = set(bytes(self.eval_node(arg)))
        arg_text = self.text(arg)
        for c in sorted(members):
            self.add(arg, "table-", "bytes(c for c in (%s) if c != %d)" % (arg_text, c))
        for p in PROBES:
            if p not in members:
                self.add(arg, "table+", "(%s) + bytes([%d])" % (arg_text, p))

    # -- regular expressions ---------------------------------------------
    def regex(self, arg):
        try:
            pattern = self.eval_node(arg)
        except Exception:
            return
        if not isinstance(pattern, bytes):
            return
        seen = set()
        for op, new in _regex_mutants(pattern):
            if new == pattern or new in seen:
                continue
            try:
                re.compile(new)
            except re.error:
                continue
            seen.add(new)
            self.add(arg, op, repr(new))


def _scan(p):
    """Return (classes, groups, quants, qmarks) of a bytes pattern: index spans outside escapes."""
    classes, groups, stack, qmarks = [], [], [], []
    i, n = 0, len(p)
    while i < n:
        c = p[i]
        if c == 0x5C:
            i += 2
            continue
        if c == 0x5B:  # [
            j = i + 1
            if j < n and p[j] == 0x5E:
                j += 1
            if j < n and p[j] == 0x5D:
                j += 1
            while j < n and p[j] != 0x5D:
                j += 2 if p[j] == 0x5C else 1
            classes.append((i, j))
            i = j + 1
            continue
        if c == 0x28:
            stack.append(i)
        elif c == 0x29 and stack:
            groups.append((stack.pop(), i + 1))
        elif c == 0x3F and i > 0 and p[i - 1] != 0x28 and p[i - 1] not in b"+*?}":
            qmarks.append(i)
        i += 1
    quants = [m for m in re.finditer(rb"\{(\d+)(?:,(\d*))?\}", p)
              if not any(a < m.start() < b for a, b in classes)]
    return classes, groups, quants, qmarks


def _class_items(body):
    """Parse a class body into (lo, hi) byte ranges, or None if it uses anything but plain bytes."""
    items, i, n = [], 0, len(body)

    def token(i):
        if body[i] == 0x5C:
            if i + 1 >= n or chr(body[i + 1]).isalnum():
                return None, i
            return body[i + 1], i + 2
        return body[i], i + 1

    while i < n:
        lo, i = token(i)
        if lo is None:
            return None
        hi = lo
        if i + 1 < n and body[i] == 0x2D:
            hi, i = token(i + 1)
            if hi is None:
                return None
        items.append((lo, hi))
    return items


def _lit(b):
    return bytes([b]) if chr(b).isascii() and chr(b).isalnum() else b"\\x%02x" % b


def _render(items):
    return b"".join(_lit(lo) + ((b"-" + _lit(hi)) if hi > lo else b"") for lo, hi in items)


def _narrowed(p, a, close):
    """Classes with one item shortened at an end, one singleton dropped, or a range split in the middle."""
    if p[a + 1:a + 2] == b"^":
        return
    items = _class_items(p[a + 1:close])
    if not items:
        return
    for k, (lo, hi) in enumerate(items):
        if lo == hi:
            repl = [[]]
        else:
            repl = [[(lo + 1, hi)], [(lo, hi - 1)]]
            if hi - lo >= 2:
                mid = (lo + hi) // 2
                repl.append([(lo, mid - 1)] + ([(mid + 1, hi)] if mid < hi else []))
        for r in repl:
            yield p[:a + 1] + _render(items[:k] + r + items[k + 1:]) + p[close:]


def _regex_mutants(p):
    classes, groups, quants, qmarks = _scan(p)
    for m in quants:
        for gi in (1, 2):
            if m.group(gi):
                for delta in (1, -1):
                    nums = [m.group(1), m.group(2)]
                    v = int(nums[gi - 1]) + delta
                    if v < 0:
                        continue
                    nums[gi - 1] = str(v).encode()
                    lo, hi = int(nums[0]), (int(nums[1]) if nums[1] else None)
                    if hi is not None and lo > hi:
                        continue
                    body = nums[0] + ((b"," + nums[1]) if m.group(2) is not None else b"")
                    yield "re-quant", p[:m.start()] + b"{" + body + b"}" + p[m.end():]
    for a, close in classes:
        for probe in PROBES:
            if re.fullmatch(p[a:close + 1], bytes([probe])):
                continue  # the class already matches this byte, so widening cannot change anything
            lit = b"\\" + bytes([probe]) if probe in b"-" else bytes([probe])
            yield "re-class", p[:close] + lit + p[close:]
    for a, close in classes:
        for new in _narrowed(p, a, close):
            yield "re-narrow", new
    for a, b in groups:
        if p[a:a + 4] in (b"(?<!", b"(?<=") or p[a:a + 3] in (b"(?!", b"(?="):
            yield "re-look", p[:a] + p[b:]
    for q in qmarks:
        yield "re-opt", p[:q] + p[q + 1:]
    sites = [close + 1 for _, close in classes] + [b for _, b in groups]
    for s in sites:
        if s >= len(p) or p[s] not in b"?*+{":
            yield "re-opt", p[:s] + b"?" + p[s:]


def generate(source, file=DEFAULT_FILE):
    """All generated mutants of `source`, in source order, with stable ids."""
    g = _Generator(source, file)
    g.visit(ast.parse(source))
    out, counts = [], {}
    for line, op, original, replacement, scope, edits in g.raw:
        key = (scope, op, original, replacement)
        counts[key] = counts.get(key, 0) + 1
        h = hashlib.sha1("\0".join((file, scope, op, original, replacement, str(counts[key]))).encode()).hexdigest()
        out.append(GenMutant(h[:10], file, line, op, original, replacement, scope, edits))
    return out


# ---------------------------------------------------------------------------
# Ledger and the ratchet
# ---------------------------------------------------------------------------


def dump_ledger(entries):
    return json.dumps(sorted(entries, key=lambda e: e["id"]), indent=1, ensure_ascii=True) + "\n"


def load_ledger(path):
    path = Path(path)
    entries = json.loads(path.read_text(encoding="utf-8")) if path.exists() else []
    ledger = {}
    for e in entries:
        reason = str(e.get("reason", "")).strip()
        if not reason or reason.upper().startswith("TODO"):
            raise ValueError("ledger entry %s needs a real reason" % e.get("id"))
        if e["id"] in ledger:
            raise ValueError("duplicate ledger id %s" % e["id"])
        ledger[e["id"]] = e
    return ledger


@dataclasses.dataclass
class GenReport:
    results: list
    mutants: dict
    baseline_ok: bool = True
    baseline_detail: str = ""
    full: bool = True
    seed: object = None  # the sample seed, printed so a failing sample can be reproduced
    unknown: list = dataclasses.field(default_factory=list)  # results: survivors not in the ledger
    stale: list = dataclasses.field(default_factory=list)    # ids: in the ledger but now killed
    missing: list = dataclasses.field(default_factory=list)  # ids: in the ledger, no such mutant (full runs)
    errors: list = dataclasses.field(default_factory=list)   # results that could not run

    def exit_code(self):
        bad = self.unknown or self.stale or self.missing or self.errors
        return 1 if (bad or not self.baseline_ok) else 0


def evaluate_generated(root, file, ledger_path, sample=None, seed=0, jobs=None, timeout=30, cmd=mc.DEFAULT_CMD,
                       progress=None, only=None):
    root = Path(root)
    if sample is not None and sample < 1:
        raise ValueError("--sample must be at least 1")
    mutants = generate((root / file).read_text(encoding="utf-8"), file)
    by_id = {m.id: m for m in mutants}
    ledger = load_ledger(ledger_path)
    chosen = sorted(mutants, key=lambda m: m.id)
    if only is not None:
        unknown = [i for i in only if i not in by_id]
        if unknown:
            raise ValueError("no such mutant id: %s" % ", ".join(unknown))
        chosen = [by_id[i] for i in sorted(set(only))]
    elif sample is not None and sample < len(chosen):
        chosen = sorted(random.Random(seed).sample(chosen, sample), key=lambda m: m.id)
    rep = mc.evaluate(root, chosen, [], cmd, jobs, timeout, progress)
    full = len(chosen) == len(mutants)
    out = GenReport(rep.results, by_id, rep.baseline_ok, rep.baseline_detail, full, seed=seed if sample else None)
    for r in rep.results:
        if r.status == "error":
            out.errors.append(r)
        elif r.status == "survived" and r.id not in ledger:
            out.unknown.append(r)
        elif r.status == "killed" and r.id in ledger:
            out.stale.append(r.id)
    if full:
        out.missing = sorted(i for i in ledger if i not in by_id)
    return out


def format_report(rep, show_killed=False):
    if not rep.baseline_ok:
        return "BASELINE FAILED: the unmutated copy does not pass its own suite: %s" % rep.baseline_detail
    lines = []
    for r in rep.unknown:
        m = rep.mutants[r.id]
        lines.append("UNKNOWN SURVIVOR %s  line %d  [%s]  %s  ->  %s" % (r.id, m.line, m.op, m.original, m.replacement))
        lines.append('    ledger entry: {"id": "%s", "reason": "TODO"}' % r.id)
    for r in rep.errors:
        lines.append("ERROR %s: %s" % (r.id, r.detail))
    for i in rep.stale:
        lines.append("STALE LEDGER ENTRY %s: the mutant is now killed, remove it from the ledger" % i)
    for i in rep.missing:
        lines.append("MISSING MUTANT for ledger entry %s: the code changed, remove or redo the entry" % i)
    killed = sum(r.status == "killed" for r in rep.results)
    survived = sum(r.status == "survived" for r in rep.results)
    timeouts = sum(r.status == "killed" and r.detail.startswith("timeout") for r in rep.results)
    lines.append("")
    lines.append("%d mutants run (%s%s): %d killed (%d by timeout), %d survived (%d unknown), %d errors"
                 % (len(rep.results), "full" if rep.full else "sample",
                    "" if rep.seed is None else ", seed %s" % rep.seed, killed, timeouts, survived,
                    len(rep.unknown), len(rep.errors)))
    problems = len(rep.unknown) + len(rep.stale) + len(rep.missing) + len(rep.errors)
    lines.append("FAIL: %d problem(s)" % problems if problems else "OK")
    return "\n".join(lines)


def main(argv=None, root=None, file=DEFAULT_FILE, ledger=DEFAULT_LEDGER):
    ap = argparse.ArgumentParser(prog="python -m tests.mutation_generate", description=__doc__.split("\n")[0])
    ap.add_argument("--sample", type=int, metavar="N", help="run only N mutants, chosen by --seed")
    ap.add_argument("--seed", type=int, default=0)
    ap.add_argument("-j", "--jobs", type=int, default=None)
    ap.add_argument("--timeout", type=int, default=30,
                    help="seconds per suite run; a mutant that hangs (a loop that no longer advances) counts as killed")
    ap.add_argument("--only", metavar="ID[,ID...]", help="run only these mutant ids (for triage)")
    ap.add_argument("--list", action="store_true", help="list the generated mutants and exit")
    args = ap.parse_args(argv)
    root = Path(root or mc.DEFAULT_ROOT)
    if args.list:
        muts = generate((root / file).read_text(encoding="utf-8"), file)
        counts = {}
        for m in muts:
            counts[m.op] = counts.get(m.op, 0) + 1
            print("%s  line %-4d %-8s %s  ->  %s" % (m.id, m.line, m.op, m.original, m.replacement))
        print("%d mutants: %s" % (len(muts), ", ".join("%s %d" % kv for kv in sorted(counts.items()))))
        return 0
    t0 = time.monotonic()
    def progress(done, total):
        if done % 100 == 0 or done == total:
            print("  ... %d/%d mutants done (%.0fs)" % (done, total, time.monotonic() - t0), file=sys.stderr, flush=True)

    try:
        rep = evaluate_generated(root, file, ledger, args.sample, args.seed, args.jobs, args.timeout,
                                 progress=progress, only=args.only.split(",") if args.only else None)
    except ValueError as e:
        print("mutation_generate: %s" % e, file=sys.stderr)
        return 2
    print(format_report(rep))
    print("(wall time %.0fs)" % (time.monotonic() - t0))
    return rep.exit_code()


if __name__ == "__main__":
    sys.exit(main())
