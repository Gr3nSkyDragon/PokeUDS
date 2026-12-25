"""The app's self-test (README, Self-test): ``adb shell am start -n org.pokeuds.app/.PokeudsActivity --ez selftest true``
logs one ``selftest PASS`` or ``selftest FAIL`` line per check under the PokeUDS tag. No board is needed."""

import threading
import time
import traceback


def _imports():
    import importlib

    for name in ("pokeuds.cli", "pokeuds.radio.esp32", "pokeuds.games.gen6.trade", "pokeuds.games.gen7.trade",
                 "pokeuds.vc", "pokeuds.online.relays", "pokeuds.app.board", "gui.shell", "serial", "esptool",
                 "Crypto.Cipher.AES", "certifi"):
        try:
            importlib.import_module(name)
        except ModuleNotFoundError as error:
            if error.name != name:                # a module the list names that this version does not have is fine
                raise
    return "imports"


def _aes():
    from Crypto.Cipher import AES

    key = bytes(range(16))
    out = AES.new(key, AES.MODE_ECB).encrypt(bytes.fromhex("00112233445566778899aabbccddeeff"))
    assert out.hex() == "69c4e0d86a7b0430d8cdb78070b4c55a", out.hex()     # FIPS-197 C.1
    return "AES"


def _pkhex():
    from pokeuds import pkhex

    gift = pkhex.shared().card("xy", kind="pokemon", species=25, level=5,
                               trainer={"ot": "Test", "tid": 1, "sid": 2, "gender": 0})
    assert gift.card_data, "no card"
    return f"PKHeX ({pkhex.helper_path()})"


def _run_in_process():
    from pokeuds.app import runner

    done, lines = threading.Event(), []
    run = runner.start(["probe", "--radio", "demo"], on_line=lines.append, on_event=lambda e: None,
                       on_exit=lambda code: (lines.append(f"exit {code}"), done.set()))
    assert isinstance(run, runner.InProcess), type(run)
    assert done.wait(60), "the run did not end"
    assert lines[-1] == "exit 0" and any(x.startswith("OK: ") for x in lines), lines[-3:]
    return "in-process run"


def _usb():
    from pokeuds.app import android
    from pokeuds.radio import esp32

    state = android.usb_state()
    return f"USB ({state}, ports {esp32.board_ports()})"


def _firmware():
    from pokeuds.app import board

    images = board.bundled()
    bad = {chip: v for chip, v in images.items() if isinstance(v, str) and board.IMAGES[chip][1] is not None}
    assert not bad, bad
    return f"firmware ({len(images)} chips)"


CHECKS = (_imports, _aes, _pkhex, _run_in_process, _usb, _firmware)


def run(only=""):
    out = []
    for check in CHECKS:
        if only and only not in check.__name__:
            continue
        started = time.monotonic()
        try:
            name = check()
            out.append(f"PASS {name} ({time.monotonic() - started:.1f} s)")
        except Exception as error:
            out.append(f"FAIL {check.__name__.strip('_')}: {error!r}\n{traceback.format_exc()}")
    return "\n".join(out)
