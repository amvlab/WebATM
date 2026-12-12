"""Mechanism tests for BlueSkyProcessManager.

These reproduce the exact behavior the live-log + kill features rely on, using a
synthetic process tree (a `python -c` "parent" that itself spawns a "child"
inheriting its stdout) -- so they need no real BlueSky:

* a child writing to the *inherited* stdout fd is captured in the manager's
  single merged pipe (this is precisely how BlueSky's `addnodes` spawns nodes:
  `subprocess.Popen([...])` with no stdout/stderr/start_new_session), and
* `kill()` reaps the whole process group, not just the parent.

The manager is imported flask-free (webatm_integrated/__init__ defers its Flask
imports into register()), so only `pytest` + the stdlib are required.
"""

import os
import signal
import subprocess
import sys
import threading
import time

import pytest
import webatm_integrated.process_manager as pm
from webatm_integrated.process_manager import BlueSkyProcessManager


def _collector():
    """Thread-safe line collector returning (on_line, snapshot)."""
    captured: list[str] = []
    lock = threading.Lock()

    def on_line(line: str) -> None:
        with lock:
            captured.append(line)

    def snapshot() -> list[str]:
        with lock:
            return list(captured)

    return on_line, snapshot


def _wait_for(predicate, timeout: float = 10.0, interval: float = 0.05):
    """Poll predicate until it returns truthy or the timeout elapses."""
    deadline = time.time() + timeout
    while time.time() < deadline:
        result = predicate()
        if result:
            return result
        time.sleep(interval)
    return predicate()


def _pid_running(pid: int) -> bool:
    """True if pid exists and is not a reaped-pending zombie."""
    try:
        os.kill(pid, 0)
    except ProcessLookupError:
        return False
    except PermissionError:
        return True
    # Exists; on Linux a zombie is dead-but-unreaped -> treat as not running.
    try:
        with open(f"/proc/{pid}/stat") as fh:
            state = fh.read().rsplit(") ", 1)[1].split()[0]
        return state != "Z"
    except FileNotFoundError:
        # No /proc (e.g. macOS): os.kill already said it exists.
        return True
    except OSError:
        return False


def test_merged_capture_includes_child_output():
    """A child writing to the inherited stdout fd lands in the merged pipe, in order."""
    on_line, snapshot = _collector()
    parent_src = (
        "import subprocess, sys\n"
        "print('P1', flush=True)\n"
        "subprocess.Popen([sys.executable, '-c', \"print('C1', flush=True)\"]).wait()\n"
        "print('P2', flush=True)\n"
    )
    manager = BlueSkyProcessManager(
        on_line=on_line, cmd=[sys.executable, "-c", parent_src]
    )
    try:
        assert manager.start()["success"] is True
        got = _wait_for(lambda: {"P1", "C1", "P2"} <= set(snapshot()))
        captured = snapshot()
        assert got, f"missing expected lines; captured={captured}"
        # Deterministic order: parent P1, then child C1 (waited), then parent P2.
        assert captured.index("P1") < captured.index("C1") < captured.index("P2")
    finally:
        manager.kill()


def test_kill_reaps_the_whole_process_group():
    """kill() takes down the inherited-group child, not just the parent."""
    on_line, snapshot = _collector()
    parent_src = (
        "import subprocess, sys, time\n"
        "child = subprocess.Popen([sys.executable, '-c', 'import time; time.sleep(60)'])\n"
        "print('CHILD', child.pid, flush=True)\n"
        "time.sleep(60)\n"
    )
    manager = BlueSkyProcessManager(
        on_line=on_line, cmd=[sys.executable, "-c", parent_src]
    )
    manager.start()
    try:
        child_line = _wait_for(
            lambda: next((ln for ln in snapshot() if ln.startswith("CHILD ")), None)
        )
        assert child_line, f"never saw CHILD line; captured={snapshot()}"
        child_pid = int(child_line.split()[1])
        assert _pid_running(child_pid), "child should be alive before kill"

        manager.kill()

        dead = _wait_for(lambda: not _pid_running(child_pid))
        assert dead, f"child {child_pid} still running after kill()"
        assert manager.status()["running"] is False
    finally:
        manager.kill()


def test_reader_keeps_draining_when_on_line_raises():
    """A raising on_line callback must not stop pipe draining: an abandoned
    pipe fills up and then blocks the whole BlueSky tree on its next write."""
    captured: list[str] = []
    lock = threading.Lock()

    def on_line(line: str) -> None:
        if line == "BOOM":
            raise RuntimeError("handler failed")
        with lock:
            captured.append(line)

    exit_codes: list[int] = []
    src = "print('BOOM', flush=True)\nprint('AFTER', flush=True)\n"
    manager = BlueSkyProcessManager(
        on_line=on_line, on_exit=exit_codes.append, cmd=[sys.executable, "-c", src]
    )
    try:
        assert manager.start()["success"] is True
        got = _wait_for(lambda: "AFTER" in captured)
        assert got, f"reader died on the raising line; captured={captured}"
        assert _wait_for(lambda: exit_codes == [0])
    finally:
        manager.kill()


