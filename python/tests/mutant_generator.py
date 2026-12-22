"""Generate mutants of a Python source file, so a machine explores the mutant space.

    from tests.mutant_generator import generate
    mutants = generate(root, ["sawlog_ref/analyzer.py"])

Each mutant is a `tests.mutation_check.Mutant` (so the existing runner applies and runs
it) with two extra fields, `operator` and `line`.  Its id is a hash of file, line,
operator and replacement, so it is stable while that line stays where it is.

Operators (the name is the `operator` field):
  int+1, int-1                  every integer literal
  bool-flip                     True <-> False (not a loop or branch test, not a helper return)
  cmp-flip                      each comparison operator replaced by each other one
                                (< <= > >= == != ; in <-> not in ; is <-> is not)
  bool-swap, bool-drop          `and` <-> `or`; each operand of and/or dropped in turn
  guard-true, guard-false       every if / while / conditional-expression / comprehension
                                test forced (`while True` is never generated: it hangs)
  helper-true/false/not         return value of the boundary helpers (_start_ok, _end_ok)
  bytes-remove, bytes-probe     byte-table sources (arguments of _table(), the names they
                                read, and `x in b"..."` sets): each member removed once,
                                each probe byte added unless already a member
  re-quant+1, re-quant-1        each number of each {m,n} quantifier in a compiled pattern
  re-class-probe                each [...] class widened by each probe byte
  re-lookaround-drop            each lookaround removed
  re-opt-drop, re-opt-add       each `?` quantifier removed; `?` added after each atom
  const-append, const-trunc     string and bytes constants (not docstrings, help text,
                                regex pieces or byte sets): "X" appended, last char dropped

Patterns are mutated after the pieces are joined (`rb"..." + _W + rb"..."`), so one
lookaround or class is one mutation however the source spells it.  Anything that does
not compile, or does not change the source, is dropped.  Standard library only.
"""
import ast
import hashlib
import io
import re
import tokenize
from dataclasses import dataclass
from pathlib import Path

from tests.mutation_check import Mutant

PROBES = b"gxZ_.:-/ \x80"
BOUNDARY_HELPERS = ("_start_ok", "_end_ok")
_CMP = {ast.Lt: "<", ast.LtE: "<=", ast.Gt: ">", ast.GtE: ">=", ast.Eq: "==", ast.NotEq: "!="}
_CMP_OTHER = {ast.In: "not in", ast.NotIn: "in", ast.Is: "is not", ast.IsNot: "is"}
_HUMAN_KEYWORDS = ("help", "description")


@dataclass(frozen=True)
class GeneratedMutant(Mutant):
    operator: str = ""
    line: int = 0
    replacement: str = ""   # the new text (the id hashes it)
    source_line: str = ""   # the original line, stripped (what --rekey matches on)
    column: int = 0         # where the edit starts in its line (a moved line keeps its columns)
    scope: str = ""         # enclosing class and function names, "<module>" at top level


def mutant_id(file, line, operator, replacement, ordinal=0):
    raw = "\0".join([file, str(line), operator, replacement, str(ordinal)])
    return "gen/%s/%s:%d/%s" % (operator, file, line, hashlib.sha1(raw.encode("utf-8", "surrogateescape")).hexdigest()[:10])


# ---------------------------------------------------------------------------
# Positions: ast columns are UTF-8 byte offsets, tokenize columns are characters.
# Everything below works in absolute character offsets of the source string.
# ---------------------------------------------------------------------------

class _Source:
    def __init__(self, text):
        self.text = text
        self.lines = text.split("\n")
        self.starts = [0]
        for ln in self.lines:
            self.starts.append(self.starts[-1] + len(ln) + 1)

    def at(self, lineno, col_bytes):
        line = self.lines[lineno - 1]
        col = len(line.encode("utf-8")[:col_bytes].decode("utf-8", "ignore"))
        return self.starts[lineno - 1] + col

    def span(self, node):
        return self.at(node.lineno, node.col_offset), self.at(node.end_lineno, node.end_col_offset)

    def tokens(self):
        out = []
        for t in tokenize.generate_tokens(io.StringIO(self.text).readline):
            a = self.starts[t.start[0] - 1] + t.start[1]
            b = self.starts[t.end[0] - 1] + t.end[1]
            out.append((t.type, t.string, a, b))
        return out


def _lineno_of(src, offset):
    lo, hi = 0, len(src.starts) - 1
    while lo < hi:
        mid = (lo + hi + 1) // 2
        if src.starts[mid] <= offset:
            lo = mid
        else:
            hi = mid - 1
    return lo + 1


