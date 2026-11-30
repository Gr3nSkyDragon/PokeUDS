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
TRADE_EVOLUTIONS = {64: 65, 67: 68, 75: 76, 93: 94}     # Kadabra, Machoke, Graveler, Haunter (no item needed)
CMD_STOP = union.CMD_STOP
DEMO_MAC = bytes.fromhex("0009bfde4d01")
STATUS_NAMES = {gt.STATUS_QUIT: "quit", gt.STATUS_CHOSE: "chose", gt.STATUS_CONFIRMED: "yes",
                gt.STATUS_DECLINED: "no"}


def demo_record(species: int, pid: int, nickname: str, level: int, game: str = "platinum") -> bytes:
    """An encrypted party record (236 bytes): the fields a trade shows, the demo trainer as OT."""
    plain = bytearray(pk45.PARTY_SIZES[4])
    struct.pack_into("<I", plain, 0x00, pid)
    struct.pack_into("<HH", plain, 0x08, species, 0)                 # species, no held item
    struct.pack_into("<HH", plain, 0x0C, 4242, 2424)                 # TID, SID
    plain[0x17] = 2                                                  # language: English
    struct.pack_into("<4H", plain, 0x28, 33, 45, 0, 0)               # Tackle, Growl
    plain[0x48:0x5E] = pk45.encode_g4(nickname, 11)
    plain[0x5F] = union.GAMES.get(game, 12)                          # origin game
    plain[0x68:0x78] = pk45.encode_g4("DEMO", 8)
    plain[0x8C] = level
    return pk45.encrypt(bytes(plain))


def evolve(record: bytes) -> tuple[bytes, int, int]:
    """A received Pokemon as the game leaves it: a trade evolution done. -> (record, species before, after)."""
    from .. import species

    plain = bytearray(pk45.plain(record, 4))
    before = struct.unpack_from("<H", plain, 0x08)[0]
    after = TRADE_EVOLUTIONS.get(before, before)
    if after != before:
        struct.pack_into("<H", plain, 0x08, after)
        if pk45.summary(bytes(plain), 4).nickname.upper() == species.name(before).upper():   # not nicknamed
            plain[0x48:0x5E] = pk45.encode_g4(species.name(after).upper(), 11)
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


class DemoDsRadio:
    """The board's side of ``gen4trade.Host`` and ``union.UnionRoomHost``, with a ``SimulatedDs`` on the air."""

    features = union.FEATURE_NIFI_HOST
    firmware = "demo"

    def __init__(self, game: str = "platinum") -> None:
        game = (game or "platinum").lower()
        if game not in GAMES:
            raise ValueError(f"demo radio: unknown DS game {game!r}; use {', '.join(GAMES)}")
        self.serial = object()               # open: UnionRoomHost opens a closed board first
        self._status = threading.Condition()
        self._status_results: dict[int, int] = {}
        self._awaiting: set[int] = set()
        self._seq = 1
        self._beacon: bytes | None = None
        self._lock = threading.Lock()
        self.ds = SimulatedDs(game, self._deliver)
        self._dispatch = lambda frame: None   # the host puts its own reader here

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
