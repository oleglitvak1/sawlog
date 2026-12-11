"""Input suites and generated-file reuse (design doc step 2, section 3.1)."""
import subprocess
import sys
from dataclasses import dataclass
from pathlib import Path

from sawlog_bench.runner import hash_file

PYDIR = Path(__file__).resolve().parent.parent
CORPUS = PYDIR / "tests" / "corpus"


class SuiteError(Exception):
    pass


@dataclass(frozen=True)
class GenSpec:
    seed: int
    size: str
    clean: bool
    no_final_newline: bool


@dataclass(frozen=True)
class PathSpec:
    path: str


def gen_name(seed, size, clean, no_final_newline):
    return "gen-%d-%s%s%s.log" % (seed, size, "-clean" if clean else "", "-nofinalnl" if no_final_newline else "")


def suite_specs(name):
    if name not in ("smoke", "full"):
        raise ValueError("unknown suite %r (smoke or full)" % name)
    specs = [PathSpec(str(p)) for p in sorted(CORPUS.glob("*.log"))]
    for seed in (1, 2, 3):
        for clean, nofinal in ((False, False), (True, False), (False, True)):
            specs.append(GenSpec(seed, "tiny", clean, nofinal))
    specs.append(GenSpec(42, "small", False, False))
    if name == "full":
        specs += [GenSpec(42, "medium", False, False), GenSpec(42, "large", False, False)]
    return specs


def ensure(spec, data_dir):
    """Path of the generated file, making it unless a copy with a matching recorded hash is there."""
    data_dir = Path(data_dir).resolve()
    data_dir.mkdir(parents=True, exist_ok=True)
    path = data_dir / gen_name(spec.seed, spec.size, spec.clean, spec.no_final_newline)
    side = Path(str(path) + ".sha256")
    if path.is_file() and side.is_file():
        recorded = side.read_text().split()
        if recorded and recorded[0] == hash_file(path):
            return path
    side.unlink(missing_ok=True)  # until the file is complete, it is not trusted
    cmd = [sys.executable, "-m", "sawlog_ref.loggen", "--seed", str(spec.seed), "--size", spec.size, "--out", str(path)]
    if spec.clean:
        cmd.append("--clean")
    if spec.no_final_newline:
        cmd.append("--no-final-newline")
    done = subprocess.run(cmd, cwd=PYDIR, capture_output=True, text=True)
    if done.returncode != 0:
        raise SuiteError("the generator failed (%s): %s" % (" ".join(cmd[3:]), done.stderr.strip()))
    side.write_text("%s  %s\n" % (hash_file(path), path.name))
    return path
