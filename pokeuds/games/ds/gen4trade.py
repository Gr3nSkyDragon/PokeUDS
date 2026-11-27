"""A Gen 4 Union Room trade with a real DS: PokeUDS hosts (its trainer stands in the Union Room, ``union``), the DS
walks up, talks to it and asks for a trade, and the two trade one Pokemon each.

What PokeUDS says is what a Platinum host said in a trade with a retail HeartGold (decoded with ``gen4comm`` from
melonDS's capture of it), in the order pokeplatinum's code does it:

- joining: the DS's FREAK, answered "GAME"; the players' info (each machine's, then the host's copy of all, then
  "done"); the syncs (``Session._sync``), which PokeUDS always reaches as soon as the DS does.
- the Union Room: the DS proposes an activity (command 99); PokeUDS accepts a trade (103 = 3) and declines anything
  else (103 = 7).
- the trade room (its own command table, from sync 80 on): the host's stagger delay and ribbons; after sync 81 the DS
  sends its party, PokeUDS its own, the DS acknowledges; PalPads; Chatot cries; the cursors (each side's own slot,
  0-5, or 12 to quit); and the statuses: 2 a Pokemon chosen, 3 confirmed, 4 declined, 1 quit. Both 3: each side takes
  the other's ``party[slot]``, and the room opens again (with the parties as they are now) until both quit.

Session is the protocol alone (``from_ds`` takes the DS's buffers, ``next_slots`` gives PokeUDS's), so it runs against
a capture as well as the air; Host drives it on the board.

    python -m pokeuds.games.ds.gen4trade --offer my.pk4 [--port COM5] [--channel 7] [--name LUCAS]
"""

from __future__ import annotations

import argparse
import collections
import logging
import queue
import struct
import threading
import time
from pathlib import Path

from ... import pk45
from . import gen4comm as comm
from . import union

log = logging.getLogger(__name__)

PARTY_SIZE = 236
PARTY_STRUCT = 8 + 6 * PARTY_SIZE          # capacity u32, count u32, six party records: 1424
SLOT_QUIT = 12
STATUS_QUIT, STATUS_CHOSE, STATUS_CONFIRMED, STATUS_DECLINED = 1, 2, 3, 4
ACTIVITY_TRADE, ACTIVITY_DECLINED = 3, 7
FREAK_ANSWER = b"\x01GAME\x00"
CHATOT_CRY = bytes(4) + b"\x88" * 1000      # no cry recorded (valid = 0), as the games send it
STAGGER = 0x12


def player_info(trainer: bytes, mac: bytes, net_id: int) -> bytes:
    """pokeplatinum's CommPlayerInfo (104 bytes): regulation (none), TrainerInfo, friend data (none), a name buffer
    left empty, the MAC, the net id, country and region (unset)."""
    info = bytearray(104)
    info[32:64] = trainer
    info[76:78] = b"\xff\xff"
    info[92:98] = mac
    info[98] = net_id
    return bytes(info)


def pal_pad(trainer: bytes) -> bytes:
    """A PalPad (136 bytes) with no friends in it: name, ID, language, game, gender."""
    pad = bytearray(136)
    pad[0:16] = trainer[0:16]
    pad[16:20] = trainer[16:20]
    pad[20], pad[21], pad[22] = trainer[25], trainer[28], trainer[24]
    return bytes(pad)


def party_struct(records: list[bytes]) -> bytes:
    """The party the trade room sends: capacity 6, the count, six encrypted party records (empty slots zero)."""
    if not 1 <= len(records) <= 6 or any(len(r) != PARTY_SIZE for r in records):
        raise ValueError("a party is 1 to 6 records of 236 bytes")
    return struct.pack("<II", 6, len(records)) + b"".join(records) + bytes(PARTY_SIZE * (6 - len(records)))


def party_records(party: bytes) -> list[bytes]:
    _, count = struct.unpack_from("<II", party, 0)
    return [party[8 + PARTY_SIZE * i:8 + PARTY_SIZE * (i + 1)] for i in range(min(count, 6))]


