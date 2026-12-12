"""The demo radio for the DS games: a simulated Gen 4 DS in the Union Room, for trying a DS trade without hardware.

``--radio demo:platinum`` (or diamond, pearl, heartgold, soulsilver) stands in for the ESP32 board in its NiFi host
mode: it takes the commands ``games.ds.gen4trade.Host`` sends the board (host mode, beacons, frames, CMDs) and answers
with the events a board would (the DS's frames, each CMD's report), every reply heard. Behind it a DS plays the
game's side of the Union Room, scripted from the messages of a retail trade: it joins PokeUDS's trainer, asks for a
trade, sends its party (a Kadabra and a Bidoof; HeartGold and SoulSilver a Machoke and a Sentret), offers the first,
says yes once PokeUDS has chosen, then leaves.

It evolves a Kadabra or Machoke it receives, as the game does, so a Touch Trade shows its point; what it
receives is kept in a ``pokeuds-demo-ds-*`` folder in the temp folder. Two PokeUDS runs online, each with a demo DS,
trade with each other through the relays.

A development and demonstration aid like ``demo``: it proves nothing about a real DS (its timing is not a DS's).
"""

from __future__ import annotations

import logging
import struct
import tempfile
import threading
import time
from pathlib import Path

from .. import pk45
from ..games.ds import gen4comm as comm
from ..games.ds import gen4trade as gt
from ..games.ds import union
from .esp32_wire import Frame

log = logging.getLogger(__name__)

GAMES = {"diamond": "Diamond", "pearl": "Pearl", "platinum": "Platinum", "heartgold": "HeartGold",
         "soulsilver": "SoulSilver"}
GEN5_GAMES = {"black": "Black", "white": "White", "black2": "Black 2", "white2": "White 2"}
ALL_GAMES = {**GAMES, **GEN5_GAMES}
# Kadabra, Machoke, Graveler, Haunter; Boldore, Gurdurr (no item needed; Karrablast and Shelmet only for each other)
TRADE_EVOLUTIONS = {64: 65, 67: 68, 75: 76, 93: 94, 525: 526, 533: 534}
CMD_STOP = union.CMD_STOP
DEMO_MAC = bytes.fromhex("0009bfde4d01")
STATUS_NAMES = {gt.STATUS_QUIT: "quit", gt.STATUS_CHOSE: "chose", gt.STATUS_CONFIRMED: "yes",
                gt.STATUS_DECLINED: "no"}


def _name(text: str, chars: int, gen: int) -> bytes:
    if gen == 4:
        return pk45.encode_g4(text, chars)
    return (text.encode("utf-16-le") + bytes([0xFF, 0xFF])).ljust(2 * chars, bytes(1))


def demo_record(species: int, pid: int, nickname: str, level: int, game: str = "platinum", gen: int = 4) -> bytes:
    """An encrypted party record (236 bytes; Gen 5's 220): the fields a trade shows, the demo trainer as OT."""
    plain = bytearray(pk45.PARTY_SIZES[gen])
    struct.pack_into("<I", plain, 0x00, pid)
    struct.pack_into("<HH", plain, 0x08, species, 0)                 # species, no held item
    struct.pack_into("<HH", plain, 0x0C, 4242, 2424)                 # TID, SID
    plain[0x17] = 2                                                  # language: English
    struct.pack_into("<4H", plain, 0x28, 33, 45, 0, 0)               # Tackle, Growl
    plain[0x48:0x5E] = _name(nickname, 11, gen)
    plain[0x5F] = union.GAMES.get(game, 12) if gen == 4 else {"white": 20, "black": 21, "white2": 22,
                                                               "black2": 23}.get(game, 21)     # origin game
    plain[0x68:0x78] = _name("DEMO", 8, gen)
    plain[0x8C] = level
    return pk45.encrypt(bytes(plain))


def evolve(record: bytes, gen: int = 4) -> tuple[bytes, int, int]:
    """A received Pokemon as the game leaves it: a trade evolution done. -> (record, species before, after)."""
    from .. import species

    plain = bytearray(pk45.plain(record, gen))
    before = struct.unpack_from("<H", plain, 0x08)[0]
    after = TRADE_EVOLUTIONS.get(before, before)
    if after != before:
        struct.pack_into("<H", plain, 0x08, after)
        if pk45.summary(bytes(plain), gen).nickname.upper() == species.name(before).upper():   # not nicknamed
            plain[0x48:0x5E] = _name(species.name(after).upper(), 11, gen)
    return pk45.encrypt(bytes(plain)), before, after


