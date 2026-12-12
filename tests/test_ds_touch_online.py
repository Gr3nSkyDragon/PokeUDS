"""A DS trade's Touch Trade and online trade (pokeuds.games.ds.remote, gen4trade.Session with a remote), and the
simulated DS (pokeuds.radio.demo_ds) that runs them without the board."""

import os
import struct
import threading
import time

import pytest

from pokeuds import pk45
from pokeuds.games.ds import gen4comm as comm
from pokeuds.games.ds import gen4trade as gt
from pokeuds.games.ds import remote as ds_remote
from pokeuds.games.ds import union
from pokeuds.radio.demo_ds import DemoDsRadio, demo_record, evolve


class Pair:
    """Two ``Remote``s joined in memory, each with its own rounds, as two PokeUDS apps over the relays."""

    def __init__(self):
        self.boxes = {}
        self.sides = [Side(self, 0), Side(self, 1)]


class Side:
    def __init__(self, pair, me):
        self.pair, self.me, self.round = pair, me, 0
        self.refusals, self.left, self.paired = [], "", True

    def ready(self):
        return self.paired

    def send(self, key, data):
        self.pair.boxes[(self.me, self.round, key)] = bytes(data)

    def get(self, key):
        return self.pair.boxes.get((1 - self.me, self.round, key))

    def next_round(self):
        self.round += 1

    def refuse(self, reason):
        self.refusals.append(reason)

    def gone(self):
        return self.left

    def close(self, reason=""):
        pass


class Ds:
    """A DS scripted from a retail trade's messages, talking to a Session (no air)."""

    def __init__(self, session):
        self.session, self.writer, self.heard = session, comm.Writer(), comm.Stream()

    def say(self, *messages):
        for cmd, data in messages:
            self.writer.send(cmd, data)
        while (b := self.writer.next_buffer()) is not None:
            self.session.from_ds(b)
        return self.hear()

    def hear(self):
        """What PokeUDS says next (after the remote partner's moves)."""
        self.session.tick()
        out = []
        while True:
            slots = self.session.next_slots()
            if not slots[0] and not slots[1]:
                return out
            if slots[0]:
                self.heard.table = self.session.ds.table
                out += [(m.cmd, m.data) for m in self.heard.feed_buffer(slots[0])]

    def into_trade_room(self, party):
        info = bytearray(104)
        info[32:48] = pk45.encode_g4("FLY", 8)
        self.say((6, b"FREAK\x00"))
        self.say((3, bytes(info)))
        self.say((16, b"\x64"))
        said = self.say((99, b"\x03"))
        self.say((16, b"\x03"))
        self.say((16, b"\x50"))
        self.say((16, b"\x51"))
        return said, self.say((22, gt.party_struct(party)))


def session(remote=None, offer=None, check=None, events=None):
    info = union.user_info("LUCAS", 12345, 54321, female=False, look=11)
    log = events if events is not None else []
    return gt.Session(info[0x10:0x30], union.mac_for(12345, 54321), bytes(6), offer, remote=remote, check=check,
                      on_event=lambda kind, detail=None: log.append((kind, detail)))


def statuses(said):
    return [d[0] for c, d in said if c == 24]


def test_a_touch_trade_shows_the_ds_its_own_party_and_picks_what_it_picks():
    party = [demo_record(16, 1, "PIDGEY", 5), demo_record(64, 2, "KADABRA", 30)]
    events = []
    s = session(ds_remote.MirrorRemote(), events=events)
    ds = Ds(s)
    accepted, answer = ds.into_trade_room(party)
    assert accepted == [(103, b"\x03")]                        # the mirror is always there
    assert answer[0][0] == 22 and gt.party_records(answer[0][1]) == party
    ds.say((27, b"\x00"))
    ds.say((28, bytes(136)))
    assert ds.say((29, gt.CHATOT_CRY)) == [(23, b"\x00")]
    assert ds.say((23, b"\x01"), (24, b"\x02")) == [(23, b"\x01"), (24, b"\x02"), (23, b"\x01")]   # its own pick
    assert ds.say((24, b"\x03")) == [(24, b"\x03")]
    assert s.received == [party[1]] and s.last_trade == (party[1], party[1])
    assert [k for k, _ in events].count("traded") == 1