class _Collector:
    def __init__(self, file, text):
        self.file = file
        self.src = _Source(text)
        self.out = []  # (operator, start, end, replacement)
        self.scopes = []  # (start, end, qualified name) of every class and function

    def scope_at(self, offset):
        inside = [sc for sc in self.scopes if sc[0] <= offset < sc[1]]
        return min(inside, key=lambda sc: sc[1] - sc[0])[2] if inside else "<module>"

    def add(self, operator, start, end, replacement):
        if self.src.text[start:end] != replacement:
            self.out.append((operator, start, end, replacement))

    def add_node(self, operator, node, replacement):
        self.add(operator, *self.src.span(node), replacement)


def _unique_edit(text, start, end, new):
    """Widen [start, end) until its text occurs once in `text`; return (old, new) for it."""
    lo, hi = start, end
    while text.count(text[lo:hi]) != 1:
        if lo > 0:
            lo -= 1
        if hi < len(text) and text.count(text[lo:hi]) != 1:
            hi += 1
    return text[lo:hi], text[lo:start] + new + text[end:hi]


# ---------------------------------------------------------------------------
# Regular expressions: mutate the joined pattern.
# ---------------------------------------------------------------------------

_SIMPLE_LITERAL = re.compile(r"([bB]?)([\"'])([^\"'\\\n]*)\2")
_BRACES = re.compile(r"\{(\d+)(?:,(\d+))?\}")


def _tokenize_pattern(p):
    """Tokens (kind, start, end, extra): atom, class, group (extra: is a lookaround), quant."""
    toks, stack, i = [], [], 0
    while i < len(p):
        c = p[i]
        if c == "\\":
            j = i + 4 if p[i + 1:i + 2] == "x" else i + 2
            toks.append(("atom", i, j, None))
            i = j
        elif c == "[":
            j = i + 1
            if p[j:j + 1] == "^":
                j += 1
            if p[j:j + 1] == "]":
                j += 1
            while p[j] != "]":
                j += 2 if p[j] == "\\" else 1
            toks.append(("class", i, j + 1, None))
            i = j + 1
        elif c == "(":
            n, look = 1, False
            for opener, is_look in (("(?<!", True), ("(?<=", True), ("(?!", True), ("(?=", True), ("(?:", False)):
                if p.startswith(opener, i):
                    n, look = len(opener), is_look
                    break
            stack.append((i, look))
            i += n
        elif c == ")":
            s, look = stack.pop()
            toks.append(("group", s, i + 1, look))
            i += 1
        elif c in "*+?":
            j = i + 1
            if p[j:j + 1] in ("?", "+"):
                j += 1
            toks.append(("quant", i, j, p[i:j]))
            i = j
        elif c == "{" and _BRACES.match(p, i):
            m = _BRACES.match(p, i)
            j = m.end()
            if p[j:j + 1] in ("?", "+"):
                j += 1
            toks.append(("quant", i, j, p[i:j]))
            i = j
        elif c == "|":
            toks.append(("alt", i, i + 1, None))
            i += 1
        else:
            toks.append(("atom", i, i + 1, None))
            i += 1
    return toks


_CLASS_ESCAPES = {"d": set(b"0123456789"), "s": set(b" \t\n\r\x0b\x0c"),
                  "w": set(b"ABCDEFGHIJKLMNOPQRSTUVWXYZabcdefghijklmnopqrstuvwxyz0123456789_")}


def _class_members(body):
    """The bytes a character class body (between [ and ]) matches, or None if unsure."""
    if body.startswith("^"):
        return None
    out, i = set(), 0
    while i < len(body):
        c = body[i]
        if c == "\\":
            nxt = body[i + 1:i + 2]
            if nxt == "x":
                lo, i = int(body[i + 2:i + 4], 16), i + 4
            elif nxt in _CLASS_ESCAPES:
                out |= _CLASS_ESCAPES[nxt]
                i += 2
                continue
            elif nxt.isalnum() or not nxt:
                return None
            else:
                lo, i = ord(nxt), i + 2
        else:
            lo, i = ord(c), i + 1
        if body[i:i + 1] == "-" and i + 1 < len(body):
            hi_c = body[i + 1]
            if hi_c == "\\":
                return None
            out |= set(range(lo, ord(hi_c) + 1))
            i += 2
        else:
            out.add(lo)
    return out


