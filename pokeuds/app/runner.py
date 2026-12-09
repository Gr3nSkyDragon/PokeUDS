"""Runs the command line as a child process for the app, one at a time.

The app never opens the radio itself: a trade is ``python -m pokeuds ...`` in a child, which the app
reads line by line (``pokeuds.status`` events and the plain log). Stop closes the child's stdin, which
the child turns into a KeyboardInterrupt and a clean shutdown; a child that does not end in a few
seconds is terminated, then killed.
"""

from __future__ import annotations

import os
import subprocess
import sys
import threading
from typing import Callable

from .. import status
from ..util import NO_WINDOW

ROOT = os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__))))


def command(*args: str) -> list[str]:
    if getattr(sys, "frozen", False):          # the packaged app: its own exe is the command line (packaging/)
        return [sys.executable, "--cli", *args]
    return [sys.executable, "-u", "-m", "pokeuds", *args]


class Run:
    def __init__(self, args: list[str], *, on_line: Callable[[str], None], on_event: Callable[[dict], None],
                 on_exit: Callable[[int], None], env: dict | None = None) -> None:
        child_env = {**os.environ, **(env or {}), "POKEUDS_STATUS": "1", "POKEUDS_MANAGED": "1",
                     "PYTHONUNBUFFERED": "1", "PYTHONIOENCODING": "utf-8"}
        self.args = args
        self.proc = subprocess.Popen(command(*args), cwd=ROOT, env=child_env, stdin=subprocess.PIPE,
                                     stdout=subprocess.PIPE, stderr=subprocess.STDOUT, text=True,
                                     encoding="utf-8", errors="replace", bufsize=1, **NO_WINDOW)
        self.on_line, self.on_event, self.on_exit = on_line, on_event, on_exit
        self.lines: list[str] = []
        self._reader = threading.Thread(target=self._pump, daemon=True, name="pokeuds-child")
        self._reader.start()

    def running(self) -> bool:
        return self.proc.poll() is None

    def _pump(self) -> None:
        for raw in self.proc.stdout:
            line = raw.rstrip("\n")
            self.lines.append(line)
            event = status.parse(line)
            if event is not None:
                self.on_event(event)
            else:
                self.on_line(line)
        self.on_exit(self.proc.wait())

    def stop(self, grace: float = 4.0) -> None:
        if not self.running():
            return
        try:
            self.proc.stdin.close()
        except OSError:
            pass

        def escalate() -> None:
            try:
                self.proc.wait(grace)
            except subprocess.TimeoutExpired:
                self.proc.terminate()
                try:
                    self.proc.wait(2.0)
                except subprocess.TimeoutExpired:
                    self.proc.kill()

        threading.Thread(target=escalate, daemon=True).start()

    def wait(self, timeout: float | None = None) -> int:
        code = self.proc.wait(timeout)
        self._reader.join(timeout=2.0)
        return code


# -- in-process runs (Android) -----------------------------------------------------------------------------------

_before_run: list[Callable[[], None]] = []
_after_run: list[Callable[[], None]] = []


def before_run(hook: Callable[[], None]) -> None:
    """``hook`` runs on the run's thread before each in-process run (the Android app keeps the screen on)."""
    _before_run.append(hook)


def after_run(hook: Callable[[], None]) -> None:
    """``hook`` runs after each in-process run, whatever its outcome."""
    _after_run.append(hook)


class _Lines:
    """sys.stdout and sys.stderr while an in-process run holds them: whole lines to ``take``."""

    encoding = "utf-8"
    errors = "replace"

    def __init__(self, take: Callable[[str], None]) -> None:
        self._take, self._part, self._lock = take, "", threading.Lock()

    def write(self, text: str) -> int:
        with self._lock:
            self._part += text
            *whole, self._part = self._part.split("\n")
        for line in whole:
            self._take(line.rstrip("\r"))
        return len(text)

    def flush(self) -> None:
        with self._lock:
            part, self._part = self._part, ""
        if part:
            self._take(part)

    def isatty(self) -> bool:
        return False

    def fileno(self) -> int:
        raise OSError("an in-process run's output has no file descriptor")


