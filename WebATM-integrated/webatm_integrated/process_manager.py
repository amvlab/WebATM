"""BlueSky headless server process manager.

Owns the lifecycle of the ``bluesky --headless`` process *tree*: the headless
server plus every node child process it spawns. On POSIX, BlueSky spawns node
children as ordinary subprocesses that inherit the parent's stdout/stderr and
live in the parent's process group, so:

* a single merged pipe on the parent captures the server *and* all node-child
  output, already interleaved in order; and
* launching the parent in its own session (``start_new_session=True``) lets us
  reap the entire tree with one ``os.killpg``.
"""

from __future__ import annotations

import logging
import os
import signal
import subprocess
import sys
import threading
from collections.abc import Callable

# Stdlib logger (not WebATM.logger) so this module stays importable without
# Flask; it still propagates into WebATM's root logger configuration.
logger = logging.getLogger(f"WebATM.{__name__}")


def _default_spawn(target: Callable, *args) -> threading.Thread:
    """Fallback spawn primitive (a daemon thread) if none is provided."""
    thread = threading.Thread(target=target, args=args, daemon=True)
    thread.start()
    return thread


def _signal_group(pgid: int, sig: int) -> None:
    """Signal a process group, tolerating one that has already exited."""
    try:
        os.killpg(pgid, sig)
    except ProcessLookupError:
        pass


# Blocks until its stdin reaches EOF (the WebATM process holding the other end
# is gone), then kills the process group named in argv[1].
_WATCHDOG_SRC = (
    "import os, signal, sys\n"
    "os.read(0, 1)\n"
    "os.killpg(int(sys.argv[1]), signal.SIGKILL)\n"
)


def _start_watchdog(pgid: int) -> subprocess.Popen | None:
    """Start a helper that kills process group ``pgid`` once this process dies.

    Covers exits that skip atexit, e.g. gunicorn SIGKILLing a worker that
    still has a browser connected at shutdown.

    Returns:
        subprocess.Popen | None: The helper, or None if it could not start.
    """
    try:
        return subprocess.Popen(
            [sys.executable, "-c", _WATCHDOG_SRC, str(pgid)],
            stdin=subprocess.PIPE,
            stdout=subprocess.DEVNULL,
            stderr=subprocess.DEVNULL,
            start_new_session=True,
        )
    except OSError:
        logger.warning("Could not start the BlueSky watchdog", exc_info=True)
        return None