def _pattern_mutants(pattern):
    """Yield (operator, new_pattern_bytes) for a pattern given as bytes."""
    p = pattern.decode("latin-1")
    toks = _tokenize_pattern(p)
    starts = {t[1]: t for t in toks}
    for kind, a, b, extra in toks:
        if kind == "quant":
            m = _BRACES.fullmatch(extra) if extra.endswith("}") else None
            if m:
                for gi in (1, 2):
                    if m.group(gi) is None:
                        continue
                    for op, d in (("re-quant+1", 1), ("re-quant-1", -1)):
                        v = int(m.group(gi)) + d
                        if v >= 0:
                            s = m.start(gi) + a
                            yield op, p[:s] + str(v) + p[s + len(m.group(gi)):]
            elif extra == "?":
                yield "re-opt-drop", p[:a] + p[b:]
        elif kind == "class":
            members = _class_members(p[a + 1:b - 1])
            for probe in PROBES:
                if members is None or probe not in members:  # adding a member changes nothing
                    yield "re-class-probe", p[:b - 1] + chr(probe) + p[b - 1:]
        if kind == "group" and extra:
            yield "re-lookaround-drop", p[:a] + p[b:]
        if kind in ("atom", "class", "group") and not (b in starts and starts[b][0] == "quant"):
            yield "re-opt-add", p[:b] + "?" + p[b:]
    # (generator ends; callers validate each pattern with re.compile)


def _eval_pattern(node, env, sub=None):
    """Statically evaluate a bytes expression made of constants, names and +.

    `sub` maps constant nodes to replacement values (to ask what a mutant would build).
    """
    if sub and node in sub:
        return sub[node]
    if isinstance(node, ast.Constant) and isinstance(node.value, bytes):
        return node.value
    if isinstance(node, ast.Name) and isinstance(env.get(node.id), bytes):
        return env[node.id]
    if isinstance(node, ast.BinOp) and isinstance(node.op, ast.Add):
        a, b = _eval_pattern(node.left, env, sub), _eval_pattern(node.right, env, sub)
        return None if a is None or b is None else a + b
    return None


def _table_sets(tree, table_calls, sub):
    """The byte set each _table() call builds, with the constants in `sub` replaced (None if unknown)."""
    env = {}
    for stmt in tree.body:
        if isinstance(stmt, ast.Assign) and len(stmt.targets) == 1 and isinstance(stmt.targets[0], ast.Name):
            v = _eval_pattern(stmt.value, env, sub)
            if v is not None:
                env[stmt.targets[0].id] = v
    sets = []
    for call in table_calls:
        v = _eval_pattern(call.args[0], env, sub) if call.args else None
        if v is None:
            return None
        sets.append(set(v))
    return sets


def _is_compile(call):
    return (isinstance(call, ast.Call) and isinstance(call.func, ast.Attribute)
            and call.func.attr == "compile" and isinstance(call.func.value, ast.Name)
            and call.func.value.id == "re" and call.args)


# ---------------------------------------------------------------------------
# The generator
# ---------------------------------------------------------------------------

def _is_main_guard(node):
    t = node.test
    return (isinstance(t, ast.Compare) and isinstance(t.left, ast.Name) and t.left.id == "__name__"
            and len(t.comparators) == 1 and isinstance(t.comparators[0], ast.Constant)
            and t.comparators[0].value == "__main__")


def _names_in(node):
    return {n.id for n in ast.walk(node) if isinstance(n, ast.Name)}