def test_reader_keeps_draining_past_undecodable_output():
    """A stray non-UTF-8 byte must not kill the reader: with nobody draining
    the pipe the process blocks on its next write once the pipe fills."""
    on_line, snapshot = _collector()
    exit_codes: list[int] = []
    src = (
        "import sys\n"
        "sys.stdout.buffer.write(b'bad \\xff byte\\n')\n"
        "sys.stdout.flush()\n"
        # More than a pipe buffer (64 KiB), so a dead reader would block us.
        "for _ in range(2000): print('x' * 100, flush=True)\n"
        "print('AFTER', flush=True)\n"
    )
    manager = BlueSkyProcessManager(
        on_line=on_line, on_exit=exit_codes.append, cmd=[sys.executable, "-c", src]
    )
    try:
        assert manager.start()["success"] is True
        assert _wait_for(lambda: exit_codes == [0]), "process never finished"
        captured = snapshot()
        assert captured[0] == "bad \ufffd byte"
        assert captured[-1] == "AFTER"
    finally:
        manager.kill()


def test_children_are_reaped_when_the_server_dies_on_its_own():
    """A server that dies alone (crash, OOM kill) must not leave its node
    children running: stop()/kill() only act on a live server, and the nodes
    hold the log pipe open so the exit would never be reported."""
    on_line, snapshot = _collector()
    exit_codes: list[int] = []
    parent_src = (
        "import subprocess, sys, time\n"
        "child = subprocess.Popen([sys.executable, '-c', 'import time; time.sleep(60)'])\n"
        "print('CHILD', child.pid, flush=True)\n"
        "time.sleep(60)\n"
    )
    manager = BlueSkyProcessManager(
        on_line=on_line,
        on_exit=exit_codes.append,
        cmd=[sys.executable, "-c", parent_src],
    )
    try:
        server_pid = manager.start()["pid"]
        child_line = _wait_for(
            lambda: next((ln for ln in snapshot() if ln.startswith("CHILD ")), None)
        )
        assert child_line, f"never saw CHILD line; captured={snapshot()}"
        child_pid = int(child_line.split()[1])

        os.kill(server_pid, signal.SIGKILL)  # the server only, not its group

        assert _wait_for(lambda: not _pid_running(child_pid)), "child left orphaned"
        assert _wait_for(lambda: exit_codes == [-signal.SIGKILL])
        assert manager.status()["running"] is False
    finally:
        manager.kill()


def test_a_failing_signal_does_not_strand_the_state_at_stopping(monkeypatch):
    """If killpg raises anything but ProcessLookupError, stop() must still leave
    a usable state: a stranded "stopping" makes every later start() wait 15s and
    then refuse, with no control surface able to clear it."""
    manager = BlueSkyProcessManager(
        cmd=[sys.executable, "-c", "import time; time.sleep(60)"]
    )
    try:
        assert manager.start()["success"] is True

        def denied(pgid, sig):
            raise PermissionError("operation not permitted")

        monkeypatch.setattr(pm.os, "killpg", denied)
        with pytest.raises(PermissionError):
            manager.stop()

        # The process really is still up, so that is what status must report --
        # and a retry must be able to proceed rather than hit the stop-wait.
        assert manager.status()["status"] == "running"
        monkeypatch.undo()
        assert manager.stop()["success"] is True
        assert manager.status()["running"] is False
    finally:
        manager.kill()


def test_kill_on_a_stopped_server_does_not_claim_it_killed_something():
    """The UI renders this message verbatim, so Kill on an already-stopped
    server must say so rather than report a kill that never happened."""
    manager = BlueSkyProcessManager(cmd=[sys.executable, "-c", "pass"])

    result = manager.kill()

    assert result["success"] is True
    assert result["status"] == "stopped"
    assert result["message"] == "BlueSky server is not running"


def test_kill_reports_a_kill_when_a_process_was_actually_running():
    manager = BlueSkyProcessManager(
        cmd=[sys.executable, "-c", "import time; time.sleep(60)"]
    )
    assert manager.start()["success"] is True

    result = manager.kill()

    assert result["success"] is True
    assert result["message"] == "BlueSky server killed"


def test_restart_propagates_stop_failure_instead_of_claiming_success():
    """restart() must not report "restarted" while the old tree is still alive."""
    manager = BlueSkyProcessManager(cmd=[sys.executable, "-c", "pass"])
    failure = {
        "success": False,
        "status": "error",
        "message": "BlueSky server did not exit after SIGKILL",
    }
    manager.stop = lambda: failure  # type: ignore[method-assign]

    result = manager.restart()

    assert result["success"] is False
    assert result["message"] == "BlueSky server did not exit after SIGKILL"
    # start() was never attempted, so nothing is running.
    assert manager.status()["running"] is False