class BlueSkyProcessManager:
    """Thread-safe lifecycle manager for the ``bluesky --headless`` process tree.

    Tracks only the parent process; signals (stop/kill) address the whole
    process group so node children are reaped together with the server.
    """

    def __init__(
        self,
        on_line: Callable[[str], None] | None = None,
        on_exit: Callable[[int], None] | None = None,
        spawn: Callable | None = None,
        cmd: list[str] | None = None,
    ):
        """Initialize the process manager.

        Args:
            on_line: Callback invoked with each output line of the process
                tree (newline stripped).
            on_exit: Callback invoked with the return code when the server
                process exits.
            spawn: Spawn primitive for the reader task (e.g.
                ``socketio.start_background_task``); defaults to a plain
                daemon thread.
            cmd (list[str] | None): Command to launch; defaults to
                ``["bluesky", "--headless"]``.
        """
        self._lock = threading.RLock()
        self._proc: subprocess.Popen | None = None
        self._on_line = on_line
        self._on_exit = on_exit
        self._spawn = spawn or _default_spawn
        self._cmd = cmd or ["bluesky", "--headless"]
        self._state = "stopped"  # stopped | running | stopping

    # ---- lifecycle ------------------------------------------------------

    def start(self) -> dict:
        """Spawn the headless server (in its own process group) and a reader.

        The process is started in a new session with merged, line-buffered
        stdout/stderr so the reader receives one ordered stream for the
        server and all node children. A no-op if the server is already
        running. If a concurrent :meth:`stop` is mid-shutdown, waits for it
        to finish and then starts a fresh server instead of reporting the
        doomed process as "already running".

        Returns:
            dict: Result with ``success``, ``status``, ``pid`` and
                ``message`` (plus ``error`` on failure).
        """
        with self._lock:
            stopping_proc = self._proc if self._state == "stopping" else None
        if stopping_proc is not None:
            # A concurrent stop() owns this process's shutdown; wait it out
            # (worst case escalate_after + the 5s SIGKILL wait) rather than
            # report a pid that is about to die as "already running".
            try:
                stopping_proc.wait(timeout=15)
            except subprocess.TimeoutExpired:
                return {
                    "success": False,
                    "status": "error",
                    "message": "BlueSky server is still stopping; retry shortly",
                }

        with self._lock:
            if self._proc is not None and self._proc.poll() is None:
                return {
                    "success": True,
                    "status": "running",
                    "pid": self._proc.pid,
                    "message": "BlueSky server already running",
                }
            # PYTHONUNBUFFERED keeps the server's (and inherited children's)
            # stdout line-buffered so log lines arrive promptly and in order.
            env = dict(os.environ, PYTHONUNBUFFERED="1")
            try:
                self._proc = subprocess.Popen(
                    self._cmd,
                    stdout=subprocess.PIPE,
                    stderr=subprocess.STDOUT,  # merge -> single ordered stream
                    stdin=subprocess.DEVNULL,
                    bufsize=1,
                    text=True,
                    # One undecodable byte must not kill the reader: nothing
                    # would drain the pipe and BlueSky would block on it.
                    errors="replace",
                    env=env,
                    start_new_session=True,  # own process group / session
                    close_fds=True,
                )
            except Exception as e:
                self._state = "stopped"
                return {
                    "success": False,
                    "status": "error",
                    "message": f"Failed to start BlueSky: {e}",
                    "error": str(e),
                }
            self._state = "running"
            proc = self._proc
            # start_new_session made the server its own group leader.
            watchdog = _start_watchdog(proc.pid)

        # Launch the reader and the orphan reaper outside the lock.
        self._spawn(self._read_loop, proc, watchdog)
        self._spawn(self._reap_orphans, proc)
        return {
            "success": True,
            "status": "running",
            "pid": proc.pid,
            "message": "BlueSky server started",
        }

    def _read_loop(
        self, proc: subprocess.Popen, watchdog: subprocess.Popen | None
    ) -> None:
        """Stream merged stdout/stderr line by line until the process exits."""
        stream = proc.stdout
        try:
            if stream is not None:
                for line in iter(stream.readline, ""):
                    if self._on_line:
                        try:
                            self._on_line(line.rstrip("\n"))
                        except Exception:
                            # Keep draining: an abandoned pipe fills up and
                            # then blocks the whole BlueSky tree on its next
                            # write, freezing the simulation.
                            logger.exception("Log line callback failed")
        finally:
            return_code = proc.wait()
            if watchdog is not None:
                # Kill before the pipe closes: EOF is the watchdog's cue to
                # fire, and by now the group id could belong to another process.
                with watchdog:
                    watchdog.kill()
            with self._lock:
                # Only flip to stopped if this is still the current process
                # (a restart may have already replaced it).
                if self._proc is proc:
                    self._state = "stopped"
            if self._on_exit:
                self._on_exit(return_code)

    def _reap_orphans(self, proc: subprocess.Popen) -> None:
        """Kill node children that outlive the server process.

        A server that dies alone (crash, OOM kill) leaves its nodes beyond the
        reach of stop()/kill(), holding the log pipe open so the reader never
        sees the exit. SIGKILL, because a node whose server is gone hangs in
        its SIGTERM handler. A clean shutdown waits for every node first.
        """
        proc.wait()
        _signal_group(proc.pid, signal.SIGKILL)  # the server leads its group

    def stop(self, sig: int = signal.SIGTERM, escalate_after: float = 5.0) -> dict:
        """Signal the whole process group, escalating to SIGKILL if needed.

        Args:
            sig (int): Signal sent to the process group first.
            escalate_after (float): Seconds to wait for exit before
                force-killing the group with SIGKILL.

        Returns:
            dict: Result with ``success``, ``status`` and ``message``.
                ``success`` is False if the process survives even SIGKILL.
        """
        with self._lock:
            proc = self._proc
            if proc is None or proc.poll() is not None:
                self._state = "stopped"
                return {
                    "success": True,
                    "status": "stopped",
                    "message": "BlueSky server is not running",
                }
            self._state = "stopping"

        try:
            return self._terminate(proc, sig, escalate_after)
        except BaseException:
            # Never leave the state stranded at "stopping": start() would wait
            # 15s and then refuse, with no control surface able to clear it.
            self._settle(proc)
            raise

    def _terminate(
        self, proc: subprocess.Popen, sig: int, escalate_after: float
    ) -> dict:
        """Signal ``proc``'s group, escalating to SIGKILL, and settle the state."""
        try:
            pgid = os.getpgid(proc.pid)
        except ProcessLookupError:
            self._settle(proc)
            return {
                "success": True,
                "status": "stopped",
                "message": "BlueSky server already exited",
            }

        # Signal the whole group (server + all node children) outside the lock.
        _signal_group(pgid, sig)
        try:
            proc.wait(timeout=escalate_after)
        except subprocess.TimeoutExpired:
            _signal_group(pgid, signal.SIGKILL)
            try:
                proc.wait(timeout=5)
            except subprocess.TimeoutExpired:
                logger.error("BlueSky process group %s survived SIGKILL", pgid)
                self._settle(proc)
                return {
                    "success": False,
                    "status": "error",
                    "message": "BlueSky server did not exit after SIGKILL",
                }

        self._settle(proc)
        return {
            "success": True,
            "status": "stopped",
            "message": "BlueSky server stopped",
        }

    def _settle(self, proc: subprocess.Popen) -> None:
        """Re-derive the state from whether ``proc`` is actually still alive.

        Skipped if a restart already installed a different process, whose own
        state must not be clobbered by this one's teardown.
        """
        with self._lock:
            if self._proc is proc:
                self._state = "running" if proc.poll() is None else "stopped"

    def kill(self) -> dict:
        """Force-kill the whole process group immediately (no graceful wait).

        Returns:
            dict: Result with ``success``, ``status`` and ``message``.
        """
        with self._lock:
            proc = self._proc
            was_running = proc is not None and proc.poll() is None
        result = self.stop(sig=signal.SIGKILL, escalate_after=2.0)
        # Only claim a kill if there was actually a live process to kill --
        # otherwise keep stop()'s "is not running", which the UI shows verbatim.
        if was_running and result.get("success") and result.get("status") == "stopped":
            result["message"] = "BlueSky server killed"
        return result

    def restart(self) -> dict:
        """Stop the current tree (if any) and start a fresh one.

        Returns:
            dict: The ``start()`` result, with the message adjusted to
                "restarted" on success. If the old tree could not be stopped,
                its failure result is returned instead of starting a new one
                (``start()`` would just report the surviving process as
                "already running").
        """
        stop_result = self.stop()
        if not stop_result.get("success"):
            return stop_result
        result = self.start()
        if result.get("success"):
            result["message"] = "BlueSky server restarted"
        return result

    def status(self) -> dict:
        """Report whether the server is running, with its pid and state.

        Returns:
            dict: Result with ``success``, ``running``, ``status`` and
                ``pid`` (None when stopped).
        """
        with self._lock:
            proc = self._proc
            if proc is None or proc.poll() is not None:
                return {
                    "success": True,
                    "running": False,
                    "status": "stopped",
                    "pid": None,
                }
            return {
                "success": True,
                "running": True,
                "status": self._state,
                "pid": proc.pid,
            }
