"""Runs the desktop app's interface (gui/main.py) as a local web server the Activity's WebView shows (README, How it
works). Adapted from pokeldn's examples/android/src/python/android_gui.py (Decryptu/pokeldn, AGPL-3.0)."""

import os
import signal
import sys
import threading
from pathlib import Path

_signal = signal.signal


def _signal_on_main_thread_only(signum, handler):
    # Flet and the command line install SIGINT handlers; Chaquopy runs them off Python's main thread, where
    # signal.signal raises. Off it, the handler is left as it is.
    if threading.current_thread() is threading.main_thread():
        return _signal(signum, handler)
    return signal.getsignal(signum)


def _crypto_holds_the_gil():
    # PyCryptodome's tiny AES calls through ctypes.PyDLL: no GIL release per call (pokeldn measured it on a phone).
    import ctypes

    from Crypto.Util import _raw_api
    if _raw_api.backend == "ctypes":
        _raw_api.CDLL = ctypes.PyDLL


def _runs_keep_the_screen_on():
    # A trade runs on the app's own interpreter (pokeuds.app.runner.InProcess): the screen stays on and a foreground
    # service keeps Android from stopping it while it holds the board.
    from pokeuds.app import android, runner

    runner.before_run(lambda: android.keep_awake(True))
    runner.after_run(lambda: android.keep_awake(False))


def serve(port, files_dir, native_dir):
    signal.signal = _signal_on_main_thread_only
    home = Path(files_dir)
    os.environ.update(HOME=str(home), POKEUDS_DATA=str(home / "data"), POKEUDS_GUI_WEB=str(port),
                      POKEUDS_PLATFORM="android", POKEUDS_PKHEX=str(Path(native_dir) / "libpokeuds_pkhex.so"))
    # PKHeX (.NET, compiled ahead of time) reserves address space for its heap from the size of the machine: by default
    # far more than some phones' kernels give a process, and a failed reservation ends it at its first request. A
    # 1 GB limit keeps the reservation small; the helper uses well under that.
    os.environ.setdefault("DOTNET_GCHeapHardLimit", "0x40000000")
    import shutil
    shutil.rmtree(home / "outbox", ignore_errors=True)   # copies already handed to Android's pickers
    import pokeuds
    os.chdir(Path(pokeuds.__file__).resolve().parent.parent)
    sys.path.insert(0, os.getcwd())
    from pokeuds.app import android
    android.install()
    _crypto_holds_the_gil()
    _runs_keep_the_screen_on()
    from gui import main
    main.run()
