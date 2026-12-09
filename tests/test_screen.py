"""The board screen's sprite style (pokeuds.screen): pokeldn's DISPLAY commands, its one-bit sprites, the style setting,
and what a trade sends to a board that has the command and to one that has not."""

import struct
import zlib

import pytest

from pokeuds import screen
from pokeuds.radio import esp32_wire as wire


def png(width: int, height: int, pixel) -> bytes:
    """An RGBA PNG whose pixel (x, y) is pixel(x, y)."""
    raw = b"".join(b"\0" + b"".join(bytes(pixel(x, y)) for x in range(width)) for y in range(height))

    def chunk(kind: bytes, body: bytes) -> bytes:
        return struct.pack(">I", len(body)) + kind + body + struct.pack(">I", zlib.crc32(kind + body))

    return (b"\x89PNG\r\n\x1a\n" + chunk(b"IHDR", struct.pack(">IIBBBBB", width, height, 8, 6, 0, 0, 0))
            + chunk(b"IDAT", zlib.compress(raw)) + chunk(b"IEND", b""))


class Board:
    """An Esp32Radio as the screen sees it: its HELLO features and the DISPLAY payloads it was given."""

    def __init__(self, features: int = wire.FEATURE_DISPLAY) -> None:
        self.features = features
        self.sent: list[bytes] = []

    def display(self, payload: bytes) -> None:
        self.sent.append(payload)


@pytest.fixture(autouse=True)
def fresh(monkeypatch, tmp_path):
    monkeypatch.setenv("POKEUDS_DATA", str(tmp_path))
    monkeypatch.delenv("POKEUDS_SCREEN", raising=False)
    monkeypatch.setattr(screen, "_board", None)
    # No network: a species gets a small square "sprite".
    monkeypatch.setattr(screen, "sprite_bits", lambda species, form=0, size=64: [[True] * 4] * 3)
    yield
    screen.drain(2.0)
    monkeypatch.setattr(screen, "_board", None)


def test_payloads_are_pokeldns():
    assert screen.show_payload("trade", 0, "X/Y", "Pikachu") == b"\x00\x01\x00\x00X/Y\x00Pikachu\x00"
    assert screen.show_payload("traded", 300, "", "") == b"\x00\x02\x2c\x01\x00\x00"
    assert screen.show_payload("arrived") == b"\x00\x05\x00\x00\x00\x00"
    assert screen.show_payload("gift", 0, "x" * 30, "")[4:] == b"x" * 21 + b"\0\0"
    # Rows MSB first, padded to whole bytes.
    rows = [[True] + [False] * 8, [False] * 8 + [True]]
    assert screen.sprite_payload("theirs", rows) == b"\x01\x01\x09\x02" + bytes([0x80, 0x00, 0x00, 0x80])
    assert screen.sprite_payload("ours", None) == b"\x01\x00\x00\x00"      # no sprite: a Poke Ball
    assert screen.style_payload("sprites") == b"\x04\x01" and screen.style_payload("classic") == b"\x04\x00"
    with pytest.raises(ValueError):
        screen.sprite_payload("ours", [[True] * 65])


def test_to_bits_crops_and_lights_the_body():
    # A 20x10 grey body inside a transparent 40x40 image, with a dark eye.
    def pixel(x, y):
        if 10 <= x < 30 and 15 <= y < 25:
            return (40, 40, 40, 255) if (x, y) == (15, 18) else (200, 200, 200, 255)
        return (0, 0, 0, 0)

    bits = screen.to_bits(png(40, 40, pixel))
    assert len(bits) == 10 and len(bits[0]) == 20                    # cropped to what shows
    assert bits[0][0] and bits[9][19]
    assert not bits[3][5]                                            # the eye stays dark
    assert screen.to_bits(png(4, 4, lambda x, y: (0, 0, 0, 0))) is None
    assert screen.to_bits(b"not a png") is None


