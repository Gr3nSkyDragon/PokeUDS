"""The iOS app's Python side, off iOS (examples/ios/README.md): main.m's two local sockets and Documents/.radio stood
in for, the board as a socket:// serial port, iOS's pickers and export sheet, the Board page's Bluetooth states, and
PKHeX as a library on a thread."""

from __future__ import annotations

import json
import os
import socket
import threading

import pytest

from pokeuds.app import ios, runner


class Control:
    """main.m's FileBridge: one request line in, the reply lines out."""

    def __init__(self, replies=None):
        self.requests: list[str] = []
        self.replies = replies or {}
        self.server = socket.create_server(("127.0.0.1", 0))
        self.port = self.server.getsockname()[1]
        threading.Thread(target=self.serve, daemon=True).start()

    def serve(self):
        while True:
            try:
                conn, _ = self.server.accept()
            except OSError:
                return
            with conn:
                line = b""
                while not line.endswith(b"\n"):
                    line += conn.recv(4096)
                request = line.decode().strip()
                self.requests.append(request)
                conn.sendall(("\n".join(self.replies.get(request.split(" ")[0], [])) + "\n").encode())


@pytest.fixture
def phone(monkeypatch, tmp_path):
    documents = tmp_path / "Documents"
    documents.mkdir()
    control = Control()
    monkeypatch.setattr(ios, "CONTROL", ("127.0.0.1", control.port))
    monkeypatch.setenv("POKEUDS_PLATFORM", "ios")
    monkeypatch.setenv("POKEUDS_IOS_DOCUMENTS", str(documents))
    monkeypatch.setenv("POKEUDS_IOS_RADIO", "socket://127.0.0.1:47821")
    monkeypatch.setenv("POKEUDS_DATA", str(documents / "data"))
    monkeypatch.setenv("HOME", str(documents))
    yield documents, control
    control.server.close()


def _radio(documents, state, name=""):
    (documents / ".radio").write_text(state, encoding="utf-8")
    (documents / ".radio-name").write_text(name, encoding="utf-8")


def test_runs_go_in_process_on_ios(phone, monkeypatch):
    monkeypatch.delenv("POKEUDS_IN_PROCESS", raising=False)
    assert ios.active() and runner.in_process()


def test_the_board_is_listed_once_bluetooth_has_it(phone, monkeypatch):
    import sys

    documents, _ = phone
    assert ios.radio_state() == "off" and ios.comports() == []
    _radio(documents, "scanning")
    assert ios.comports() == []
    _radio(documents, "ready", "UDS Bridge 1A2B")
    [port] = ios.comports()
    assert port.device == "socket://127.0.0.1:47821" and port.description == "UDS Bridge 1A2B"
    assert (port.vid, port.pid) == (0x303A, 0x1001) and port[0] == port.device

    monkeypatch.delitem(sys.modules, "serial.tools.list_ports_posix", raising=False)
    monkeypatch.delitem(sys.modules, "serial.tools.list_ports", raising=False)
    ios.install()
    import serial.tools  # noqa: F401 - as pyserial's list_ports does on a posix system such as iOS
    from serial.tools.list_ports_posix import comports

    assert comports is ios.comports


def test_the_board_page_lists_it_as_a_native_port(phone, monkeypatch):
    from serial.tools import list_ports

    from pokeuds.app import board

    documents, _ = phone
    _radio(documents, "ready", "UDS Bridge 1A2B")
    monkeypatch.setattr(list_ports, "comports", ios.comports)
    [port] = board.ports()
    assert port.device == "socket://127.0.0.1:47821" and port.native


def test_changes_follow_the_radio(phone):
    documents, _ = phone
    before = ios.changes()
    _radio(documents, "ready", "UDS Bridge 1A2B")
    assert ios.changes() != before == ("off", "")


def test_a_board_check_over_the_socket_reads_the_ble_line(phone, monkeypatch):
    """identify() opens the socket:// port as pyserial would, with no USB id to look up."""
    from pokeuds.app import board
    from tests.test_ble import Board

    fake = Board()
    server = socket.create_server(("127.0.0.1", 0))

    def serve():
        conn, _ = server.accept()
        fake.notify = lambda _, data: conn.sendall(bytes(data))
        with conn:
            while data := conn.recv(4096):
                fake.written(data)
    threading.Thread(target=serve, daemon=True).start()
    identity = board.identify(f"socket://127.0.0.1:{server.getsockname()[1]}")
    server.close()
    assert identity.build == "ble" and board.advice(identity) == ""
    assert "Bluetooth" in board.describe(identity)


