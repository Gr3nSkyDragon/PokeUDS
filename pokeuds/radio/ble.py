"""The board over Bluetooth LE (esp32-uds-bridge's ble line, 2.1-ble: host_ble.c in VC-Adapter), as a pyserial-like
port, so ``Esp32Radio`` reads and writes it as it does a USB port: ``esp32:ble`` takes the first board found,
``esp32:ble:NAME`` the one whose name or address is NAME ("UDS Bridge 1A2B", or its Bluetooth address).

The board's GATT service carries the same COBS stream as USB: PokeUDS writes it to RX (write without response) and the
board notifies it on TX. Needs bleak (``pip install bleak``), which runs on Windows, macOS and Linux; the iOS app does its
Bluetooth natively and hands the radio a ``socket://`` port instead (examples/ios).
"""

from __future__ import annotations

import asyncio
import threading
import time

SERVICE = "6e6f6301-7364-4955-b9a5-55445342524b"
RX = "6e6f6302-7364-4955-b9a5-55445342524b"   # PokeUDS to the board
TX = "6e6f6303-7364-4955-b9a5-55445342524b"   # the board to PokeUDS
NAME_PREFIX = "UDS Bridge"
PORT = "ble"
SCAN_TIMEOUT = 10.0
CONNECT_TIMEOUT = 20.0
WRITE_PIECE = 20            # the default ATT MTU's, until the link reports a bigger one


def is_ble(name: str | None) -> bool:
    return bool(name) and (name == PORT or name.startswith(PORT + ":"))


def target(name: str) -> str:
    """The NAME of ``ble:NAME`` ("" for the first board found)."""
    return name[len(PORT) + 1:] if name.startswith(PORT + ":") else ""


def _bleak():
    try:
        import bleak
    except ImportError as exc:
        raise RuntimeError("Reaching a board over Bluetooth needs bleak: pip install bleak") from exc
    return bleak


def _matches(device, advert, wanted: str) -> bool:
    uuids = [u.lower() for u in (getattr(advert, "service_uuids", None) or [])]
    name = getattr(advert, "local_name", None) or getattr(device, "name", None) or ""
    ours = SERVICE in uuids or name.startswith(NAME_PREFIX)
    if not ours:
        return False
    return not wanted or wanted.lower() in (name.lower(), str(device.address).lower())


def scan(timeout: float = 5.0) -> list[tuple[str, str, int]]:
    """Boards advertising the bridge service: (name, address, RSSI), strongest first."""
    bleak = _bleak()

    async def run():
        found = await bleak.BleakScanner.discover(timeout=timeout, return_adv=True)
        return [(advert.local_name or device.name or "", device.address, advert.rssi)
                for device, advert in found.values() if _matches(device, advert, "")]

    return sorted(asyncio.run(run()), key=lambda board: -board[2])


class BleSerial:
    """read, write, in_waiting and close over the board's GATT service, on an asyncio loop in a thread of its own. A
    lost link makes read and write raise, as an unplugged USB port does."""

    def __init__(self, name: str = "", timeout: float = 0.02) -> None:
        self.wanted = name
        self.timeout = timeout
        self.port = f"{PORT}:{name}" if name else PORT
        self.description = ""
        self._buffer = bytearray()
        self._arrived = threading.Condition()
        self._lost: str | None = None
        self._client = None
        self._piece = WRITE_PIECE
        self._loop = asyncio.new_event_loop()
        self._thread = threading.Thread(target=self._loop.run_forever, name="ble-loop", daemon=True)
        self._thread.start()
        try:
            self._call(self._connect(), CONNECT_TIMEOUT + SCAN_TIMEOUT + 5)
        except BaseException:
            self.close()
            raise

    # -- the loop's side ----------------------------------------------------------------------------------------------

    def _call(self, coroutine, timeout: float):
        return asyncio.run_coroutine_threadsafe(coroutine, self._loop).result(timeout)

    async def _connect(self) -> None:
        bleak = _bleak()
        device = await bleak.BleakScanner.find_device_by_filter(
            lambda d, a: _matches(d, a, self.wanted), timeout=SCAN_TIMEOUT)
        if device is None:
            which = f'"{self.wanted}"' if self.wanted else "a board running the Bluetooth firmware (2.1-ble)"
            raise OSError(f"No Bluetooth board found: looked for {which}. Is it powered, and not connected to another "
                          "phone or computer?")
        client = bleak.BleakClient(device, disconnected_callback=self._disconnected, timeout=CONNECT_TIMEOUT)
        await client.connect()
        self._client = client
        self.description = device.name or device.address
        self.port = f"{PORT}:{device.name or device.address}"
        try:
            size = client.services.get_characteristic(RX).max_write_without_response_size
            self._piece = max(WRITE_PIECE, min(size, 512))
        except Exception:
            self._piece = max(WRITE_PIECE, getattr(client, "mtu_size", 23) - 3)
        await client.start_notify(TX, self._notified)

    def _notified(self, _characteristic, data: bytearray) -> None:
        with self._arrived:
            self._buffer += data
            self._arrived.notify_all()

    def _disconnected(self, _client) -> None:
        with self._arrived:
            self._lost = self._lost or "the board's Bluetooth link was lost"
            self._arrived.notify_all()

    async def _write(self, data: bytes) -> None:
        for at in range(0, len(data), self._piece):
            await self._client.write_gatt_char(RX, data[at:at + self._piece], response=False)

    # -- pyserial's side -----------------------------------------------------------------------------------------------

    @property
    def is_open(self) -> bool:
        return self._client is not None and self._lost is None

    @property
    def in_waiting(self) -> int:
        return len(self._buffer)

    def read(self, size: int = 1) -> bytes:
        deadline = time.monotonic() + (self.timeout or 0)
        with self._arrived:
            while not self._buffer:
                if self._lost:
                    raise OSError(self._lost)
                left = deadline - time.monotonic()
                if left <= 0:
                    return b""
                self._arrived.wait(left)
            out = bytes(self._buffer[:size])
            del self._buffer[:size]
            return out

    def write(self, data: bytes) -> int:
        if self._lost:
            raise OSError(self._lost)
        if self._client is None:
            raise OSError("the Bluetooth port is not open")
        self._call(self._write(bytes(data)), 5.0)
        return len(data)

    def flush(self) -> None:
        pass

    def close(self) -> None:
        client, self._client = self._client, None
        if client is not None and self._loop.is_running():
            try:
                self._call(client.disconnect(), 5.0)
            except Exception:
                pass
        if self._loop.is_running():
            self._loop.call_soon_threadsafe(self._loop.stop)
        self._thread.join(timeout=2.0)
        with self._arrived:
            self._lost = self._lost or "closed"
            self._arrived.notify_all()

    def __enter__(self):
        return self

    def __exit__(self, *exc) -> None:
        self.close()
