"""The record of a run and its Markdown table (design doc step 2, section 5)."""
import hashlib
import json

from sawlog_bench import stats

SCHEMA_VERSION = 1
KINDS = ("smoke", "published")
SMOKE_BANNER = "SMOKE TEST: timings from an unverified environment, one-off numbers. Not a benchmark. Do not quote."
REQUIRED = ("schema_version", "kind", "started_utc", "finished_utc", "banner", "code", "machine", "params", "inputs", "results",
            "failures")
TYPES = {"schema_version": int, "kind": str, "started_utc": str, "finished_utc": str, "banner": str, "code": dict,
         "machine": dict, "params": dict, "inputs": list, "results": list, "failures": list}
INPUT_KEYS = ("name", "bytes", "sha256", "seed", "size", "flags")
RAN_KEYS = ("name", "class", "answer_checked", "runs", "wall_times", "stats", "cpu_seconds", "peak_rss_bytes", "rss_floor_bytes",
            "rss_exact", "startup_seconds", "report_sha256", "answer_ok", "mb_per_s")
HEADER = ["implementation", "class", "runs", "median s", "min s", "CV", "MB/s", "peak MB", "CPU s",
          "speed vs ref", "speed vs best same-task", "flags"]


def banner(kind, machine, code):
    if kind == "smoke":
        return SMOKE_BANNER
    if kind == "published":
        return "PUBLISHED BENCHMARK: %s, %s cores, %s; commit %s, clean tree, answers verified on every run." % (
            machine.get("cpu_model"), machine.get("cores"), machine.get("platform"), (code.get("commit") or "")[:12])
    raise ValueError("unknown kind %r" % kind)


def to_json_bytes(rec):
    return json.dumps(rec, sort_keys=True, indent=1).encode("ascii") + b"\n"


def validate(rec):
    problems = ["missing key %s" % k for k in REQUIRED if k not in rec]
    if problems:
        return problems
    wrong_type = ["%s has the wrong type" % k for k, t in TYPES.items() if not isinstance(rec[k], t) or isinstance(rec[k], bool)]
    if wrong_type:
        return wrong_type
    if rec["schema_version"] != SCHEMA_VERSION:
        problems.append("schema_version must be %d" % SCHEMA_VERSION)
    if rec["kind"] not in KINDS:
        problems.append("kind must be smoke or published")
    elif rec["banner"] != banner(rec["kind"], rec["machine"], rec["code"]):
        problems.append("banner does not match the kind")
    for i in rec["inputs"]:
        missing = next((k for k in INPUT_KEYS if k not in i), None)
        if missing:
            problems.append("input %s: missing %s" % (i.get("name"), missing))
    for res in rec["results"]:
        for e in res["impls"]:
            if "skipped" in e:
                continue
            missing = next((k for k in RAN_KEYS if k not in e), None)
            if missing:
                problems.append("result %s, %s: missing %s" % (res["input"], e.get("name"), missing))
    return problems


VOLATILE_MACHINE_KEYS = ("load_before", "load_after")  # they differ on every run of the same machine and setup


def run_id(rec):
    machine = {k: v for k, v in rec["machine"].items() if k not in VOLATILE_MACHINE_KEYS}
    text = json.dumps({"machine": machine, "params": rec["params"]}, sort_keys=True, separators=(",", ":"))
    return hashlib.sha256(text.encode()).hexdigest()[:8]


def file_stem(rec):
    stamp = rec["started_utc"].replace("-", "").replace(":", "")
    return "%s-%s-%s" % (stamp, rec["kind"], run_id(rec))


def _fmt(value, spec):
    return "-" if value is None else spec % value


def _flags(entry):
    """Flags of a row that has numbers; a wrong answer has its own row without them."""
    flags = []
    if stats.is_noisy(entry["stats"]):
        flags.append("noisy")
    if entry["runs"] == 1:
        flags.append("runs: 1")
    if not entry["answer_checked"]:
        flags.append("not answer-checked")
    return ", ".join(flags)


def _rows(impls):
    ran = [e for e in impls if "skipped" not in e]
    first = impls[0] if impls else None  # the reference: when it did not run there is none, not the next one
    ref = first["stats"]["median"] if first is not None and "skipped" not in first and first.get("answer_ok") is not False else None
    same = [e["stats"]["median"] for e in ran if e["answer_checked"] and e.get("answer_ok") is not False]
    best = min(same) if same else None
    rows = []
    for e in ran:
        if e.get("answer_ok") is False:
            rows.append([e["name"], e["class"], str(e["runs"]), "WRONG ANSWER"] + ["-"] * 7 + ["WRONG ANSWER"])
            continue
        s = e["stats"]
        rows.append([
            e["name"], e["class"], str(e["runs"]), "%.3f" % s["median"], "%.3f" % s["min"],
            _fmt(None if s["cv"] is None else 100 * s["cv"], "%.1f%%"), _fmt(e["mb_per_s"], "%.1f"),
            ("" if e["rss_exact"] else "<=") + "%.1f" % (e["peak_rss_bytes"] / 1e6), _fmt(e["cpu_seconds"], "%.2f"),
            _fmt(ref / s["median"] if ref and s["median"] > 0 else None, "%.2fx"),
            _fmt(best / s["median"] if best and s["median"] > 0 else None, "%.2fx"), _flags(e)])
    return rows


def render_markdown(rec):
    m, c = rec["machine"], rec["code"]
    inputs = {i["name"]: i for i in rec["inputs"]}
    out = ["# " + rec["banner"], "",
           "Machine: %s, %s cores, %s" % (m.get("cpu_model"), m.get("cores"), m.get("platform")),
           "Commit: %s%s" % ((c.get("commit") or "unknown")[:12], " (dirty tree)" if c.get("dirty") else ""), ""]
    for res in rec["results"]:
        info = inputs.get(res["input"], {})
        out += ["## %s (%s bytes)" % (res["input"], info.get("bytes")), "", "| " + " | ".join(HEADER) + " |",
                "|" + "---|" * len(HEADER)]
        out += ["| " + " | ".join(r) + " |" for r in _rows(res["impls"])]
        skipped = ["%s (%s)" % (e["name"], e["skipped"]) for e in res["impls"] if "skipped" in e]
        if skipped:
            out += ["", "Skipped: " + ", ".join(skipped)]
        out.append("")
    if rec.get("failures"):
        out += ["Failures:"] + ["- " + f for f in rec["failures"]] + [""]
    out.append(rec["banner"])
    return "\n".join(out) + "\n"
