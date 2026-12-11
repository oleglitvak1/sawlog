"""Run one command and measure it (design doc step 2, section 4.1).

The child's CPU time and peak memory come from os.wait4, which reports them per child.
resource.getrusage(RUSAGE_CHILDREN) would give the maximum over all earlier children.
"""
import hashlib
import os
import resource
import signal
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
    maxrss: int  # bytes: the child's peak, but never below `floor`
    floor: int   # bytes: this process's own peak when the child was started


# After fork and exec the child's ru_maxrss still holds its parent's peak (the kernel keeps the old
# address space's high-water mark across exec).  So a reading at or below `floor` only says "at most".


def rss_bytes(value, platform=None):
    """ru_maxrss is in KiB on Linux and in bytes on macOS."""
    return value if (platform or sys.platform) == "darwin" else value * 1024


def run(argv, out_path, timeout, env=None, cwd=None):
    """Run argv with stdout sent to out_path; wait at most `timeout` seconds, then kill it."""
    full_env = None if env is None else {**os.environ, **env}
    floor = rss_bytes(resource.getrusage(resource.RUSAGE_SELF).ru_maxrss)
    with open(out_path, "wb") as out:
        start = time.perf_counter()
        try:
            proc = subprocess.Popen(argv, stdout=out, stdin=subprocess.DEVNULL, env=full_env, cwd=cwd,
                                    start_new_session=True)
        except OSError as e:
            raise StartError("cannot start %r: %s" % (argv[0], e)) from e
        lock, state = threading.Lock(), {"done": False, "fired": False}

        def kill():
            with lock:
                if state["done"]:
                    return
                state["fired"] = True
                try:
                    os.killpg(proc.pid, signal.SIGKILL)  # the whole group: a pipeline's stages must not outlive the run
                except ProcessLookupError:
                    pass

        timer = threading.Timer(timeout, kill)
        timer.start()
        try:
            _, status, usage = os.wait4(proc.pid, 0)
        except BaseException:  # an interrupt reaches this process only (the child has its own session)
            try:
                os.killpg(proc.pid, signal.SIGKILL)
            except ProcessLookupError:
                pass
            try:
                os.wait4(proc.pid, 0)
            except ChildProcessError:
                pass
            raise
        finally:
            with lock:
                state["done"] = True
            timer.cancel()
        wall = time.perf_counter() - start
    proc.returncode = os.waitstatus_to_exitcode(status)  # Popen did not reap it itself
    killed = state["fired"] and proc.returncode == -signal.SIGKILL  # not a run that finished just before the timer
    return RunResult(proc.returncode, killed, wall, usage.ru_utime, usage.ru_stime,
                     rss_bytes(usage.ru_maxrss), floor)


def hash_file(path, chunk=1 << 20):
    h = hashlib.sha256()
    with open(path, "rb") as f:
        while True:
            block = f.read(chunk)
            if not block:
                return h.hexdigest()
            h.update(block)
