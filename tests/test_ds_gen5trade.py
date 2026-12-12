"""A Gen 5 Union Room trade (pokeuds.games.ds.gen5trade): PokeUDS's beacon and messages, the Session's steps, and
whole trades through the board host against the simulated Gen 5 DS (pokeuds.radio.demo_ds)."""

import struct
import threading

import pytest

from pokeuds import pk45
from pokeuds.games.ds import gen5comm as comm
from pokeuds.games.ds import gen5trade as g5
from pokeuds.radio.demo_ds import DemoDsRadio, demo_record

HOST, DS = bytes.fromhex("0009bf0201aa"), bytes.fromhex("0009bfde4d05")


def mon(species, pid, name, level=30):
    return demo_record(species, pid, name, level, "black", gen=5)


FODDER = [mon(504, 0xF0D0, "PATRAT", 5), mon(506, 0xF0D1, "LILLIPUP", 5), mon(509, 0xF0D2, "PURRLOIN", 5)]


@pytest.fixture(autouse=True)
def no_room_delay(monkeypatch):
    monkeypatch.setattr(g5.Session, "ENTER_DELAY", 0)
    monkeypatch.setattr(g5.Session, "BOX_DELAY", 0)
    for pace in ("FIRST_OFFER_DELAY", "OFFER_GAP", "RECORD_DELAY"):
        monkeypatch.setattr(g5.Session, pace, 0)


def fodder(i):
    return FODDER[i]


def test_the_beacon_calls_a_ds_and_carries_its_own_crc():
    user = g5.user_data(name="SAM", tid=0xAB5E, sid=0x88FE, version=g5.VERSIONS["black"], mac=HOST, target=DS,
                        activity=b"\x05\x00")
    assert len(user) == 112 and struct.unpack_from("<H", user)[0] == comm.crc(user[2:])
    assert user[4] == 0x14 and user[8:14] == DS and user[16] == 0x15 and user[18:20] == b"\x05\x00"
    assert user[20:36] == b"S\0A\0M\0\xff\xff" + bytes(6) + b"\xff\xff"        # as a retail Black's
    assert user[48:56] == HOST + b"\x00\x02" and struct.unpack_from("<I", user, 100)[0] == 0x88FEAB5E
    frame = g5.beacon(HOST, 13, user, 0x1234)
    info = g5.union_beacon(frame)
    assert info == {"mac": HOST, "name": "SAM", "version": 0x15, "players": 1, "target": DS}
    seven = g5.user_data(name="LUCASXY", tid=1, sid=2, version=0x14, mac=HOST)
    assert len(seven) == 112 and seven[34:36] == b"\xff\xff"                  # a 7-letter name fills the field
    with pytest.raises(ValueError):
        g5.encode_name("TOOLONGNAME", 16)


def test_player_info_is_a_retail_blacks():
    assert g5.player_info("SAM", 0xAB5E, 0x88FE, 0x15) == bytes.fromhex(
        "530041004d00ffff00000000000000005eabfe880000000000000215" + "00000000")


def test_the_writer_cuts_messages_into_packets():
    w = g5.Writer()
    w.send(0x0007, bytes([0x1A, 0x08, 0xFF, 0x01]))
    w.send(0x0C07, bytes(range(220)))
    w.send(0x0C17)
    packets = []
    while (p := w.next_packet()) is not None:
        packets.append(p)
    # 9 + 225 + 5 bytes: the first packet starts a message, the next two go on with the record, the last holds its
    # end and the 0x0C17 (fragment 2: it starts mid-message), as the games pack them.
    assert [len(p.data) for p in packets] == [83, 83, 73] and [p.frag for p in packets] == [1, 2, 2]
    s = comm.Stream()
    got = [m for p in packets for m in s.feed(comm.Packet.unpack(p.pack()))]
    assert [(m.cmd, len(m.data)) for m in got] == [(0x0007, 4), (0x0C07, 220), (0x0C17, 0)]


class Ds:
    """The DS's side, message by message (no air): what PokeUDS says back is read from its packets."""

    def __init__(self, session):
        self.s, self.heard = session, comm.Stream()

    def say(self, cmd, data=b""):
        self.s._handle(comm.Message(cmd, data))
        out = []
        while (p := self.s.writer.next_packet()) is not None:
            out += [(m.cmd, m.data) for m in self.heard.feed(comm.Packet.unpack(p.pack()))]
        return out

    def sync(self, a, b):
        return self.say(0x0007, bytes([a, b, 0xFF, 0x01]))


