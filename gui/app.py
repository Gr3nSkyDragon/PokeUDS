"""State the pages share: the page, the settings, the file picker and the one run a radio allows."""

from __future__ import annotations

import asyncio
import threading
import time
from pathlib import Path
from typing import Callable

import flet as ft

from pokeuds.app import android, ios, runner
from pokeuds.app.progress import Progress
from pokeuds.app.runner import Run
from pokeuds.app.settings import Settings, data_dir

LOGS_KEPT = 30                 # run logs kept in <data>/logs, newest first
LINES_KEPT, LINES_CUT = 2000, 500      # the lines of a run the app keeps; past both, the oldest LINES_CUT go at once
MOMENT = 0.05                  # seconds the lines and events of a run gather before the window shows them


def logs_folder() -> Path | None:
    """``<data>/logs`` (beside the packaged app: Data/logs), or None when there is no data folder."""
    try:
        return Path(data_dir()) / "logs"
    except Exception:                            # AppFolderNotWritable and the like: no logs, but the run goes on
        return None


def new_log(kind: str, args: list[str]) -> Path | None:
    """An empty file in logs_folder() named for this run; the oldest beyond LOGS_KEPT go. -> the path, or None."""
    folder = logs_folder()
    if folder is None:
        return None
    try:
        folder.mkdir(parents=True, exist_ok=True)
        what = next((a for a in args if not a.startswith("-")), kind)
        if len(args) > 1 and args[0] in ("trade", "vc", "gift") and not args[1].startswith("-"):
            what = f"{args[0]}-{args[1]}"
        now = time.time()
        path = folder / f"{time.strftime('%Y%m%d-%H%M%S', time.localtime(now))}-{int(now * 1000) % 1000:03d}_{kind}_{what}.txt"
        path.write_text("", encoding="utf-8")
        for old in sorted(folder.glob("*.txt"), reverse=True)[LOGS_KEPT:]:
            old.unlink(missing_ok=True)
        return path
    except OSError:
        return None


class RunLog:
    """A run's log file, written a line at a time as the run goes: it holds every line (the page shows only the last
    ones) and is on disk even if the app is closed or the run is killed midway."""

    def __init__(self, kind: str, args: list[str]) -> None:
        self._lock = threading.Lock()
        self.path = new_log(kind, args)
        self._file = None
        if self.path is not None:
            try:
                self._file = self.path.open("a", encoding="utf-8", newline="\n")
            except OSError:
                self.path = None

    def write(self, text: str) -> None:
        with self._lock:
            if self._file is None:
                return
            try:
                self._file.write(text + "\n")
                self._file.flush()
            except (OSError, ValueError):
                self._file = None

    def close(self) -> None:
        with self._lock:
            if self._file is not None:
                try:
                    self._file.close()
                except OSError:
                    pass
                self._file = None


