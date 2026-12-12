"""A Gen 5 DS trade's Touch Trade and online trade (gen5trade.Session with a remote, remote.SIZES5): message by
message, and whole trades through the board host against the simulated Gen 5 DS (pokeuds.radio.demo_ds)."""

import threading

import pytest

from pokeuds import pk45
from pokeuds.games.ds import gen5comm as comm
from pokeuds.games.ds import gen5trade as g5
from pokeuds.games.ds import remote as ds_remote
from pokeuds.radio.demo_ds import DemoDsRadio, demo_record

HOST, DS = bytes.fromhex("0009bf0201aa"), bytes.fromhex("0009bfde4d05")


def mon(species, pid, name, level=30):
    return demo_record(species, pid, name, level, "black", gen=5)


STAND_INS = [mon(63, 0xF0D0, "WRAPPER", 5), mon(359, 0xF0D1, "OPTIMISM", 5), mon(63, 0xF0D2, "WRAPPER", 5)]
MINE = [mon(525, 5, "BOLDORE"), mon(533, 6, "GURDURR"), mon(504, 7, "PATRAT")]
THEIRS = [mon(500, 1, "EMBOAR"), mon(144, 2, "ARTICUNO"), mon(622, 3, "GOLETT")]


@pytest.fixture(autouse=True)
def no_room_delay(monkeypatch):
    for pace in ("ENTER_DELAY", "BOX_DELAY", "FIRST_OFFER_DELAY", "OFFER_GAP", "RECORD_DELAY"):
        monkeypatch.setattr(g5.Session, pace, 0)


class Pair:
    """Two ``Remote``s joined in memory, each with its own rounds, as two PokeUDS apps over the relays."""

    def __init__(self):
        self.boxes = {}
        self.sides = [Side(self, 0), Side(self, 1)]


class Side:
    def __init__(self, pair, me):
        self.pair, self.me, self.round = pair, me, 0
        self.refusals, self.left, self.paired = [], "", True
        self.lock = threading.Lock()

    def ready(self):
        return self.paired

    def send(self, key, data):
        assert len(data) == ds_remote.SIZES5[key]
        with self.lock:
            self.pair.boxes[(self.me, self.round, key)] = bytes(data)

    def get(self, key):
        with self.lock:
            return self.pair.boxes.get((1 - self.me, self.round, key))

    def next_round(self):
        self.round += 1

    def refuse(self, reason):
        self.refusals.append(reason)

    def gone(self):
        return self.left

    def close(self, reason=""):
        self.left = self.left or reason


class Ds:
    """The DS's side, message by message (no air): what PokeUDS says back, after the partner's moves."""

    def __init__(self, session):
        self.s, self.heard = session, comm.Stream()

    def hear(self):
        self.s.tick()
        out = []
        while (p := self.s.writer.next_packet()) is not None:
            out += [(m.cmd, m.data) for m in self.heard.feed(comm.Packet.unpack(p.pack()))]
        return out

    def say(self, cmd, data=b""):
        self.s._handle(comm.Message(cmd, data))
        return self.hear()

    def sync(self, a, b):
        return self.say(0x0007, bytes([a, b, 0xFF, 0x01]))

    def offer_all(self, records):
        for i, r in enumerate(records):
            self.say(g5.OFFER_ANNOUNCE[i], b"\x00")
            assert self.say(g5.OFFER[i], r) == [(0x0C17, b"")]

    def into_room(self):
        self.sync(0x16, 0x08)
        return self.sync(0x12, 0x08)

    def take_offers(self, said):
        """PokeUDS's offers in ``said``, each acknowledged as the DS does: -> the records by slot."""
        shown = {}
        while True:
            offers = [(g5.OFFER.index(c), d) for c, d in said if c in g5.OFFER]
            if not offers:
                return shown
            shown.update(offers)
            said = self.say(0x0C17)


def synced(said, a, b):
    return (0x0008, bytes([a, b])) in said


def session(remote, check=None):
    return g5.Session("SAM", 1, 2, 0x15, HOST, DS, [], remote=remote, check=check, fodder=lambda i: STAND_INS[i])