def describe_record(encrypted: bytes) -> str:
    from ... import species

    s = pk45.summary(pk45.plain(encrypted, 4), 4)
    name = species.name(s.species)
    nick = f" '{s.nickname}'" if s.nickname.upper() != name.upper() else ""
    return f"{name}{nick} Lv {s.level}, OT {s.ot_name} {s.tid:05d}" + (" (shiny)" if s.shiny else "")


class Session:
    """PokeUDS's side of one DS's visit, as the host (net id 0; the DS is 1).

    ``offer`` is the encrypted party record PokeUDS trades (in its party's first slot; ``filler`` fills a second slot,
    since a party of one cannot trade). ``on_event(kind, detail)``: "joined", "proposal", "trade room", "party", "chose",
    "traded" (detail: the DS's encrypted record), "quit", "left"."""

    def __init__(self, trainer: bytes, mac: bytes, ds_mac: bytes, offer: bytes, *, filler: bytes | None = None,
                 on_event=None) -> None:
        self.trainer, self.mac, self.ds_mac = trainer, mac, ds_mac
        self.party = [offer, filler or offer]
        self.our_slot = 0
        self.on_event = on_event or (lambda kind, detail=None: None)
        self.writer = comm.Writer()
        self.ds = comm.Stream(handler=self._handle)
        self.relay: collections.deque[bytes] = collections.deque()
        self._relay_seq: int | None = None
        self.ds_info: bytes | None = None
        self.ds_party: list[bytes] = []
        self.ds_cursor = 0
        self.ds_choice: int | None = None
        self.agreed = False
        self.trades = 0
        self.received: list[bytes] = []
        self.done = False
        self._answered_freak = self._answered_info = False

    # -- the air ------------------------------------------------------------------------------------------------------

    def from_ds(self, buffer: bytes) -> None:
        """A 38-byte buffer from the DS's reply. A new one is relayed in the host's next CMDs (the DS reads its own
        messages back from there, as every machine does) and read for its messages."""
        if not comm.buffer_has_data(buffer):
            return
        seq = buffer[0] >> 4
        if seq == self._relay_seq:
            return                                   # the same buffer again: the DS did not hear our ACK
        self._relay_seq = seq
        self.relay.append(bytes(buffer))
        self.ds.feed_buffer(buffer)                  # each message goes to _handle as it is read

    def next_slots(self) -> list[bytes | None]:
        """The slots of the next new CMD: PokeUDS's next buffer and the DS's next one to relay (b"" when nothing)."""
        ours = self.writer.next_buffer() or b""
        theirs = self.relay.popleft() if self.relay else b""
        return [ours, theirs, None, None, None]

    # -- the conversation ---------------------------------------------------------------------------------------------

    def _send(self, cmd: int, data: bytes = b"") -> None:
        self.writer.send(cmd, data)

    def _sync(self, n: int) -> None:
        """The DS reached sync ``n``: PokeUDS reaches it too, and as the host says both have (CommCmd_16)."""
        self._send(16, bytes([n]))
        self._send(18, bytes([1, n]))
        self._send(18, bytes([0, n]))
        self._send(17, bytes([n]))
        if n == comm.SYNC_TRADE_ROOM and self.agreed:
            # The DS's trade room registered its table before this sync: what it sends next, and reads from here on,
            # is the trade room's.
            self.ds.table = "trade"
            self._send(31, bytes([STAGGER]))         # the host's stagger delay, then the ribbons (none to give)
            self._send(32, bytes(14))
            self.on_event("trade room", self.trades)
        elif n == comm.SYNC_TRADE_ROOM_LEFT and self.ds.table == "trade":
            self.ds.table = "union"
            self.agreed = False
            self.on_event("left", self.trades)

    def _handle(self, m: comm.Message) -> None:
        log.debug("DS: %s", m.describe())
        if m.cmd == 6:                               # every FREAK is answered (the DS sends a few)
            self._send(7, FREAK_ANSWER)
        elif m.cmd == 3:                             # the DS's info: PokeUDS's own once, then everyone's and "done"
            self.ds_info = m.data
            ours = player_info(self.trainer, self.mac, 0)
            theirs = bytearray(m.data)
            theirs[98] = 1
            if not self._answered_info:
                self._send(3, ours)
            self._send(4, bytes(theirs))
            self._send(4, ours)
            self._send(5)
            if not self._answered_info:
                self.on_event("joined", pk45._text(m.data[32:48], 4))
            self._answered_info = True
        elif m.cmd == 16 and m.data:
            self._sync(m.data[0])
        elif m.table == "union" and m.cmd == 99 and m.data:
            proposal = m.data[0]
            self.on_event("proposal", proposal)
            if proposal == ACTIVITY_TRADE:
                self.agreed = True
                self._send(103, bytes([ACTIVITY_TRADE]))
            elif proposal != ACTIVITY_DECLINED:
                self._send(103, bytes([ACTIVITY_DECLINED]))
        elif m.table == "trade":
            self._trade_room(m)

    def _trade_room(self, m: comm.Message) -> None:
        if m.cmd == 22:                              # the DS's party (it goes first): PokeUDS's in answer
            self.ds_party = party_records(m.data)
            self.ds_choice = None
            self._send(22, party_struct(self.party))
            self.on_event("party", [describe_record(r) for r in self.ds_party])
        elif m.cmd == 27:                            # the DS has PokeUDS's party: PalPad next
            self._send(28, pal_pad(self.trainer))
        elif m.cmd == 28:                            # the DS's PalPad: the Chatot cry next
            self._send(29, CHATOT_CRY)
        elif m.cmd == 29:                            # the DS's cry: the room opens, PokeUDS's cursor on its offer
            self._send(23, bytes([self.our_slot]))
        elif m.cmd == 23 and m.data:
            self.ds_cursor = m.data[0]
        elif m.cmd == 24 and m.data:
            status = m.data[0]
            if status == STATUS_CHOSE and self.ds_cursor < 6:
                self.ds_choice = self.ds_cursor
                self.on_event("chose", self.ds_choice)
                self._send(23, bytes([self.our_slot]))
                self._send(24, bytes([STATUS_CHOSE]))
                self._send(23, bytes([self.our_slot]))
            elif status == STATUS_CONFIRMED and self.ds_choice is not None:
                self._send(24, bytes([STATUS_CONFIRMED]))
                got = self.ds_party[self.ds_choice]
                self.received.append(got)
                self.party[self.our_slot] = got    # PokeUDS's party now, for the room's next opening
                self.trades += 1
                self.on_event("traded", got)
            elif status == STATUS_DECLINED:
                self._send(24, bytes([STATUS_DECLINED]))
                self.ds_choice = None
            elif status == STATUS_QUIT:
                self._send(23, bytes([SLOT_QUIT]))
                self._send(24, bytes([STATUS_QUIT]))
                self._send(23, bytes([SLOT_QUIT]))
                self.on_event("quit", self.trades)


