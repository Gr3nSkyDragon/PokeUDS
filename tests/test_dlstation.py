"""The DS Download Station protocol parser (pokeuds/games/ds/station.py)."""

from __future__ import annotations

import struct
from types import SimpleNamespace

import pytest

from pokeuds.games.ds import station
from tests.test_wmb import beacon, sample_advert

HOST = bytes.fromhex("001122334455")
CLIENT = bytes.fromhex("001656040302")


def header(fc: int, a1: bytes, a2: bytes, a3: bytes, seq: int = 0) -> bytes:
    return struct.pack("<HH", fc, 0) + a1 + a2 + a3 + struct.pack("<H", (seq & 0xFFF) << 4)


def host_frame(kind: int, seq: int, data: bytes, client_id: int = 2) -> bytes:
    size = len(data)
    frame = (header(0x0228, station.HOST_DA, HOST, HOST)
             + station.MAGIC + bytes([(size + 2) // 2, kind]) + struct.pack("<H", seq) + data
             + b"\x00\x00" + struct.pack("<H", client_id) + b"\x02\x00")
    import zlib
    return frame + struct.pack("<I", zlib.crc32(frame) & 0xFFFFFFFF)


def request(text: str) -> bytes:
    body = b"\x04\x00" + text.encode("ascii")
    return header(0x0118, HOST, CLIENT, station.REPLY_DA) + body


def test_menu_is_found_as_a_substring_as_station_c_does():
    program = station.learn_station(sample_frames() + [request("menu ")])
    assert program.demo_id == "rom0000d"    # "menu " is not taken as a demo id
    assert station.parse_request(request("menu ")) == "menu "


def sample_frames() -> list[bytes]:
    frames = [beacon(sample_advert(), n) for n in range(9)]
    frames += [host_frame(station.MENU_TYPE, n, bytes([n]) * 8) for n in range(3)]
    frames.append(host_frame(station.MENU_TYPE, station.MENU_END, b""))
    frames.append(request("menu"))
    frames.append(host_frame(station.DEMO_TYPE, 0, station.LZO_MAGIC + b"\x00" * 8))
    frames += [host_frame(station.DEMO_TYPE, n, bytes([n]) * 12) for n in range(1, 4)]
    frames.append(host_frame(station.DEMO_TYPE, station.DEMO_END, b""))
    frames.append(request("rom0000d"))
    return frames


def test_parse_host_frame():
    frame = host_frame(station.DEMO_TYPE, 7, b"abcd", client_id=5)
    parsed = station.parse_host_frame(frame)
    assert parsed is not None
    assert (parsed.kind, parsed.seq, parsed.data, parsed.client_id) == (station.DEMO_TYPE, 7, b"abcd", 5)
    assert parsed.body[:4] == station.MAGIC
    assert parsed.body[8:12] == b"abcd"


def test_parse_request():
    assert station.parse_request(request("menu")) == "menu"
    assert station.parse_request(request("rom0000d")) == "rom0000d"
    assert station.parse_request(host_frame(station.MENU_TYPE, 0, b"x")) is None


def test_learn_station_keeps_menu_demo_and_the_request():
    program = station.learn_station(sample_frames(), source="test")
    assert len(program.menu) == 4                      # 0, 1, 2 and the 0xFFFF end
    assert len(program.demo) == 5                      # header 0, data 1..3 and the 0xFFFE end
    assert program.demo_id == "rom0000d"
    assert station.parse_host_frame_from_body(program.menu[0]).seq == 0
    assert station.parse_host_frame_from_body(program.demo[0]).kind == station.DEMO_TYPE


def test_station_program_json_round_trip():
    program = station.learn_station(sample_frames())
    again = station.StationProgram.from_json(program.to_json())
    assert again.menu == program.menu and again.demo == program.demo
    assert again.demo_id == program.demo_id


def test_learn_rejects_a_missing_demo():
    frames = [f for f in sample_frames() if not (station.parse_host_frame(f) or station.HostFrame(0, 0, b"", 0, b"")).kind == station.DEMO_TYPE]
    with pytest.raises(ValueError, match="demo"):
        station.learn_station(frames)


def test_inspect_station_reports_packets_and_requests():
    report = station.inspect_station(sample_frames())
    assert len(report) == 1
    item = report[0]
    assert item["menu_packets"] == 3 and item["menu_end"]
    assert item["demo_packets"] == 4
    assert item["menu_missing"] == [] and item["demo_missing"] == []
    assert item["requests"] == ["menu", "rom0000d"]


def test_the_host_answers_and_replays_menu_and_demo(monkeypatch):
    from pokeuds.games.ds import station_host

    program = station.learn_station(sample_frames())
    sent = []
    mac = b""

    class FakeRadio:
        def __init__(self):
            self.queue = []

        def start(self, channel, address):
            nonlocal mac
            mac = address
            self.queue = [
                station._header(0x00B0, 0x00A2, address, CLIENT, address, 0) + b"\x00\x00\x01\x00\x00\x00",
                station._header(0x0000, 0x00A2, address, CLIENT, address, 0) + b"\x21\x00\x01\x00",
                station._header(0x0118, 0, address, CLIENT, station.REPLY_DA, 0) + b"\x04\x00menu",
                station._header(0x0118, 0, address, CLIENT, station.REPLY_DA, 1) + b"\x04\x00rom0000d",
            ]

        def recv(self, timeout=None):
            return SimpleNamespace(mpdu=self.queue.pop(0)) if self.queue else None

        def send_at(self, mpdu, rate):
            sent.append((rate, mpdu))

        def close(self):
            pass

    monkeypatch.setattr(station_host.time, "sleep", lambda seconds: None)
    assert station_host.run(FakeRadio(), program, seconds=0.2) > 0
    assert sent and all(rate in (2, 4) for rate, _ in sent)
    assert any(rate == 4 for rate, _ in sent)      # beacons and the menu/demo stay at 2 Mbit/s
    host_bodies = [mpdu[24:] for _, mpdu in sent if mpdu[4:10] == station.HOST_DA]
    assert program.menu[0][:-4] in [body[:-4] for body in host_bodies]
    assert program.demo[0][:-4] in [body[:-4] for body in host_bodies]
    from pokeuds.games.ds import wmb

    for _, mpdu in sent:
        if mpdu[4:10] == station.HOST_DA:
            assert station.validate_host_frame(mpdu)       # the DS's own CheckDLFrame, CRC included
        elif (mpdu[0] >> 4) & 0xF == 8 and (mpdu[0] >> 2) & 3 == 0:
            assert wmb.beacon_advert(mpdu) is not None     # a beacon the DS can read


def test_captured_beacon_is_patched_for_our_host():
    source = beacon(sample_advert(), 0)
    patched = station.captured_beacon(source, CLIENT, 0x123, 0x0102030405060708, 7)
    assert patched[10:16] == CLIENT and patched[16:22] == CLIENT
    assert struct.unpack_from("<H", patched, 22)[0] == (0x123 << 4)
    assert struct.unpack_from("<Q", patched, 24)[0] == 0x0102030405060708
    assert b"\x03\x01\x07" in patched


def test_beacon_checksum_matches_wmb_asm():
    data = struct.pack("<3H", 0xFFFF, 0x8000, 0x8000)   # sum 0x1FFFF: the second fold matters
    total = sum(struct.unpack_from("<3H", data))
    expected = (-(((total >> 16) + (total & 0xFFFF)) + 1)) & 0xFFFF
    assert expected == 0xFFFF
    assert station._beacon_checksum(data) == expected


def test_beacon_frames_carry_the_learned_advertisement():
    from pokeuds.games.ds import wmb

    program = station.learn_station(sample_frames())
    snippets = {}
    for number in range(9):
        frame = station.beacon_frame(program, number, HOST, number)
        assert len(frame) == 188
        parsed = wmb.beacon_advert(frame)
        assert parsed is not None
        data, found, game_id, stream = parsed
        assert found == number and game_id == program.game_id and stream == program.stream
        snippets[number] = data
    assert b"".join(snippets[n] for n in range(9)) == program.advert


def test_host_frame_has_its_crc_when_the_body_carries_one():
    import zlib

    body = station.MAGIC + b"\x03\x1e\x00\x00abcd\x00\x00\x02\x00" + b"\x00\x00\x00\x00"
    frame = station.host_mpdu(body, HOST, 1)
    assert frame[-6:-4] == b"\x02\x00"
    assert struct.unpack_from("<I", frame, len(frame) - 4)[0] == zlib.crc32(frame[:-4]) & 0xFFFFFFFF
    assert station.validate_host_frame(frame)


def test_validate_rejects_a_bad_crc_or_flow():
    body = station.MAGIC + b"\x03\x1e\x00\x00abcd\x00\x00\x02\x00" + b"\x00\x00\x00\x00"
    frame = bytearray(station.host_mpdu(body, HOST, 1))
    frame[-1] ^= 0xFF
    assert not station.validate_host_frame(bytes(frame))
    frame = bytearray(station.host_mpdu(body, HOST, 1))
    frame[9] = 0x01       # not 03:09:BF:00:00:00
    assert not station.validate_host_frame(bytes(frame))