class SimulatedDs:
    """The DS: its 802.11 join, its MP replies and the game's messages. ``deliver(type, payload)`` hands an event to
    whatever reads the board (a NIFI_RX with one of its frames, a NIFI_TX report)."""

    PICK = 0                                 # it offers the Pokemon in its first slot

    def __init__(self, game: str, deliver) -> None:
        self.game, self.deliver = game, deliver
        self.name = GAMES[game]
        self.mac = DEMO_MAC
        self.trainer = union.user_info("DEMO", 4242, 2424, female=False, look=11, game=game)[0x10:0x30]
        # Each brings a Pokemon a trade evolves: a Kadabra from Sinnoh, a Machoke from Johto (two demo DSes trading
        # online then show which went where).
        self.party = ([demo_record(67, 0x0D5D0067, "MACHOKE", 30, game), demo_record(161, 0x0D5D0161, "SENTRET", 9, game)]
                      if game in ("heartgold", "soulsilver") else
                      [demo_record(64, 0x0D5D0064, "KADABRA", 30, game), demo_record(399, 0x0D5D0399, "BIDOOF", 12, game)])
        self.folder = Path(tempfile.mkdtemp(prefix="pokeuds-demo-ds-"))
        self.lock = threading.RLock()
        self.host: bytes | None = None
        self.state = "scanning"              # scanning, joining, associated, left
        self.writer = comm.Writer()
        self.heard = comm.Stream(handler=self._message)
        self.seq = 0
        self.host_party: list[bytes] = []
        self.host_cursor = 0
        self.chosen = self.confirmed = self.host_chose = self.quitting = False
        self.room_open = False
        self.received: list[bytes] = []
        self.timers: list[threading.Timer] = []

    def say(self, text: str) -> None:
        log.info("demo DS: %s", text)
        print(f"[demo DS] {text}", flush=True)

    # -- what the host sends (the board's commands) --------------------------------------------------------------------

    def frame(self, mpdu: bytes) -> None:
        """A frame PokeUDS sent (TX_FRAME): a beacon, or the answer to an authentication or association."""
        with self.lock:
            if len(mpdu) < 24:
                return
            if mpdu[0] == 0x80 and self.state == "scanning" and union.describe_beacon(mpdu):
                self.host = mpdu[10:16]
                self.state = "joining"
                self.say(f"{self.name} sees PokeUDS's trainer in the Union Room and walks up to talk")
                self._later(0.3, self._authenticate)
            elif mpdu[0] == 0xB0 and mpdu[4:10] == self.mac:
                self._send_frame(b"\x00\x00\x00\x00" + self.host + self.mac + self.host + self._seq()
                                 + struct.pack("<HH", 0x0021, 1) + b"\x00\x00" + b"\x01\x02\x82\x84")
            elif mpdu[0] == 0x10 and mpdu[4:10] == self.mac and self.state == "joining":
                self.state = "associated"
                self.writer.send(6, b"FREAK\x00")

    def cmd(self, mpdu: bytes) -> None:
        """A CMD (NIFI_CMD): read the host's slot, answer with the next buffer, and report both as the board does."""
        with self.lock:
            if self.state != "associated" or len(mpdu) < 30:
                return
            cmd_seq = struct.unpack_from("<H", mpdu, 22)[0] >> 4
            header = struct.unpack_from("<H", mpdu, 28)[0]
            mp_seq = 0
            if header != comm.PARENT_EMPTY and len(mpdu) >= 30 + comm.PARENT_SIZE:
                self.heard.feed_buffer(comm.parent_slots(mpdu[30:30 + comm.PARENT_SIZE])[0])
                if len(mpdu) >= 30 + comm.PARENT_SIZE + 2:
                    mp_seq = struct.unpack_from("<H", mpdu, 30 + comm.PARENT_SIZE)[0]
            buffer = self.writer.next_buffer() or bytes([comm.FLAG_EMPTY]) + bytes([comm.FILL]) * comm.DATA
            reply = (b"\x18\x01\x00\x00" + self.host + self.mac + gt.MP_REPLY + self._seq()
                     + struct.pack("<H", comm.CHILD_HEADER) + buffer + struct.pack("<H", mp_seq))
            self._rx(reply)
            now = int(time.perf_counter() * 1e6) & 0xFFFFFFFF
            self.deliver(gt.EVT_NIFI_TX, struct.pack("<BBHIIIH", 1, 0, cmd_seq, now, now + 300, now + 600, 0))

    # -- the game -------------------------------------------------------------------------------------------------------

    def _message(self, m: comm.Message) -> None:
        """One of PokeUDS's messages, as the DS's game reacts to it."""
        w = self.writer
        if m.cmd == 7:                                       # FREAK answered: the DS's player info
            w.send(3, gt.player_info(self.trainer, self.mac, 1))
        elif m.cmd == 5:
            w.send(16, bytes([comm.SYNC_JOINED]))
        elif m.cmd == 17 and m.data:
            self._synced(m.data[0])
        elif m.table == "union" and m.cmd == 103 and m.data:
            if m.data[0] == gt.ACTIVITY_TRADE:
                self.say("PokeUDS agreed to trade")
                w.send(16, bytes([comm.SYNC_TRADE_AGREED]))
            else:
                self.say("PokeUDS declined the trade: the DS walks away")
                self._later(0.5, self._leave)
        elif m.table == "trade":
            self._trade_room(m)

    def _synced(self, n: int) -> None:
        w = self.writer
        if n == comm.SYNC_JOINED:
            self.say("asks PokeUDS's trainer for a trade")
            w.send(99, bytes([gt.ACTIVITY_TRADE]))
        elif n == comm.SYNC_TRADE_AGREED:
            w.send(16, bytes([comm.SYNC_TRADE_ROOM]))
        elif n == comm.SYNC_TRADE_ROOM:
            self.heard.table = "trade"                       # the rest of PokeUDS's buffer is the trade room's
            w.send(16, bytes([comm.SYNC_TRADE_ROOM_PARTIES]))
        elif n == comm.SYNC_TRADE_ROOM_PARTIES:
            w.send(22, gt.party_struct(self.party))
        elif n == comm.SYNC_TRADE_ROOM_LEFT:
            self.heard.table = "union"
            self._later(0.5, self._leave)

    def _trade_room(self, m: comm.Message) -> None:
        w = self.writer
        if m.cmd == 22:
            self.host_party = gt.party_records(m.data)
            self.say("PokeUDS's party: " + "; ".join(gt.describe_record(r) for r in self.host_party))
            w.send(27, b"\x00")
        elif m.cmd == 28:
            w.send(28, gt.pal_pad(self.trainer))
        elif m.cmd == 29:
            w.send(29, gt.CHATOT_CRY)
            self.room_open = True
        elif m.cmd == 23 and m.data:
            self.host_cursor = m.data[0]
            if self.room_open and not self.chosen and not self.quitting:
                self.chosen = True
                self.say(f"offers {gt.describe_record(self.party[self.PICK])}")
                w.send(23, bytes([self.PICK]))
                w.send(24, bytes([gt.STATUS_CHOSE]))
        elif m.cmd == 24 and m.data:
            status = m.data[0]
            if status == gt.STATUS_CHOSE and self.host_cursor < len(self.host_party):
                self.host_chose = True
                self.say(f"PokeUDS offers {gt.describe_record(self.host_party[self.host_cursor])}")
            elif status == gt.STATUS_CONFIRMED and self.confirmed:
                self._traded()
            elif status == gt.STATUS_DECLINED:
                self.say("PokeUDS said no: choosing again")
                self.chosen = self.confirmed = self.host_chose = False
                self.room_open = True
                w.send(23, bytes([self.PICK]))
            elif status == gt.STATUS_QUIT:
                if not self.quitting:
                    self.say("PokeUDS left the trade room")
                    self.quitting = True
                    w.send(23, bytes([gt.SLOT_QUIT]))
                    w.send(24, bytes([gt.STATUS_QUIT]))
                w.send(16, bytes([comm.SYNC_TRADE_ROOM_LEFT]))
            if self.chosen and self.host_chose and not self.confirmed and not self.quitting:
                self.confirmed = True
                self.say("says yes to the trade")
                w.send(24, bytes([gt.STATUS_CONFIRMED]))

    def _traded(self) -> None:
        got = self.host_party[self.host_cursor]
        sent = self.party[self.PICK]
        got, before, after = evolve(got)
        self.party[self.PICK] = got
        self.received.append(got)
        path = self.folder / f"received-{len(self.received)}.pk4"
        path.write_bytes(pk45.plain(got, 4)[:pk45.STORED_SIZE])
        from .. import species

        self.say(f"traded {gt.describe_record(sent)} for {gt.describe_record(got)}"
                 + (f": its {species.name(before)} evolved into {species.name(after)}" if after != before else "")
                 + f" (kept in {path})")
        self.say("leaves the trade room")
        self.quitting = True
        self.writer.send(23, bytes([gt.SLOT_QUIT]))
        self.writer.send(24, bytes([gt.STATUS_QUIT]))

    # -- the air ---------------------------------------------------------------------------------------------------------

    def _seq(self) -> bytes:
        self.seq = (self.seq + 1) & 0x0FFF
        return struct.pack("<H", self.seq << 4)

    def _rx(self, mpdu: bytes) -> None:
        now = int(time.perf_counter() * 1e6) & 0xFFFFFFFF
        header = struct.pack("<BbBBBBIIH", 7, -40, 4, 0, 0, 0, now, now, len(mpdu))
        self.deliver(union.EVT_NIFI_RX, header + mpdu)

    def _send_frame(self, mpdu: bytes) -> None:
        self._rx(mpdu)

    def _authenticate(self) -> None:
        with self.lock:
            if self.state == "joining" and self.host:
                self._send_frame(b"\xb0\x00\x00\x00" + self.host + self.mac + self.host + self._seq()
                                 + struct.pack("<HHH", 0, 1, 0))

    def _leave(self) -> None:
        with self.lock:
            if self.state != "associated":
                return
            self.state = "left"
            self.say("leaves the Union Room")
            self._send_frame(b"\xc0\x00\x00\x00" + self.host + self.mac + self.host + self._seq()
                             + struct.pack("<H", 3))

    def _later(self, seconds: float, action) -> None:
        timer = threading.Timer(seconds, action)
        timer.daemon = True
        self.timers.append(timer)
        timer.start()

    def close(self) -> None:
        for timer in self.timers:
            timer.cancel()