# -- frames ------------------------------------------------------------------------------------------------------------

MP_BROADCAST = bytes.fromhex("0309bf000000")
MP_REPLY = bytes.fromhex("0309bf000010")
REPLY_TIME_US = 382
CMD_DURATION = 0x0278
CMD_NIFI_CMD = 0x23
CMD_TX_FRAME = 0x06
EVT_NIFI_TX = 0xA1
ACK_MODE_REPLY, ACK_DELAY_US, ACK_COUNT = 2, 2000, 0x54
TX_RATE_2M = 4


def _seq_control(seq: int) -> bytes:
    return struct.pack("<H", (seq & 0x0FFF) << 4)


def auth_response(mac: bytes, ds: bytes, seq: int) -> bytes:
    """Open system authentication, step 2, success."""
    return b"\xb0\x00\x00\x00" + ds + mac + mac + _seq_control(seq) + struct.pack("<HHH", 0, 2, 0)


def assoc_response(mac: bytes, ds: bytes, seq: int, aid: int = 1) -> bytes:
    """Association granted, as the DS's AID ``aid`` (the games' first client is 1)."""
    return (b"\x10\x00\x00\x00" + ds + mac + mac + _seq_control(seq)
            + struct.pack("<HHH", 0x0021, 0, 0xC000 | aid) + b"\x01\x02\x82\x84")


