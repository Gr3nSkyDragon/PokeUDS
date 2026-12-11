"""The app on Android (examples/android): the ESP32's USB link as a serial port, so the radio, the Board page and
esptool reach it unchanged, and the Android calls that stand in for a desktop's pickers and browser.

Everything here needs Chaquopy's ``java`` module; nothing imports it off Android. Adapted from pokeldn's
``pokeldn/app/android.py`` (Decryptu/pokeldn, AGPL-3.0).
"""

from __future__ import annotations

import os
import sys
import time

PORT = "android://board"
PLATFORM_ENV = "POKEUDS_PLATFORM"


def active() -> bool:
    return os.environ.get(PLATFORM_ENV) == "android"


def bridge():
    from java import jclass

    return jclass("org.pokeuds.app.Bridge")


def _serial_class():
    """pyserial's Serial over UsbStream.java, made on first use so that importing this module needs no pyserial."""
    from serial.serialutil import PortNotOpenError, SerialBase, SerialException, Timeout

    class Serial(SerialBase):
        """``serial.Serial(PORT)`` and ``serial_for_url(PORT)`` on a phone: the one board on its USB port."""

        def open(self):
            if self.is_open:
                raise SerialException("Port is already open.")
            if self._port != PORT:
                raise SerialException(f"Only {PORT} exists on this phone, not {self._port!r}.")
            # A reset into the ROM loader re-enumerates native USB (esptool reopens the port): wait for it.
            deadline = time.monotonic() + 10
            while True:
                try:
                    self._usb = bridge().open()
                    break
                except Exception as error:
                    if time.monotonic() > deadline:
                        raise SerialException(str(error)) from error
                    time.sleep(0.25)
            self.is_open = True
            self._reconfigure_port()
            self._update_dtr_state()

        def close(self):
            if self.is_open:
                self.is_open = False
                self._usb.close()

        def from_url(self, url):
            return url

        def _reconfigure_port(self):
            if self.is_open:
                self._usb.setBaud(int(self._baudrate))

        def _update_dtr_state(self):
            if self.is_open:
                self._usb.setLines(bool(self._dtr_state), bool(self._rts_state))

        _update_rts_state = _update_dtr_state

        def _set_lines(self, dtr, rts):
            self._dtr_state, self._rts_state = bool(dtr), bool(rts)
            self._update_dtr_state()

        def _update_break_state(self):
            pass

        @property
        def in_waiting(self):
            if not self.is_open:
                raise PortNotOpenError()
            return int(self._usb.available())

        @property
        def out_waiting(self):
            return 0

        def read(self, size=1):
            if not self.is_open:
                raise PortNotOpenError()
            data = bytearray()
            timeout = Timeout(self._timeout)
            while len(data) < size:
                chunk = bytes(self._usb.read(size - len(data)))   # waits up to 20 ms for a USB transfer
                data += chunk
                if self._usb.isClosed() and not chunk:
                    raise SerialException("The board's USB link closed.")
                if timeout.expired():
                    break
            return bytes(data)

        def write(self, data):
            if not self.is_open:
                raise PortNotOpenError()
            data = bytes(data)
            self._usb.write(data)
            return len(data)

        def flush(self):
            pass

        def reset_input_buffer(self):
            if self.is_open:
                while self._usb.available():
                    self._usb.read(65536)

        def reset_output_buffer(self):
            pass

        @property
        def cts(self):
            return True

        @property
        def dsr(self):
            return True

        @property
        def ri(self):
            return False

        @property
        def cd(self):
            return True

    return Serial


class _Port:
    """A ListPortInfo for the board: the fields pokeuds.radio.esp32 and pokeuds.app.board read."""

    def __init__(self):
        b = bridge()
        self.device = PORT
        self.vid, self.pid = int(b.deviceVendorId()), int(b.deviceProductId())
        self.serial_number = ""
        self.description = self.product = str(b.deviceName())
        self.manufacturer = "Espressif" if self.vid == 0x303A else "Silicon Labs"
        self.hwid, self.location, self.interface = f"USB VID:PID={self.vid:04X}:{self.pid:04X}", "", ""

    def __getitem__(self, index):
        return (self.device, self.description, self.hwid)[index]


def comports(include_links=False):
    return [_Port()] if usb_state() == "ready" else []


