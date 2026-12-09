"""Runs the desktop app's interface (gui/main.py) as the local web server the app's WKWebView shows, with the board
reached over Bluetooth through main.m's socket (examples/ios/README.md). Adapted from pokeldn's
examples/ios/src/python/ios_gui.py (Decryptu/pokeldn, AGPL-3.0)."""

import os
import signal
import sys
import threading
from pathlib import Path

_signal = signal.signal


def _signal_on_main_thread_only(signum, handler):
    # main.m runs Python on a thread of its own; Flet and the command line install SIGINT handlers, which
    # signal.signal refuses off the main thread. Off it, the handler is left as it is.
    if threading.current_thread() is threading.main_thread():
        return _signal(signum, handler)
    return signal.getsignal(signum)


def _crypto_libraries():
    # PyCryptodome loads its C code with ctypes from beside each module; on iOS a library lives in the bundle's
    # Frameworks as Name.framework/Name (build.py), and a .fwork file beside the module says where.
    import ctypes

    from Crypto.Util import _file_system, _raw_api

    original = _raw_api.load_pycryptodome_raw_lib

    def load(name, cdecl):
        *package, base = name.split(".")
        for suffix in _raw_api.extension_suffixes:
            fwork = Path(_file_system.pycryptodome_filename(package, base + suffix.removesuffix(".so") + ".fwork"))
            if fwork.is_file():
                return _raw_api.load_lib(str(Path(os.environ["POKEUDS_IOS_BUNDLE"]) / fwork.read_text().strip()), cdecl)
        return original(name, cdecl)

    _raw_api.load_pycryptodome_raw_lib = load
    if _raw_api.backend == "ctypes":      # tiny AES calls keep the GIL (pokeldn measured it on phones)
        _raw_api.CDLL = ctypes.PyDLL


def _runs_keep_the_screen_on():
    from pokeuds.app import ios, runner

    runner.before_run(lambda: ios.keep_awake(True))
    runner.after_run(lambda: ios.keep_awake(False))


def selftest():
    """``--selftest`` at launch: one ``selftest PASS`` or ``FAIL`` line per piece in Documents/pokeuds.log: AES, PKHeX,
    a demo run on the app's own interpreter, and with a board in range, HELLO round trips over Bluetooth."""
    import time
    import traceback

    def check(name, fn):
        try:
            print(f"selftest PASS {name}: {fn()}", flush=True)
        except Exception:
            print(f"selftest FAIL {name}: {traceback.format_exc()}", flush=True)

    def aes():
        from Crypto.Cipher import AES

        key = bytes(range(16))
        return AES.new(key, AES.MODE_ECB).encrypt(bytes.fromhex("00112233445566778899aabbccddeeff")).hex() == \
            "69c4e0d86a7b0430d8cdb78070b4c55a"

    def pkhex():
        from pokeuds import pkhex as helper

        return helper.shared().ping()

    def demo_run():
        from pokeuds.app import runner

        done, lines = threading.Event(), []
        runner.InProcess(["probe", "--radio", "demo"], on_line=lines.append, on_event=lambda e: None,
                         on_exit=lambda code: (lines.append(f"exit {code}"), done.set()))
        assert done.wait(60), "no exit"
        return lines[-1]

    def board():
        from pokeuds.app import ios
        from pokeuds.radio import esp32_wire as wire
        from pokeuds.radio.esp32 import Esp32Radio

        for _ in range(100):                      # main.m connects in the first seconds
            if ios.radio_state() == "ready":
                break
            time.sleep(0.1)
        else:
            return f"no board ready ({ios.radio_state()}); module imports"
        radio = Esp32Radio(ios.port())
        radio.open()
        try:
            n, began = 50, time.monotonic()
            for _ in range(n):
                radio._hello_event.clear()
                radio._send(wire.Type.HELLO)
                assert radio._hello_event.wait(3), "no HELLO_ACK"
            return f"{radio.describe()}; HELLO round trip {(time.monotonic() - began) / n * 1000:.1f} ms"
        finally:
            radio.close()

    for name, fn in (("aes", aes), ("pkhex", pkhex), ("demo run", demo_run), ("board", board)):
        check(name, fn)


def main():
    signal.signal = _signal_on_main_thread_only
    import webbrowser    # Flet's web server opens a browser; on iOS that is Safari, over the app

    webbrowser.open = lambda *args, **kwargs: True
    documents = Path(os.environ["POKEUDS_IOS_DOCUMENTS"])
    app = Path(__file__).resolve().parent
    os.environ.update(HOME=str(documents), POKEUDS_DATA=str(documents / "data"), POKEUDS_PLATFORM="ios",
                      POKEUDS_IOS_BUNDLE=str(app.parent),
                      POKEUDS_PKHEX=str(app.parent / "Frameworks" / "pokeuds_pkhex.framework" / "pokeuds_pkhex"))
    import shutil

    shutil.rmtree(documents / "outbox", ignore_errors=True)     # copies already handed to the export sheet
    os.chdir(app)
    sys.path.insert(0, str(app))
    from pokeuds.app import ios

    ios.install()
    try:
        _crypto_libraries()
    except ImportError:
        pass
    _runs_keep_the_screen_on()
    if os.environ.get("POKEUDS_IOS_SELFTEST"):
        selftest()
    from gui import main as gui_main

    gui_main.run()


if __name__ == "__main__":
    main()