class App:
    def __init__(self, page: ft.Page | None, settings: Settings | None = None) -> None:
        self.page = page
        self.settings = settings or Settings.load()
        from pokeuds.app import sprites

        # Sprites download only in the running app (never in a test's page-less App), and when Settings allow it.
        sprites.CACHE.online = page is not None and self.settings.sprites
        self.picker = ft.FilePicker() if page is not None else None
        if page is not None and android.active():   # a web view's picker gives no paths (pokeuds/app/android.py)
            self.picker = android.Picker()
        elif page is not None and ios.active():     # nor on iOS (pokeuds/app/ios.py)
            self.picker = ios.Picker()
        self.clipboard = ft.Clipboard() if page is not None else None
        if page is not None:                     # dialogs are translated too (gui/translate.py)
            from .translate import translate

            show = page.show_dialog
            page.show_dialog = lambda dialog: show(translate(dialog))
        self.run: Run | None = None
        self.run_kind = ""                       # "trade", "probe", "scan", "analyze", "board", "gift"
        self.progress = Progress()
        self.log: list[str] = []
        self.saved_log: Path | None = None       # the current or last run's log file (RunLog), every line of it
        self.run_file: RunLog | None = None
        self.log_box = None                      # the log on the page in the window (gui/views/log.py)
        self.listeners: list[Callable[[], None]] = []
        self._due: set[Callable[[], None]] = set()
        self.navigate: Callable[[str], None] = lambda key: None
        self.rebuild_shell: Callable[[], None] = self.changed     # every page and the rail anew (the shell's, once there)
        self.views: dict = {}                    # key -> view, set by the shell
        self.bank_for = ""                       # a game key while the Bank page picks an offer for it
        from pokeuds.radio.ldnd_daemon import Daemon

        folder = logs_folder()                   # ldnd.exe for the USB Wi-Fi adapter, started by a run that needs it
        self.ldnd = Daemon(log_path=folder / "ldnd.log" if folder is not None else None, on_line=self._ldnd_line)
        self.on_ldnd_output: Callable[[], None] | None = None     # the Plugins page's Radio section, to redraw itself

    def open_url(self, url: str) -> None:
        """Open a web address in the browser. Flet 1.1's Page has no launch_url (it moved to a UrlLauncher service), so
        this is the standard library's, as the PokeLDN banner and the update bar use."""
        if android.active():                     # a phone has no webbrowser module's browser: Android's own opens it
            android.open_url(url)
            return
        if ios.active():                         # Safari, over the app
            ios.open_url(url)
            return
        import webbrowser

        webbrowser.open(url)

    # -- threads --------------------------------------------------------------------------------

    def ui(self, fn: Callable[[], None], after: float = 0.0) -> None:
        """Run fn on the page's event loop (``after`` seconds from now): controls must not be updated from worker
        threads."""
        if self.page is None:
            fn()
            return

        async def call() -> None:
            if after:
                await asyncio.sleep(after)
            try:
                fn()
            except RuntimeError as error:   # a view that was replaced while the worker ran
                if "must be added to the page" not in str(error):
                    raise
        self.page.run_task(call)

    def soon(self, fn: Callable[[], None]) -> None:
        """``ui(fn)`` in a MOMENT, once for every time it is asked for until then: a run's lines and events come in
        bursts, and one drawing shows them all."""
        if fn in self._due:
            return
        self._due.add(fn)

        def due() -> None:
            self._due.discard(fn)       # before it runs: what comes from now on needs another one
            fn()
        self.ui(due, after=MOMENT)

    def changed(self) -> None:
        for listener in list(self.listeners):
            listener()

    def save(self) -> None:
        self.settings.save()

    # -- the run --------------------------------------------------------------------------------

    def busy(self) -> bool:
        return self.run is not None and self.run.running()

    def follow_board(self, args: list[str]) -> tuple[list[str], str]:
        """A run on the saved ESP32 (``--radio esp32:PORT``) whose board is no longer on that port goes to the only
        board plugged in, and that port is saved for next time (pokeuds.app.board.follow). -> the run's arguments,
        and a line for its log saying so ("" when nothing moved)."""
        s = self.settings
        if s.radio != "esp32" or not s.port or "--radio" not in args:
            return args, ""
        at = args.index("--radio") + 1
        if at >= len(args) or args[at] != s.radio_spec():
            return args, ""                         # a radio named for this run only
        from pokeuds.app import board
        from pokeuds.radio.esp32 import board_ports

        old = s.port
        new = board.follow(s, board_ports())
        if not new:
            return args, ""
        self.save()
        args = [*args[:at], s.radio_spec(), *args[at + 1:]]
        return args, f"No board on {old}: using the one on {new}, the only ESP32 plugged in (saved for next time)."

    def _add_line(self, file: RunLog, text: str) -> None:
        """A line of a run: into its file, the lines the app keeps, and soon the log box on the page, which draws that
        and nothing else."""
        file.write(text)
        self.log.append(text)
        if len(self.log) > LINES_KEPT + LINES_CUT:
            del self.log[:LINES_CUT]
        self.soon(self._follow)

    def _follow(self) -> None:
        if self.log_box is not None:
            self.log_box.follow()

    def _ldnd_line(self, text: str) -> None:
        """ldnd.exe said something: into the running run's log, and to the Radio section, which redraws only itself."""
        if self.busy() and self.run_file is not None:
            self._add_line(self.run_file, f"[ldnd.exe] {text}")
            if not self.ldnd.running():
                self.soon(self.changed)          # its last words: the page says whether it runs
        if self.on_ldnd_output is not None:
            self.on_ldnd_output()

    def start_ldnd(self, args: list[str]) -> tuple[dict | None, str]:
        """A run on the USB Wi-Fi adapter (``--radio ldnd[:PIPE]``) whose pipe is not open: start ldnd.exe first
        (Settings.ldnd_start; pokeuds.radio.ldnd_daemon), and let the child wait for its pipe. -> the child's extra
        environment, and a line for its log ("" when nothing was started)."""
        from pokeuds.radio import ldnd, ldnd_daemon

        spec = next((args[i + 1] for i, a in enumerate(args[:-1]) if a == "--radio"), None)
        spec = spec or next((a[len("--radio="):] for a in args if a.startswith("--radio=")), "")
        kind, _, pipe = spec.partition(":")
        if kind.lower() != "ldnd" or not self.settings.ldnd_start:
            return None, ""
        setup = ldnd_daemon.Setup.of(self.settings)
        setup.pipe = pipe or ldnd.DEFAULT_PIPE
        if ldnd_daemon.pipe_exists(setup.pipe):
            return None, ""                      # running: ours from an earlier run, or one the player started
        try:
            self.ldnd.start(setup)
        except (OSError, ValueError) as exc:
            return None, f"Could not start ldnd.exe: {exc}"
        return ({ldnd.WAIT_ENV: str(ldnd_daemon.START_WAIT)},
                f"Started ldnd.exe for the USB Wi-Fi adapter {setup.usb}; the run waits for it to open the adapter.")

    def start(self, kind: str, args: list[str], on_event: Callable[[dict], None] | None = None,
              on_exit: Callable[[int], None] | None = None, timeout: float | None = None, timeout_note: str = "") -> None:
        """Run ``pokeuds ARGS`` as the one child. With ``timeout`` (seconds) a run still going then is stopped, and
        ``timeout_note`` (or a plain "gave up") is logged as its last word, so a check always ends with an answer."""
        if self.busy():
            raise RuntimeError("a run is already going")
        args, moved = self.follow_board(args)
        env, started = self.start_ldnd(args)
        self.run_kind, self.log = kind, []
        self.run_file = file = RunLog(kind, args)
        self.saved_log = file.path
        for text in (f"$ pokeuds {' '.join(args)}", moved, started):
            if text:
                self._add_line(file, text)
        if kind == "trade":
            self.progress.start()

        def line(text: str) -> None:
            self._add_line(file, text)

        def event(ev: dict) -> None:
            if kind == "trade":
                self.progress.take(ev)
            if on_event:
                on_event(ev)
            self.soon(self.changed)

        expired = threading.Event()
        timer: list[threading.Timer] = []

        def exited(code: int) -> None:
            for t in timer:
                t.cancel()
            if kind == "trade":
                self.progress.exited(code)
            if expired.is_set():                 # its last line, after anything it said while being stopped
                line(timeout_note or f"Gave up after {timeout:g} s without an answer.")
            line(f"(exited with code {code})")
            file.close()
            if on_exit:
                on_exit(code)
            self.ui(self.changed)

        self.run = run = runner.start(args, on_line=line, on_event=event, on_exit=exited, **({"env": env} if env else {}))
        if timeout:
            def expire() -> None:
                if run.running():
                    expired.set()
                    run.stop()                   # stdin closed, then terminate, then kill: it does end
            timer.append(threading.Timer(timeout, expire))
            timer[0].daemon = True
            timer[0].start()
        self.changed()

    def stop(self) -> None:
        if self.run:
            self.run.stop()

    def closing(self) -> None:
        """The window is closing: the run stops, and ldnd.exe if the app started it."""
        self.stop()
        self.ldnd.stop()