def test_the_session_follows_a_retail_trade():
    offers = [mon(500, 1, "EMBOAR"), mon(144, 2, "ARTICUNO")]
    events = []
    s = g5.Session("SAM", 1, 2, 0x15, HOST, DS, offers, on_event=lambda k, d=None: events.append(k), fodder=fodder)
    ds = Ds(s)
    said = ds.say(0x0003, DS + bytes([1, 0x14, 0]))
    assert [c for c, _ in said] == [0x0004, 0x0003, 0x0004, 0x0004] and said[0][1] == HOST + DS + bytes([1, 1, 0x14, 0x14])
    assert ds.say(0x1403, DS + b"\x01\x00") == [(0x1404, bytes([1, 0, 0, 0]))]
    assert ds.sync(0x02, 0x14) == [(0x0007, bytes([2, 0x14, 0xFF, 1])), (0x0008, bytes([2, 0x14])),
                                   (0x1405, g5.player_info("SAM", 1, 2, 0x15))]
    assert ds.say(0x1405, g5.player_info("TOM", 3, 4, 0x14)) == [(0x1401, bytes([0x18, 0, 0, 0]))]
    ds.say(0x1402, bytes([1, 0, 0, 0]))
    ds.sync(0x06, 0x14)
    room = ds.sync(0x16, 0x08)
    assert (0x0C10, bytes([0x08, 0])) in room and (0x0C0E, g5.BOX_VIEW) in room
    first = ds.sync(0x12, 0x08)
    assert first[-2:] == [(0x0C13, b"\x00"), (0x0C07, offers[0])]          # one at a time
    assert ds.say(0x0C17) == [(0x0C14, b"\x00"), (0x0C08, offers[1])]
    assert ds.say(0x0C17) == [(0x0C15, b"\x00"), (0x0C09, FODDER[0])]      # made up to three with fodder
    assert ds.say(0x0C17) == []
    theirs = [mon(525, 5, "BOLDORE"), mon(533, 6, "GURDURR"), mon(504, 7, "PATRAT")]
    for i, r in enumerate(theirs):
        ds.say(g5.OFFER_ANNOUNCE[i], b"\x00")
        assert ds.say(g5.OFFER[i], r) == [(0x0C17, b"")]
    ds.say(0x0C0B, bytes([0, 0, 0, 0]))                                   # its first taken back and offered again
    ds.say(g5.OFFER[0], theirs[0])
    assert ds.say(0x0C00, b"\x0a") == [(0x0C00, b"\x0a")]
    assert ds.sync(0x1A, 0x08)[-1] == (0x0008, bytes([0x1A, 0x08]))        # the choice comes after the sync...
    picked = ds.say(0x0C0F, b"\x01")                                       # ...and only then PokeUDS picks
    assert picked == [(0x0C0F, b"\x01"), (0x0C0A, b"\x01"), (0x0C16, g5.TRADE_STATE), (0x0C01, theirs[0])]
    assert ds.say(0x0C16, g5.TRADE_STATE) == []
    assert ds.say(0x0C01, offers[1]) == [(0x0C17, b"")]                   # the DS takes the Articuno
    assert ds.say(0x0C17) == [(0x0C00, b"\x0b")]
    ds.sync(0x1C, 0x08)
    assert ds.sync(0x1E, 0x08)[-1] == (0x0C00, b"\x0d")
    ds.say(0x0C00, b"\x0d")
    ds.sync(0x1D, 0x08)
    assert ds.sync(0x0D, 0x08)[-1] == (0x0C03, b"\x00")
    assert s.received == [theirs[0]] and s.last_trade == (theirs[0], offers[1])
    after = ds.say(0x0C12, g5.player_info("TOM", 3, 4, 0x14) + bytes(8))
    assert after[0][1][32:36] == struct.pack("<HH", 525, 144)              # received, then given
    assert s.pool == [offers[0]]                                          # the Articuno is gone from the queue
    ds.sync(0x16, 0x08)
    again = ds.sync(0x12, 0x08)
    assert (0x0C07, offers[0]) in again
    ds.say(0x0C00, b"\x04")
    ds.sync(0x1A, 0x08)
    assert ds.say(0x0C0F, b"\x02") == [(0x0C0F, b"\x02")]                 # leaving: no pick
    ds.sync(0x02, 0x14)
    assert ds.say(0x1405, g5.player_info("TOM", 3, 4, 0x14)) == [(0x1401, bytes(4)), (0x1400, b"")]
    ds.say(0x1400)
    assert s.done and events.count("traded") == 1


