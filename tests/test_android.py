"""The Android app's Python side, off Android (examples/android/README.md): runs on the app's own interpreter, the
board as a serial port over a stand-in for Bridge.java, and the phone layout of every page."""

from __future__ import annotations

import threading
import time

import pytest

from pokeuds.app import android, runner


def _run(args, **kw):
    done, lines, events = threading.Event(), [], []
    run = runner.InProcess(args, on_line=lines.append, on_event=events.append,
                           on_exit=lambda code: (lines.append(f"exit {code}"), done.set()), **kw)
    return run, done, lines, events


def test_runs_go_in_process_on_android(monkeypatch):
    monkeypatch.delenv("POKEUDS_IN_PROCESS", raising=False)
    monkeypatch.delenv("POKEUDS_PLATFORM", raising=False)
    assert not runner.in_process()
    monkeypatch.setenv("POKEUDS_PLATFORM", "android")
    assert runner.in_process() and android.active()


def test_an_in_process_run_ends_and_gives_back_the_process(monkeypatch):
    import os
    import sys

    monkeypatch.setenv("POKEUDS_MANAGED", "1")            # the app's own: a run must not take stdin for its stop
    before = sys.stdout, dict(os.environ)
    run, done, lines, _ = _run(["probe", "--radio", "demo"], env={"POKEUDS_EXTRA": "x"})
    assert done.wait(30)
    assert lines[-1] == "exit 0" and any(x.startswith("OK: ") for x in lines)
    assert run.code == 0 and not run.running()
    assert (sys.stdout, dict(os.environ)) == before
    assert runner.InProcess.current is None


def test_stop_ends_an_in_process_run_and_another_can_start():
    run, done, lines, _ = _run(["scan", "--radio", "demo", "--seconds", "30"])
    time.sleep(1.0)
    started = time.monotonic()
    run.stop()
    assert done.wait(10) and time.monotonic() - started < 10
    again, done2, lines2, _ = _run(["probe", "--radio", "demo"])
    assert done2.wait(30) and again.code == 0


def test_one_in_process_run_at_a_time():
    run, done, _, _ = _run(["scan", "--radio", "demo", "--seconds", "30"])
    try:
        with pytest.raises(RuntimeError):
            _run(["probe", "--radio", "demo"])
    finally:
        run.stop()
        assert done.wait(10)


def test_hooks_wrap_each_run(monkeypatch):
    calls = []
    monkeypatch.setattr(runner, "_before_run", [lambda: calls.append("before")])
    monkeypatch.setattr(runner, "_after_run", [lambda: calls.append("after")])
    _, done, _, _ = _run(["probe", "--radio", "demo"])
    assert done.wait(30) and calls == ["before", "after"]


# -- the board over Bridge.java ---------------------------------------------------------------------------------


class FakeUsb:
    """UsbStream.java's calls, with a loopback of what is written."""

    def __init__(self):
        self.buffer, self.baud, self.lines, self.closed = bytearray(), 0, None, False

    def setBaud(self, baud):
        self.baud = baud

    def setLines(self, dtr, rts):
        self.lines = (dtr, rts)

    def available(self):
        return len(self.buffer)

    def read(self, size):
        out, self.buffer[:] = bytes(self.buffer[:size]), self.buffer[size:]
        return out

    def write(self, data):
        self.buffer += data

    def isClosed(self):
        return self.closed

    def close(self):
        self.closed = True


class FakeBridge:
    def __init__(self, state="ready"):
        self.state, self.usb = state, FakeUsb()

    def usbState(self):
        return self.state

    def deviceVendorId(self):
        return 0x303A

    def deviceProductId(self):
        return 0x1001

    def deviceName(self):
        return "ESP32 (native USB)"

    def open(self):
        return self.usb


@pytest.fixture
def phone(monkeypatch):
    import sys

    import serial

    fake = FakeBridge()
    monkeypatch.setattr(android, "bridge", lambda: fake)
    saved = serial.Serial, list(serial.protocol_handler_packages), dict(sys.modules)
    pytest.importorskip("esp_pylib")
    import esp_pylib.serial_ports as serial_ports
    import esp_pylib.serial_reset as serial_reset

    hooks = serial_ports.get_port_vid_pid, serial_reset.set_dtr_rts
    android.install()
    yield fake
    serial.Serial = saved[0]
    serial.protocol_handler_packages[:] = saved[1]
    for name in [n for n in sys.modules if n not in saved[2]]:
        del sys.modules[name]
    sys.modules.update({k: v for k, v in saved[2].items() if k.startswith("serial")})
    serial_ports.get_port_vid_pid, serial_reset.set_dtr_rts = hooks