def test_open_url_and_keep_awake_ask_main_m(phone):
    _, control = phone
    ios.open_url("https://example.org/x")
    ios.keep_awake(True)
    ios.keep_awake(False)
    assert control.requests == ["open https://example.org/x", "awake 1", "awake 0"]


def test_picked_files_outlive_tmp(phone, tmp_path):
    import asyncio

    documents, control = phone
    picked = tmp_path / "tmp-inbox"
    picked.mkdir()
    (picked / "keys.txt").write_text("k", encoding="utf-8")
    (picked / "mon.pk7").write_bytes(b"\0" * 232)
    control.replies["pick"] = [str(picked / "keys.txt"), str(picked / "mon.pk7")]
    files = asyncio.run(ios.Picker().pick_files(allow_multiple=True, allowed_extensions=["pk7"]))
    assert [f.name for f in files] == ["mon.pk7"] and files[0].size == 232
    assert control.requests == ["pick 1"]
    assert str(documents / "data" / "picked") in files[0].path and os.path.isfile(files[0].path)
    assert not (picked / "mon.pk7").exists()


def test_save_with_bytes_goes_to_the_export_sheet(phone):
    import asyncio

    documents, control = phone
    path = asyncio.run(ios.Picker().save_file(file_name="box.pk7", src_bytes=b"abc"))
    assert open(path, "rb").read() == b"abc" and path.startswith(str(documents / "outbox"))
    assert control.requests == ["save " + path]


def test_save_without_bytes_exports_once_written(phone):
    documents, control = phone
    path = os.path.join(ios._outbox(), "later.txt")
    with open(path, "w", encoding="utf-8") as f:
        f.write("done")
    ios._export_when_written(path, settle=0.1, limit=5)
    assert control.requests == ["save " + path]


def test_a_folder_is_shared_as_a_zip(phone, tmp_path):
    import zipfile

    _, control = phone
    folder = tmp_path / "received"
    folder.mkdir()
    (folder / "a.pk7").write_bytes(b"x")
    ios.share_folder(str(folder))
    [request] = control.requests
    archive = request.removeprefix("save ")
    assert archive.endswith("received.zip") and zipfile.ZipFile(archive).namelist() == ["a.pk7"]


def test_paths_move_to_the_new_container(phone, monkeypatch, tmp_path):
    documents = "/var/mobile/Containers/Data/Application/NEW-ID/Documents"
    monkeypatch.setenv("POKEUDS_IOS_DOCUMENTS", documents)
    old = "/var/mobile/Containers/Data/Application/OLD-ID/Documents/received"
    assert ios.rebase(old) == "/var/mobile/Containers/Data/Application/NEW-ID/Documents/received"
    assert ios.rebase("/private" + old) == ios.rebase(old)
    assert ios.rebase("relative/path") == "relative/path" and ios.rebase(3) == 3


def test_settings_load_rebases_saved_paths(phone, monkeypatch, tmp_path):
    from pokeuds.app.settings import Settings

    data = tmp_path / "data"
    monkeypatch.setenv("POKEUDS_DATA", str(data))
    monkeypatch.setenv("POKEUDS_IOS_DOCUMENTS", "/var/mobile/Containers/Data/Application/NEW/Documents")
    data.mkdir()
    old = "/var/mobile/Containers/Data/Application/OLD/Documents/received"
    Settings.path().write_text(json.dumps({"output": old}), encoding="utf-8")
    assert Settings.load().output == "/var/mobile/Containers/Data/Application/NEW/Documents/received"


# -- the pages -----------------------------------------------------------------------------------------------------