def test_after_a_no_both_pick_again():
    offers = [mon(500, 1, "EMBOAR")]
    s = g5.Session("SAM", 1, 2, 0x15, HOST, DS, offers, fodder=fodder)
    ds = Ds(s)
    ds.sync(0x16, 0x08)
    ds.sync(0x12, 0x08)
    s.ds_offers = {0: mon(525, 5, "BOLDORE")}
    ds.say(0x0C00, b"\x0a")
    ds.say(0x0C0F, b"\x01")
    ds.sync(0x1A, 0x08)
    ds.say(0x0C01, offers[0])
    ds.say(0x0C17)
    assert ds.sync(0x1E, 0x08)[-1] == (0x0C00, b"\x0d")
    ds.say(0x0C00, b"\x0e")
    ds.sync(0x1D, 0x08)
    again = ds.sync(0x19, 0x08)
    assert again[-2:] == [(0x0C16, g5.TRADE_STATE), (0x0C01, s.ds_offers[0])]
    ds.say(0x0C01, offers[0])
    assert ds.say(0x0C17) == [(0x0C00, b"\x0b")]                          # its phases go again
    assert ds.sync(0x1E, 0x08)[-1] == (0x0C00, b"\x0d")
    assert s.trades == 0


def run_host(radio, offers, out):
    done = threading.Event()

    def go():
        try:
            g5.run(radio, offers, output=out, name="ASH", tid=1, sid=2)
        finally:
            done.set()

    threading.Thread(target=go, daemon=True).start()
    return done


@pytest.mark.parametrize("pick,say_no", [(1, False), (2, True)])
def test_pokeuds_calls_the_demo_ds_and_trades(tmp_path, pick, say_no):
    offers = [mon(500, 1, "EMBOAR"), mon(144, 2, "ARTICUNO"), mon(622, 3, "GOLETT")]
    radio = DemoDsRadio("white", pick=pick, say_no_once=say_no)
    assert run_host(radio, offers, tmp_path).wait(40)
    assert radio.ds.received == [offers[pick]]                            # the DS has what it picked
    saved = list(tmp_path.glob("*.pk5"))
    assert len(saved) == 1 and pk45.summary(saved[0].read_bytes(), 5).species == 525    # PokeUDS: its first offer


def test_a_short_queue_without_pkhex_offers_what_the_ds_gave():
    # Three queued and no PKHeX: the first trade leaves two, and nothing can make fodder.
    from pokeuds import pkhex

    def missing(i):
        raise pkhex.HelperMissing("no PKHeX")

    queue = [mon(500, 1, "EMBOAR"), mon(144, 2, "ARTICUNO"), mon(622, 3, "GOLETT")]
    s = g5.Session("SAM", 1, 2, 0x15, HOST, DS, queue, fodder=missing)
    assert s._three() == queue
    got = mon(525, 5, "BOLDORE")
    s.our_pick, s.ds_pick = got, queue[1]
    s._traded()
    assert s._three() == [queue[0], queue[2], got]


def test_the_trade_page_runs_a_gen5_trade(monkeypatch, tmp_path):
    from pokeuds import pkhex
    from pokeuds.app import catalog
    from pokeuds.app.settings import Settings

    monkeypatch.setattr(pkhex, "helper_path", lambda: tmp_path)      # set up, whether or not it is here
    entry = catalog.BY_KEY["bw_b2w2"]
    s = Settings(radio="esp32", port="COM9", output="out", trainer_name="PokeUDSTrainer")
    offer = catalog.Offer("a.pk5", "Emboar")
    assert entry.complete and catalog.missing_for_start(entry, s, [offer]) == []
    assert catalog.command(entry, s, offer=["a.pk5"], role="host")[:3] == ["ds", "trade", "bw_b2w2"]
    assert catalog.missing_for_start(entry, Settings(radio="demo", port="white", trainer_name="ASH"), [offer]) == []
    assert any("ESP32" in p for p in catalog.missing_for_start(entry, Settings(radio="demo", port="platinum"), [offer]))
    assert any("ESP32" in p for p in catalog.missing_for_start(catalog.BY_KEY["dppt_hgss"],
                                                               Settings(radio="demo", port="white"), [offer]))
    assert "first offer" in catalog.trade_mode(entry, offer)