def test_a_touch_trade_offers_the_dss_own_three_back_and_picks_what_it_picks():
    s = session(ds_remote.MirrorRemote())
    ds = Ds(s)
    ds.into_room()
    said = []
    for i, r in enumerate(MINE):
        ds.say(g5.OFFER_ANNOUNCE[i], b"\x00")
        said += ds.say(g5.OFFER[i], r)
    assert ds.take_offers(said) == dict(enumerate(MINE))                       # its own three, slot for slot
    assert ds.say(0x0C00, b"\x0a") == [(0x0C00, b"\x0a")]                     # the mirror chose to trade too
    assert synced(ds.sync(0x1A, 0x08), 0x1A, 0x08)
    picked = ds.say(0x0C0F, b"\x01")
    assert picked == [(0x0C0F, b"\x01"), (0x0C0A, b"\x01")]                   # PokeUDS picks once the DS has
    ds.say(0x0C16, g5.TRADE_STATE)
    assert ds.say(0x0C01, MINE[1]) == [(0x0C17, b""), (0x0C16, g5.TRADE_STATE), (0x0C01, MINE[1])]
    assert ds.say(0x0C17) == [(0x0C00, b"\x0b")]
    assert synced(ds.sync(0x1C, 0x08), 0x1C, 0x08)
    assert ds.sync(0x1E, 0x08)[-1] == (0x0008, bytes([0x1E, 0x08]))           # no answer before the DS's
    assert ds.say(0x0C00, b"\x0d") == [(0x0C00, b"\x0d")]
    ds.sync(0x1D, 0x08)
    assert ds.sync(0x0D, 0x08)[-1] == (0x0C03, b"\x00")
    assert s.last_trade == (MINE[1], MINE[1]) and s.trades == 1                # its own Gurdurr, both ways


def test_the_menu_pick_and_answer_wait_for_the_partner():
    pair = Pair()
    me, them = pair.sides
    s = session(me)
    ds = Ds(s)
    ds.into_room()
    ds.offer_all(MINE)
    assert pair.boxes[(0, 0, "offers")] == b"".join(MINE)                      # the DS's offers go to the partner
    assert ds.hear() == []                                                     # nothing to offer yet
    them.send("offers", b"".join(THEIRS[:2]) + bytes(220))
    assert ds.take_offers(ds.hear()) == {0: THEIRS[0], 1: THEIRS[1]}
    them.send("offers", b"".join(THEIRS))
    assert ds.take_offers(ds.hear()) == {2: THEIRS[2]}
    assert ds.say(0x0C00, b"\x0a") == []                                       # PokeUDS chooses when the partner has
    assert pair.boxes[(0, 0, "choice")] == b"\x01"
    held = ds.sync(0x1A, 0x08)
    assert not synced(held, 0x1A, 0x08)
    assert ds.say(0x0C0F, b"\x01") == []
    them.send("choice", b"\x01")
    let_go = ds.hear()
    assert let_go[0] == (0x0C00, b"\x0a") and synced(let_go, 0x1A, 0x08)
    assert let_go[-2:] == [(0x0C0F, b"\x01"), (0x0C0A, b"\x01")]
    ds.say(0x0C16, g5.TRADE_STATE)
    ds.say(0x0C01, THEIRS[2])                                                  # the DS wants the partner's Golett
    assert pair.boxes[(0, 0, "pick")] == bytes([1, 2])
    assert not synced(ds.sync(0x1C, 0x08), 0x1C, 0x08)                         # PokeUDS has not picked yet
    them.send("pick", bytes([1, 0]))                                           # the partner's DS wants the Boldore
    assert ds.hear()[-1] == (0x0C01, MINE[0])
    let_go = ds.say(0x0C17)                                                    # the DS has PokeUDS's pick
    assert let_go[0] == (0x0C00, b"\x0b") and synced(let_go, 0x1C, 0x08)
    ds.sync(0x1E, 0x08)
    ds.say(0x0C00, b"\x0d")
    assert pair.boxes[(0, 0, "answer")] == bytes([1, 0x0D])
    assert not synced(ds.sync(0x1D, 0x08), 0x1D, 0x08)                         # waits for the partner's answer
    them.send("answer", bytes([1, 0x0D]))
    yes = ds.hear()
    assert yes[0] == (0x0C00, b"\x0d") and synced(yes, 0x1D, 0x08)
    assert ds.sync(0x0D, 0x08)[-1] == (0x0C03, b"\x00")
    assert s.last_trade == (MINE[0], THEIRS[2]) and me.round == 1


