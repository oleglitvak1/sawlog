"""Compare two reports and explain a mismatch (design doc step 2, sections 3.2 and 3.3)."""
import json
from collections import Counter
from dataclasses import dataclass

CONTEXT = 40  # bytes shown on each side of the first differing byte


@dataclass(frozen=True)
class Outcome:
    kind: str       # "equal", "invalid", "structure" or "bytes"
    findings: list  # at most max_diffs strings
    total: int      # how many findings there were before the cap


def _same(a, b):
    return type(a) is type(b) and a == b


def _key(x):
    return json.dumps(x, sort_keys=True)


def _diff_value(path, a, b, out):
    """Generic, recursive: dicts by key, lists by element, anything else by value and type."""
    if isinstance(a, dict) and isinstance(b, dict):
        _diff_dict(path, a, b, out)
    elif isinstance(a, list) and isinstance(b, list):
        _diff_list(path, a, b, out)
    elif not _same(a, b):
        out.append("%s: ref %r got %r" % (path, a, b))


def _diff_dict(path, a, b, out, skip=()):
    for k in sorted(set(a) | set(b)):
        if k in skip:
            continue
        sub = "%s.%s" % (path, k) if path else str(k)
        if k not in b:
            out.append("%s only in ref" % sub)
        elif k not in a:
            out.append("%s only in got" % sub)
        else:
            _diff_value(sub, a[k], b[k], out)


def _show(xs):
    return "[%s]" % ", ".join(repr(x) for x in xs)


def _diff_list(path, a, b, out):
    ka, kb = [_key(x) for x in a], [_key(x) for x in b]
    if ka == kb:
        return
    first = next((i for i in range(min(len(a), len(b))) if ka[i] != kb[i]), min(len(a), len(b)))
    where = "first difference at index %d: ref %s got %s" % (
        first, repr(a[first]) if first < len(a) else "<end>", repr(b[first]) if first < len(b) else "<end>")
    if Counter(ka) == Counter(kb):
        out.append("%s: same elements in a different order, %s" % (path, where))
        return
    only_ref = list((Counter(ka) - Counter(kb)).elements())
    only_got = list((Counter(kb) - Counter(ka)).elements())
    by_key_a, by_key_b = dict(zip(ka, a, strict=True)), dict(zip(kb, b, strict=True))
    ref_items = [by_key_a[k] for k in dict.fromkeys(ka) if k in set(only_ref)]
    got_items = [by_key_b[k] for k in dict.fromkeys(kb) if k in set(only_got)]
    if ref_items:
        out.append("%s: only in ref: %s" % (path, _show(ref_items)))
    if got_items:
        out.append("%s: only in got: %s" % (path, _show(got_items)))
    out.append("%s: %s" % (path, where))


def _by_template(side, rows, out):
    index = {}
    for i, row in enumerate(rows):
        if not isinstance(row, dict) or "template" not in row:
            return None
        t = row["template"]
        if t in index:
            out.append("%s: duplicate template %s" % (side, json.dumps(t)))
        else:
            index[t] = i
    return index


def _diff_templates(a, b, out):
    notes = []
    ia, ib = _by_template("ref", a, notes), _by_template("got", b, notes)
    if ia is None or ib is None:
        _diff_list("templates", a, b, out)
        return
    for t in ia:
        if t not in ib:
            out.append("templates: only in ref: %s (first_line %s)" % (json.dumps(t), a[ia[t]].get("first_line")))
    for t in ib:
        if t not in ia:
            out.append("templates: only in got: %s (first_line %s)" % (json.dumps(t), b[ib[t]].get("first_line")))
    for t in ia:
        if t in ib:
            _diff_dict("templates[%s]" % json.dumps(t), a[ia[t]], b[ib[t]], out, skip=("template",))
    common_ref = [t for t in ia if t in ib]
    common_got = [t for t in ib if t in ia]
    for x, y in zip(common_ref, common_got, strict=False):
        if x != y:
            out.append("templates order: ref has %s at index %d, got index %d" % (json.dumps(x), ia[x], ib[x]))
            break
    out.extend(notes)


def _structure(ref, got):
    out = []
    plain = [k for k in sorted(set(ref) | set(got))
             if k != "templates" and not (isinstance(ref.get(k), list) and isinstance(got.get(k), list))]
    for k in plain:
        if k not in got:
            out.append("%s only in ref" % k)
        elif k not in ref:
            out.append("%s only in got" % k)
        else:
            _diff_value(k, ref[k], got[k], out)
    if isinstance(ref.get("templates"), list) and isinstance(got.get("templates"), list):
        _diff_templates(ref["templates"], got["templates"], out)
    elif "templates" in ref and "templates" in got:
        _diff_value("templates", ref["templates"], got["templates"], out)
    for k in sorted(set(ref) & set(got)):
        if k != "templates" and isinstance(ref[k], list) and isinstance(got[k], list):
            _diff_list(k, ref[k], got[k], out)
    for side, rep in (("ref", ref), ("got", got)):
        total, rows = rep.get("templates_total"), rep.get("templates")
        if isinstance(rows, list) and isinstance(total, int) and not isinstance(total, bool) and total != len(rows):
            out.append("%s: templates_total %d but %d templates" % (side, total, len(rows)))
    return out


def _parse(side, data):
    if not data:
        return None, "%s is empty" % side
    try:
        obj = json.loads(data.decode("utf-8"))
    except (UnicodeDecodeError, ValueError) as e:
        return None, "%s is not valid JSON: %s" % (side, e)
    if not isinstance(obj, dict):
        return None, "%s is not a JSON object" % side
    return obj, None


def first_byte_difference(ref, got):
    n = next((i for i in range(min(len(ref), len(got))) if ref[i] != got[i]), min(len(ref), len(got)))
    lo = max(0, n - CONTEXT)
    return "first difference at offset %d: ref %s got %s" % (
        n, ascii(ref[lo:n + CONTEXT]), ascii(got[lo:n + CONTEXT]))


def compare(ref, got, max_diffs=20):
    """Compare two report byte strings.  The caller usually knows they differ; equal bytes pass at once."""
    if ref == got:
        return Outcome("equal", [], 0)
    findings = []
    ref_obj, err = _parse("ref", ref)
    got_obj, err2 = _parse("got", got)
    bad = [e for e in (err, err2) if e]
    if bad:
        return Outcome("invalid", bad[:max_diffs], len(bad))
    notes = ["%s does not end with a newline" % s for s, d in (("ref", ref), ("got", got)) if not d.endswith(b"\n")]
    structural = _structure(ref_obj, got_obj)
    if structural:
        kind, findings = "structure", notes + structural
    else:
        kind = "bytes"
        findings = notes + ["same content, different bytes: " + first_byte_difference(ref, got)]
    return Outcome(kind, findings[:max_diffs], len(findings))
