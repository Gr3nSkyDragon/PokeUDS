"""DS Download Play: the learned program and the capture parser (pokeuds/games/ds/wmb.py)."""

from __future__ import annotations

import json
import struct
from pathlib import Path

import pytest

from pokeuds.games.ds import wmb

MAC = bytes.fromhex("001122334455")
CLIENT = bytes.fromhex("001656040302")
GAME_ID = bytes.fromhex("01400000")
STREAM = bytes.fromhex("3412")


def header(fc: int, a1: bytes, a2: bytes, a3: bytes, seq: int = 0) -> bytes:
    return struct.pack("<HH", fc, 0) + a1 + a2 + a3 + struct.pack("<H", (seq & 0xFFF) << 4)


def beacon(advert: bytes, snippet: int, channel: int = 1) -> bytes:
    ie = bytearray(0x88)
    ie[0:4] = b"\x00\x09\xbf\x00"
    ie[4:6] = struct.pack("<H", 0x000A)
    ie[8:12] = struct.pack("<I", 0x00400001)
    ie[12:16] = GAME_ID
    ie[16:18] = STREAM
    ie[18] = 0x70
    ie[19] = wmb.MULTIBOOT_TYPE
    struct.pack_into("<H", ie, 20, 0x01FE)
    struct.pack_into("<H", ie, 22, 0x0008)
    payload = bytearray(0x70)
    payload[0:4] = GAME_ID
    payload[6] = 1
    payload[7] = snippet
    payload[10] = snippet
    payload[11] = 9
    size = 1 if snippet == 9 else (0x48 if snippet == 8 else 0x62)
    struct.pack_into("<H", payload, 12, size)
    if snippet < 9:
        payload[14:14 + size] = advert[snippet * 0x62:snippet * 0x62 + size]
    ie[24:24 + 0x70] = payload
    tags = bytes([0x01, 0x02, 0x82, 0x84, 0x03, 0x01, channel,
                  0x05, 0x05, 0x00, 0x02, 0x00, 0x00, 0x00, 0xDD, 0x88])
    fixed = b"\0" * 12
    return header(0x0080, b"\xff" * 6, MAC, MAC) + fixed + tags + bytes(ie)


def cmd(body: bytes, number: int = 0) -> bytes:
    return header(0x0228, wmb.CMD_DA, MAC, MAC, number) + body


def data_body(number: int, data: bytes) -> bytes:
    return (bytes([0x06, 0x01, 0x02, 0x00, 0xFF, 0x11, 0x04, 0x00, 0x00])
            + struct.pack("<H", number) + data + b"\x00\x02\x00")


def rsa_body() -> bytes:
    return bytes([0x06, 0x01, 0x02, 0x00, 0x75, 0x11, 0x03]) + bytes(range(0xE4)) + b"\x00\x02\x00"


def program_frames(advert: bytes, packets: int = 4) -> list[bytes]:
    frames = [beacon(advert, n) for n in range(10)]
    frames.append(cmd(wmb.NAME_BODY))
    frames.append(cmd(rsa_body()))
    for n in range(packets):
        frames.append(cmd(data_body(n, bytes([n]) * (0x1F8 if n else 0x160))))
    frames.append(cmd(wmb.FINAL_BODY))
    return frames


def sample_advert() -> bytes:
    advert = bytearray(0x358)
    title = "HaxxStation GBARunner3".encode("utf-16-le").ljust(0x60, b"\0")
    advert[0x238:0x238 + 0x60] = title
    desc = "Ruby from Slot-2".encode("utf-16-le").ljust(0x40, b"\0")
    advert[0x298:0x298 + 0x40] = desc
    return bytes(advert)


def test_learn_round_trip():
    advert = sample_advert()
    frames = program_frames(advert)
    program = wmb.learn(frames, source="test")

    assert program.title == "HaxxStation GBARunner3"
    assert program.description == "Ruby from Slot-2"
    assert program.total == 4
    assert program.game_id == GAME_ID
    assert program.stream == STREAM
    assert program.host_mac == MAC
    assert program.advert == advert
    assert set(program.packets) == {0, 1, 2, 3}
    assert program.name == wmb.NAME_BODY
    assert program.rsa == rsa_body()
    assert program.final == wmb.FINAL_BODY


def test_learn_rejects_an_incomplete_advertisement():
    advert = sample_advert()
    frames = [f for f in program_frames(advert) if (wmb.beacon_advert(f) or (None, -1, None, None))[1] != 3]
    with pytest.raises(ValueError, match="incomplete"):
        wmb.learn(frames)


def test_learn_rejects_a_missing_packet():
    advert = sample_advert()
    frames = [f for f in program_frames(advert) if wmb.packet_number(wmb.cmd_body(f) or b"") != 2]
    with pytest.raises(ValueError, match="missing"):
        wmb.learn(frames)


def test_learn_rejects_no_data_packets():
    advert = sample_advert()
    frames = [f for f in program_frames(advert) if wmb.command(wmb.cmd_body(f) or b"") != 4]
    with pytest.raises(ValueError, match="no WMB data packets"):
        wmb.learn(frames)