def test_a_no_from_the_partner_sends_both_to_pick_again():
    pair = Pair()
    me, them = pair.sides
    s = session(me)
    ds = Ds(s)
    ds.into_room()
    ds.offer_all(MINE)
    them.send("offers", b"".join(THEIRS))
    ds.take_offers(ds.hear())
    them.send("choice", b"\x01")
    ds.say(0x0C00, b"\x0a")
    ds.sync(0x1A, 0x08)
    ds.say(0x0C0F, b"\x01")
    ds.say(0x0C01, THEIRS[0])
    them.send("pick", bytes([1, 1]))
    ds.hear()
    ds.say(0x0C17)
    ds.sync(0x1C, 0x08)
    ds.sync(0x1E, 0x08)
    ds.say(0x0C00, b"\x0d")
    them.send("answer", bytes([1, 0x0E]))
    no = ds.hear()
    assert (0x0C00, b"\x0e") in no
    ds.sync(0x1D, 0x08)
    assert ds.sync(0x19, 0x08)[-1] == (0x0008, bytes([0x19, 0x08]))            # no pick until the partner's next
    ds.say(0x0C01, THEIRS[1])
    assert pair.boxes[(0, 0, "pick")] == bytes([2, 1])
    them.send("pick", bytes([2, 2]))
    assert ds.hear()[-1] == (0x0C01, MINE[2])
    assert s.trades == 0


def test_a_refused_offer_has_a_stand_in_and_picking_it_is_a_no():
    pair = Pair()
    me, them = pair.sides

    def check(record):
        return ("PKHeX finds something the games never released", "") if record == THEIRS[1] else (None, "fine")

    events = []
    s = session(me, check)
    s.on_event = lambda kind, detail=None: events.append(kind)
    ds = Ds(s)
    ds.into_room()
    ds.offer_all(MINE)
    them.send("offers", b"".join(THEIRS))
    assert ds.take_offers(ds.hear()) == {0: THEIRS[0], 1: STAND_INS[1], 2: THEIRS[2]}
    assert "refused" in events and "never released" in me.refusals[0]
    them.send("choice", b"\x01")
    ds.say(0x0C00, b"\x0a")
    ds.sync(0x1A, 0x08)
    ds.say(0x0C0F, b"\x01")
    ds.say(0x0C01, STAND_INS[1])                                               # the stand-in
    them.send("pick", bytes([1, 0]))
    ds.hear()
    ds.say(0x0C17)
    ds.sync(0x1C, 0x08)
    assert (0x0C00, b"\x0e") in ds.sync(0x1E, 0x08)                            # no at once
    ds.say(0x0C00, b"\x0d")
    assert pair.boxes[(0, 0, "answer")] == bytes([1, 0x0E])                    # and the partner hears no


def test_a_partner_who_leaves_at_the_menu_takes_pokeuds_out_of_the_room():
    pair = Pair()
    me, them = pair.sides
    s = session(me)
    ds = Ds(s)
    ds.into_room()
    ds.offer_all(MINE)
    them.send("offers", b"".join(THEIRS))
    ds.take_offers(ds.hear())
    ds.say(0x0C00, b"\x0a")
    ds.sync(0x1A, 0x08)
    them.send("choice", b"\x02")
    out = ds.hear()
    assert out[0] == (0x0C00, b"\x04") and synced(out, 0x1A, 0x08) and s.ending
    assert ds.say(0x0C0F, b"\x01") == [(0x0C0F, b"\x02")]                      # PokeUDS chose to leave
    assert not s.aborted


def test_a_partner_gone_mid_trade_drops_the_ds():
    pair = Pair()
    me = pair.sides[0]
    s = session(me)
    ds = Ds(s)
    ds.into_room()
    ds.offer_all(MINE)
    me.left = "the partner left"                                               # what this side hears of them
    ds.hear()
    assert s.aborted == "the partner left"