class InProcess:
    """``pokeuds ARGS`` on a thread of this interpreter, where no second one can start (the Android app: Chaquopy
    has no python executable). One at a time: it holds the process's stdout, stderr, argv and environment while it
    runs, as a child would hold its own. Stop raises KeyboardInterrupt in its thread, which the command line already
    treats as the player's stop (a child's closed stdin raises the same). Adapted from pokeldn's runner.InProcess."""

    current: "InProcess | None" = None

    def __init__(self, args: list[str], *, on_line: Callable[[str], None], on_event: Callable[[dict], None],
                 on_exit: Callable[[int], None], env: dict | None = None) -> None:
        if InProcess.current is not None and InProcess.current.running():
            raise RuntimeError("a run is already going")
        # POKEUDS_MANAGED is left out: it would watch this process's stdin for the stop.
        self.env = {**os.environ, **(env or {}), "POKEUDS_STATUS": "1", "PYTHONIOENCODING": "utf-8"}
        self.env.pop("POKEUDS_MANAGED", None)
        self.args = args
        self.on_line, self.on_event, self.on_exit = on_line, on_event, on_exit
        self.lines: list[str] = []
        self.code: int | None = None
        self.stopping = False
        InProcess.current = self
        self.thread = threading.Thread(target=self._main, name="pokeuds-run", daemon=True)
        self.thread.start()

    def running(self) -> bool:
        return self.code is None

    def _take(self, line: str) -> None:
        self.lines.append(line)
        event = status.parse(line)
        if event is not None:
            self.on_event(event)
        else:
            self.on_line(line)

    def _main(self) -> None:
        import logging
        import traceback

        from .. import cli

        saved = dict(os.environ), list(sys.argv), sys.stdout, sys.stderr
        root = logging.getLogger()
        handlers = list(root.handlers)
        lines = _Lines(self._take)
        code = 0
        try:
            os.environ.clear()
            os.environ.update(self.env)
            sys.argv[:] = ["pokeuds", *self.args]
            sys.stdout = sys.stderr = lines
            for handler in handlers:                 # basicConfig does nothing once set: let it point at this run
                root.removeHandler(handler)
            for hook in _before_run:
                hook()
            code = cli.main(self.args) or 0
        except SystemExit as exc:
            if isinstance(exc.code, int) or exc.code is None:
                code = exc.code or 0
            else:
                lines.write(f"{exc.code}\n")
                code = 1
        except KeyboardInterrupt:
            code = 130
        except BaseException:
            lines.write(traceback.format_exc())
            code = 1
        finally:
            lines.flush()
            for handler in list(root.handlers):
                root.removeHandler(handler)
            for handler in handlers:
                root.addHandler(handler)
            environ, argv, sys.stdout, sys.stderr = saved
            sys.argv[:] = argv
            os.environ.clear()
            os.environ.update(environ)
            for hook in _after_run:
                try:
                    hook()
                except Exception:                    # cleanup never hides the run's own exit code
                    pass
            self.code = code
            InProcess.current = None
            self.on_exit(code)

    def stop(self, grace: float = 4.0) -> None:
        """The KeyboardInterrupt a closed stdin raises in a child, raised in the run's thread instead."""
        import ctypes

        if not self.running() or self.thread.ident is None:
            return
        self.stopping = True
        ctypes.pythonapi.PyThreadState_SetAsyncExc(ctypes.c_ulong(self.thread.ident), ctypes.py_object(KeyboardInterrupt))

    def wait(self, timeout: float | None = None) -> int:
        self.thread.join(timeout)
        return self.code if self.code is not None else -1


def in_process() -> bool:
    """Whether runs go on this interpreter's thread (the Android and iOS apps) rather than in a child."""
    from . import android, ios

    return android.active() or ios.active() or os.environ.get("POKEUDS_IN_PROCESS") == "1"


def start(args: list[str], **kwargs):
    """A run of ``pokeuds ARGS``: a child process, or on Android a thread (InProcess)."""
    return (InProcess if in_process() else Run)(args, **kwargs)
