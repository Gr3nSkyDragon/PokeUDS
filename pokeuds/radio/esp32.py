"""ESP32 radio backend (VC-Adapter ``firmware/esp32-uds-bridge``): an S3, C3 or C6 on its native USB port, an S2
(alpha) on its TinyUSB CDC port, or a classic ESP32 through its board's USB-UART bridge (CP210x, CH340...) at 921600
baud, opened without pulsing DTR and RTS, which such boards wire to the chip's reset (firmware 2.1-uds;
docs/hardware.md).

The board captures and injects raw MPDUs and replays a beacon template on its own timer, so a slow
USB round trip never shows up as a missing beacon. The protocol is in ``esp32_wire``; the
behaviour below follows azahar_uds ``nl80211_monitor.cpp`` (``Esp32Session`` / ``RunEsp32Body``).
"""

from __future__ import annotations

import logging
import queue
import re
import struct
import threading
import time
from collections import deque

from . import ble
from . import esp32_wire as wire
from .base import BoardLinkLost, BoardTimeout, Radio, RxFrame, data_rate, is_group_addressed

log = logging.getLogger(__name__)

# Espressif USB Serial/JTAG, the native USB port of the S3, C3 and C6.
ESPRESSIF_VID = 0x303A
ESPRESSIF_JTAG_PID = 0x1001
# The S2's firmware port (TinyUSB CDC, which pokeldn's S2 image uses too) and its ROM's download mode.
S2_CDC_USB = (ESPRESSIF_VID, 0x4001)
S2_ROM_USB = (ESPRESSIF_VID, 0x0002)
S2_SHARED_SERIAL = "123456"   # TinyUSB's default USB serial number: every S2 board reports it, so it names none
NATIVE_USB = {(ESPRESSIF_VID, ESPRESSIF_JTAG_PID), S2_CDC_USB}
# USB-UART bridges boards put on a UART: the classic ESP32's only way in.
BRIDGES = {(0x10C4, 0xEA60): "CP210x", (0x1A86, 0x7523): "CH340", (0x1A86, 0x55D3): "CH343",
           (0x0403, 0x6001): "FTDI", (0x0403, 0x6010): "FTDI"}
NATIVE_BAUD = 3_000_000   # ignored by native USB
BRIDGE_BAUD = 921_600     # the classic ESP32's UART, from boot (2.0 on)

PING_INTERVAL = 2.0
PONG_TIMEOUT = 8.0
COMMAND_TIMEOUT = 3.0
WIRELESS_COMMAND_TIMEOUT = 10.0   # past the Bluetooth link's 4 s supervision timeout: a board that restarted shows as a lost link
BOARD_LOG_LINES = 6     # the board's last log lines, kept for an error message
OPEN_TIMEOUT = 25.0     # covers firmware 1.8's restart from Switch mode into 3DS mode
UNOPENED_TIMEOUT = 5.0  # a port that never opens (not plugged in, another board's old port, in use): give up sooner
HELLO_WINDOW = 4.0      # HELLOs on one connection before it is reopened
REOPEN_DELAY = 1.0
MIN_FIRMWARE = (1, 7)   # the first 3DS-only image with the screen; 1.8 adds the Switch side


def is_native_radio_port(port) -> bool:
    """Identify native radio candidates without opening a known pokeldn port."""
    usb_id = (port.vid, port.pid)
    # Both S2 runtimes share a USB ID. Keep CDC devices without a product string eligible.
    return usb_id in NATIVE_USB and not (usb_id == S2_CDC_USB and getattr(port, "product", None) == "pokeldn ESP32-S2")


def find_port() -> str | None:
    """The serial port of an attached ESP32: a native USB radio candidate first (S2, S3, C3, C6), else a USB-UART bridge (a
    classic ESP32); None when there is neither."""
    from serial.tools import list_ports

    ports = list(list_ports.comports())
    for port in ports:
        if is_native_radio_port(port):
            return port.device
    for port in ports:
        if (port.vid, port.pid) in BRIDGES:
            return port.device
    return None