def cmd_mpdu(mac: bytes, seq: int, slots: list[bytes | None], client_mask: int = 0x0002) -> bytes:
    """A CMD: the 802.11 header, then the polled clients and the 192 bytes, or an empty CMD (MP header 0x8000) when
    no slot has anything new."""
    header = struct.pack("<HH", 0x0228, CMD_DURATION) + MP_BROADCAST + mac + mac + _seq_control(seq)
    if all(not s for s in slots):
        return header + struct.pack("<HHH", REPLY_TIME_US, client_mask, comm.PARENT_EMPTY)
    return header + comm.cmd_body(slots, REPLY_TIME_US, client_mask)


# -- on the board ------------------------------------------------------------------------------------------------------

class Host(union.UnionRoomHost):
    """The Union Room host on the board, and a Session for the DS that joins: authentication, association, then a CMD
    at a time (``NIFI_CMD``, the board's MP ACK once the reply is heard), each one new after the DS answered the last
    and the same again when it did not."""

    INTERVAL = 0.004                         # at least this long between CMDs
    REPORT_TIMEOUT = 0.05

    def __init__(self, radio, *, offer: bytes, filler: bytes | None = None, on_event=None, **trainer) -> None:
        super().__init__(radio, on_event=on_event, **trainer)
        self.offer, self.filler = offer, filler
        self.trainer_info = self.info[0x10:0x30]
        self.events = on_event or (lambda kind, detail=None: None)
        self.session: Session | None = None
        self.ds_mac: bytes | None = None
        self._inbox: queue.Queue = queue.Queue()
        self._mgmt_seq = 0
        self._cmd_seq = 0
        self._stop = threading.Event()
        self._thread: threading.Thread | None = None
        self.stats = collections.Counter()

    # The reader thread: everything goes to the inbox, the host thread acts on it.
    def _intercept(self, frame) -> None:
        if frame.type == EVT_NIFI_TX:
            p = frame.payload
            if len(p) >= 18 and p[0] == 1:          # {kind, result, seq, queued, done, reply_us, fail}: 18 bytes
                _, result, seq, _, _, reply_us = struct.unpack_from("<BBHIII", p, 0)
                self._inbox.put(("tx", seq, result, reply_us))
            return
        if frame.type != union.EVT_NIFI_RX:
            self._dispatch(frame)
            return
        p = frame.payload
        if len(p) < 16 + 24:
            return
        mpdu = p[16:-4] if p[3] & 0x02 else p[16:]
        if mpdu[0] == 0x80:
            super()._intercept(frame)            # Union Room DSes heard hosting
        elif mpdu[4:10] == self.mac:
            self._inbox.put(("rx", mpdu))

    def start(self) -> None:
        super().start()
        self._thread = threading.Thread(target=self._run, name="gen4-host", daemon=True)
        self._thread.start()

    def stop(self) -> None:
        self._stop.set()
        if self._thread:
            self._thread.join(2)
        super().stop()

    def wait(self, timeout: float | None = None) -> bool:
        """Until the DS leaves (or ``timeout``); true if it left."""
        return self._stop.wait(timeout)

    def _tx_frame(self, mpdu: bytes) -> None:
        self.radio._send(CMD_TX_FRAME, bytes([0, TX_RATE_2M]) + mpdu)

    def _management(self, mpdu: bytes) -> None:
        kind, ds = mpdu[0], mpdu[10:16]
        if kind == 0xB0 and len(mpdu) >= 30 and struct.unpack_from("<H", mpdu, 26)[0] == 1:
            self._mgmt_seq += 1
            self._tx_frame(auth_response(self.mac, ds, self._mgmt_seq))
            self.events("authenticated", ds.hex(":"))
        elif kind == 0x00:
            self._mgmt_seq += 1
            self._tx_frame(assoc_response(self.mac, ds, self._mgmt_seq))
            if self.session is None or self.ds_mac != ds:
                self.ds_mac = ds
                self.session = Session(self.trainer_info, self.mac, ds, self.offer, filler=self.filler,
                                       on_event=self.events)
            self.events("associated", ds.hex(":"))
        elif kind in (0xC0, 0xA0) and ds == self.ds_mac:      # deauthentication, disassociation
            self.events("disconnected", ds.hex(":"))
            self._stop.set()

    def _drain(self, until_tx: int | None = None, timeout: float = 0.0):
        """Act on what came in; with ``until_tx``, wait (up to ``timeout``) for that CMD's report: (result, reply_us)."""
        deadline = time.perf_counter() + timeout
        while True:
            left = deadline - time.perf_counter()
            try:
                item = self._inbox.get(timeout=max(left, 0)) if until_tx is not None and left > 0 else \
                    self._inbox.get_nowait()
            except queue.Empty:
                return None
            if item[0] == "tx":
                if until_tx is not None and item[1] == until_tx:
                    return item[2], item[3]
                continue
            mpdu = item[1]
            if (mpdu[0] & 0x0C) == 0x08 and mpdu[16:22] == MP_REPLY:      # a reply to a CMD
                if self.session and len(mpdu) >= 24 + 2 + comm.SLOT and \
                        struct.unpack_from("<H", mpdu, 24)[0] == comm.CHILD_HEADER:
                    self.session.from_ds(mpdu[26:26 + comm.SLOT])
                    self.stats["buffers"] += 1
            elif (mpdu[0] & 0x0C) == 0x00:
                self._management(mpdu)

    def _run(self) -> None:
        frame: bytes | None = None
        replied = True
        last = 0.0
        while not self._stop.is_set():
            self._drain()
            if self.session is None:
                time.sleep(0.005)
                continue
            # Every CMD has its own 802.11 sequence number (a real host's never repeat); its data is new only after
            # the DS answered the last one.
            self._cmd_seq = (self._cmd_seq + 1) & 0x0FFF
            if replied or frame is None:
                frame = cmd_mpdu(self.mac, self._cmd_seq, self.session.next_slots())
            else:
                frame = frame[:22] + _seq_control(self._cmd_seq) + frame[24:]
            while time.perf_counter() - last < self.INTERVAL:
                pass
            last = time.perf_counter()
            self.radio._send(CMD_NIFI_CMD, struct.pack("<BHH", ACK_MODE_REPLY, ACK_DELAY_US, ACK_COUNT) + frame)
            self.stats["cmds"] += 1
            report = self._drain(until_tx=self._cmd_seq, timeout=self.REPORT_TIMEOUT)
            replied = bool(report and report[0] == 0 and report[1])
            if not replied:
                self.stats["missed"] += 1
            self._drain()                         # the reply comes before its report; anything after it too


