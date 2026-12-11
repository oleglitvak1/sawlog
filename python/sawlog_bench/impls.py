"""Implementations and baselines (design doc step 2, sections 2 and 4.3)."""
import re
import shlex
import shutil
import sys
from dataclasses import dataclass
from pathlib import Path

PYDIR = Path(__file__).resolve().parent.parent
NAME_RE = re.compile(r"^[A-Za-z0-9_.-]+$")
SAME_TASK, FLOOR, RIVAL = "same-task", "floor", "rival"


@dataclass(frozen=True)
class Impl:
    name: str
    template: list            # argv tokens; {input} and {out} are replaced inside each token
    klass: str = SAME_TASK    # same-task, floor or rival
    answer_checked: bool = True
    cwd: object = None
    env: object = None        # extra environment variables
    ok_codes: tuple = (0,)    # exit codes that count as success
    tools: tuple = ()         # programs that must be on PATH


def parse_impl(spec):
    """`NAME=COMMAND TEMPLATE` from the command line."""
    name, eq, rest = spec.partition("=")
    if not eq or not name or not rest.strip():
        raise ValueError("an implementation is NAME=COMMAND, got %r" % spec)
    if not NAME_RE.match(name):
        raise ValueError("bad implementation name %r (letters, digits, . _ - only)" % name)
    template = shlex.split(rest)
    if not any("{input}" in t for t in template):
        raise ValueError("the command of %r has no {input} placeholder" % name)
    return Impl(name, template, tools=(template[0],))


def expand(impl, input_path, out_path):
    return [t.replace("{input}", str(input_path)).replace("{out}", str(out_path)) for t in impl.template]


def uses_out_file(impl):
    return any("{out}" in t for t in impl.template)


def builtin():
    py = str(PYDIR)
    base = [sys.executable, "-m", "sawlog_ref.analyzer", "--normalizer"]
    return [Impl("py-" + n, base + [n, "--no-cache", "{input}"], cwd=py) for n in ("scan", "re")]


def with_extra(base, extra):
    names = [i.name for i in base]
    for i in extra:
        if i.name in names:
            raise ValueError("implementation name %r is used twice" % i.name)
        names.append(i.name)
    return base + list(extra)


def select(all_impls, only):
    """Keep the named implementations in the order given; the first is the reference."""
    if not only:
        return list(all_impls)
    by_name = {i.name: i for i in all_impls}
    for n in only:
        if n not in by_name:
            raise ValueError("unknown implementation %r (have: %s)" % (n, ", ".join(by_name)))
    return [by_name[n] for n in only]


_SED = (r's/0[xX][0-9a-fA-F]+/<HEX>/g; s/[0-9]+/<NUM>/g')


def baselines():
    c = {"LC_ALL": "C"}
    return [
        Impl("wc-l", ["wc", "-l", "{input}"], FLOOR, False, env=c, tools=("wc",)),
        Impl("rg-count", ["rg", "-c", " ERROR ", "{input}"], FLOOR, False, env=c, ok_codes=(0, 1), tools=("rg",)),
        Impl("sed-sort-uniq", ["sh", "-c", 'sed -E "%s" "$1" | sort | uniq -c | sort -rn' % _SED, "sh", "{input}"],
             RIVAL, False, env=c, tools=("sh", "sed", "sort", "uniq")),
    ]


def missing_tools(impl, path=None):
    return [t for t in impl.tools if shutil.which(t, path=path) is None]
