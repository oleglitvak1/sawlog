"""Facts about the machine and the code, and the gates of a published run (design doc step 2, sections 5 and 6).

Every read goes through a Sources object so tests can feed fixture text.  A fact that cannot be
read is None, never a guess.
"""
import hashlib
import os
import platform as _platform
import subprocess
import sys
from dataclasses import dataclass
from pathlib import Path

SANDBOX_ENV = ("CLAUDE_CODE_REMOTE", "CODESPACES", "GITHUB_ACTIONS", "GITPOD_WORKSPACE_ID", "KUBERNETES_SERVICE_HOST", "CI")
CONTAINER_NAMES = ("docker", "kubepods", "containerd", "lxc")
MIN_PUBLISHED_REPEAT = 5


@dataclass
class Sources:
    read: object       # path -> text or None
    exists: object     # path -> bool
    command: object    # argv -> stdout text or None
    env: dict
    cpu_count: object  # () -> int or None
    loadavg: object    # () -> (1, 5, 15 minute averages) or None
    platform: str      # sys.platform


def _read(path):
    try:
        with open(path, encoding="utf-8", errors="replace") as f:
            return f.read()
    except OSError:
        return None


def _command(argv):
    try:
        done = subprocess.run(argv, capture_output=True, text=True, timeout=10)
    except (OSError, subprocess.SubprocessError):
        return None
    return done.stdout if done.returncode == 0 else None


def _loadavg():
    try:
        return os.getloadavg()
    except OSError:
        return None


def real_sources():
    return Sources(_read, os.path.exists, _command, dict(os.environ), os.cpu_count, _loadavg, sys.platform)


def _darwin(src):
    return src.platform == "darwin"


def cpu_model(src):
    if _darwin(src):
        out = src.command(["sysctl", "-n", "machdep.cpu.brand_string"])
        return out.strip() or None if out else None
    text = src.read("/proc/cpuinfo")
    for line in (text or "").splitlines():
        if line.startswith("model name"):
            return line.partition(":")[2].strip() or None
    return None


def ram_bytes(src):
    if _darwin(src):
        out = src.command(["sysctl", "-n", "hw.memsize"])
        return int(out.strip()) if out and out.strip().isdigit() else None
    for line in (src.read("/proc/meminfo") or "").splitlines():
        if line.startswith("MemTotal:"):
            parts = line.split()
            if len(parts) >= 2 and parts[1].isdigit():
                return int(parts[1]) * 1024
    return None


def governor(src):
    text = src.read("/sys/devices/system/cpu/cpu0/cpufreq/scaling_governor")
    return text.strip() or None if text else None


def on_ac_power(src):
    if _darwin(src):
        out = src.command(["pmset", "-g", "ps"])
        if out and "AC Power" in out:
            return True
        if out and "Battery Power" in out:
            return False
        return None
    for name in ("AC", "ACAD", "ADP1"):
        text = src.read("/sys/class/power_supply/%s/online" % name)
        if text and text.strip() in ("0", "1"):
            return text.strip() == "1"
    return None


def tool_version(src, tool):
    out = src.command([tool, "--version"])
    return out.splitlines()[0].strip() if out and out.strip() else None


def virtualization_markers(src):
    found = []
    if src.exists("/.dockerenv"):
        found.append("/.dockerenv")
    if any(kv.startswith("container=") for kv in (src.read("/proc/1/environ") or "").split("\0")):
        found.append("container variable in /proc/1/environ")
    cgroup = src.read("/proc/1/cgroup") or ""
    if any(n in cgroup for n in CONTAINER_NAMES):
        found.append("container name in /proc/1/cgroup")
    for line in (src.read("/proc/cpuinfo") or "").splitlines():
        if line.startswith("flags") and "hypervisor" in line.partition(":")[2].split():
            found.append("hypervisor flag in /proc/cpuinfo")
            break
    for name in SANDBOX_ENV:
        if src.env.get(name):
            found.append("environment variable " + name)
    if _darwin(src):
        out = src.command(["sysctl", "-n", "kern.hv_vmm_present"])
        if out and out.strip() == "1":
            found.append("kern.hv_vmm_present is 1")
    return found


def collect(src, tools=()):
    load = src.loadavg()
    return {
        "platform": _platform.platform(),
        "architecture": _platform.machine(),
        "cpu_model": cpu_model(src),
        "cores": src.cpu_count(),
        "ram_bytes": ram_bytes(src),
        "python": _platform.python_version(),
        "python_implementation": _platform.python_implementation(),
        "governor": governor(src),
        "on_ac_power": on_ac_power(src),
        "load_before": list(load) if load else None,
        "virtualization_markers": virtualization_markers(src),
        "tool_versions": {t: tool_version(src, t) for t in tools},
    }


def source_hash(directory):
    h = hashlib.sha256()
    for p in sorted(Path(directory).glob("*.py")):
        h.update(p.name.encode() + b"\0" + p.read_bytes() + b"\0")
    return h.hexdigest()


def code_facts(repo_root, harness_dir, src):
    commit = src.command(["git", "-C", str(repo_root), "rev-parse", "HEAD"])
    status = src.command(["git", "-C", str(repo_root), "status", "--porcelain"])
    return {
        "commit": commit.strip() if commit else None,
        "dirty": bool(status.strip()) if status is not None else None,
        "harness_sha256": source_hash(harness_dir) if Path(harness_dir).is_dir() else None,
    }


def published_problems(src, code, repeats_by_size, note):
    """The reasons a --published run is refused; empty when every gate holds."""
    problems = []
    if code.get("dirty") is None or not code.get("commit"):
        problems.append("the git commit or tree state cannot be read")
    elif code["dirty"]:
        problems.append("the git tree is not clean")
    marks = virtualization_markers(src)
    if marks:
        problems.append("this looks like a container or virtual machine (%s)" % ", ".join(marks))
    for size, n in repeats_by_size.items():
        if n < MIN_PUBLISHED_REPEAT:
            problems.append("size %s runs only %d times, a published run needs at least %d" % (size, n, MIN_PUBLISHED_REPEAT))
    if not note or not note.strip():
        problems.append("a published run needs --note, the owner's statement of the conditions")
    return problems