class SimulatedGen5Ds:
    """A Gen 5 DS in the Union Room (gen5comm): it beacons until a host's beacon names it, then joins, agrees to the
    trade it is asked for, offers three Pokemon (a Boldore, a Gurdurr, a Patrat), picks the host's offer number
    ``pick`` (0-2), says yes (or no once first, with ``say_no_once``), and after one trade leaves the room and the
    talk. Its messages, and when it sends them, are a retail White's in the captures.

    It steps in lockstep with the host's data sets (WM data sharing), as the retail DSes did: a poll (empty CMD) gets
    its packet for the next set once (0x8D2D), then 0x8000 until a new set comes; for ``ROOM_LOAD`` seconds after the
    trade room's sync it does not step at all (a retail White took 1.3 s). A set it sent no packet for is one its game
    never takes: it ends the talk with a communication error, as the retail Black did. Each packet has a count, set k
    holds packet k - 2 (every set of the retail captures), and every fifth packet is sent twice, as a DS that missed the
    MP ACK does (a seventh of a retail Black's replies to the board)."""

    BEACON_EVERY = 0.2
    ROOM_LOAD = 1.0

    def __init__(self, game: str, deliver, pick: int = 0, say_no_once: bool = False) -> None:
        from ..games.ds import gen5comm, gen5trade

        self.c, self.t = gen5comm, gen5trade
        self.game, self.deliver, self.pick, self.say_no = game, deliver, pick, say_no_once
        self.name = GEN5_GAMES[game]
        self.version = gen5trade.VERSIONS[game]
        self.mac = bytes.fromhex("0009bfde4d05")
        self.offers = [demo_record(525, 0x0D5D0525, "BOLDORE", 30, game, 5),
                       demo_record(533, 0x0D5D0533, "GURDURR", 30, game, 5),
                       demo_record(504, 0x0D5D0504, "PATRAT", 8, game, 5)]
        self.folder = Path(tempfile.mkdtemp(prefix="pokeuds-demo-ds-"))
        self.lock = threading.RLock()
        self.state = "scanning"
        self.host: bytes | None = None
        self.writer = gen5trade.Writer(to=gen5comm.TO_FROM_CLIENT)
        self.heard = gen5comm.Stream()
        self.seq = 0
        self.host_offers: dict[int, bytes] = {}
        self.host_pick: bytes | None = None
        self.received: list[bytes] = []
        self.rooms = 0
        self._offered = 0                    # its offers acknowledged so far
        self._awaiting = ""                  # what the host's next 0x0C17 acknowledges
        self._said_no = False
        self._leaving = False
        self._chose = False
        self._answered_no = False
        self._host_said_no = False           # the host answered no to this pick: both pick again
        self._announce = False
        self.state_error = False             # it saw something a retail DS would end the talk over
        self._started = False                # a set came: it shares data from then on (polls before get nothing)
        self._stepped = False                # its packet for the next set went out: it waits for that set
        self._last_set: int | None = None    # the last set's MP sequence number (a resend has the same)
        self._busy_until = 0.0               # loading a screen: no steps until then
        self._count = 0                      # its packets so far (each reply carries its packet's count)
        self._packets: dict[int, bytes] = {}   # by count: set k must hold packet k - 2
        self._again: bytes | None = None     # a reply to repeat, as when it did not hear the MP ACK
        self.timers: list[threading.Timer] = []
        self._stop = threading.Event()
        threading.Thread(target=self._beacons, name="demo-gen5-beacons", daemon=True).start()

    def say(self, text: str) -> None:
        log.info("demo DS: %s", text)
        print(f"[demo DS] {text}", flush=True)

    # -- the air ----------------------------------------------------------------------------------------------------------

    def _beacons(self) -> None:
        """Its own Union Room beacon, as a DS there sends one, until it has joined someone."""
        t = self.t
        user = t.user_data(name="DEMO", tid=4242, sid=2424, version=self.version, mac=self.mac)
        frame = t.beacon(self.mac, 13, user, 0x0D5D)
        while not self._stop.wait(self.BEACON_EVERY):
            with self.lock:
                if self.state == "scanning":
                    self._rx(frame)

    def frame(self, mpdu: bytes) -> None:
        with self.lock:
            if len(mpdu) < 24:
                return
            info = self.t.union_beacon(mpdu) if mpdu[0] == 0x80 else None
            if info and info["target"] == self.mac and self.state == "scanning":
                self.host, self.state = info["mac"], "joining"
                self.say(f"{self.name}: {info['name']} wants to talk (the request shows up); joining")
                self._later(0.3, self._authenticate)
            elif mpdu[0] == 0xB0 and mpdu[4:10] == self.mac and self.host:
                self._rx(b"\x00\x00\x00\x00" + self.host + self.mac + self.host + self._seq()
                         + struct.pack("<HH", 0x0021, 1) + b"\x00\x00" + b"\x01\x02\x82\x84")
            elif mpdu[0] == 0x10 and mpdu[4:10] == self.mac and self.state == "joining":
                self.state = "associated"
                self._announce = True            # its address, once the host's CMDs count it in (cmd)

    def cmd(self, mpdu: bytes) -> None:
        """A CMD: an empty one (a poll) is answered with its packet for the next set, once per step, after the first
        set; a full one (a data set) holding its packet (head 0x03) is read (slot 0, the host's) and answered empty,
        and one without (0x01, the host's own at the start) may be answered with its packet, as the retail DSes did."""
        c = self.c
        with self.lock:
            if self.state != "associated" or len(mpdu) < 30:
                return
            cmd_seq = struct.unpack_from("<H", mpdu, 22)[0] >> 4
            header = struct.unpack_from("<H", mpdu, 28)[0]
            body = struct.pack("<H", 0x8000)
            answer = not (header & 0x7FFF == c.PARENT_HEADER & 0x7FFF)        # a poll: its packet, if it has stepped
            if not answer and len(mpdu) >= 30 + c.PARENT_SIZE:
                holds_mine = bool(mpdu[30 + 2] & 0x02)       # the head's second bitmap: the set holds its packet
                mp_seq = struct.unpack_from("<H", mpdu, 30 + c.PARENT_SIZE)[0]
                if mp_seq != self._last_set and not self.state_error:
                    self._last_set = mp_seq
                    self._started = True                     # retail: the host's own sets (0x01) come first
                    slot1 = c.parent_slots(mpdu[30:30 + c.PARENT_SIZE])[1]
                    if holds_mine and (not self._stepped or slot1 != self._packets.get(mp_seq - 2, slot1)):
                        self.say("communication error: PokeUDS sent a data set this DS sent no packet for")
                        self.state_error = True
                        self._later(0.3, self._leave)
                    elif holds_mine:
                        self._stepped = False
                        # As a retail White: nothing of its own until a set holds its packet.
                        if self._announce:
                            self._announce = False
                            self.writer.send(0x0003, self.mac + bytes([0x01, 0x14, 0x00]))
                        self.heard_packet(c.Packet.unpack(c.parent_slots(mpdu[30:30 + c.PARENT_SIZE])[0]))
                answer = not holds_mine                      # a set without its packet may get it (a retail White's first)
            if answer and self._started and not self._stepped and time.perf_counter() >= self._busy_until \
                    and not self.state_error:
                p = self.writer.next_packet()
                self._stepped = True
                self._count += 1
                slot = p.pack() if p else c.idle(c.TO_FROM_CLIENT)
                self._packets[self._count] = slot
                self._packets.pop(self._count - 8, None)
                body = struct.pack("<H", c.CHILD_HEADER) + slot + struct.pack("<H", self._count)
                self._again = body if self._count % 5 == 0 else None     # every fifth comes twice
            elif self._again is not None and self._started:
                body, self._again = self._again, None
            self._rx(b"\x18\x01\x00\x00" + self.host + self.mac + gt.MP_REPLY + self._seq() + body)
            now = int(time.perf_counter() * 1e6) & 0xFFFFFFFF
            self.deliver(gt.EVT_NIFI_TX, struct.pack("<BBHIIIH", 1, 0, cmd_seq, now, now + 300, now + 600, 0))

    def heard_packet(self, packet) -> None:
        for m in self.heard.feed(packet):
            self._message(m.cmd, m.data)

    # -- the game -----------------------------------------------------------------------------------------------------------

    def _sync(self, a: int, b: int) -> None:
        self.writer.send(0x0007, bytes([a, b, 0xFF, 0x01]))

    def _message(self, cmd: int, d: bytes) -> None:
        w, t = self.writer, self.t
        if cmd == 0x0003:                                      # the host's address: ask in
            w.send(0x1403, self.mac + bytes([0x01, 0x00]))
        elif cmd == 0x1404:
            self._sync(0x02, 0x14)
        elif cmd == 0x1401 and d:
            if d[0] == self.c.ACTIVITY_TRADE:
                self.say("PokeUDS asks for a trade: yes")
                w.send(0x1402, bytes([1, 0, 0, 0]))
                self._sync(0x06, 0x14)
        elif cmd == 0x1400:
            w.send(0x1400)
            self._later(0.5, self._leave)
        elif cmd in t.OFFER and len(d) == t.PARTY_SIZE:
            slot = t.OFFER.index(cmd)
            if any(r[:4] == d[:4] for k, r in self.host_offers.items() if k != slot):
                # A player picks three different Pokemon from their boxes: the same one twice is no game's offer.
                self.say("communication error: PokeUDS offered the same Pokemon twice")
                self.state_error = True
                self._later(0.3, self._leave)
                return
            self.host_offers[slot] = d
            w.send(0x0C17)
            self._maybe_trade()
        elif cmd == 0x0C0E:                                    # the host's boxes: its own, and ready for the offers
            w.send(0x0C0E, t.BOX_VIEW)
            self._sync(0x12, 0x08)
        elif cmd == 0x0C17:
            if self._awaiting == "offer":
                self._offered += 1
                self._offer()
                self._maybe_trade()
            elif self._awaiting == "pick":
                self._awaiting = ""
                w.send(0x0C00, bytes([t.PHASE_PICKED]))
                self._sync(0x1C, 0x08)
        elif cmd == 0x0C01 and len(d) == t.PARTY_SIZE:     # the host's pick: which of its offers it takes
            self.host_pick = d
            w.send(0x0C17)
        elif cmd == 0x0C0B and d:                              # the host took an offer back
            self.host_offers.pop(d[0], None)
        elif cmd == 0x0C00 and d and d[0] in (t.PHASE_YES, t.PHASE_NO):
            self._host_said_no = d[0] == t.PHASE_NO
        elif cmd == 0x0008 and len(d) >= 2:
            self._synced(d[0], d[1])

    def _synced(self, a: int, b: int) -> None:
        w, t = self.writer, self.t
        if (a, b) == (0x02, 0x14):
            w.send(0x1405, t.player_info("DEMO", 4242, 2424, self.version))
        elif (a, b) == (0x06, 0x14):
            self._sync(0x16, 0x08)
        elif (a, b) == (0x16, 0x08):
            self._busy_until = time.perf_counter() + self.ROOM_LOAD      # loading the trade room
            self.rooms += 1
            w.send(0x0C10, bytes([0x18, 0]))              # its boxes after the host's (_message), as the retail DSes
        elif (a, b) == (0x12, 0x08):
            if self.received:                                 # traded once: leave the room, then the talk
                self._leaving = True
                w.send(0x0C00, bytes([t.PHASE_LEAVE]))
                self._sync(0x1A, 0x08)
            else:
                self._offered = 0
                self._offer()
        elif (a, b) == (0x1A, 0x08):
            if self._leaving:
                w.send(0x0C0F, b"\x02")
                self._sync(0x14, 0x08)
            else:
                w.send(0x0C0A, b"\x01")
                self._send_pick()
        elif (a, b) == (0x14, 0x08):
            self._sync(0x07, 0x14)
        elif (a, b) == (0x07, 0x14):
            self._sync(0x02, 0x14)
        elif (a, b) == (0x1C, 0x08):
            self._sync(0x1E, 0x08)
        elif (a, b) == (0x1E, 0x08):
            no = self.say_no and not self._said_no
            self._said_no = self._said_no or no
            self.say("says no to the trade, once" if no else "says yes to the trade")
            w.send(0x0C00, bytes([t.PHASE_NO if no else t.PHASE_YES]))
            self._sync(0x1D, 0x08)
            self._answered_no = no
        elif (a, b) == (0x1D, 0x08):
            if self._host_said_no and not self._answered_no:
                self.say("PokeUDS said no to the trade: picks again")
            self._sync(0x19, 0x08) if self._answered_no or self._host_said_no else self._sync(0x0D, 0x08)
        elif (a, b) == (0x19, 0x08):
            self._host_said_no = False
            self._send_pick()
        elif (a, b) == (0x0D, 0x08):
            w.send(0x0C03, b"\x00")
            self._traded()
            self._sync(0x11, 0x08)
        elif (a, b) == (0x11, 0x08):
            got = self.received[-1]
            w.send(0x0C12, t.player_info("DEMO", 4242, 2424, self.version)
                   + struct.pack("<HH", t.species_of(got), t.species_of(self.host_pick or b"")) + bytes([8, 12, 0x10, 2]))
            self._sync(0x17, 0x08)
        elif (a, b) == (0x17, 0x08):
            self._sync(0x16, 0x08)                            # the room opens again

    def _offer(self) -> None:
        t = self.t
        if self._offered >= 3:
            self._awaiting = ""
            return
        i = self._offered
        self._awaiting = "offer"
        self.say(f"offers {t.describe_record(self.offers[i])}")
        self.writer.send(t.OFFER_ANNOUNCE[i], b"\x00")
        self.writer.send(t.OFFER[i], self.offers[i])

    def _maybe_trade(self) -> None:
        """All its offers taken and the host's three heard: it chooses to trade."""
        t = self.t
        if self._offered >= 3 and len(self.host_offers) >= 3 and not self._awaiting and not self.received \
                and not self._chose:
            self._chose = True
            self.writer.send(0x0C00, bytes([t.PHASE_TRADE]))
            self._sync(0x1A, 0x08)
            self.writer.send(0x0C0F, b"\x01")

    def _send_pick(self) -> None:
        t = self.t
        want = self.host_offers[min(self.pick, max(self.host_offers))]
        self.say(f"picks PokeUDS's offer {self.pick + 1}: {t.describe_record(want)}")
        self._awaiting = "pick"
        self.writer.send(0x0C16, t.TRADE_STATE)
        self.writer.send(0x0C01, want)

    def _traded(self) -> None:
        from .. import species

        t = self.t
        got = self.host_offers[min(self.pick, max(self.host_offers))]
        gave = self.host_pick
        got, before, after = evolve(got, 5)
        self.received.append(got)
        path = self.folder / f"received-{len(self.received)}.pk5"
        path.write_bytes(pk45.plain(got, 5)[:pk45.STORED_SIZE])
        self.say(f"traded {t.describe_record(gave) if gave else '?'} for {t.describe_record(got)}"
                 + (f": its {species.name(before)} evolved into {species.name(after)}" if after != before else "")
                 + f" (kept in {path})")

    def _seq(self) -> bytes:
        self.seq = (self.seq + 1) & 0x0FFF
        return struct.pack("<H", self.seq << 4)

    def _rx(self, mpdu: bytes) -> None:
        now = int(time.perf_counter() * 1e6) & 0xFFFFFFFF
        self.deliver(union.EVT_NIFI_RX, struct.pack("<BbBBBBIIH", 13, -40, 4, 0, 0, 0, now, now, len(mpdu)) + mpdu)

    def _authenticate(self) -> None:
        with self.lock:
            if self.state == "joining" and self.host:
                self._rx(b"\xb0\x00\x00\x00" + self.host + self.mac + self.host + self._seq()
                         + struct.pack("<HHH", 0, 1, 0))

    def _leave(self) -> None:
        with self.lock:
            if self.state != "associated":
                return
            self.state = "left"
            self.say("leaves the Union Room")
            self._rx(b"\xc0\x00\x00\x00" + self.host + self.mac + self.host + self._seq() + struct.pack("<H", 3))

    def _later(self, seconds: float, action) -> None:
        timer = threading.Timer(seconds, action)
        timer.daemon = True
        self.timers.append(timer)
        timer.start()

    def close(self) -> None:
        self._stop.set()
        for timer in self.timers:
            timer.cancel()