def full_cmd(connected: int, mp_seq: int = 1) -> bytes:
    body = struct.pack("<HHH", comm.REPLY_TIME_US, 2, comm.PARENT_HEADER) + bytes([0x1F, 0, connected, 0]) \
        + comm.idle(comm.TO_FROM_HOST) + comm.idle(comm.TO_FROM_CLIENT) + bytes(comm.SLOT * 3) \
        + struct.pack("<HH", mp_seq, 2)
    return struct.pack("<HH", 0x0228, g5.CMD_DURATION) + bytes.fromhex("0309bf000000") + HOST + HOST + b"\0\0" + body


def poll_cmd() -> bytes:
    return struct.pack("<HH", 0x0228, g5.CMD_DURATION) + bytes.fromhex("0309bf000000") + HOST + HOST + b"\0\0" \
        + struct.pack("<HHH", comm.REPLY_TIME_US, 2, 0x0000)


def answers(ds) -> list[bytes]:
    """The simulated DS's replies (their MP header and after), as it sends them."""
    out: list[bytes] = []
    ds._rx = lambda mpdu: out.append(mpdu[24:])
    return out


def test_a_ds_says_nothing_until_the_cmd_head_counts_it_in():
    # A retail White joined Black and answered with empty packets until Black's CMD head said 0x03 (host and DS 1);
    # PokeUDS once waited for the DS's first message before saying so, and the DS left after 6 s.
    radio = DemoDsRadio("white")
    try:
        ds = radio.ds
        ds.state, ds.host, ds._announce = "associated", HOST, True
        for k in range(1, 4):
            ds.cmd(poll_cmd())
            ds.cmd(full_cmd(0x01, k))
        assert ds.writer.pending == 0 and not ds.state_error
        ds.cmd(poll_cmd())
        ds.cmd(full_cmd(0x03, 4))
        assert ds.writer.next_packet().data[:2] == b"\x00\x03"          # its address, at last
    finally:
        radio.close()


def test_a_ds_steps_in_lockstep_with_the_hosts_data_sets():
    # WM data sharing, as the retail hosts ran it (gen5-trade2/3): a poll gets the DS's packet once, then 0x8000 until
    # a set comes; a set it sent no packet for breaks its stream. PokeUDS's first hardware trade streamed its box view
    # in sets while the DS loaded the trade room, and the DS ended with a communication error.
    radio = DemoDsRadio("white")
    try:
        ds = radio.ds
        ds.state, ds.host = "associated", HOST
        sent = answers(ds)
        ds.cmd(poll_cmd())                                             # only polled, it never starts (retail: the
        ds.cmd(full_cmd(0x01, 1))                                      # host's own sets come first; one answered
        ds.cmd(poll_cmd())                                             # with its first packet)
        assert [struct.unpack_from("<H", r)[0] for r in sent] == [0x8000, comm.CHILD_HEADER, 0x8000]
        ds.cmd(full_cmd(0x03, 2))
        ds.cmd(full_cmd(0x03, 2))                                      # a resend (same MP sequence): no new set
        assert not ds.state_error
        ds._busy_until = float("inf")                                  # loading a screen: no step
        ds.cmd(poll_cmd())
        assert struct.unpack_from("<H", sent[-1])[0] == 0x8000
        ds.cmd(full_cmd(0x03, 3))                                      # a set without its packet
        assert ds.state_error
    finally:
        radio.close()


class FakeSession:
    def __init__(self):
        self.heard, self.slots = [], 0

    def from_ds(self, packet):
        self.heard.append(packet.data)

    def next_slot(self):
        self.slots += 1
        return comm.idle(comm.TO_FROM_HOST)


def reply(slot: bytes, count: int) -> bytes:
    return bytes(24) + struct.pack("<H", comm.CHILD_HEADER) + slot + struct.pack("<H", count)