# -- the run ------------------------------------------------------------------------------------------------------------

def offer_record(path: str) -> bytes:
    """The Pokemon to trade from a .pk4, as the 236-byte encrypted party record the games send. PKHeX computes the
    party stats a box record (136 bytes) lacks."""
    raw = Path(path).read_bytes()
    record = pk45.plain(raw, 4)
    if len(record) == pk45.STORED_SIZE or not any(record[0x88:]):
        from ... import pkhex

        record = pkhex.shared().check("dppt_hgss", record[:pk45.STORED_SIZE]).data
    if len(record) != PARTY_SIZE:
        raise ValueError(f"{path}: not a Gen 4 record PokeUDS can send")
    return pk45.encrypt(record)


def _main() -> None:
    from ...app.settings import Settings
    from ...radio.esp32 import Esp32Radio

    settings = Settings.load()
    trainer = settings.trainer or {}
    parser = argparse.ArgumentParser(prog="python -m pokeuds.games.ds.gen4trade",
                                     description="Trade with a Gen 4 DS in its Union Room, PokeUDS hosting.")
    parser.add_argument("--offer", required=True, help="the .pk4 PokeUDS offers")
    parser.add_argument("--port", default=settings.port if settings.radio == "esp32" else "")
    parser.add_argument("--channel", type=int, default=7, choices=(1, 7, 13))
    parser.add_argument("--name", default=(settings.trainer_name or "POKEUDS")[:7])
    parser.add_argument("--tid", type=int, default=int(trainer.get("tid", 12345)))
    parser.add_argument("--sid", type=int, default=int(trainer.get("sid", 54321)))
    parser.add_argument("--female", action="store_true", default=bool(trainer.get("female", False)))
    parser.add_argument("--look", type=int)
    parser.add_argument("--game", default="platinum", choices=sorted(union.GAMES))
    parser.add_argument("--output", default=settings.output or ".", help="where the received .pk4 goes")
    parser.add_argument("-v", "--verbose", action="store_true", help="every message from the DS")
    args = parser.parse_args()
    logging.basicConfig(level=logging.DEBUG if args.verbose else logging.INFO, format="%(message)s")
    look = args.look if args.look is not None else (14 if args.female else 11)
    offer = offer_record(args.offer)
    out = Path(args.output)
    out.mkdir(parents=True, exist_ok=True)
    print(f"offering {describe_record(offer)}", flush=True)

    def event(kind: str, detail=None) -> None:
        if kind == "ds":
            print(f"heard {detail['name']} ({detail['game']}) in the Union Room on channel {detail['channel']}")
        elif kind == "join":
            pass
        elif kind == "party":
            print("the DS's party: " + "; ".join(f"{i + 1}. {d}" for i, d in enumerate(detail)))
        elif kind == "proposal":
            print("the DS asks for a trade: accepted" if detail == ACTIVITY_TRADE else
                  f"the DS asks for activity {detail}: PokeUDS only trades" if detail != ACTIVITY_DECLINED else
                  "the DS ends the chat")
        elif kind == "chose":
            print(f"the DS chose its Pokemon in slot {detail + 1}; PokeUDS offers its own")
        elif kind == "traded":
            record = pk45.plain(detail, 4)[:pk45.STORED_SIZE]
            s = pk45.summary(record, 4)
            path = out / f"{time.strftime('%Y%m%d-%H%M%S')}_dppt_hgss_{s.species:03d}_{s.pid:08x}.pk4"
            path.write_bytes(record)
            print(f"traded: received {describe_record(detail)} -> {path}")
        else:
            print(f"{kind}" + (f": {detail}" if detail not in (None, "") else ""))
        sys_flush()

    def sys_flush() -> None:
        import sys
        sys.stdout.flush()

    radio = Esp32Radio(args.port or None)
    host = Host(radio, offer=offer, name=args.name, tid=args.tid, sid=args.sid, female=args.female, look=look,
                game=args.game, channel=args.channel, on_event=event)
    host.start()
    print(f"{radio.describe()}: {args.name} is in the Union Room on channel {args.channel}. Talk to them on the DS "
          "and choose Trade. Ctrl+C stops.", flush=True)
    try:
        while not host.wait(1.0):
            pass
    except KeyboardInterrupt:
        pass
    finally:
        host.stop()
        radio.close()
        print(f"CMDs {host.stats['cmds']}, unanswered {host.stats['missed']}, DS buffers {host.stats['buffers']}")


if __name__ == "__main__":
    _main()