def test_a_touch_trade_takes_a_no_and_a_second_pick():
    party = [demo_record(16, 1, "PIDGEY", 5), demo_record(64, 2, "KADABRA", 30)]
    s = session(ds_remote.MirrorRemote())
    ds = Ds(s)
    ds.into_trade_room(party)
    for m in ((27, b"\x00"), (28, bytes(136)), (29, gt.CHATOT_CRY)):
        ds.say(m)
    ds.say((23, b"\x00"), (24, b"\x02"))
    assert statuses(ds.say((24, b"\x04"))) == [gt.STATUS_DECLINED]    # answered once, not again by the mirror
    assert ds.hear() == []
    assert statuses(ds.say((23, b"\x01"), (24, b"\x02"))) == [gt.STATUS_CHOSE]
    assert statuses(ds.say((24, b"\x03"))) == [gt.STATUS_CONFIRMED] and s.received == [party[1]]
    quit_ = ds.say((23, b"\x0c"), (24, b"\x01"))
    assert statuses(quit_) == [gt.STATUS_QUIT] and ds.hear() == []    # left once


def two_in_the_trade_room(parties, check=None):
    pair = Pair()
    events = ([], [])
    sessions = [session(pair.sides[i], check=check, events=events[i]) for i in range(2)]
    dses = [Ds(s) for s in sessions]
    first = dses[0].into_trade_room(parties[0])[1]
    assert first == []                                         # PokeUDS waits for the partner's party
    second = dses[1].into_trade_room(parties[1])[1]
    first = dses[0].hear()
    return pair, sessions, dses, events, first, second


def test_two_online_sessions_trade_each_ds_with_the_other():
    a_party = [demo_record(64, 1, "KADABRA", 30), demo_record(399, 2, "BIDOOF", 12)]
    b_party = [demo_record(67, 3, "MACHOKE", 30), demo_record(161, 4, "SENTRET", 9)]
    pair, (sa, sb), (a, b), events, first, second = two_in_the_trade_room([a_party, b_party])
    assert gt.party_records(first[0][1]) == b_party and gt.party_records(second[0][1]) == a_party
    for ds in (a, b):
        for m in ((27, b"\x00"), (28, bytes(136)), (29, gt.CHATOT_CRY)):
            ds.say(m)
    assert a.say((23, b"\x00"), (24, b"\x02")) == []           # PokeUDS chooses when the partner does
    said = b.say((23, b"\x01"), (24, b"\x02"))
    assert said == [(23, b"\x00"), (24, b"\x02"), (23, b"\x00")]   # B's DS sees A's pick: slot 0
    assert a.hear() == [(23, b"\x01"), (24, b"\x02"), (23, b"\x01")]
    # A says no: both choose again, and B's DS is told once.
    assert statuses(a.say((24, b"\x04"))) == [gt.STATUS_DECLINED]
    assert statuses(b.hear()) == [gt.STATUS_DECLINED] and statuses(b.hear()) == []
    assert ("partner declined", None) in events[1]
    # Both pick again (B its first this time), both say yes: the trade goes through on both sides.
    a.say((23, b"\x00"), (24, b"\x02"))
    assert statuses(b.say((23, b"\x00"), (24, b"\x02"))) == [gt.STATUS_CHOSE]
    assert statuses(a.hear()) == [gt.STATUS_CHOSE]
    assert a.say((24, b"\x03")) == []                          # waits for B's yes
    assert statuses(b.say((24, b"\x03"))) == [gt.STATUS_CONFIRMED]
    assert statuses(a.hear()) == [gt.STATUS_CONFIRMED]
    assert sa.last_trade == (a_party[0], b_party[0]) and sb.last_trade == (b_party[0], a_party[0])
    assert pair.sides[0].round == pair.sides[1].round == 1


def test_an_online_partners_pokemon_that_fails_the_check_is_left_out():
    bad, good = demo_record(25, 1, "BAD", 5), demo_record(64, 2, "KADABRA", 30)
    check = lambda record: ("an unreleased item", "") if record == bad else (None, "fine")
    pair, (sa, sb), (a, b), events, first, second = two_in_the_trade_room(
        [[demo_record(1, 9, "BULBA", 5)], [bad, good]], check=check)
    assert gt.party_records(first[0][1]) == [good]             # A's DS sees B's party without the refused one
    assert pair.sides[0].refusals == ["slot 1: an unreleased item"]
    for ds in (a, b):
        for m in ((27, b"\x00"), (28, bytes(136)), (29, gt.CHATOT_CRY)):
            ds.say(m)
    b.say((23, b"\x01"), (24, b"\x02"))                        # B's DS picks the good one, its slot 2
    assert a.hear() == [(23, b"\x00"), (24, b"\x02"), (23, b"\x00")]   # A's PokeUDS slot 1
    b.say((23, b"\x00"), (24, b"\x04"))                        # B says no and picks the refused one at once:
    b.say((23, b"\x00"), (24, b"\x02"))
    assert statuses(a.hear()) == [gt.STATUS_DECLINED]          # A's DS hears the no, and is shown no new pick
    assert any(k == "refused" for k, _ in events[0]) and statuses(a.hear()) == []


