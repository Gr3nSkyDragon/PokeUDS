"""The Gen 4 link layer (pokeuds.games.ds.gen4comm) and PokeUDS's side of a Union Room trade (gen4trade.Session),
against a DS scripted from a real trade's messages."""

import struct

from pokeuds import pk45
from pokeuds.games.ds import gen4comm as comm
from pokeuds.games.ds import gen4trade as gt
from pokeuds.games.ds import union


def record(species: int, pid: int, nickname: str) -> bytes:
    """An encrypted party record (236 bytes) with the fields the summary reads."""
    plain = bytearray(gt.PARTY_SIZE)
    struct.pack_into("<IHHHH", plain, 0, pid, 0, 0, species, 0)
    struct.pack_into("<HH", plain, 0x0C, 4242, 2424)
    plain[0x48:0x5E] = pk45.encode_g4(nickname, 11)
    plain[0x68:0x78] = pk45.encode_g4("DS", 8)
    plain[0x8C] = 30
    return pk45.encrypt(bytes(plain))


def test_messages_survive_the_buffers():
    w, s = comm.Writer(), comm.Stream(table="trade")
    party = bytes(range(256)) * 5 + bytes(1424 - 1280)
    w.send(16, b"\x50")
    w.send(22, party)
    w.send(23, b"\x03")
    buffers = []
    while (b := w.next_buffer()) is not None:
        assert len(b) == comm.SLOT and comm.buffer_has_data(b)
        buffers.append(b)
    for b in buffers:
        s.feed_buffer(b)
        s.feed_buffer(b)                       # a resend adds nothing
    assert [(m.cmd, m.data) for m in s.messages] == [(16, b"\x50"), (22, party), (23, b"\x03")] and not s.error


def test_a_cmd_carries_five_slots():
    mac = union.mac_for(1, 2)
    full = gt.cmd_mpdu(mac, 5, [b"\x10" + b"\x07\x01" + bytes(35), b"", None, None, None])
    assert len(full) == 24 + 6 + 192 + 4 and struct.unpack_from("<HHH", full, 24) == (382, 2, comm.PARENT_HEADER)
    slots = comm.parent_slots(full[30:])
    assert slots[0][:3] == b"\x10\x07\x01" and slots[1][0] == comm.IDLE
    assert slots[2] == b"\xff" + b"\xee" * 37 and full[-6:-4] == b"\xee\xee"     # as a real host's
    assert full[-4:] == b"\x01\x00\x02\x00"           # the MP sequence number, then the clients: melonDS's first
    idle = gt.cmd_mpdu(mac, 7, [b"", None, None, None, None], mp_seq=3)
    assert len(idle) == 24 + 6 + 192 + 4 and idle[30] == comm.IDLE and idle[30 + 38] == comm.ABSENT
    assert idle[-4:] == b"\x03\x00\x02\x00"
    empty = gt.cmd_mpdu(mac, 6, [], empty=True)
    assert len(empty) == 30 and struct.unpack_from("<H", empty, 28)[0] == comm.PARENT_EMPTY
    assert struct.unpack_from("<H", full, 22)[0] >> 4 == 5
    assert gt.assoc_response(mac, b"\x00\x21\x47\x00\x00\x01", 3)[-8:-4] == b"\x00\x00\x01\xc0"   # status 0, AID 1


def test_records_encrypt_both_ways():
    r = record(445, 0x8F448F45, "SCREAM")
    plain = pk45.plain(r, 4)
    assert pk45.encrypt(plain) == r and pk45.summary(plain, 4).nickname == "SCREAM"


