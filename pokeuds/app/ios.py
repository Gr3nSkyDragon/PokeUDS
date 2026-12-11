"""The app on iOS (examples/ios): the board over Bluetooth, which the app's own code (main.m) carries on a local
socket, listed as the one serial port so the Board page and the runs reach it unchanged; and iOS's document picker,
export sheet and browser, asked over a second local socket. After pokeldn's pokeldn/app/ios.py (AGPL-3.0).

The board runs the Bluetooth firmware (2.1-ble, ``pokeuds.radio.ble``); an iPhone app cannot open a USB serial
device, so the board needs USB only for power.
"""

from __future__ import annotations

import os
import sys

VID, PID = 0x303A, 0x1001        # listed as a native USB port: the firmware speaks the same stream over Bluetooth
CONTROL = ("127.0.0.1", 47822)   # main.m FileBridge: one request line, one reply
CONTAINER = "/var/mobile/Containers/Data/Application/"


def active() -> bool:
    return os.environ.get("POKEUDS_PLATFORM") == "ios"


def port() -> str:
    """The board's stream as pyserial opens it: ``socket://127.0.0.1:47821`` (main.m RadioBridge)."""
    return os.environ.get("POKEUDS_IOS_RADIO", "")


def documents() -> str:
    return os.environ.get("POKEUDS_IOS_DOCUMENTS", "")


def radio_state() -> str:
    """What main.m last wrote to Documents/.radio: off (Bluetooth off), denied (no Bluetooth permission), scanning
    (no board in range yet), connecting, or ready (a board connected and subscribed)."""
    try:
        with open(os.path.join(documents(), ".radio"), encoding="utf-8") as f:
            return f.read().strip() or "off"
    except OSError:
        return "off"


def radio_name() -> str:
    """The board's Bluetooth name while one is connected ("UDS Bridge 1A2B")."""
    try:
        with open(os.path.join(documents(), ".radio-name"), encoding="utf-8") as f:
            return f.read().strip()
    except OSError:
        return ""


def changes() -> tuple[str, str]:
    """Changes when Bluetooth turns on or off or a board comes or goes (the GUI redraws on a change)."""
    return radio_state(), radio_name()


def rebase(value):
    """A path saved under an earlier install's data container, moved to this one: iOS gives the app a new container
    path on every install and update, and refuses the old one."""
    import posixpath

    home = documents()
    for prefix in (CONTAINER, "/private" + CONTAINER):
        if isinstance(value, str) and value.startswith(prefix) and home:
            current = posixpath.dirname(home)        # the container: Documents' parent
            rest = value[len(prefix):].split("/", 1)
            return posixpath.join(current, rest[1]) if len(rest) == 2 else current
    return value


class _Port:
    """A ListPortInfo for the board, with the fields the Board page and the radio read."""

    def __init__(self):
        self.device, self.vid, self.pid = port(), VID, PID
        self.description = self.product = radio_name() or "Bluetooth board"
        self.serial_number = ""
        self.manufacturer, self.hwid, self.location, self.interface = "Espressif", "BLE", "", ""

    def __getitem__(self, index):
        return (self.device, self.description, self.hwid)[index]


def comports(include_links=False):
    return [_Port()] if radio_state() == "ready" else []


def install() -> None:
    """Before anything imports serial.tools.list_ports: pyserial has no port list for iOS."""
    import types

    posix = types.ModuleType("serial.tools.list_ports_posix")
    posix.comports = comports
    sys.modules["serial.tools.list_ports_posix"] = posix


def _ask(request: str) -> list[str]:
    import socket

    with socket.create_connection(CONTROL) as s:
        s.sendall(request.encode() + b"\n")
        reply = b""
        while not reply.endswith(b"\n"):
            chunk = s.recv(4096)
            if not chunk:
                break
            reply += chunk
    return [line for line in reply.decode().strip().split("\n") if line]


def open_url(url: str) -> None:
    """In Safari, over the app."""
    _ask("open " + url)


def keep_awake(on: bool) -> None:
    """The screen stays on while a run holds the board (main.m turns the idle timer off for the whole app too)."""
    _ask("awake " + ("1" if on else "0"))


def _outbox() -> str:
    import tempfile

    outbox = os.path.join(os.environ.get("HOME", tempfile.gettempdir()), "outbox")
    os.makedirs(outbox, exist_ok=True)
    return outbox


class PickedFile:
    def __init__(self, path: str):
        self.path, self.name, self.size = path, os.path.basename(path), os.path.getsize(path)


def _keep(path: str) -> str:
    """The picker's copy sits in tmp, which iOS empties: a setting such as aes_keys.txt must outlive it."""
    import shutil
    import tempfile

    from .settings import data_dir

    picked = data_dir() / "picked"
    picked.mkdir(parents=True, exist_ok=True)
    kept = os.path.join(tempfile.mkdtemp(dir=picked), os.path.basename(path))
    shutil.move(path, kept)
    return kept


class Picker:
    """flet.FilePicker's calls on iOS's document picker: in a web view Flet's picker returns no paths."""

    async def pick_files(self, allow_multiple: bool = False, allowed_extensions=None, **_):
        import asyncio

        paths = await asyncio.to_thread(_ask, f"pick {int(bool(allow_multiple))}")
        files = [PickedFile(_keep(p)) for p in paths]
        if allowed_extensions:
            wanted = {e.lower().lstrip(".") for e in allowed_extensions}
            files = [f for f in files if f.name.rsplit(".", 1)[-1].lower() in wanted] or files
        return files

    async def save_file(self, file_name: str = "", src_bytes: bytes | None = None, **_):
        """A path in the app's outbox. With ``src_bytes`` they are written there and the export sheet asks where
        they go; otherwise the caller writes the path, and the sheet comes up once it stops changing."""
        import tempfile
        import threading

        path = os.path.join(tempfile.mkdtemp(dir=_outbox()), file_name or "file")
        if src_bytes is not None:
            with open(path, "wb") as f:
                f.write(src_bytes)
            import asyncio

            await asyncio.to_thread(_ask, "save " + path)
            return path
        threading.Thread(target=_export_when_written, args=(path,), daemon=True).start()
        return path

    async def get_directory_path(self, initial_directory: str = "", **_):
        return initial_directory or None


def _export_when_written(path: str, settle: float = 1.0, limit: float = 600.0) -> None:
    import time

    deadline, seen, since = time.monotonic() + limit, None, time.monotonic()
    while time.monotonic() < deadline:
        try:
            now = os.stat(path).st_size, os.stat(path).st_mtime
        except OSError:
            now = None
        if now != seen:
            seen, since = now, time.monotonic()
        elif now is not None and time.monotonic() - since >= settle:
            _ask("save " + path)
            return
        time.sleep(0.2)


def share_folder(path: str) -> None:
    """Zips ``path`` into the outbox and offers the archive to the export sheet (Files, iCloud Drive)."""
    import shutil
    import tempfile

    name = os.path.basename(os.path.normpath(path)) or "pokeuds"
    archive = shutil.make_archive(os.path.join(tempfile.mkdtemp(dir=_outbox()), name), "zip", path)
    _ask("save " + archive)