def test_when_the_online_partner_leaves_the_room_pokeuds_leaves_too():
    pair, (sa, sb), (a, b), events, *_ = two_in_the_trade_room([[demo_record(1, 1, "A", 5)], [demo_record(4, 2, "B", 5)]])
    assert statuses(b.say((23, b"\x0c"), (24, b"\x01"))) == [gt.STATUS_QUIT]
    assert statuses(a.hear()) == [gt.STATUS_QUIT] and ("partner quit", None) in events[0]
    pair2, (s2, _), (c, _), events2, *_ = two_in_the_trade_room([[demo_record(1, 1, "A", 5)], [demo_record(4, 2, "B", 5)]])
    pair2.sides[0].left = "the partner left"
    assert statuses(c.hear()) == [gt.STATUS_QUIT] and ("partner gone", "the partner left") in events2[0]


def test_a_trade_proposal_waits_for_an_online_partner(monkeypatch):
    pair = Pair()
    pair.sides[0].paired = False
    events = []
    s = session(pair.sides[0], events=events)
    ds = Ds(s)
    info = bytearray(104)
    ds.say((6, b"FREAK\x00"))
    ds.say((3, bytes(info)))
    ds.say((16, b"\x64"))
    assert ds.say((99, b"\x03")) == [] and ("waiting", None) in events
    assert ds.hear() == []
    pair.sides[0].paired = True
    assert ds.hear() == [(103, b"\x03")]
    s2 = session(Pair().sides[0])
    s2.remote.paired = False
    ds2 = Ds(s2)
    ds2.say((99, b"\x03"))
    monkeypatch.setattr(gt, "HOLD_PROPOSAL", -1.0)
    assert ds2.hear() == [(103, bytes([gt.ACTIVITY_DECLINED]))]


def test_the_demo_ds_evolves_what_a_trade_evolves():
    got, before, after = evolve(demo_record(64, 7, "KADABRA", 30))
    s = pk45.summary(pk45.plain(got, 4), 4)
    assert (before, after, s.species, s.nickname) == (64, 65, 65, "ALAKAZAM")
    nicknamed, _, _ = evolve(demo_record(64, 7, "ZAPPY", 30))
    assert pk45.summary(pk45.plain(nicknamed, 4), 4).nickname == "ZAPPY"
    same, before, after = evolve(demo_record(399, 8, "BIDOOF", 5))
    assert before == after == 399


def run_host(radio, **kw):
    """gen4trade.run against a demo DS, in a thread: (thread, captured stdout lines via run's prints)."""
    done = threading.Event()

    def go():
        try:
            gt.run(radio, kw.pop("offers", []), name="POKEUDS", tid=1, sid=2, **kw)
        finally:
            done.set()

    thread = threading.Thread(target=go, daemon=True)
    thread.start()
    return done


def test_pokeuds_trades_with_the_demo_ds_from_its_queue_and_by_touch_trade(tmp_path):
    offer = demo_record(25, 0x25, "PIKACHU", 20)
    queue = DemoDsRadio("heartgold")
    assert run_host(queue, offers=[offer], output=tmp_path / "queue").wait(30)
    assert queue.ds.received == [offer]
    saved = list((tmp_path / "queue").glob("*.pk4"))
    assert len(saved) == 1 and pk45.summary(saved[0].read_bytes(), 4).species == 67      # its Machoke
    touch = DemoDsRadio("platinum")
    assert run_host(touch, output=tmp_path / "touch", remote=ds_remote.MirrorRemote(), touch=True).wait(30)
    assert [pk45.summary(pk45.plain(r, 4), 4).species for r in touch.ds.received] == [65]   # its Kadabra, evolved
    assert not list((tmp_path / "touch").glob("*.pk4"))                                   # nothing kept


def test_two_pokeuds_trade_online_each_beside_a_demo_ds(tmp_path):
    pair = Pair()
    radios = [DemoDsRadio("platinum"), DemoDsRadio("soulsilver")]
    dones = [run_host(radios[i], output=tmp_path / str(i), remote=pair.sides[i], check=lambda r: (None, ""))
             for i in range(2)]
    assert all(d.wait(40) for d in dones)
    species = [[pk45.summary(pk45.plain(r, 4), 4).species for r in radio.ds.received] for radio in radios]
    assert species == [[68], [65]]            # Platinum got the Machoke (Machamp), SoulSilver the Kadabra (Alakazam)
    assert not list(tmp_path.rglob("*.pk4"))


