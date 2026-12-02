"""The Gen 5 link layer (pokeuds.games.ds.gen5comm), against a packet from a retail Black/White trade."""

import struct

from pokeuds.games.ds import gen5comm as g


def test_a_retail_packet_reads_and_rebuilds_crc_included():
    # White's first sync in the trade capture (slot 1 of Black's CMD): crc 0xBB46 over the slot's other 88 bytes.
    slot = bytes.fromhex("46bb090101020000070004ff0214ff01").ljust(g.SLOT, b"\0")
    p = g.Packet.unpack(slot)
    assert p == g.Packet(g.TO_FROM_CLIENT, g.FRAG_FIRST, 2, bytes.fromhex("00070004ff0214ff01"))
    assert p.pack() == slot
    assert g.Packet.unpack(b"\0\0" + slot[2:]) is None                 # a crc that fails
    assert g.Packet.unpack(g.idle(g.TO_FROM_HOST)) is None             # nothing to send


def test_a_long_message_crosses_packets_and_comes_back_whole():
    record = bytes(range(220))
    stream = g.message(0x0C13, b"\x00") + g.message(0x0C07, record) + g.message(0x0C17)
    packets = g.packets_for(stream, g.TO_FROM_HOST, 7)
    assert [p.frag for p in packets] == [1, 1, 2, 2, 1] and [p.seq for p in packets] == [7, 8, 9, 10, 11]
    s = g.Stream()
    got = []
    for p in packets:
        slot = p.pack()
        got += s.feed(g.Packet.unpack(slot))
        assert s.feed(g.Packet.unpack(slot)) == []                     # a resend adds nothing
    assert [(m.cmd, m.data) for m in got] == [(0x0C13, b"\x00"), (0x0C07, record), (0x0C17, b"")]


def test_a_cmd_carries_a_head_and_five_slots():
    payload = bytes.fromhex("1f000300") + g.idle(g.TO_FROM_HOST) + g.Packet(1, 1, 2, b"\x00\x07\x00\x00\xff").pack() \
        + g.idle(0) * 3
    assert len(payload) == g.PARENT_SIZE == 454 and (g.PARENT_HEADER & 0xFF) * 2 == 454
    assert (g.CHILD_HEADER & 0xFF) * 2 == g.SLOT
    slots = g.parent_slots(payload)
    assert g.Packet.unpack(slots[0]) is None and g.Packet.unpack(slots[1]).data == b"\x00\x07\x00\x00\xff"
    assert struct.unpack(">HHB", g.message(0x1401, b"\x18\0\0\0")[:5]) == (0x1401, 4, 0xFF)