@pytest.mark.parametrize("state", ["off", "denied", "scanning", "connecting"])
def test_the_board_page_says_what_bluetooth_is_doing(phone, monkeypatch, tmp_path, state):
    pytest.importorskip("flet")
    from gui import theme as t
    from gui.app import App
    from gui.views.board import BoardView
    from gui.views.plugins import PluginsView
    from pokeuds.app import board
    from pokeuds.app.settings import Settings

    documents, _ = phone
    monkeypatch.setattr(t, "compact", True)
    monkeypatch.setattr(board, "ports", lambda: [])
    _radio(documents, state)
    app = App(None, Settings(output=str(tmp_path / "received")))
    text = _texts(BoardView(app).control())
    assert "2.1-ble" in text and "Install 2.1" not in text
    assert {"off": "Turn Bluetooth on", "denied": "Allow Bluetooth", "scanning": "Looking for your board",
            "connecting": "Connecting..."}[state] in text
    assert PluginsView(app).control() is not None


def test_a_connected_board_offers_no_install(phone, monkeypatch, tmp_path):
    pytest.importorskip("flet")
    from gui.app import App
    from gui.views.board import BoardView
    from pokeuds.app import board
    from pokeuds.app.settings import Settings

    monkeypatch.setattr(board, "ports", lambda: [board.Port("socket://127.0.0.1:47821", "ESP32 native USB", True)])
    app = App(None, Settings(output=str(tmp_path / "received")))
    text = _texts(BoardView(app).control())
    assert "Use for trades" in text and "Install" not in text.replace("Install it once", "")


def _texts(control) -> str:
    seen, out = set(), []

    def walk(c):
        if c is None or id(c) in seen:
            return
        seen.add(id(c))
        for attr in ("value", "text", "content", "controls", "label"):
            v = getattr(c, attr, None)
            if isinstance(v, str):
                out.append(v)
            elif isinstance(v, list):
                for x in v:
                    walk(x)
            elif v is not None and hasattr(v, "__dict__"):
                walk(v)
    walk(control)
    return "\n".join(out)


# -- PKHeX as a library --------------------------------------------------------------------------------------------


def test_the_framework_is_a_library():
    from pokeuds import pkhex

    assert pkhex.is_library("/x/PokeUDS.app/Frameworks/pokeuds_pkhex.framework/pokeuds_pkhex")
    assert pkhex.is_library("/build/libpokeuds_pkhex.dylib")
    assert not pkhex.is_library("/build/pokeuds-pkhex") and not pkhex.is_library("C:/x/pokeuds-pkhex.exe")


def test_a_library_helper_answers_on_a_thread(monkeypatch, tmp_path):
    """Library.cs's loop stood in for: read request lines from one descriptor, answer on the other, end at EOF."""
    import ctypes

    from pokeuds import pkhex

    def serve(requests, replies):
        with os.fdopen(requests, "r", encoding="utf-8") as inp, os.fdopen(replies, "w", encoding="utf-8") as out:
            for line in inp:
                ask = json.loads(line)
                out.write(json.dumps({"ok": True, "id": ask["id"], "pkhex": "26.01.01"}) + "\n")
                out.flush()

    class Lib:
        pokeuds_pkhex_serve = staticmethod(serve)

    monkeypatch.setattr(ctypes, "CDLL", lambda path: Lib())
    helper = pkhex.Helper(tmp_path.as_posix() + "/pokeuds_pkhex.framework/pokeuds_pkhex")   # an iOS path
    assert isinstance(helper.proc, pkhex._Library)
    assert helper.ping() == "26.01.01" and helper.ping() == "26.01.01"
    assert helper.proc.poll() is None
    helper.proc.stdin.close()
    assert helper.proc.wait(5) == 0 and helper.proc.poll() == 0


def test_the_desktop_offers_the_bluetooth_line_except_on_the_s2(monkeypatch, tmp_path):
    pytest.importorskip("flet")
    from gui.app import App
    from gui.views.board import BoardView
    from pokeuds.app import board
    from pokeuds.app.settings import Settings

    monkeypatch.delenv("POKEUDS_PLATFORM", raising=False)
    monkeypatch.setenv("POKEUDS_DATA", str(tmp_path / "data"))
    monkeypatch.setattr(board, "ports", lambda: [board.Port("COM3", "ESP32 native USB (S3, C3 or C6)", True),
                                                 board.Port("COM4", "ESP32-S2 native USB CDC", True, chip="ESP32-S2")])
    app = App(None, Settings(output=str(tmp_path / "received")))
    text = _texts(BoardView(app).control())
    assert text.count("Install 2.1-ble (Bluetooth, for iPhone)") == 1