def test_the_trade_page_runs_ds_online_and_touch_trades(monkeypatch):
    from pokeuds import pkhex
    from pokeuds.app import catalog
    from pokeuds.app.settings import Settings

    entry = catalog.BY_KEY["dppt_hgss"]
    assert catalog.online_ready(entry)
    s = Settings(radio="esp32", port="COM9", output="out", trainer_name="ASH", online_code=" desk ")
    run = catalog.command(entry, s, offer=["a.pk4"], role="host", online=True)
    assert run[:3] == ["ds", "trade", "dppt_hgss"] and "--offer" not in run
    assert run[-3:] == ["--online", "--online-code", "desk"]
    assert catalog.command(entry, s, offer=["a.pk4"], role="host", touch=True)[-1] == "--touch-trade"
    monkeypatch.setattr(pkhex, "helper_path", lambda: "pkhex.exe")
    assert catalog.missing_for_start(entry, s, [], online=True) == []        # no queue needed
    assert catalog.missing_for_start(entry, s, [], touch=True) == []
    monkeypatch.setattr(pkhex, "helper_path", lambda: None)
    assert ["PKHeX" in p for p in catalog.missing_for_start(entry, s, [], online=True)] == [True]
    assert catalog.missing_for_start(entry, s, [], touch=True) == []         # a Touch Trade checks nothing
    demo = Settings(radio="demo", port="platinum", trainer_name="ASH")
    assert catalog.missing_for_start(entry, demo, [], touch=True) == []      # the simulated DS stands in for the board
    assert any("ESP32" in p for p in catalog.missing_for_start(entry, Settings(radio="demo", port="red"), [], touch=True))
    assert any("only in the DS games" in p for p in catalog.missing_for_start(catalog.BY_KEY["xy"], demo, None))
    gen5 = catalog.BY_KEY["bw_b2w2"]                                         # BW / B2W2 the same way
    assert catalog.online_ready(gen5)
    assert catalog.command(gen5, s, offer=["a.pk5"], role="host", touch=True)[-1] == "--touch-trade"
    assert catalog.missing_for_start(gen5, s, [], touch=True) == []
    assert ["PKHeX" in p for p in catalog.missing_for_start(gen5, s, [], online=True)] == [True]
    monkeypatch.setattr(pkhex, "helper_path", lambda: "pkhex.exe")
    assert catalog.missing_for_start(gen5, s, [], online=True) == []


@pytest.mark.parametrize("argv,why", [
    (["ds", "trade", "dppt_hgss", "--radio", "demo:platinum", "--touch-trade", "--online"], "do not go together"),
    (["ds", "trade", "dppt_hgss", "--radio", "demo:platinum", "--touch-trade", "--offer", "a.pk4"], "leave out --offer"),
    (["ds", "trade", "dppt_hgss", "--radio", "demo:platinum", "--online-code", "x", "--offer", "a.pk4"],
     "leave out --offer"),
    (["ds", "trade", "dppt_hgss", "--radio", "demo:red", "--touch-trade"], "simulated DS"),
    (["ds", "trade", "dppt_hgss", "--radio", "demo:platinum"], "choose a .pk4"),
])
def test_the_ds_command_line_says_what_a_trade_takes(argv, why, tmp_path, monkeypatch):
    from pokeuds import cli

    monkeypatch.setenv("POKEUDS_DATA", str(tmp_path))
    with pytest.raises(SystemExit) as stop:
        cli.main(argv)
    assert why in str(stop.value)


def test_two_command_line_runs_trade_ds_online_through_a_relay(tmp_path):
    """`pokeuds ds trade --online-code desk` beside a demo Platinum, and again beside a demo SoulSilver, through a
    loopback relay: both trade (PKHeX checking the partner's party), keep nothing, and end when the demo DSes leave."""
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
    runs = [subprocess.Popen([sys.executable, "-m", "pokeuds", "ds", "trade", "dppt_hgss", "--radio", f"demo:{game}",
                              "--online-code", "desk", "--output", str(tmp_path / game)],
                             cwd=root, env=env, stdout=subprocess.PIPE, stderr=subprocess.STDOUT, text=True)
            for game in ("platinum", "soulsilver")]
    try:
        outputs = [run.communicate(timeout=150)[0] for run in runs]
        assert [run.returncode for run in runs] == [0, 0], outputs
        for text in outputs:
            assert "[online] looking for a partner: gen4, code desk" in text and "[done] trade 1 complete" in text
            assert "evolved into" in text
            events = [e for e in map(status.parse, text.splitlines()) if e and e["event"] == "online"]
            assert any(e.get("offer") for e in events), events      # the session panel's "Their DS offers"
        assert not list(tmp_path.rglob("*.pk4"))
    finally:
        for run in runs:
            if run.poll() is None:
                run.kill()
        stop()