def _collect(file, text):
    tree = ast.parse(text)
    c = _Collector(file, text)
    src = c.src
    toks = None

    def collect_scopes(node, prefix):
        for child in ast.iter_child_nodes(node):
            if isinstance(child, (ast.FunctionDef, ast.AsyncFunctionDef, ast.ClassDef)):
                name = prefix + child.name
                a, b = src.span(child)
                c.scopes.append((a, b, name))
                collect_scopes(child, name + ".")
            else:
                collect_scopes(child, prefix)

    collect_scopes(tree, "")

    def tokens():
        nonlocal toks
        if toks is None:
            toks = src.tokens()
        return toks

    # Skip `if __name__ == "__main__":` blocks entirely (forcing it would run the CLI on import).
    skipped, parents = set(), {}
    for node in ast.walk(tree):
        for child in ast.iter_child_nodes(node):
            parents[child] = node
        if isinstance(node, ast.If) and _is_main_guard(node):
            skipped.update(ast.walk(node))

    # Statically known module-level bytes names and regex pieces.
    env, regex_calls, table_names = {}, [], set()
    for stmt in tree.body:
        if isinstance(stmt, ast.Assign) and len(stmt.targets) == 1 and isinstance(stmt.targets[0], ast.Name):
            name = stmt.targets[0].id
            v = _eval_pattern(stmt.value, env)
            if v is not None:
                env[name] = v
            if _is_compile(stmt.value):
                regex_calls.append((stmt.value, stmt.value.args[0]))
    table_calls = [n for n in ast.walk(tree) if isinstance(n, ast.Call)
                   and isinstance(n.func, ast.Name) and n.func.id == "_table"]
    for call in table_calls:
        table_names |= _names_in(call)

    handled = set()  # constants covered by a dedicated operator

    # -- regex patterns --------------------------------------------------
    regex_names = set()
    for _call, arg in regex_calls:
        regex_names |= _names_in(arg)
        handled.update(ast.walk(arg))
    for stmt in tree.body:
        if isinstance(stmt, ast.Assign) and isinstance(stmt.targets[0], ast.Name) \
                and stmt.targets[0].id in regex_names:
            handled.update(ast.walk(stmt.value))
    for _call, arg in regex_calls:
        pattern = _eval_pattern(arg, env)
        if pattern is None:
            continue
        a, b = src.span(arg)
        seen = set()
        for op, new in _pattern_mutants(pattern):
            new_b = new.encode("latin-1")
            if new_b == pattern or (op, new_b) in seen:
                continue
            seen.add((op, new_b))
            try:
                re.compile(new_b)
            except (re.error, RecursionError, OverflowError):
                continue
            c.add(op, a, b, repr(new_b))

    # -- byte sets -------------------------------------------------------
    byte_nodes = []
    for call in table_calls:
        byte_nodes += [n for n in ast.walk(call) if isinstance(n, ast.Constant) and isinstance(n.value, bytes)]
    for stmt in tree.body:
        if (isinstance(stmt, ast.Assign) and len(stmt.targets) == 1 and isinstance(stmt.targets[0], ast.Name)
                and stmt.targets[0].id in table_names and isinstance(stmt.value, ast.Constant)
                and isinstance(stmt.value.value, bytes)):
            byte_nodes.append(stmt.value)
    for node in ast.walk(tree):
        if isinstance(node, ast.Compare):
            for op, right in zip(node.ops, node.comparators, strict=True):
                if isinstance(op, (ast.In, ast.NotIn)) and isinstance(right, ast.Constant) \
                        and isinstance(right.value, bytes):
                    byte_nodes.append(right)
    base_tables = _table_sets(tree, table_calls, {})
    in_table = set()
    for call in table_calls:
        in_table.update(n for n in ast.walk(call) if isinstance(n, ast.Constant))
    in_table.update(n for n in byte_nodes if isinstance(n, ast.Constant)
                    and any(isinstance(s_, ast.Assign) and s_.value is n for s_ in tree.body))

    def changes_a_table(node, new):
        """False when `new` in place of the literal builds exactly the same tables (a no-op mutant)."""
        if node not in in_table or base_tables is None:
            return True
        after = _table_sets(tree, table_calls, {node: new})
        return after is None or after != base_tables

    for node in byte_nodes:
        handled.add(node)
        if node in skipped or not node.value:
            continue
        v = node.value
        seen = set()
        for i in range(len(v)):
            new = v[:i] + v[i + 1:]
            if set(new) != set(v) and new not in seen and changes_a_table(node, new):
                seen.add(new)
                c.add_node("bytes-remove", node, repr(new))
        for probe in PROBES:
            new = v + bytes([probe])
            if probe not in v and changes_a_table(node, new):
                c.add_node("bytes-probe", node, repr(new))

    # -- walk the rest ----------------------------------------------------
    helper_returns = set()
    for fn in ast.walk(tree):
        if isinstance(fn, ast.FunctionDef) and fn.name in BOUNDARY_HELPERS:
            helper_returns |= {n for n in ast.walk(fn) if isinstance(n, ast.Return) and n.value is not None}

    docstrings = set()
    for node in ast.walk(tree):
        if isinstance(node, ast.Expr) and isinstance(node.value, ast.Constant) and isinstance(node.value.value, str):
            docstrings.add(node.value)
        if isinstance(node, ast.keyword) and node.arg in _HUMAN_KEYWORDS:
            docstrings.update(n for n in ast.walk(node.value))

    def unparse(n):
        return ast.unparse(n)

    for node in ast.walk(tree):
        if node in skipped:
            continue
        if isinstance(node, ast.Constant):
            v = node.value
            if v is None or node in handled or node in docstrings:
                continue
            if isinstance(v, bool):
                parent = parents.get(node)
                # a test is guard-true/false's business (and `while True` hangs); so is a helper's return
                if not (isinstance(parent, (ast.If, ast.IfExp, ast.While)) and parent.test is node) \
                        and parent not in helper_returns:
                    c.add_node("bool-flip", node, str(not v))
                continue
            if isinstance(parents.get(node), ast.JoinedStr):
                continue  # a piece of an f-string: its span is not a literal of its own
            if isinstance(v, int):
                c.add_node("int+1", node, str(v + 1))
                c.add_node("int-1", node, str(v - 1))
            elif isinstance(v, (str, bytes)):
                a, b = src.span(node)
                simple = _SIMPLE_LITERAL.fullmatch(text, a, b)
                if simple:  # keep the original quotes
                    pre, q, body = simple.group(1), simple.group(2), simple.group(3)
                    c.add("const-append", a, b, "%s%s%sX%s" % (pre, q, body, q))
                    if body:
                        c.add("const-trunc", a, b, "%s%s%s%s" % (pre, q, body[:-1], q))
                else:
                    pad = "X" if isinstance(v, str) else b"X"
                    c.add("const-append", a, b, repr(v + pad))
                    if v:
                        c.add("const-trunc", a, b, repr(v[:-1]))
        elif isinstance(node, ast.Compare):
            left = node.left
            for op, right in zip(node.ops, node.comparators, strict=True):
                lo = src.span(left)[1]
                hi = src.span(right)[0]
                inside = [t for t in tokens() if t[2] >= lo and t[3] <= hi]
                optext = _CMP.get(type(op)) or {ast.In: "in", ast.NotIn: "not in", ast.Is: "is", ast.IsNot: "is not"}[type(op)]
                words = optext.split()
                found = None
                for k in range(len(inside) - len(words) + 1):
                    if [t[1] for t in inside[k:k + len(words)]] == words:
                        found = (inside[k][2], inside[k + len(words) - 1][3])
                        break
                if found:
                    if type(op) in _CMP:
                        for other in _CMP.values():
                            if other != optext:
                                c.add("cmp-flip", found[0], found[1], other)
                    else:
                        c.add("cmp-flip", found[0], found[1], _CMP_OTHER[type(op)])
                left = right
        elif isinstance(node, ast.BoolOp):
            word = "and" if isinstance(node.op, ast.And) else "or"
            other = "or" if word == "and" else "and"
            for left, right in zip(node.values, node.values[1:], strict=False):
                lo, hi = src.span(left)[1], src.span(right)[0]
                for t in tokens():
                    if t[2] >= lo and t[3] <= hi and t[1] == word:
                        c.add("bool-swap", t[2], t[3], other)
                        break
            for i in range(len(node.values)):
                rest = node.values[:i] + node.values[i + 1:]
                new = rest[0] if len(rest) == 1 else ast.BoolOp(node.op, rest)
                c.add_node("bool-drop", node, unparse(new))
        elif isinstance(node, (ast.If, ast.IfExp, ast.While)):
            t = node.test
            if not (isinstance(t, ast.Constant) and isinstance(t.value, bool)):
                if not isinstance(node, ast.While):
                    c.add_node("guard-true", t, "True")
                c.add_node("guard-false", t, "False")
        elif isinstance(node, ast.comprehension):
            for t in node.ifs:
                c.add_node("guard-true", t, "True")
                c.add_node("guard-false", t, "False")
        elif isinstance(node, ast.Return) and node in helper_returns:
            c.add_node("helper-true", node.value, "True")
            c.add_node("helper-false", node.value, "False")
            c.add_node("helper-not", node.value, "not (%s)" % unparse(node.value))
    return c


def generate_source(file, text):
    """All mutants of one file's text, sorted by line then id."""
    c = _collect(file, text)
    seen_keys = {}
    out = []
    for operator, start, end, replacement in c.out:
        old, new = _unique_edit(text, start, end, replacement)
        mutated = text[:start] + replacement + text[end:]
        try:
            compile(mutated, file, "exec")
        except (SyntaxError, ValueError, RecursionError):
            continue
        line = _lineno_of(c.src, start)
        key = (line, operator, replacement)
        ordinal = seen_keys.get(key, 0)
        seen_keys[key] = ordinal + 1
        out.append(GeneratedMutant(
            id=mutant_id(file, line, operator, replacement, ordinal), file=file, old=old, new=new,
            reason="%s at %s:%d -> %s" % (operator, file, line, replacement[:60].replace("\n", " ")),
            operator=operator, line=line, replacement=replacement,
            source_line=c.src.lines[line - 1].strip(), column=start - c.src.starts[line - 1],
            scope=c.scope_at(start)))
    out.sort(key=lambda m: (m.line, m.id))
    return out


def generate(root, files):
    out = []
    for f in files:
        out += generate_source(f, (Path(root) / f).read_text(encoding="utf-8"))
    return out