def board_ports() -> list[str]:
    """Every attached ESP32's serial port, native USB ones first; [] when pyserial cannot list them."""
    try:
        from serial.tools import list_ports

        ports = list(list_ports.comports())
    except (ImportError, OSError):
        return []
    native = [p.device for p in ports if is_native_radio_port(p)]
    return native + [p.device for p in ports if (p.vid, p.pid) in BRIDGES]


def usb_serial(device: str) -> str:
    """The USB serial number of the port ``device`` ("" when it has none or cannot be listed). The S3, C3 and C6
    give their MAC address there, so it names the board whatever port name the system gives it. An S2's is the same
    on every board, so it is taken as none."""
    try:
        from serial.tools import list_ports

        port = next((p for p in list_ports.comports() if p.device == device), None)
    except (ImportError, OSError):
        return ""
    serial = (getattr(port, "serial_number", None) or "") if port else ""
    if (port and (port.vid, port.pid) == S2_CDC_USB) and serial == S2_SHARED_SERIAL:
        return ""
    return serial


def find_again(name: str, serial: str) -> str | None:
    """Where the board that was on ``name`` is now, after it restarted (a board with the Switch side does on the first
    HELLO): ``name`` while that port is there, else the port with the board's USB ``serial`` number, since macOS (and
    sometimes Linux) can bring it back under another name (/dev/cu.usbmodem1101, then ...1103). None while it is not
    back yet. Never another board: with no serial number to match, a missing port stays missing."""
    try:
        from serial.tools import list_ports

        ports = list(list_ports.comports())
    except (ImportError, OSError):
        return None
    if any(p.device == name for p in ports):
        return name
    if serial:
        for p in ports:
            if getattr(p, "serial_number", None) == serial:
                return p.device
    return None


def unopened(name: str) -> str:
    """Why ``name`` could not be opened, naming the boards that are attached when it is not one of them."""
    attached = board_ports()
    if name in attached:
        return f"Could not open {name}. Is another program (Azahar, a serial monitor, esptool) using it?"
    if attached:
        return (f"No board on {name}: it is not connected. An ESP32 is on {', '.join(attached)}: choose it on the "
                f"Board page (Check, or Use for trades), or pass --port {attached[0]}.")
    return f"No board on {name}: it is not connected. Plug the board in by its USB port, then check it on the Board page."


def port_usb_id(device: str) -> tuple[int | None, int | None] | None:
    """The USB (vid, pid) of the port ``device``; None when it is not there or ports cannot be listed."""
    try:
        from serial.tools import list_ports

        return next(((p.vid, p.pid) for p in list_ports.comports() if p.device == device), None)
    except (ImportError, OSError):
        return None


def is_bridge(device: str) -> bool:
    """Whether ``device`` is a USB-UART bridge (a classic ESP32's port) rather than a chip's native USB."""
    return port_usb_id(device) in BRIDGES


def open_serial(name: str, baud: int, bridge: bool):
    """The port, opened. A bridge's DTR and RTS drive the board's EN and GPIO0 (auto-reset): they are set low before
    the port opens, so opening it never resets the board."""
    import serial

    if not bridge:
        return serial.Serial(name, baud, timeout=0.02, write_timeout=1.0)
    port = serial.Serial(None, baud, timeout=0.02, write_timeout=1.0)
    port.dtr = False
    port.rts = False
    port.port = name
    port.open()
    return port


