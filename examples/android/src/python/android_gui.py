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


def _pkhex_finds_openssl(home, native_dir):
    # PKHeX (.NET) loads OpenSSL with dlopen("libssl.so"). Left to itself that finds Android's own libssl, BoringSSL,
    # which lacks what .NET needs: the helper stops with SIGABRT ("Cannot get required symbol ... from libssl") at its
    # first request. Chaquopy's Python carries a full OpenSSL 3 as libssl_python.so: a libssl.so link to it, first on
    # the helper's LD_LIBRARY_PATH, is found instead, and its libcrypto_python.so in the app's library folder.
    ssl = Path(native_dir) / "libssl_python.so"
    if not ssl.exists():
        return
    folder = home / "openssl"
    folder.mkdir(parents=True, exist_ok=True)
    link = folder / "libssl.so"
    try:
        current = os.readlink(link).removeprefix("\\\\?\\")   # Windows, where the tests run, says \\?\C:\...
    except OSError:
        current = None
    if current != str(ssl):                # the library folder moves when the app is updated
        if current is not None or link.exists():
            link.unlink()
        link.symlink_to(ssl)
    os.environ["LD_LIBRARY_PATH"] = os.pathsep.join(
        part for part in (str(folder), str(native_dir), os.environ.get("LD_LIBRARY_PATH")) if part)


def serve(port, files_dir, native_dir, token):
    signal.signal = _signal_on_main_thread_only
    home = Path(files_dir)
    os.environ.update(HOME=str(home), POKEUDS_DATA=str(home / "data"), POKEUDS_GUI_WEB=str(port),
                      POKEUDS_GUI_HOST="127.0.0.1", POKEUDS_GUI_TOKEN=str(token),
                      POKEUDS_PLATFORM="android", POKEUDS_PKHEX=str(Path(native_dir) / "libpokeuds_pkhex.so"))
    _pkhex_finds_openssl(home, native_dir)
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