def test_set_k_holds_the_dss_packet_k_minus_2_and_a_repeat_is_no_new_packet():
    # Every one of 23,931 sets in two retail captures and melonDS's whole trade (2026-12-02) holds packet k - 2. A DS that
    # missed the MP ACK sends its packet again with the same count; PokeUDS took those for new ones, its sets ran ahead
    # (set 22 when the DS had sent 9 packets), and the DS left with a communication error.
    radio = DemoDsRadio("white")
    host = g5.Host(radio, offers=[mon(500, 1, "EMBOAR")], name="ASH", tid=1, sid=2)
    host.session = s = FakeSession()
    try:
        first, second = host._next_set(s), host._next_set(s)               # two without a packet of the DS's
        for data in (first, second):
            assert data[2] == 0x01 and comm.parent_slots(data)[1] == bytes(comm.SLOT)
        assert s.slots == 0 and host._next_set(s) is None                  # the third waits for its first packet
        packets = [comm.Packet(1, comm.FRAG_FIRST, k, bytes([k] * 5)).pack() for k in range(4)]
        for count, slot in ((1, packets[0]), (1, packets[0]), (2, packets[1]), (2, packets[1]), (2, packets[1])):
            host._reply(reply(slot, count))
        assert len(s.heard) == 2 and host.stats["repeats"] == 3            # each heard once
        third, fourth = host._next_set(s), host._next_set(s)
        assert third[2] == 0x03 and comm.parent_slots(third)[1] == packets[0] and comm.parent_slots(fourth)[1] == packets[1]
        assert host._next_set(s) is None and host._mp_seq == 4
    finally:
        radio.close()


def test_the_first_cmd_of_a_frame_has_bit_15_clear():
    assert [g5.Host._bit15(h, first) for h, first in ((comm.PARENT_HEADER, True), (comm.PARENT_HEADER, False),
                                                     (0x0000, True), (0x0000, False))] == [0x1DE3, 0x9DE3, 0x0000, 0x8000]


def test_the_offers_come_at_a_players_pace(monkeypatch):
    # All three in 1.2 s, each announced the moment the last was acknowledged: a retail Black showed the first two as empty
    # slots (2026-12-02). Between real games the next announcement comes 1.1 s or more after the acknowledgement.
    for pace, seconds in (("FIRST_OFFER_DELAY", 2.0), ("OFFER_GAP", 2.0), ("RECORD_DELAY", 0.4)):
        monkeypatch.setattr(g5.Session, pace, seconds)
    now = [100.0]
    monkeypatch.setattr(g5.time, "perf_counter", lambda: now[0])
    s = g5.Session("SAM", 1, 2, 0x15, HOST, DS, [mon(500, 1, "EMBOAR")], fodder=fodder)

    def sent_within(seconds):
        out = comm.Stream()
        said = []
        for _ in range(int(seconds / 0.05)):
            now[0] += 0.05
            said += [(round(now[0] - 100, 2), m.cmd) for m in out.feed(comm.Packet.unpack(s.next_slot()))]
        return said

    s._synced(g5.S_OFFERS)
    first = sent_within(5)
    assert [c for _, c in first] == [0x0C13, 0x0C07]                       # only the first, until it is acknowledged
    assert first[0][0] >= 2.0 and first[1][0] - first[0][0] >= 0.35
    acknowledged = now[0] - 100
    s._handle(comm.Message(0x0C17, b""))
    second = sent_within(5)
    assert [c for _, c in second] == [0x0C14, 0x0C08] and second[0][0] - acknowledged >= 1.9
    s._handle(comm.Message(0x0C17, b""))
    s._handle(comm.Message(0x0C00, bytes([g5.PHASE_LEAVE])))               # it leaves: the third is not sent any more
    assert 0x0C15 not in [c for _, c in sent_within(5)]


def test_the_room_messages_wait_as_a_real_host_does(monkeypatch):
    monkeypatch.setattr(g5.Session, "ENTER_DELAY", 2.5)
    monkeypatch.setattr(g5.Session, "BOX_DELAY", 3.5)
    now = [100.0]
    monkeypatch.setattr(g5.time, "perf_counter", lambda: now[0])
    s = g5.Session("SAM", 1, 2, 0x15, HOST, DS, [mon(500, 1, "EMBOAR")], fodder=fodder)
    s._synced(g5.S_ROOM)
    assert not comm.Packet.unpack(s.next_slot())
    now[0] += 2.6
    assert comm.Packet.unpack(s.next_slot()).data[:2] == b"\x0c\x10"
    assert not comm.Packet.unpack(s.next_slot())
    now[0] += 1.0
    assert comm.Packet.unpack(s.next_slot()).data[:2] == b"\x0c\x0e"