class Esp32Radio(Radio):
    def __init__(self, port: str | None = None, baud: int | None = None) -> None:
        self.port_name = port
        self.baud = baud               # None: the native USB's or the bridge's, by the port found
        self.serial = None
        self.hello: bytes | None = None
        self.firmware = "?"
        self.factory_mac = b""
        self.version = (0, 0)
        self.features = 0
        self.features2 = 0             # HELLO_ACK's 11th byte (2.1-ble on)
        self._decoder = wire.Decoder()
        self._rx: queue.Queue[RxFrame] = queue.Queue(maxsize=4096)
        self._wmb_want: queue.Queue[int] = queue.Queue(maxsize=4096)
        self._wmb_state: queue.Queue[dict] = queue.Queue(maxsize=4096)
        # Diagnostic: every frame the board took while hosting (WMB_RX), oldest first, capped. The
        # handshake log is read from here; nothing else depends on it.
        self.wmb_rx: list[dict] = []
        self.wmb_state: dict = {}
        self._write_lock = threading.Lock()
        self._status = threading.Condition()
        self._status_results: dict[int, int] = {}
        self._awaiting: set[int] = set()  # Only commands we wait on; TX_FRAME statuses are ignored.
        self._hello_event = threading.Event()
        self._seq = 1
        self._last_pong = time.monotonic()
        self._pings: dict[int, float] = {}     # seq: when that ping was sent
        self._answered_ping = 0.0              # when the newest ping with an answer was sent
        self.board_log: deque[str] = deque(maxlen=BOARD_LOG_LINES)
        self._stop = threading.Event()
        self._reader: threading.Thread | None = None
        self._link_lost: str | None = None    # why the reader stopped, when it was not told to: commands fail on it at once
        self._beacon: bytes | None = None

    # -- link ---------------------------------------------------------------------------------

    def open(self) -> None:
        """Connect and say HELLO until the firmware answers.

        Opening the native USB port can reset the chip, and firmware with the Switch side (2.1-ldn,
        2.0-uds, 1.8) boots in Switch mode until a HELLO restarts it in 3DS mode: the port then drops
        and comes back, on macOS (and sometimes Linux) under another name. So a lost port is closed,
        found again by the board's USB serial number (``find_again``) and reopened, and HELLO is
        repeated, until OPEN_TIMEOUT. 2.1-uds has no Switch side and never restarts.
        """
        import serial

        auto = not self.port_name
        name = self.port_name or find_port()
        if not name:
            raise RuntimeError(
                "No ESP32 found. Connect an S2, S3, C3 or C6 board's native USB port (Espressif USB CDC or Serial/JTAG, "
                "303A:4001 or 303A:1001), or a classic ESP32 board's USB port (its CP210x or CH340), or pass --port.")
        wireless = ble.is_ble(name) or "://" in name     # Bluetooth (ble.py), or a URL: the iOS app's Bluetooth socket
        serial_number = "" if wireless else usb_serial(name)   # read while the port is there: after a restart its name may change
        began = time.monotonic()
        deadline = began + OPEN_TIMEOUT
        restarted = opened = False
        while True:
            try:
                if ble.is_ble(name):
                    port = ble.BleSerial(ble.target(name))
                    name = port.port          # the board found, so a reconnection finds the same one
                    self._attach(port)
                elif "://" in name:
                    self._attach(serial.serial_for_url(name, timeout=0.02, write_timeout=1.0))
                else:
                    usb_id = port_usb_id(name)
                    bridge = usb_id in BRIDGES
                    default_baud = BRIDGE_BAUD if bridge else NATIVE_BAUD
                    if usb_id == S2_CDC_USB:
                        default_baud = 115200  # CDC line coding only; the S2 sends at USB speed.
                    baud = self.baud or default_baud
                    self._attach(open_serial(name, baud, bridge))
                opened = True
                if self._say_hello(min(deadline, time.monotonic() + HELLO_WINDOW)):
                    break
            except (OSError, serial.SerialException) as exc:   # The port went away under us.
                log.debug("ESP32 on %s: %s", name, exc)
                if wireless and not opened:
                    raise RuntimeError(str(exc)) from exc        # no board in range: says so itself
            lost = self._reader is not None and not self._reader.is_alive()
            self._detach()
            # The long wait is for a board that answered the port and then restarted (1.8); a port that has never
            # opened is not coming back by itself, so say why soon rather than retrying it for OPEN_TIMEOUT.
            if not opened and time.monotonic() - began >= UNOPENED_TIMEOUT:
                raise RuntimeError(unopened(name))
            if time.monotonic() >= deadline and wireless:
                raise RuntimeError(f"{name} connected but did not answer. Is its firmware the Bluetooth line (2.1-ble)?")
            if time.monotonic() >= deadline:
                raise RuntimeError(
                    f"Something is on {name} but it did not answer. Is the esp32-uds-bridge firmware flashed? "
                    "Install it on the Board page (or with `pokeuds board flash`). If it is, unplug the board and "
                    "plug it back in.")
            if lost and not restarted:
                restarted = True
                log.info("ESP32 on %s dropped its port; waiting for it", name)
            time.sleep(REOPEN_DELAY)
            found = None if wireless else find_again(name, serial_number) or (find_port() if auto else None)
            if found and found != name:
                log.info("ESP32 came back on %s (was %s)", found, name)
                name = found
                serial_number = serial_number or usb_serial(name)
        self.port_name = name
        ack = self.hello or b""
        if len(ack) >= 3:
            self.firmware = f"{ack[1]}.{ack[2]} (protocol {ack[0]})"
            self.version = (ack[1], ack[2])
        if len(ack) >= 9:
            self.factory_mac = ack[3:9]
        self.features = ack[9] if len(ack) >= 10 else 0
        self.features2 = ack[10] if len(ack) >= 11 else 0
        if self.features & wire.FEATURE_LINK_PORT:
            self.firmware += ", VC-Adapter board build"
        elif self.features2 & wire.FEATURE2_BLE:
            self.firmware += ", Bluetooth line"
        elif self.features & wire.FEATURE_NO_SWITCH:
            self.firmware += ", 3DS side only"
        log.info("ESP32 on %s, firmware %s", name, self.firmware)
        if self.version < MIN_FIRMWARE:
            log.warning("firmware %d.%d is older than %d.%d, which PokeUDS is tested with; update it on the Board page",
                        *self.version, *MIN_FIRMWARE)
        from .. import screen

        screen.attach(self)        # the screen's style (Settings, "Board screen"): pokeldn's animations or the classic ones

    def _attach(self, port) -> None:
        self.serial = port
        self._link_lost = None
        self._last_pong = time.monotonic()    # pings start with this connection
        self._stop.clear()
        self._decoder = wire.Decoder()
        self._hello_event.clear()
        self._reader = threading.Thread(target=self._read_loop, name="esp32-rx", daemon=True)
        self._reader.start()

    def _say_hello(self, until: float) -> bool:
        while time.monotonic() < until and self._reader.is_alive():
            self._send(wire.Type.HELLO)
            if self._hello_event.wait(0.5):
                return True
        return False

    def _detach(self) -> None:
        self._stop.set()
        if self._reader is not None:
            self._reader.join(timeout=1.0)
            self._reader = None
        if self.serial is not None:
            try:
                self.serial.close()
            except Exception:
                pass
            self.serial = None

    def describe(self) -> str:
        return f"ESP32 on {self.port_name}, firmware {self.firmware}"

    def display(self, payload: bytes) -> None:
        """One DISPLAY command for the board's screen (``pokeuds.screen`` builds them). Fire and forget: the board's
        STATUS is not waited for, and firmware without FEATURE_DISPLAY is never sent one."""
        if self.features & wire.FEATURE_DISPLAY:
            self._send(wire.Type.DISPLAY, payload)

    def _send(self, type_: int, payload: bytes = b"", flags: int = 0, *, await_status: bool = False) -> int:
        if self.serial is None:
            raise RuntimeError("ESP32 is not open")
        with self._write_lock:
            seq = self._seq
            self._seq = (self._seq + 1) & 0xFF or 1
            if await_status:  # Registered before the write so a fast reply is not dropped.
                with self._status:
                    self._awaiting.add(seq)
            self.serial.write(wire.encode(type_, seq, flags, payload))
        return seq

    def _command(self, type_: int, payload: bytes = b"", timeout: float | None = None) -> int:
        name = wire.Type(type_).name
        if self._link_lost is not None:
            raise BoardLinkLost(self._lost_message(name))
        try:
            seq = self._send(type_, payload, await_status=True)
        except (OSError, RuntimeError) as exc:     # the write itself failed: the link is gone (pyserial's errors are OSErrors)
            raise BoardLinkLost(self._lost_message(name, str(exc))) from exc
        sent = time.monotonic()
        if timeout is None:
            timeout = WIRELESS_COMMAND_TIMEOUT if self._wireless() else COMMAND_TIMEOUT
        deadline = sent + timeout
        with self._status:
            try:
                while seq not in self._status_results:
                    # The reader stopped (the link went): no answer can come, so say why now, not after the timeout.
                    if self._link_lost is not None:
                        raise BoardLinkLost(self._lost_message(name))
                    remaining = deadline - time.monotonic()
                    if remaining <= 0:
                        raise BoardTimeout(self._timeout_message(name, sent, timeout))
                    self._status.wait(remaining)
                result = self._status_results.pop(seq)
            finally:
                self._awaiting.discard(seq)
        if result != 0:
            log.warning("ESP32 %s returned %d", wire.Type(type_).name, result)
        return result

    def _wireless(self) -> bool:
        name = self.port_name or ""
        return ble.is_ble(name) or "://" in name

    def _lost_message(self, command: str, why: str | None = None) -> str:
        why = why or self._link_lost or "the connection closed"
        if self._wireless():
            hint = ("The board dropped the Bluetooth connection or restarted. A board on the Bluetooth firmware may do "
                    "this as its Wi-Fi radio starts (the two share one antenna); keep the phone close and try again, "
                    "and if it keeps happening, watch the board's serial output (115200 baud) over USB during a run.")
        else:
            hint = "The board was unplugged or restarted. Check the cable and try again."
        return f"Lost the connection to the ESP32 board while waiting for {command} ({why}). {hint}{self._log_message()}"

    def _timeout_message(self, command: str, sent: float, timeout: float) -> str:
        # Only a ping sent after the command says anything about the board now: an older one's answer may still arrive.
        state = ("it still answers pings" if self._answered_ping > sent
                 else "it has not answered a ping since either, so it may have hung or restarted")
        return f"The ESP32 board did not answer {command} within {timeout:.0f} s; {state}.{self._log_message()}"

    def _log_message(self) -> str:
        """The board's last log lines (its reset reason, free memory, how far Wi-Fi's start got), for a report."""
        lines = list(self.board_log)
        return "\nThe board's last log lines:\n  " + "\n  ".join(lines) if lines else ""

    def wait_for_log(self, text: str, timeout: float) -> str:
        """The board's newest log line with ``text`` in it, waited for up to ``timeout``; "" when none came."""
        deadline = time.monotonic() + timeout
        while True:
            for line in reversed(list(self.board_log)):
                if text in line:
                    return line
            if time.monotonic() >= deadline:
                return ""
            time.sleep(0.02)

    def _lose_link(self, why: str) -> None:
        """The reader is stopping on its own: remember why, and wake every command waiting for an answer."""
        log.error("ESP32 link lost: %s", why)
        with self._status:
            self._link_lost = why
            self._status.notify_all()

    def _read_loop(self) -> None:
        next_ping = time.monotonic()
        warned = False
        while not self._stop.is_set():
            try:
                # What has come, or the first byte that does: read(16384) came back only once its 20 ms had passed, so every
                # answer from the board reached PokeUDS up to 20 ms late.
                data = self.serial.read(max(1, getattr(self.serial, "in_waiting", 0)))
            except Exception as exc:  # Unplugged, or the Bluetooth link (or the iOS app's socket for it) closed.
                if not self._stop.is_set():
                    self._lose_link(str(exc) or type(exc).__name__)
                break
            if data:
                for frame in self._decoder.feed(data):
                    self._dispatch(frame)
            now = time.monotonic()
            if self._hello_event.is_set() and now >= next_ping:
                next_ping = now + PING_INTERVAL
                try:
                    self._pings[self._send(wire.Type.PING, b"\x01\x02\x03\x04")] = now
                except Exception as exc:
                    if not self._stop.is_set():
                        self._lose_link(f"could not write to it: {exc}")
                    break
                silent = now - self._last_pong > PONG_TIMEOUT
                if silent and not warned:           # once, not every ping from then on
                    log.error("ESP32 stopped answering pings")
                warned = silent

    def _dispatch(self, frame: wire.Frame) -> None:
        t = frame.type
        if t == wire.Type.HELLO_ACK:
            self.hello = frame.payload
            self._hello_event.set()
        elif t == wire.Type.STATUS:
            if len(frame.payload) >= 5:
                (result,) = struct.unpack_from("<i", frame.payload, 1)
                with self._status:
                    if frame.seq in self._awaiting:
                        self._status_results[frame.seq] = result
                        self._status.notify_all()
        elif t == wire.Type.RX:
            p = frame.payload
            if len(p) < 3 + 24:
                return
            channel = p[0] if 1 <= p[0] <= 14 else self.channel
            rssi = struct.unpack_from("b", p, 1)[0]
            try:
                self._rx.put_nowait(RxFrame(p[3:], channel, rssi, bool(p[2] & wire.RX_TRUNCATED)))
            except queue.Full:
                log.warning("dropping a captured frame: receive queue full")
        elif t == wire.Type.PONG:
            self._last_pong = time.monotonic()
            self._answered_ping = max(self._answered_ping, self._pings.pop(frame.seq, 0.0))
        elif t == wire.Type.LOG:
            line = re.sub(r"\x1b\[[0-9;]*m", "", frame.payload.decode("utf-8", "replace")).strip()
            if line:
                self.board_log.append(line)
                log.debug("ESP32: %s", line)
        elif t == wire.Type.STATS:
            stats = wire.DeviceStats.parse(frame.payload)
            if stats:
                log.debug("ESP32 stats %s, bad USB frames %d", stats, self._decoder.bad_frames)
        elif t == wire.Type.TX_DONE:
            if len(frame.payload) >= 3:
                log.debug("ESP32 unicast TX %s", "acked" if frame.payload[0] else "not acked")
        elif t == wire.Type.WMB_WANT:
            if len(frame.payload) >= 2:
                number = struct.unpack_from("<H", frame.payload, 0)[0]
                try:
                    self._wmb_want.put_nowait(number)
                except queue.Full:
                    log.warning("dropping a WMB packet request: queue full")
        elif t == wire.Type.WMB_STATE:
            if len(frame.payload) >= 6:
                state = {"state": frame.payload[0],
                         "packet": struct.unpack_from("<H", frame.payload, 1)[0],
                         "total": struct.unpack_from("<H", frame.payload, 3)[0],
                         "clients": frame.payload[5]}
                self.wmb_state = state
                try:
                    self._wmb_state.put_nowait(state)
                except queue.Full:
                    pass
        elif t == wire.Type.WMB_RX:
            if len(frame.payload) >= 2:
                self.wmb_rx.append({"length": struct.unpack_from("<H", frame.payload, 0)[0],
                                    "data": bytes(frame.payload[2:])})
                del self.wmb_rx[:-400]

    # -- Radio ----------------------------------------------------------------------------------

    def start(self, channel: int, mac: bytes) -> None:
        if self.serial is None:
            self.open()
        self.mac, self.channel = bytes(mac), channel
        # The trailing 1 asks for a twin hardware address. The chip does not pass unicast data
        # addressed to its own MAC up to the capture path, which starved the join handshake in
        # azahar_uds; with a twin, frames for our MAC arrive as sniffed traffic. The price is no
        # hardware ACK for them, so the peer retransmits a few frames.
        self._command(wire.Type.START, bytes([channel]) + self.mac + b"\x01")

    def set_channel(self, channel: int) -> None:
        if channel != self.channel:
            self._command(wire.Type.SET_CHANNEL, bytes([channel]))
            self.channel = channel

    def send(self, mpdu: bytes) -> None:
        flags = wire.TX_NO_ACK if is_group_addressed(mpdu) else 0
        self._send(wire.Type.TX_FRAME, bytes([flags, data_rate(mpdu)]) + mpdu)

    def send_at(self, mpdu: bytes, rate500k: int) -> None:
        """Send at a chosen rate (500 kbit/s units): the DS station's 2 Mbit/s, for example."""
        flags = wire.TX_NO_ACK if is_group_addressed(mpdu) else 0
        self._send(wire.Type.TX_FRAME, bytes([flags, rate500k]) + mpdu)

    def set_beacon(self, mpdu: bytes | None) -> None:
        if mpdu == self._beacon:
            return
        self._beacon = mpdu
        self._command(wire.Type.SET_BEACON, mpdu or b"")

    def watch(self, mac: bytes) -> None:
        self._send(wire.Type.SET_WATCH, bytes(mac))

    # -- DS Download Play (WMB) -----------------------------------------------------------------

    def wmb_start(self, channel: int = 1) -> None:
        """Become the Download Play station. The board takes over the radio; ``wmb_stop`` gives it back."""
        if not self.features & wire.FEATURE_WMB:
            raise RuntimeError("this board's firmware does not host DS Download Play: install the 2.2-wmb "
                               "firmware on the Board page")
        self.wmb_state = {}
        if self._command(wire.Type.WMB_START, bytes([channel])) != 0:
            raise RuntimeError("the board could not start Download Play (is another session using it?)")

    def wmb_stop(self) -> None:
        if self.features & wire.FEATURE_WMB:
            self._command(wire.Type.WMB_STOP)

    def wmb_meta(self, program) -> None:
        """Send the learned program's advertisement and fixed command bodies (not the data packets)."""
        payload = (struct.pack("<H", program.total) + program.game_id.ljust(4, b"\0")[:4]
                   + program.stream.ljust(2, b"\0")[:2]
                   + struct.pack("<HHHH", len(program.advert), len(program.name), len(program.rsa),
                                 len(program.final))
                   + program.advert + program.name + program.rsa + program.final)
        if self._command(wire.Type.WMB_META, payload) != 0:
            raise RuntimeError("the board rejected the Download Play program")

    def wmb_packet(self, number: int, body: bytes) -> None:
        """One captured station command body, by packet number. Fire and forget."""
        self._send(wire.Type.WMB_PACKET, struct.pack("<H", number) + body)

    def wmb_ack(self, body: bytes) -> None:
        """The four bytes every ACK to the DS carries: the station's command count, as captured."""
        if self._command(wire.Type.WMB_ACK, bytes(body).ljust(4, b"\0")[:4]) != 0:
            raise RuntimeError("the board rejected the Download Play ACK body")

    def wmb_want(self, timeout: float | None = None) -> int | None:
        try:
            return self._wmb_want.get(timeout=timeout)
        except queue.Empty:
            return None

    def wmb_event(self, timeout: float | None = None) -> dict | None:
        try:
            return self._wmb_state.get(timeout=timeout)
        except queue.Empty:
            return None

    def recv(self, timeout: float | None = None) -> RxFrame | None:
        try:
            return self._rx.get(timeout=timeout)
        except queue.Empty:
            return None

    def close(self) -> None:
        if self.serial is None:
            return
        from .. import screen

        screen.detach(self)        # what is queued for the screen goes first (the received Pokemon, say)
        try:
            if self._hello_event.is_set():
                self._command(wire.Type.STOP, timeout=COMMAND_TIMEOUT)
        except Exception:
            pass
        self._detach()