def test_a_trade_as_a_retail_ds_does_it():
    ds_party = [record(445, 0x11110000 + i, f"MON{i}") for i in range(6)]
    offer = record(25, 0x22220000, "SPARKY")
    info = union.user_info("LUCAS", 12345, 54321, female=False, look=11)
    events = []
    session = gt.Session(info[0x10:0x30], union.mac_for(12345, 54321), bytes(6), offer,
                         on_event=lambda kind, detail=None: events.append((kind, detail)))
    ds = comm.Writer()
    heard = comm.Stream()                     # what PokeUDS says, read as the DS reads it

    def exchange(*messages):
        for cmd, data in messages:
            ds.send(cmd, data)
        while (b := ds.next_buffer()) is not None:
            session.from_ds(b)
        out = []
        while True:
            slots = session.next_slots()
            if not slots[0] and not slots[1]:
                return out
            if slots[0]:
                heard.table = session.ds.table
                out += [(m.cmd, m.data) for m in heard.feed_buffer(slots[0])]

    ds_info = bytearray(104)
    ds_info[32:48] = pk45.encode_g4("FLY", 8)
    assert (7, gt.FREAK_ANSWER) in exchange((6, b"FREAK\x00"))
    said = exchange((3, bytes(ds_info)))
    assert [c for c, _ in said] == [3, 4, 4, 5] and said[1][1][98] == 1 and said[0][1][32:48] == info[0x10:0x20]
    assert exchange((16, b"\x64")) == [(16, b"\x64"), (18, b"\x01\x64"), (18, b"\x00\x64"), (17, b"\x64")]
    assert exchange((99, b"\x01")) == [(103, b"\x07")]                    # a trainer card: declined
    assert exchange((99, b"\x03")) == [(103, b"\x03")]                    # a trade: accepted
    exchange((16, b"\x03"))
    said = exchange((16, b"\x50"))                                       # the trade room opens
    assert (31, bytes([gt.STAGGER])) in said and (32, bytes(14)) in said and session.ds.table == "trade"
    exchange((16, b"\x51"))
    said = exchange((22, gt.party_struct(ds_party)))
    assert said[0][0] == 22 and gt.party_records(said[0][1])[0] == offer
    assert exchange((27, b"\x00")) == [(28, gt.pal_pad(info[0x10:0x30]))]
    assert exchange((28, bytes(136))) == [(29, gt.CHATOT_CRY)]
    assert exchange((29, gt.CHATOT_CRY)) == [(23, b"\x00")]
    assert exchange((23, b"\x03"), (24, b"\x02")) == [(23, b"\x00"), (24, b"\x02"), (23, b"\x00")]
    assert exchange((24, b"\x03")) == [(24, b"\x03")]
    assert session.received == [ds_party[3]] and session.party[0] == ds_party[3]
    assert exchange((23, b"\x0c"), (24, b"\x01")) == [(23, b"\x0c"), (24, b"\x01"), (23, b"\x0c")]
    exchange((16, bytes([comm.SYNC_TRADE_ROOM_LEFT])))
    assert session.ds.table == "union" and not heard.error and not session.ds.error
    kinds = [k for k, _ in events]
    assert kinds == ["joined", "proposal", "proposal", "trade room", "party", "chose", "traded", "quit", "left"]
    assert events[0][1] == "FLY"


def test_the_ds_slot_stays_absent_until_it_sends_data():
    info = union.user_info("LUCAS", 1, 2, female=False, look=11)
    session = gt.Session(info[0x10:0x30], union.mac_for(1, 2), bytes(6), record(25, 1, "SPARKY"))
    session.from_ds(bytes([comm.FLAG_EMPTY]) + bytes([comm.FILL]) * 37)     # melonDS's Platinum kept 0xFF through these
    assert session.next_slots()[1] is None
    ds = comm.Writer()
    ds.send(6, b"FREAK\x00")
    session.from_ds(ds.next_buffer())
    assert session.next_slots()[1][1:7] == b"\x06FREAK" and session.next_slots()[1] == b""