def test_the_session_panel_says_pokeuds_calls_a_gen5_ds():
    from pokeuds.app.progress import Progress

    p = Progress()
    p.start()
    p.take({"event": "ds", "state": "hosting", "channel": 13, "calls": True})
    assert "wait for PokeUDS's call" in p.headline and "Don't talk to PokeUDS's trainer" in p.detail
    p.take({"event": "ds", "state": "calling", "name": "SAM"})
    assert p.headline.startswith("Calling SAM")
    gen4 = Progress()
    gen4.take({"event": "ds", "state": "hosting", "channel": 7})
    assert "talk to PokeUDS's trainer" in gen4.headline                  # Gen 4's DS does walk up


def test_the_demo_radio_spec_opens_a_gen5_ds():
    from pokeuds.radio import open_radio
    from pokeuds.radio.demo_ds import SimulatedGen5Ds

    radio = open_radio("demo:white")
    try:
        assert isinstance(radio.ds, SimulatedGen5Ds) and "White" in radio.describe()
    finally:
        radio.close()


@pytest.mark.parametrize("argv,why", [
    (["ds", "trade", "bw_b2w2", "--radio", "demo:white", "--touch-trade", "--online"], "do not go together"),
    (["ds", "trade", "bw_b2w2", "--radio", "demo:white", "--touch-trade", "--offer", "a.pk5"], "leave out --offer"),
    (["ds", "trade", "bw_b2w2", "--radio", "demo:white"], "choose a .pk5"),
    (["ds", "trade", "bw_b2w2", "--radio", "demo:platinum", "--offer", "a.pk5"], "demo:black|white"),
    (["ds", "trade", "bw_b2w2", "--radio", "demo:white", "--as", "platinum", "--offer", "a.pk5"], "takes"),
    (["ds", "trade", "dppt_hgss", "--radio", "demo:platinum", "--as", "black", "--offer", "a.pk4"], "takes"),
])
def test_the_gen5_command_line_says_what_a_trade_takes(argv, why, tmp_path, monkeypatch):
    from pokeuds import cli

    monkeypatch.setenv("POKEUDS_DATA", str(tmp_path))
    with pytest.raises(SystemExit) as stop:
        cli.main(argv)
    assert why in str(stop.value)


def test_a_short_queue_is_made_up_with_distinct_fodder_and_a_taken_one_is_renewed():
    made = []

    def maker(i):
        made.append(i)
        return mon(504 + 2 * i, 0xF000 + len(made), "FODDER", 5)

    one = mon(500, 1, "EMBOAR")
    s = g5.Session("SAM", 1, 2, 0x15, HOST, DS, [one, one], fodder=maker)   # the same file queued twice
    shown = s._three()
    assert shown[0] == one and len({r[:4] for r in shown}) == 3 and made == [0, 1]
    # The DS takes the first fodder: PokeUDS keeps its own queue, and a new fodder replaces the one given.
    s.our_pick, s.ds_pick = mon(525, 9, "BOLDORE"), shown[1]
    s._traded()
    again = s._three()
    assert again[0] == one and shown[1] not in again and again[2] == shown[2] and made == [0, 1, 0]
    three = [mon(500, 1, "A"), mon(501, 2, "B"), mon(502, 3, "C"), mon(503, 4, "D")]
    full = g5.Session("SAM", 1, 2, 0x15, HOST, DS, three, fodder=lambda i: pytest.fail("no fodder for a full queue"))
    assert full._three() == three[:3]


def test_the_demo_ds_walks_away_from_the_same_pokemon_offered_twice(tmp_path):
    offers = [mon(500, 1, "EMBOAR")]
    radio = DemoDsRadio("white")
    done = threading.Event()

    def go():
        try:
            g5.run(radio, offers, output=tmp_path, name="ASH", tid=1, sid=2, fodder=lambda i: offers[0])
        finally:
            done.set()

    threading.Thread(target=go, daemon=True).start()
    assert done.wait(30)
    assert radio.ds.state_error and radio.ds.received == [] and not list(tmp_path.glob("*.pk5"))


def test_a_short_queue_needs_pkhex_for_its_fodder(tmp_path, monkeypatch):
    from pokeuds import pkhex

    def missing(*a, **k):
        raise pkhex.HelperMissing("not built")

    monkeypatch.setattr(g5, "make_fodder", missing)
    with pytest.raises(ValueError, match="fodder"):
        g5.run(DemoDsRadio("white"), [mon(500, 1, "EMBOAR")], output=tmp_path, name="ASH", tid=1, sid=2)


