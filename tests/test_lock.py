import fcntl
import os
import sys

from torko.jobs.lock import BUSY_EXIT, main, run_locked

# A command that tries to take the lock itself. It exits 0 when the lock is free, and 3 when another process holds it.
TRY_LOCK = (
    "import fcntl, os, sys\n"
    "fd = os.open(sys.argv[1], os.O_RDWR)\n"
    "try:\n"
    "    fcntl.flock(fd, fcntl.LOCK_EX | fcntl.LOCK_NB)\n"
    "except BlockingIOError:\n"
    "    sys.exit(3)\n"
)


def test_a_free_lock_runs_the_command_and_gives_its_exit_code(tmp_path):
    lock = tmp_path / "daily.lock"
    assert run_locked([sys.executable, "-c", "raise SystemExit(7)"], lock) == 7
    assert run_locked([sys.executable, "-c", "pass"], lock) == 0


def test_a_held_lock_stops_the_second_run_before_the_command(tmp_path):
    lock = tmp_path / "daily.lock"
    marker = tmp_path / "ran"
    fd = os.open(lock, os.O_RDWR | os.O_CREAT)
    fcntl.flock(fd, fcntl.LOCK_EX)
    try:
        code = run_locked([sys.executable, "-c", f"open({str(marker)!r}, 'w')"], lock)
    finally:
        os.close(fd)
    assert code == BUSY_EXIT
    assert not marker.exists()


def test_the_command_runs_while_the_lock_is_held(tmp_path):
    # A second process cannot take the lock while the command runs, so a parallel run would stop.
    lock = tmp_path / "daily.lock"
    probe = tmp_path / "probe.py"
    probe.write_text(TRY_LOCK)
    assert run_locked([sys.executable, str(probe), str(lock)], lock) == 3


def test_the_lock_is_free_again_after_the_command(tmp_path):
    lock = tmp_path / "daily.lock"
    run_locked([sys.executable, "-c", "pass"], lock)
    fd = os.open(lock, os.O_RDWR)
    try:
        fcntl.flock(fd, fcntl.LOCK_EX | fcntl.LOCK_NB)
    finally:
        os.close(fd)


def test_main_reads_the_command_after_the_separator(tmp_path):
    assert main(["--lock-file", str(tmp_path / "l"), "--", sys.executable, "-c", "raise SystemExit(5)"]) == 5