def install() -> None:
    """Before anything imports serial.tools.list_ports: pyserial has no port list for Android, and esptool resets a
    board through calls a phone's USB port has no file descriptor for."""
    import types

    import serial

    Serial = _serial_class()
    posix = types.ModuleType("serial.tools.list_ports_posix")
    posix.comports = comports
    sys.modules["serial.tools.list_ports_posix"] = posix
    serial.Serial = Serial
    protocol = types.ModuleType("pokeuds_android_serial.protocol_android")
    protocol.Serial = Serial
    sys.modules["pokeuds_android_serial"] = types.ModuleType("pokeuds_android_serial")
    sys.modules["pokeuds_android_serial.protocol_android"] = protocol
    serial.protocol_handler_packages.append("pokeuds_android_serial")
    try:
        import esp_pylib.serial_ports as serial_ports
        import esp_pylib.serial_reset as serial_reset
    except ImportError:          # an esptool without esp_pylib: nothing to patch
        return
    # esp_pylib refuses a URL port's ids; without them esptool resets a native USB chip the classic way and never
    # reaches its loader.
    lookup = serial_ports.get_port_vid_pid
    serial_ports.get_port_vid_pid = lambda name: (
        (int(bridge().deviceVendorId()), int(bridge().deviceProductId())) if name == PORT else lookup(name))
    if "esptool.loader" in sys.modules:
        sys.modules["esptool.loader"].get_port_vid_pid = serial_ports.get_port_vid_pid
    # A CP210x board's reset writes both lines with ioctl on fileno(), which this port has none of.
    atomic = serial_reset.set_dtr_rts
    serial_reset.set_dtr_rts = lambda port, dtr=False, rts=False: (
        port._set_lines(dtr, rts) if isinstance(port, Serial) else atomic(port, dtr, rts))


def usb_state() -> str:
    """missing, bridge, permission, denied or ready (Bridge.usbState)."""
    return str(bridge().usbState())


def manufacturer() -> str:
    """The phone's maker, lower case (some hide their USB host switch under "OTG" in Settings)."""
    from java import jclass

    return str(jclass("android.os.Build").MANUFACTURER or "").lower()


def ask_permission() -> None:
    bridge().askPermission()


def open_settings() -> None:
    bridge().openSettings()


def open_url(url: str) -> None:
    bridge().openUrl(url)


def keep_awake(on: bool) -> None:
    bridge().keepAwake(on)


def changes() -> int:
    """Bumped by every plug, unplug, USB prompt answer and return to the app: re-read the board when it moves."""
    return int(bridge().changes())


def share(path: str, kind: str = "") -> None:
    bridge().share(path, kind)


class PickedFile:
    def __init__(self, path: str):
        self.path, self.name, self.size = path, os.path.basename(path), os.path.getsize(path)


def _outbox() -> str:
    import tempfile

    folder = os.path.join(os.environ.get("HOME", tempfile.gettempdir()), "outbox")
    os.makedirs(folder, exist_ok=True)
    return folder


class Picker:
    """flet.FilePicker's calls on Android's own pickers: in a web view Flet's picker returns no paths."""

    async def pick_files(self, allow_multiple: bool = False, allowed_extensions=None, **_):
        import asyncio

        paths = await asyncio.to_thread(lambda: list(bridge().pickFiles(bool(allow_multiple))))
        files = [PickedFile(str(p)) for p in paths]
        if allowed_extensions:
            wanted = {e.lower().lstrip(".") for e in allowed_extensions}
            files = [f for f in files if f.name.rsplit(".", 1)[-1].lower() in wanted] or files
        return files

    async def save_file(self, file_name: str = "", src_bytes: bytes | None = None, **_):
        """The place is chosen first. With ``src_bytes`` they are written there; otherwise the caller writes the
        returned path, which is copied there once it stops changing."""
        import asyncio
        import tempfile
        import threading

        uri = await asyncio.to_thread(lambda: str(bridge().createDocument(file_name or "file")))
        if not uri:
            return None
        path = os.path.join(tempfile.mkdtemp(dir=_outbox()), file_name or "file")
        if src_bytes is not None:
            with open(path, "wb") as f:
                f.write(src_bytes)
            await asyncio.to_thread(lambda: bridge().copyToDocument(path, uri))
            return path
        threading.Thread(target=_deliver, args=(path, uri), daemon=True).start()
        return path

    async def get_directory_path(self, initial_directory: str = "", **_):
        return initial_directory or None


def _deliver(path: str, uri: str, settle: float = 1.0, limit: float = 600.0) -> None:
    """Copies ``path`` to the chosen document once its size has held for ``settle`` seconds."""
    deadline, seen, since = time.monotonic() + limit, None, time.monotonic()
    while time.monotonic() < deadline:
        try:
            now = os.stat(path).st_size, os.stat(path).st_mtime
        except OSError:
            now = None
        if now != seen:
            seen, since = now, time.monotonic()
        elif now is not None and time.monotonic() - since >= settle:
            bridge().copyToDocument(path, uri)
            return
        time.sleep(0.2)


def share_folder(path: str) -> None:
    """Zips ``path`` into the outbox and hands the archive to Android's share sheet (Files, Drive, a messenger)."""
    import shutil
    import tempfile

    name = os.path.basename(os.path.normpath(path)) or "pokeuds"
    archive = shutil.make_archive(os.path.join(tempfile.mkdtemp(dir=_outbox()), name), "zip", path)
    share(archive, "application/zip")
