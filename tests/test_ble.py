"""The board over Bluetooth LE (radio/ble.py) against a stand-in for bleak that answers like the 2.1-ble firmware."""

from __future__ import annotations

import struct
import sys
import threading
import types

import pytest

from pokeuds.radio import ble
from pokeuds.radio import esp32_wire as wire
from pokeuds.radio.esp32 import Esp32Radio


class Advert:
    def __init__(self, name, uuids):
        self.local_name, self.service_uuids, self.rssi = name, uuids, -50


class Device:
    def __init__(self, name, address):
        self.name, self.address = name, address


class Board:
    """The firmware's side: decodes what PokeUDS writes to RX and notifies its answers on TX, in small pieces."""

    # What 2.1-ble answers: the uds line's bits (no Switch side, the DS side, TSF mode) and the Bluetooth line's.
    def __init__(self, features=wire.FEATURE_NO_SWITCH | 0x08 | 0x10 | 0x40 | wire.FEATURE_DISPLAY, features2=wire.FEATURE2_BLE):
        self.decoder, self.notify, self.features, self.features2 = wire.Decoder(), None, features, features2
        self.writes: list[bytes] = []
        self.received: list[wire.Frame] = []

    def written(self, data: bytes) -> None:
        self.writes.append(data)
        for frame in self.decoder.feed(data):
            self.received.append(frame)
            if frame.type == wire.Type.HELLO:
                self.answer(wire.Type.HELLO_ACK, frame.seq, bytes([1, 2, 1]) + bytes(6) + bytes([self.features, self.features2]))
            elif frame.type == wire.Type.PING:
                self.answer(wire.Type.PONG, frame.seq, frame.payload)
            else:
                self.answer(wire.Type.STATUS, frame.seq, bytes([frame.type]) + struct.pack("<i", 0))

    def answer(self, type_, seq, payload) -> None:
        data = wire.encode(type_, seq, 0, payload)
        for at in range(0, len(data), 7):                 # notifications split a frame anywhere
            self.notify(None, bytearray(data[at:at + 7]))


def fake_bleak(board: Board, found: list[tuple[Device, Advert]]):
    module = types.ModuleType("bleak")

    class BleakScanner:
        @staticmethod
        async def find_device_by_filter(test, timeout=10.0):
            return next((d for d, a in found if test(d, a)), None)

        @staticmethod
        async def discover(timeout=5.0, return_adv=False):
            return {d.address: (d, a) for d, a in found}

    class Characteristic:
        max_write_without_response_size = 20

    class Services:
        def get_characteristic(self, uuid):
            assert uuid == ble.RX
            return Characteristic()

    class BleakClient:
        def __init__(self, device, disconnected_callback=None, timeout=20.0):
            self.device, self.gone = device, disconnected_callback
            self.services = Services()

        async def connect(self):
            board.client = self

        async def start_notify(self, uuid, callback):
            assert uuid == ble.TX
            board.notify = callback

        async def write_gatt_char(self, uuid, data, response=True):
            assert uuid == ble.RX and not response and len(data) <= 20
            board.written(bytes(data))

        async def disconnect(self):
            pass

    module.BleakScanner, module.BleakClient = BleakScanner, BleakClient
    return module


@pytest.fixture
def board(monkeypatch):
    fake = Board()
    found = [(Device("Phone", "AA:AA:AA:AA:AA:AA"), Advert("Phone", [])),
             (Device("UDS Bridge 1A2B", "11:22:33:44:55:66"), Advert("UDS Bridge 1A2B", [ble.SERVICE]))]
    monkeypatch.setitem(sys.modules, "bleak", fake_bleak(fake, found))
    return fake


def test_the_radio_opens_a_board_over_bluetooth(board):
    radio = Esp32Radio("ble")
    radio.open()
    assert radio.port_name == "ble:UDS Bridge 1A2B"
    assert radio.firmware == "2.1 (protocol 1), Bluetooth line"
    radio.set_channel(11)
    radio.close()
    assert all(len(w) <= 20 for w in board.writes)           # each write fits the link's MTU
    types = [f.type for f in board.received]
    assert wire.Type.DISPLAY in types                       # the screen's style goes over Bluetooth too
    sent = [t for t in types if t not in (wire.Type.PING, wire.Type.DISPLAY)]    # the keepalive may come any time
    assert sent[:2] == [wire.Type.HELLO, wire.Type.SET_CHANNEL]


def test_a_board_is_picked_by_name_or_address(board):
    assert ble.target("ble:11:22:33:44:55:66") == "11:22:33:44:55:66"
    port = ble.BleSerial("11:22:33:44:55:66")
    assert port.port == "ble:UDS Bridge 1A2B"
    port.close()
    with pytest.raises(OSError, match="No Bluetooth board found"):
        ble.BleSerial("UDS Bridge FFFF")


def test_scan_lists_only_bridges(board):
    assert ble.scan(0.1) == [("UDS Bridge 1A2B", "11:22:33:44:55:66", -50)]


def test_a_lost_link_reads_as_unplugged(board):
    port = ble.BleSerial()
    port.timeout = 1.0
    threading.Timer(0.05, lambda: board.client.gone(board.client)).start()
    with pytest.raises(OSError, match="lost"):
        port.read(1)
    port.close()


def test_the_line_is_named_ble(board):
    from pokeuds.app import board as boards

    assert boards.identify("ble").build == "ble"


def test_a_socket_url_carries_the_board(monkeypatch):
    """The iOS app's way in: its Bluetooth code serves the stream on a local socket."""
    import serial

    fake = Board()
    opened = []

    class Port:
        def __init__(self):
            self.buffer = bytearray()
            fake.notify = lambda _c, data: self.buffer.extend(data)

        def write(self, data):
            fake.written(bytes(data))
            return len(data)

        def read(self, size=1):
            threading.Event().wait(0.002)
            out = bytes(self.buffer[:size])
            del self.buffer[:size]
            return out

        def close(self):
            pass

    def for_url(url, **kw):
        opened.append(url)
        return Port()

    monkeypatch.setattr(serial, "serial_for_url", for_url)
    radio = Esp32Radio("socket://127.0.0.1:47821")
    radio.open()
    assert opened == ["socket://127.0.0.1:47821"] and radio.features2 & wire.FEATURE2_BLE
    radio._hello_event.clear()
    radio.close()