class DemoDsRadio:
    """The board's side of ``gen4trade.Host`` and ``union.UnionRoomHost``, with a ``SimulatedDs`` on the air."""

    features = union.FEATURE_NIFI_HOST
    firmware = "demo"

    def __init__(self, game: str = "platinum", **gen5) -> None:
        game = (game or "platinum").lower()
        if game not in ALL_GAMES:
            raise ValueError(f"demo radio: unknown DS game {game!r}; use {', '.join(ALL_GAMES)}")
        self.serial = object()               # open: UnionRoomHost opens a closed board first
        self._status = threading.Condition()
        self._status_results: dict[int, int] = {}
        self._awaiting: set[int] = set()
        self._seq = 1
        self._beacon: bytes | None = None
        self._lock = threading.Lock()
        self._dispatch = lambda frame: None   # the host puts its own reader here
        self.ds = SimulatedGen5Ds(game, self._deliver, **gen5) if game in GEN5_GAMES else SimulatedDs(game, self._deliver)

    def open(self) -> None:
        pass

    def describe(self) -> str:
        return f"demo radio: a simulated DS playing {self.ds.name} in the Union Room"

    def set_beacon(self, mpdu: bytes | None) -> None:
        self._beacon = mpdu

    def _send(self, type_: int, payload: bytes = b"", flags: int = 0, *, await_status: bool = False) -> int:
        with self._lock:
            seq = self._seq
            self._seq = (self._seq + 1) & 0xFF or 1
        if type_ == gt.CMD_TX_FRAME and len(payload) > 2:
            self.ds.frame(payload[2:])
        elif type_ == gt.CMD_NIFI_CMD and len(payload) > 5:
            self.ds.cmd(payload[5:])
        if await_status:
            with self._status:
                self._status_results[seq] = 0
                self._status.notify_all()
        return seq

    def _deliver(self, type_: int, payload: bytes) -> None:
        self._dispatch(Frame(type_, 0, 0, payload))

    def close(self) -> None:
        self.ds.close()
