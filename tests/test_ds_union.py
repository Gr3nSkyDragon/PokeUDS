"""The Gen 4 Union Room beacon PokeUDS sends (pokeuds.games.ds.union)."""

import struct

import pytest

from pokeuds import pk45
from pokeuds.games.ds import union


def test_the_beacon_carries_the_trainer():
    info = union.user_info("LUCAS", 12345, 54321, female=False, look=11, game="heartgold")
    mac = union.mac_for(12345, 54321)
    frame = union.beacon(mac, 13, info, 0xBEEF)
    assert len(frame) == 168 and frame[10:16] == frame[16:22] == mac
    assert union.describe_beacon(frame) == {"name": "LUCAS", "tid": 12345, "sid": 54321, "female": False,
                                            "look": "Ace Trainer", "game": "heartgold", "players": 1,
                                            "channel": 13, "mac": mac.hex(":")}
    vendor = frame.index(b"\xdd\x74") + 2
    assert struct.unpack_from("<IH", frame, vendor + 12) == (union.GGID, 0xBEEF)       # GGID, then the TGID
    assert frame[vendor + 18] == union.USER_INFO_SIZE and len(frame) - vendor - 24 == union.USER_INFO_SIZE


def test_only_union_room_trainers_are_built():
    with pytest.raises(ValueError, match="not a male"):
        union.user_info("LUCAS", 1, 2, female=False, look=7)        # 7 is the Battle Girl
    with pytest.raises(ValueError, match="longer than 7"):
        union.user_info("CHAMPION", 1, 2, female=True, look=14)


def test_gen4_names_round_trip():
    assert pk45._text(pk45.encode_g4("Dawn 2", 8), 4) == "Dawn 2"
    with pytest.raises(ValueError):
        pk45.encode_g4("Zoë", 8)


def test_the_beacon_shows_who_joined():
    info = union.user_info("LUCAS", 1, 2, female=False, look=11, players=2, group=[(0x4E854E85, 0xA5)], activity=0x0B)
    assert info[6] == 2 and info[0x30:0x34] == bytes.fromhex("854e854e") and info[0x48] == 0xA5 and info[0x4C] == 0x0B