def test_start_during_stop_waits_out_the_stop_and_starts_fresh():
    """start() racing a concurrent stop() must not report the doomed process as
    "already running" -- it waits for the stop to finish, then starts anew."""
    # SIGTERM is ignored so stop() sits in its graceful wait long enough for
    # start() to race it deterministically (stop then escalates to SIGKILL).
    # READY marks the handler as installed -- stopping before that would let
    # the default SIGTERM disposition kill the child instantly.
    src = (
        "import signal, time\n"
        "signal.signal(signal.SIGTERM, signal.SIG_IGN)\n"
        "print('READY', flush=True)\n"
        "time.sleep(60)\n"
    )
    on_line, snapshot = _collector()
    manager = BlueSkyProcessManager(on_line=on_line, cmd=[sys.executable, "-c", src])
    try:
        assert manager.start()["success"] is True
        assert _wait_for(lambda: "READY" in snapshot())
        pid1 = manager.status()["pid"]

        stop_result: dict = {}
        stopper = threading.Thread(
            target=lambda: stop_result.update(manager.stop(escalate_after=2.0))
        )
        stopper.start()
        assert _wait_for(lambda: manager.status()["status"] == "stopping")

        start_result = manager.start()
        stopper.join()

        assert stop_result["success"] is True
        assert start_result["success"] is True
        assert start_result["message"] == "BlueSky server started"
        assert start_result["pid"] != pid1
        assert manager.status()["running"] is True
        assert not _pid_running(pid1)
    finally:
        manager.kill()


def test_status_and_restart():
    """status() tracks running/stopped; restart() yields a fresh pid."""
    cmd = [sys.executable, "-c", "import time; time.sleep(30)"]
    manager = BlueSkyProcessManager(cmd=cmd)
    try:
        assert manager.status()["running"] is False

        manager.start()
        assert manager.status()["running"] is True
        pid1 = manager.status()["pid"]
        assert pid1

        manager.restart()
        pid2 = manager.status()["pid"]
        assert pid2 and pid2 != pid1
    finally:
        manager.kill()
    assert _wait_for(lambda: manager.status()["running"] is False)


def test_tree_is_reaped_when_the_owning_process_is_sigkilled():
    """SIGKILL skips atexit, so the watchdog must reap the server and its nodes."""
    parent_src = (
        "import os, subprocess, sys, time\n"
        "c = subprocess.Popen([sys.executable, '-c', 'import time; time.sleep(60)'])\n"
        "print(os.getpid(), c.pid, flush=True)\n"
        "time.sleep(60)\n"
    )
    host_src = (
        "import sys, time\n"
        "from webatm_integrated.process_manager import BlueSkyProcessManager\n"
        "BlueSkyProcessManager(\n"
        "    on_line=lambda line: print(line, flush=True),\n"
        "    cmd=[sys.executable, '-c', sys.argv[1]],\n"
        ").start()\n"
        "time.sleep(60)\n"
    )
    env = dict(os.environ, PYTHONPATH=os.pathsep.join(sys.path))
    host = subprocess.Popen(
        [sys.executable, "-c", host_src, parent_src],
        stdout=subprocess.PIPE,
        text=True,
        env=env,
    )
    pids = []
    try:
        pids = [int(pid) for pid in host.stdout.readline().split()]
        assert len(pids) == 2  # server, node
        assert all(_pid_running(pid) for pid in pids)

        host.send_signal(signal.SIGKILL)
        host.wait()

        assert _wait_for(lambda: not any(_pid_running(pid) for pid in pids)), (
            f"BlueSky tree {pids} outlived its SIGKILLed owner"
        )
    finally:
        host.kill()
        host.stdout.close()
        for pid in pids:
            try:
                os.kill(pid, signal.SIGKILL)
            except ProcessLookupError:
                pass


def test_watchdog_is_dismissed_when_the_server_stops(monkeypatch):
    """A normal stop leaves no helper behind, and the helper never fires late."""
    watchdogs = []
    real_start = pm._start_watchdog

    def recording_start(pgid):
        watchdogs.append(real_start(pgid))
        return watchdogs[-1]

    monkeypatch.setattr(pm, "_start_watchdog", recording_start)
    manager = BlueSkyProcessManager(
        cmd=[sys.executable, "-c", "import time; time.sleep(60)"]
    )
    manager.start()
    (watchdog,) = watchdogs
    assert watchdog.poll() is None

    assert manager.stop()["status"] == "stopped"

    # -SIGKILL: dismissed by the manager, not exited after firing at the group.
    assert _wait_for(lambda: watchdog.poll() is not None)
    assert watchdog.returncode == -9