class TsfBoard:
    """A board whose firmware has TSF mode (union.FEATURE_NIFI_TSF): records what PokeUDS sends it."""

    features = g5.union.FEATURE_NIFI_HOST | g5.union.FEATURE_NIFI_TSF
    firmware = "2.1"

    def __init__(self):
        self.serial = object()
        self.sent: list[tuple[int, bytes]] = []
        self._status = threading.Condition()
        self._status_results: dict[int, int] = {}
        self._awaiting: set[int] = set()
        self._dispatch = lambda frame: None
        self._beacon = None
        self._seq = 0

    def _send(self, type_, payload=b"", flags=0, *, await_status=False):
        self._seq += 1
        self.sent.append((type_, bytes(payload)))
        if await_status:
            self._status_results[self._seq] = 0
        return self._seq

    def set_beacon(self, mpdu):
        self.sent.append((0x07, bytes(mpdu or b"")))


class Frame:
    def __init__(self, type_, payload):
        self.type, self.payload = type_, payload


def test_tsf_mode_lets_the_board_time_the_beacons_and_cmds(tmp_path, monkeypatch):
    # The radio writes its own TSF into every beacon and a DS wakes on that clock's TBTTs, so with firmware that has TSF
    # mode the board sends the beacons and holds the CMDs for its vblank; PokeUDS sends no beacons of its own.
    monkeypatch.delenv("POKEUDS_TSF", raising=False)
    monkeypatch.setenv("POKEUDS_TSF_COUNTER", "1")
    board = TsfBoard()
    host = g5.Host(board, offers=[mon(500, 1, "EMBOAR")], name="POKEUDS", tid=12345, sid=54321, fodder=fodder)
    host.log = g5.g4.SessionLog(tmp_path)
    host.start()
    try:
        assert host.tsf and host._beacon_thread is None
        nifi_host = [p for t, p in board.sent if t == g5.union.CMD_NIFI_HOST][0]
        assert struct.unpack_from("<H", nifi_host, 8)[0] == g5.BEACON_INTERVAL_TU
        assert nifi_host[10:13] == bytes([0, 0, g5.union.BEACON_TSF | 1 << 1])      # TSF mode on counter 1
        assert struct.unpack_from("<H", nifi_host, 13)[0] == host.TSF_CMD_OFFSET_US
        # A new beacon (calling a DS, from the reader thread) goes to the board without waiting for its STATUS.
        board.sent.clear()
        host._set_beacon(activity=b"\x05\x00")
        assert board.sent == [(g5.union.CMD_SET_BEACON, host.frame)]
        # The board holds a CMD for the vblank only when asked to (POKEUDS_TSF_CMD=1): melonDS's trade went without.
        host._cmd(struct.pack("<HHH", comm.REPLY_TIME_US, 2, 0))
        cmd = [p for t, p in board.sent if t == g5.g4.CMD_NIFI_CMD][-1]
        assert cmd[0] == g5.g4.ACK_MODE_REPLY
        monkeypatch.setattr(host, "HOLD_FOR_VBLANK", True, raising=False)
        host._cmd(struct.pack("<HHH", comm.REPLY_TIME_US, 2, 0))
        cmd = [p for t, p in board.sent if t == g5.g4.CMD_NIFI_CMD][-1]
        assert cmd[0] == g5.g4.ACK_MODE_REPLY | g5.union.ACK_AT_VBLANK
        # The board's beacon reports are logged.
        host._intercept(Frame(g5.union.EVT_NIFI_BEACON, struct.pack("<HBBQQI4I", 7, 1, 1, 1_075_260, 1_075_200, 99,
                                                                    1, 1_075_260, 3, 4)))
    finally:
        host.stop()
        host.log.close()
    text = host.log.text_path.read_text(encoding="utf-8")
    assert "TSF mode" in text and "board beacon 7: counter 1 at 1075260 (+60 us from its TBTT)" in text


def test_without_tsf_mode_pokeuds_beacons_as_before(monkeypatch):
    board = TsfBoard()
    board.features = g5.union.FEATURE_NIFI_HOST
    host = g5.Host(board, offers=[mon(500, 1, "EMBOAR")], name="POKEUDS", tid=12345, sid=54321, fodder=fodder)
    assert not host.tsf and len(host._host_payload()) == 10
    monkeypatch.setenv("POKEUDS_TSF", "0")
    board.features |= g5.union.FEATURE_NIFI_TSF
    host.start()
    try:
        assert not host.tsf and host._beacon_thread is not None
    finally:
        host.stop()
