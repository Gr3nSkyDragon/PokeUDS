"""station_nifi's split of a learned station and its Command bodies (no radio)."""

import struct
import time
from collections import Counter

from pokeuds.games.ds import station, station_nifi


def _reply(tag: bytes) -> bytes:
    """A client reply MPDU carrying ``tag`` as its body (24-byte header, contents unused here)."""
    return b"\x00" * 24 + tag


CONFIRM = _reply(b"\x04\x8e" + b"\x00" * 6)          # the client's 0x8E, accepting the 0x1D size
DEMOMENU = _reply(b"\x04\x8d" + b"demomenu\x00")     # the client's 0x8D menu request
PLAIN = _reply(b"\x04\x81\x09\x00")                  # an answered reply that is neither request nor confirm


def body(kind: int, seq: int, payload: bytes = b"", size2: int | None = None) -> bytes:
    size = size2 if size2 is not None else (len(payload) + 2) // 2
    return (b"\x06\x01\x02\x00" + bytes([size, kind]) + struct.pack("<H", seq) + payload
            + b"\x02\x00")


def program() -> station.StationProgram:
    opening = [body(0x11, 1), body(0x11, 0), body(0x11, 3)]
    data = [body(0x11, 4, b"\x00" + struct.pack("<H", n) + b"\x00\x00\x00", size2=4) for n in range(3)]
    final = body(0x11, 5)
    opening2 = [body(0x11, 1, b"\x00\x85\x04\x39", size2=2), body(0x11, 3)]
    return station.StationProgram(handshake=opening + data + [final] + opening2,
                                  menu=[body(0x1E, 0)], demo=[body(0x1F, 0)],
                                  answers=[body(0x1D, 1), body(0x1D, 2)], beacons=[])


def test_split_finds_the_two_openings_data_and_final():
    opening, data, final, opening2 = station_nifi.split(program())
    assert [station_nifi._seq(item) for item in opening] == [1, 0, 3]
    assert sorted(data) == [0, 1, 2]
    assert station_nifi._seq(final) == 5
    assert [station_nifi._seq(item) for item in opening2] == [1, 3]


def test_reply_time_is_raised_in_every_command_body():
    host = station_nifi.Host(None, program())
    for raw in (body(0x1E, 0, b"x" * 30), station.FINISH):
        patched = host._cmd_body(raw, True)
        assert struct.unpack_from("<H", patched, 0)[0] == station_nifi.DEFAULT_REPLY_TIME_US
        assert patched[2:] == raw[2:]
        assert struct.unpack_from("<H", host._cmd_body(raw, False), 0)[0] == station_nifi.DEFAULT_REPLY_TIME_US


def test_request_and_reply_types():
    request = struct.pack("<HH", 0x1118, 0) + b"\x11" * 18 + struct.pack("<H", 0) \
        + b"\x04\x8d" + b"demomenu\x01\x00"
    assert station_nifi._request(request) == (0x8D, "demomenu")
    assert station_nifi._request(b"\xaa" * 30) is None
    reply = b"\xaa" * 24 + b"\x04\x81\x09\x02\x00"
    assert station_nifi._reply_type(reply) == 9


def test_menu_size_is_resent_until_the_client_confirms():
    """The 0x1D answer goes out until a 0x8E lands; only then does the menu stream start (fix: the
    client repeats its request forever until its size is confirmed -- the "looking for software" loop)."""
    host = station_nifi.Host(None, program())
    host.pending, host.phase = "menu", "answer"
    script = [[], [PLAIN], [PLAIN], [CONFIRM]]
    host._exchange = lambda b, *a, **k: (script.pop(0) if script else [], None)
    host._answer(); assert host.phase == "answer"               # no reply: keep waiting
    host._answer(); assert host.phase == "answer" and host._answer_sends == 1
    host._answer(); assert host.phase == "answer" and host._answer_sends == 2
    host._answer(); assert host.phase == "menu"                 # confirmed: the stream starts


def test_menu_size_is_sent_anyway_after_the_cap():
    host = station_nifi.Host(None, program())
    host.pending, host.phase = "menu", "answer"
    host._exchange = lambda b, *a, **k: ([PLAIN], None)         # answered but never confirmed
    for _ in range(station_nifi.ANSWER_CONFIRM_SENDS):
        host._answer()
    assert host.phase == "menu" and host._answer_sends >= station_nifi.ANSWER_CONFIRM_SENDS


def test_menu_packets_are_resent_an_answered_number_of_times():
    """Each packet advances only after the client has answered it ``needed`` times; the first packet
    and the end marker get the most (fix: no advancing on a single reply, no dropped packets)."""
    host = station_nifi.Host(None, program())
    frames = [body(0x1E, 0), body(0x1E, 1), body(0x1E, station.MENU_END)]
    host.stream, host.stream_i, host.phase = list(frames), 0, "menu"
    sent = []
    host._exchange = lambda b, *a, **k: (sent.append(b), ([PLAIN], None))[1]
    for _ in range(10000):
        if host.phase != "menu":
            break
        host._stream_frame()
    assert host.menu_done and host.phase == "wait"
    counts = Counter(sent)
    assert counts[frames[0]] == station_nifi.FRAME_SENDS_KEY   # first packet
    assert counts[frames[1]] == station_nifi.FRAME_SENDS       # a middle packet
    assert counts[frames[2]] == station_nifi.FRAME_SENDS_KEY   # the 0xFFFF end marker


def test_a_delivered_menu_is_not_replayed_until_a_long_stall():
    """A re-request of an already-sent menu is ignored (fix: replaying its sequence numbers, which the
    client has dropped, loops); only a long stall allows a fresh send."""
    host = station_nifi.Host(None, program())
    host.menu_done, host._menu_done_at, host.phase = True, time.monotonic(), "wait"
    assert host._scan([DEMOMENU]) is False and host.phase == "wait"
    host._menu_done_at = time.monotonic() - station_nifi.STREAM_RESTART_STALL - 1
    assert host._scan([DEMOMENU]) is True and host.phase == "answer" and host.menu_done is False