def test_the_board_is_a_serial_port(phone):
    import serial

    port = serial.Serial(None, 921600, timeout=0.05)
    port.dtr = port.rts = False
    port.port = android.PORT
    port.open()
    assert phone.usb.baud == 921600 and phone.usb.lines == (False, False)
    port.write(b"hello")
    assert port.in_waiting == 5 and port.read(5) == b"hello"
    assert port.read(1) == b""                          # times out with nothing to read
    port.close()
    assert phone.usb.closed
    with serial.serial_for_url(android.PORT, 115200, timeout=0.05) as again:
        again.write(b"x")
        assert again.read(1) == b"x"


def test_only_the_board_can_be_opened(phone):
    import serial

    with pytest.raises(serial.SerialException):
        serial.Serial("COM3")


def test_the_port_list_follows_usb_access(phone):
    ports = android.comports()
    assert [(p.device, p.vid, p.pid) for p in ports] == [(android.PORT, 0x303A, 0x1001)]
    from pokeuds.radio.esp32 import is_native_radio_port

    assert is_native_radio_port(ports[0])
    phone.state = "permission"
    assert android.comports() == []


def test_esptool_sees_the_boards_usb_id(phone):
    import esp_pylib.serial_ports as serial_ports

    assert serial_ports.get_port_vid_pid(android.PORT) == (0x303A, 0x1001)


# -- the phone layout ---------------------------------------------------------------------------------------------


@pytest.fixture
def compact(monkeypatch, tmp_path):
    pytest.importorskip("flet")
    from gui import theme as t

    monkeypatch.setenv("POKEUDS_DATA", str(tmp_path / "data"))
    monkeypatch.setattr(t, "compact", True)
    return t


def test_phone_widths_stay_on_the_screen(compact):
    assert compact.fit(560) == compact.PHONE_FIELD and compact.fit(120) == 120
    compact.compact = False
    assert compact.fit(560) == 560


def test_every_page_lays_out_on_a_phone(compact, monkeypatch, tmp_path):
    from gui.app import App
    from gui.views.bank import BankView
    from gui.views.board import BoardView
    from gui.views.docs import DocsView
    from gui.views.gifts import GiftsView
    from gui.views.gts import GtsView
    from gui.views.plugins import PluginsView
    from gui.views.settings import SettingsView
    from gui.views.trade import TradeView
    from pokeuds.app import board
    from pokeuds.app.settings import Settings

    monkeypatch.setattr(board, "ports", lambda: [])
    app = App(None, Settings(output=str(tmp_path / "received")))
    for cls in (TradeView, BankView, GiftsView, GtsView, BoardView, SettingsView, PluginsView, DocsView):
        view = cls(app)
        assert view.control() is not None, cls.__name__
    trade = TradeView(app)
    for pane in ("games", "options", "session"):
        trade.pane = pane
        shown = trade.build()
        assert shown is not trade.layout and not trade.layout.controls     # one column, not the desktop's row
    docs = DocsView(app)
    docs.open(docs.file)
    assert docs.reading


def _android_gui():
    import importlib.util
    from pathlib import Path
    path = Path(__file__).resolve().parent.parent / "examples" / "android" / "src" / "python" / "android_gui.py"
    spec = importlib.util.spec_from_file_location("android_gui_under_test", path)
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


def test_pkhex_finds_the_apps_openssl_first(tmp_path, monkeypatch):
    # Android's own libssl (BoringSSL) aborts .NET; the helper must find Chaquopy's OpenSSL 3 as libssl.so first.
    import os
    gui = _android_gui()
    old, new = tmp_path / "lib-old", tmp_path / "lib-new"
    for folder in (old, new):
        folder.mkdir()
        (folder / "libssl_python.so").write_bytes(b"ssl")
    home = tmp_path / "files"
    monkeypatch.setenv("LD_LIBRARY_PATH", "/vendor/lib64")
    try:
        gui._pkhex_finds_openssl(home, str(old))
    except OSError as error:            # Windows without the right to make links
        pytest.skip(f"no symlinks here: {error}")
    link = home / "openssl" / "libssl.so"
    assert os.readlink(link) == str(old / "libssl_python.so")
    assert os.environ["LD_LIBRARY_PATH"].split(os.pathsep) == [str(home / "openssl"), str(old), "/vendor/lib64"]
    gui._pkhex_finds_openssl(home, str(new))            # an app update moves the library folder
    assert os.readlink(link) == str(new / "libssl_python.so")


def test_no_openssl_link_without_chaquopys_openssl(tmp_path, monkeypatch):
    import os
    gui = _android_gui()
    monkeypatch.delenv("LD_LIBRARY_PATH", raising=False)
    gui._pkhex_finds_openssl(tmp_path / "files", str(tmp_path))
    assert not (tmp_path / "files").exists() and "LD_LIBRARY_PATH" not in os.environ
