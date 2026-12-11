"""Run one command and measure it (design doc step 2, section 4.1).

The child's CPU time and peak memory come from os.wait4, which reports them per child.
resource.getrusage(RUSAGE_CHILDREN) would give the maximum over all earlier children.
"""
import hashlib
import os
import subprocess
import sys
import threading
import time
from dataclasses import dataclass


class StartError(Exception):
    """The program could not be started."""


@dataclass(frozen=True)
class RunResult:
    returncode: int
    timed_out: bool
    wall: float
    user: float
    system: float
    maxrss: int  # bytes


def rss_bytes(value, platform=None):
    """ru_maxrss is in KiB on Linux and in bytes on macOS."""
    return value if (platform or sys.platform) == "darwin" else value * 1024


def run(argv, out_path, timeout, env=None, cwd=None):
    """Run argv with stdout sent to out_path; wait at most `timeout` seconds, then kill it."""
    full_env = None if env is None else {**os.environ, **env}
    with open(out_path, "wb") as out:
        start = time.perf_counter()
        try:
            proc = subprocess.Popen(argv, stdout=out, stdin=subprocess.DEVNULL, env=full_env, cwd=cwd)
        except OSError as e:
            raise StartError("cannot start %r: %s" % (argv[0], e)) from e
        timed_out = threading.Event()

        def kill():
            timed_out.set()
            proc.kill()

        timer = threading.Timer(timeout, kill)
        timer.start()
        try:
            _, status, usage = os.wait4(proc.pid, 0)
        finally:
            timer.cancel()
        wall = time.perf_counter() - start
    proc.returncode = os.waitstatus_to_exitcode(status)  # Popen did not reap it itself
    return RunResult(proc.returncode, timed_out.is_set(), wall, usage.ru_utime, usage.ru_stime,
                     rss_bytes(usage.ru_maxrss))


def hash_file(path, chunk=1 << 20):
    h = hashlib.sha256()
    with open(path, "rb") as f:
        while True:
            block = f.read(chunk)
            if not block:
                return h.hexdigest()
            h.update(block)
