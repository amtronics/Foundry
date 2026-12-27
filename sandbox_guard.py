"""Reap Bubblewrap's orphaned helpers on managed hosts with a non-reaping PID 1."""
import ctypes
import os
from pathlib import Path
import resource
import subprocess
import sys


def task_count():
    total = 0
    for proc in Path("/proc").glob("[0-9]*"):
        try:
            if proc.stat().st_uid == os.getuid():
                total += len(list((proc / "task").iterdir()))
        except OSError:
            continue
    return total


def run(argv):
    if not argv or argv[0] != "/usr/bin/prlimit":
        raise ValueError("Expected the Foundry sandbox")
    libc = ctypes.CDLL(None, use_errno=True)
    if libc.prctl(36, 1, 0, 0, 0) != 0:  # PR_SET_CHILD_SUBREAPER
        raise OSError(ctypes.get_errno(), "Cannot reap sandbox children")
    # RLIMIT_NPROC is per real UID, including unrelated cloud tools and zombies.
    # Preserve the inherited ceiling and budget up to 512 additional threads.
    soft, hard = resource.getrlimit(resource.RLIMIT_NPROC)
    limit = task_count() + 512
    for cap in (soft, hard):
        if cap != resource.RLIM_INFINITY:
            limit = min(limit, cap)
    resource.setrlimit(resource.RLIMIT_NPROC, (limit, limit))
    result = subprocess.run(argv, env={})
    while True:
        try:
            os.waitpid(-1, 0)
        except ChildProcessError:
            return result.returncode


if __name__ == "__main__":
    sys.exit(run(sys.argv[1:]))

