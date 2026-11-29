"""Run one command while this process holds a lock, so that two runs of the daily job never run at the same time.

Example. The timer starts the job at 03:30. On a day with many debates, the run is still working at 03:30 the next
day, and the timer starts the job again. The second run finds the lock held, prints a message, and stops with exit
code 1. It does not start a run, so it does not mark the first run as failed.

The lock is an flock lock (the system call of the Linux tool `flock`) on one file under var/. The kernel releases
the lock when the last process that holds the file stops, also after a crash. So an old lock file never blocks a run.
The command and all the processes that it starts keep the lock, the same as with the tool `flock`.

    python -m torko.jobs.lock -- make --no-print-directory daily-locked
"""
from __future__ import annotations

import argparse
import fcntl
import os
import subprocess
import sys
from pathlib import Path

from torko.paths import VAR

LOCK_FILE = VAR / "daily.lock"
BUSY_EXIT = 1


def run_locked(command: list[str], lock_file: Path = LOCK_FILE) -> int:
    """Run `command` while this process holds the lock. Return the exit code of the command, or BUSY_EXIT with no
    run when another process holds the lock."""
    lock_file.parent.mkdir(parents=True, exist_ok=True)
    fd = os.open(lock_file, os.O_RDWR | os.O_CREAT, 0o644)
    try:
        try:
            fcntl.flock(fd, fcntl.LOCK_EX | fcntl.LOCK_NB)
        except BlockingIOError:
            print(f"another run holds the lock {lock_file}, so this run did not start", file=sys.stderr)
            return BUSY_EXIT
        # The command gets the open lock file, so the lock stays held until the command and its children stop.
        return subprocess.run(command, pass_fds=(fd,)).returncode
    finally:
        os.close(fd)


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="Run one command while this process holds the lock of the daily job.")
    parser.add_argument("--lock-file", type=Path, default=LOCK_FILE)
    parser.add_argument("command", nargs=argparse.REMAINDER, help="the command, after --")
    args = parser.parse_args(argv)
    command = args.command[1:] if args.command[:1] == ["--"] else args.command
    if not command:
        parser.error("give the command after --")
    return run_locked(command, args.lock_file)


if __name__ == "__main__":
    raise SystemExit(main())