def run(radio, remote, out, touch=False, fodder=None):
    done = threading.Event()

    def go():
        try:
            g5.run(radio, [], output=out, name="ASH", tid=1, sid=2, remote=remote, touch=touch, fodder=fodder)
        finally:
            done.set()

    threading.Thread(target=go, daemon=True).start()
    return done


def test_a_touch_trade_with_the_demo_ds_evolves_its_own_pokemon(tmp_path):
    radio = DemoDsRadio("white", pick=1)                     # it picks its own Gurdurr
    assert run(radio, ds_remote.MirrorRemote(), tmp_path, touch=True).wait(40)
    got = radio.ds.received
    assert len(got) == 1 and pk45.summary(pk45.plain(got[0], 5), 5).species == 534     # Conkeldurr
    assert radio.ds.host_pick == radio.ds.offers[1]           # it gave the Gurdurr
    assert not list(tmp_path.glob("*.pk5"))                   # nothing kept


def test_two_demo_dses_trade_online(tmp_path):
    pair = Pair()
    a, b = DemoDsRadio("white", pick=1), DemoDsRadio("black", pick=2)
    done = [run(a, pair.sides[0], tmp_path / "a"), run(b, pair.sides[1], tmp_path / "b")]
    assert all(d.wait(60) for d in done)
    # A's DS picked B's offer 2 (its Gurdurr), B's DS A's offer 3 (its Patrat): each gives what the other picked.
    assert a.ds.host_pick == a.ds.offers[2] and b.ds.host_pick == b.ds.offers[1]
    assert pk45.summary(pk45.plain(a.ds.received[0], 5), 5).species == 534          # B's Gurdurr, evolved
    assert pk45.summary(pk45.plain(b.ds.received[0], 5), 5).species == 504          # A's Patrat


def test_online_pokeuds_calls_the_ds_only_once_a_partner_is_there(tmp_path):
    pair = Pair()
    me = pair.sides[0]
    me.paired = False
    radio = DemoDsRadio("white")
    host = g5.Host(radio, offers=[], name="ASH", tid=1, sid=2, remote=me, fodder=lambda i: STAND_INS[i])
    events = []
    host.events = lambda kind, detail=None: events.append(kind)
    try:
        host.start()
        threading.Event().wait(0.6)
        assert host.target is None and "waiting" in events
        me.paired = True
        threading.Event().wait(0.6)
        assert host.target == radio.ds.mac
    finally:
        host.stop()
        radio.close()


def test_two_command_line_runs_trade_gen5_online_through_a_relay(tmp_path):
    """`pokeuds ds trade bw_b2w2 --online-code desk` beside a demo White, and again beside a demo Black, through a
    loopback relay: both trade (PKHeX checking the partner's offers), keep nothing, and end when the demo DSes leave."""
    import os
    import subprocess
    import sys
    from pathlib import Path

    from pokeuds import pkhex, status
    from tests.fake_relay import Store, serve

    if pkhex.helper_path() is None:
        pytest.skip("PKHeX helper not built")
    root = Path(__file__).resolve().parents[1]
    url, stop = serve(Store())
    env = dict(os.environ, POKEUDS_RELAYS=url, POKEUDS_DATA=str(tmp_path / "data"), POKEUDS_STATUS="1")
    runs = [subprocess.Popen([sys.executable, "-m", "pokeuds", "ds", "trade", "bw_b2w2", "--radio", f"demo:{game}",
                              "--online-code", "desk", "--output", str(tmp_path / game)],
                             cwd=root, env=env, stdout=subprocess.PIPE, stderr=subprocess.STDOUT, text=True)
            for game in ("white", "black")]
    try:
        outputs = [run.communicate(timeout=150)[0] for run in runs]
        assert [run.returncode for run in runs] == [0, 0], outputs
        for text in outputs:
            assert "[online] looking for a partner: gen5, code desk" in text and "[done] trade 1 complete" in text
            assert "evolved into Gigalith" in text                   # each DS picked the other's Boldore
            events = [e for e in map(status.parse, text.splitlines()) if e and e["event"] == "online"]
            assert any(e.get("offer") for e in events), events      # the session panel's "Their DS offers"
        assert not list(tmp_path.rglob("*.pk5"))
    finally:
        for run in runs:
            if run.poll() is None:
                run.kill()
        stop()