def test_learn_reads_any_order_and_keeps_the_first():
    advert = sample_advert()
    frames = program_frames(advert)
    reversed_frames = list(reversed(frames))
    program = wmb.learn(reversed_frames)
    assert program.total == 4
    assert program.advert == advert


def test_program_json_round_trip():
    program = wmb.learn(program_frames(sample_advert()), source="test")
    again = wmb.WmbProgram.from_json(program.to_json())
    assert again.summary() == program.summary()
    assert again.packets == program.packets


def test_program_rejects_a_short_advert():
    with pytest.raises(ValueError):
        wmb.WmbProgram(advert=b"\0" * 10, rsa=b"\0" * 8, packets={0: b"\0" * 8}, total=1).check()


def test_station_problem_reads_the_dump():
    assert "SHA-1" in wmb.station_problem(__file__)
    assert wmb.station_problem(__file__)          # this file is not the station dump


def test_payload_problem_accepts_a_plausible_nds(monkeypatch):
    data = bytearray(0x400)
    struct.pack_into("<I", data, 0x20, 0x200)
    struct.pack_into("<I", data, 0x2C, 0x100)
    struct.pack_into("<I", data, 0x30, 0x300)
    struct.pack_into("<I", data, 0x3C, 0x100)
    monkeypatch.setattr(Path, "read_bytes", lambda self: bytes(data))
    assert wmb.payload_problem("program.nds") == ""
    monkeypatch.setattr(Path, "read_bytes", lambda self: b"\0" * 0x200)
    assert "ARM9" in wmb.payload_problem("bad.nds")


def test_capture_lines_accepts_the_radios_frames():
    from pokeuds.radio.base import RxFrame

    advert = sample_advert()
    lines = list(wmb.capture_lines([RxFrame(beacon(advert, 0), 7, -40)]))
    raw = json.loads(lines[0])
    assert raw["ch"] == 7 and raw["rssi"] == -40
    assert bytes.fromhex(raw["mpdu"]) == beacon(advert, 0)


def test_parse_frame_helpers():
    advert = sample_advert()
    frame = beacon(advert, 0)
    assert wmb.is_ds_beacon(frame)
    data, number, game_id, stream = wmb.beacon_advert(frame)
    assert number == 0 and game_id == GAME_ID and stream == STREAM
    assert data == advert[:0x62]
    body = data_body(7, b"abcd")
    assert wmb.command(body) == 4
    assert wmb.packet_number(body) == 7
    assert wmb.cmd_body(cmd(body)) == body


def test_inspect_reports_the_station_and_its_packets():
    report = wmb.inspect([(frame, 1, -40) for frame in program_frames(sample_advert())])
    assert len(report) == 1
    station = report[0]
    assert station["bssid"] == MAC.hex()
    assert station["channels"] == [1]
    assert station["missing_snippets"] == []
    assert 9 in station["snippets"]
    assert station["game_id"] == GAME_ID.hex()
    assert station["stream"] == STREAM.hex()
    assert station["data_packets"] == 4
    assert (station["first_packet"], station["last_packet"]) == (0, 3)
    assert station["missing"] == []
    assert station["commands"] == {"1": 1, "3": 1, "4": 4, "5": 1}
    assert station["rsa_len"] == len(rsa_body())


def test_inspect_shows_what_is_missing():
    advert = sample_advert()
    frames = [f for f in program_frames(advert) if (wmb.beacon_advert(f) or (None, -1, None, None))[1] != 4]
    frames = [f for f in frames if wmb.packet_number(wmb.cmd_body(f) or b"") != 2]
    station = wmb.inspect(frames)[0]
    assert station["missing_snippets"] == [4]
    assert station["missing"] == [2]


def test_the_host_prefetches_and_serves_requested_packets(monkeypatch):
    """The send loop: start, meta, prefetch, serve WMB_WANTs, stop. No radio needed."""
    from pokeuds.games.ds import wmb_host

    program = wmb.learn(program_frames(sample_advert()))
    started, sent, stopped = [], [], []
    events = [{"state": 4, "packet": 0, "total": 4, "clients": 1},
              {"state": 6, "packet": 3, "total": 4, "clients": 1}]

    class FakeRadio:
        def wmb_start(self, channel=1):
            started.append(channel)

        def wmb_meta(self, prog):
            started.append(prog.total)

        def wmb_ack(self, body):
            self.ack = body

        def wmb_packet(self, number, body):
            sent.append(number)

        def wmb_want(self, timeout=None):
            return 2 if len(sent) <= program.total else None

        def wmb_event(self, timeout=None):
            return events.pop(0) if events else None

        def wmb_stop(self):
            stopped.append(True)

        def close(self):
            pass

    monkeypatch.setattr(wmb_host.WmbProgram, "load", classmethod(lambda cls, path: program))
    monkeypatch.setattr("pokeuds.radio.open_radio", lambda spec: FakeRadio())
    assert wmb_host.send("program.wmb", "esp32", seconds=0.2) == 0
    assert started == [1, program.total]
    assert sent[:program.total] == list(range(program.total))
    assert 2 in sent[program.total:]
    assert stopped