def test_beacons_keep_a_retail_hosts_timing():
    sent = []

    class Radio:
        def _send(self, type_, payload=b"", flags=0, **_):
            sent.append(payload[2:])

    host = gt.Host(Radio(), offer=record(25, 1, "SPARKY"), name="LUCAS", tid=1, sid=2, female=False, look=70)
    host._next_seq(2)                                      # a CMD and its ACK went first
    import threading
    t = threading.Thread(target=host._beacons)
    t.start()
    import time
    time.sleep(0.3)
    host._stop.set()
    t.join()
    interval = union.BEACON_INTERVAL_TU * 1024
    assert len(sent) >= 4 and all(f[0] == 0x80 for f in sent)
    tsfs = [struct.unpack_from("<Q", f, 24)[0] for f in sent]
    # Each a whole number of intervals on (within the scheduling jitter), 936 us before a TBTT; one may be late (a
    # busy machine).
    assert sum(abs((t + 936) % interval - interval // 2) <= interval // 2 - 3000 for t in tsfs) <= 1
    assert [struct.unpack_from("<H", f, 22)[0] >> 4 for f in sent][:2] == [3, 4]
    assert all(struct.unpack_from("<H", f, 58)[0] == ((t - t % 16715) >> 6) & 0xFFFF for f, t in zip(sent, tsfs))


def test_pokeuds_has_valid_friend_data():
    # Zeros made the DS assert once both had quit the trade room (it checks the partner against its Pal Pad).
    trainer = union.user_info("LUCAS", 1, 2, female=False, look=70)[0x10:0x30]
    data = gt.player_info(trainer, union.mac_for(1, 2), 0)[64:76]
    id_data, user_lo, player = struct.unpack("<III", data)
    assert (id_data >> 11) & 3 == 1 and user_lo and player        # DWC's type bits: a login ID, not "no data"
    assert data == gt.player_info(trainer, bytes(6), 1)[64:76]
    # The retail DS's own (a WFC profile ID) reads as type 3 with the same rule.
    assert (struct.unpack_from("<I", bytes.fromhex("00180000b756f42300000000"))[0] >> 11) & 3 == 3


def test_a_queue_offers_the_next_pokemon():
    trainer = union.user_info("LUCAS", 1, 2, female=False, look=70)[0x10:0x30]
    first, second = record(25, 1, "SPARKY"), record(4, 2, "EMBER")
    session = gt.Session(trainer, union.mac_for(1, 2), bytes(6), first, queued=[second])
    got = record(445, 3, "SCREAM")
    session.ds_party, session.ds_choice = [got], 0
    session._trade_room(comm.Message(24, bytes([gt.STATUS_CONFIRMED]), "trade"))
    assert session.received == [got] and session.party[0] == second          # the next in the queue
    session._trade_room(comm.Message(24, bytes([gt.STATUS_CONFIRMED]), "trade"))
    assert session.party[0] == got                                            # then what it received


def test_the_trade_page_runs_a_gen4_trade():
    from pokeuds.app import catalog
    from pokeuds.app.settings import Settings

    entry = catalog.BY_KEY["dppt_hgss"]
    s = Settings(radio="esp32", port="COM9", output="out", trainer_name="PokeUDSTrainer")
    offer = catalog.Offer("a.pk4", "Ponyta")
    assert entry.complete and not entry.can_join and catalog.missing_for_start(entry, s, [offer]) == []
    assert catalog.command(entry, s, offer=["a.pk4", "b.pk4"], role="host") == [
        "ds", "trade", "dppt_hgss", "--radio", "esp32:COM9", "--offer", "a.pk4", "--offer", "b.pk4",
        "--output", "out", "--name", "PokeUDS"]
    assert any("ESP32" in p for p in catalog.missing_for_start(entry, Settings(radio="ldnd"), [offer]))
    assert any("Choose a Pokemon" in p for p in catalog.missing_for_start(entry, s, []))
    assert any("trainer name" in p for p in catalog.missing_for_start(entry, Settings(trainer_name="Zoë"), [offer]))
    gen5 = catalog.BY_KEY["bw_b2w2"]                 # tests/test_ds_gen5trade.py has the rest
    three = [catalog.Offer(f"{n}.pk5", "Emboar") for n in "abc"]      # three: no fodder, so no PKHeX needed
    assert gen5.complete and catalog.missing_for_start(gen5, s, three) == []


def test_pokeuds_ds_trade_needs_an_offer():
    import pytest
    from pokeuds import cli

    with pytest.raises(SystemExit, match="choose a .pk4"):
        cli.main(["ds", "trade", "dppt_hgss", "--radio", "esp32:COM_NONE"])


def test_the_session_panel_follows_a_ds_trade():
    from pokeuds.app.progress import Progress

    p = Progress()
    p.start()
    for ev in ({"event": "radio", "description": "ESP32"}, {"event": "ds", "state": "hosting", "channel": 7},
               {"event": "ds", "state": "connected"}, {"event": "ds", "state": "trade room"},
               {"event": "received", "trade": 1, "summary": "Shinx Lv 3", "path": "x.pk4"},
               {"event": "stopped", "reason": "session-ended"}):
        p.take(ev)
    assert p.step_label("console") == "DS connected" and all(p.steps.values()) and p.state == "done"