def test_to_bits_scales_a_large_sprite_down():
    bits = screen.to_bits(png(96, 96, lambda x, y: (220, 220, 220, 255)))
    assert len(bits) == 64 and len(bits[0]) == 64 and all(all(row) for row in bits)


def test_style_from_the_settings_and_the_environment(monkeypatch):
    from pokeuds.app.settings import Settings

    assert screen.style() == "classic"
    s = Settings.load()
    s.board_screen = "sprites"
    s.save()
    assert screen.style() == "sprites"
    monkeypatch.setenv("POKEUDS_SCREEN", "classic")
    assert screen.style() == "classic"
    monkeypatch.setenv("POKEUDS_SCREEN", "nonsense")
    assert screen.style() == "classic"


def test_a_board_without_the_command_is_left_alone(monkeypatch):
    monkeypatch.setenv("POKEUDS_SCREEN", "sprites")
    old = Board(features=0x40)
    assert not screen.attach(old)
    assert not screen.offer("xy", lambda: (25, 0, "Pikachu"))
    assert old.sent == []


def test_classic_tells_the_board_and_sends_no_shows(monkeypatch):
    monkeypatch.setenv("POKEUDS_SCREEN", "classic")
    board = Board()
    assert not screen.attach(board)
    assert board.sent == [screen.style_payload("classic")]
    assert not screen.traded("xy", lambda: (133, 0, "Eevee"))
    assert board.sent == [screen.style_payload("classic")]


def test_a_trade_in_the_sprite_style(monkeypatch):
    monkeypatch.setenv("POKEUDS_SCREEN", "sprites")
    monkeypatch.setitem(screen.ARRIVAL_S, "xy", 24.6)    # not on a half second: the hold rounds after the time spent
    board = Board()
    assert screen.attach(board)
    screen.offer("xy", lambda: (25, 0, "Pikachu"))
    screen.traded("xy", lambda: (133, 0, "Eevee"))
    screen.arrived()
    screen.detach(board)                         # sends what is queued, then nothing more
    assert not screen.active()
    square = screen.sprite_payload("ours", [[True] * 4] * 3)
    hold = 22
    assert board.sent == [
        screen.style_payload("sprites"),
        square, screen.show_payload("trade", 0, "X/Y", "Pikachu"),
        b"\x01\x01" + square[2:], screen.show_payload("traded", hold, "X/Y", "Eevee"),
        screen.show_payload("arrived"),
    ]
    assert not screen.arrived()


def test_a_record_that_cannot_be_read_still_shows_a_ball(monkeypatch):
    monkeypatch.setenv("POKEUDS_SCREEN", "sprites")
    board = Board()
    screen.attach(board)

    def broken():
        raise ValueError("bad record")

    screen.traded("bw", broken, wait_s=10.6)
    screen.drain(2.0)
    assert board.sent[-2:] == [screen.sprite_payload("theirs", None), screen.show_payload("traded", 8, "B/W", "")]


def test_names_on_the_screen():
    assert screen.mon(25, "Sparky") == (25, 0, "Sparky")
    assert screen.mon(25, "ピカチュウ")[2] == "Pikachu"           # not in the screen's letters: the species' name
    assert screen.mon(29, "")[2].startswith("Nidoran")
    assert screen.ascii_text("Flabébé") == "Flabebe"


def test_esp32_radio_sends_display_only_to_firmware_that_has_it():
    from pokeuds.radio.esp32 import Esp32Radio

    sent = []
    radio = Esp32Radio("COM0")
    radio._send = lambda type_, payload=b"", flags=0, **k: sent.append((type_, payload))
    radio.features = 0x40
    radio.display(b"\x04\x01")
    assert sent == []
    radio.features = wire.FEATURE_DISPLAY | 0x40
    radio.display(b"\x04\x01")
    assert sent == [(wire.Type.DISPLAY, b"\x04\x01")]
