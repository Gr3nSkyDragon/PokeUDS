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

A Touch Trade and an online trade play someone else's party to the DS instead of the queue: the DS's own
(``remote.MirrorRemote``) or a far-away player's (``remote.PartnerRemote``). The Session then sends what the DS does
to the remote and plays the partner's party, pick and answers back (``Session.tick``).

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
import zlib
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
HOLD_PROPOSAL = 60.0                     # online: how long the DS's trade proposal waits for a partner


DWC_FLAGS_SHIFT = 11                     # NitroDWC: id_data's bits 0-10 are the user ID's top bits, the flags above
DWC_LOGIN_ID = 1                         # the flags' type (bits 0-1): 0 no data, 1 login ID, 2 friend key, 3 profile ID


def friend_data(trainer: bytes) -> bytes:
    """PokeUDS's DWCFriendData (12 bytes): a login ID, as DWC_CreateExchangeToken makes for a DS never online
    (id_data with the type and the user ID's top 11 bits, the user ID's low 32 bits, a player ID). It has to be valid
    (a type other than 0): once both quit the trade room, the DS checks its partner's against its Pal Pad, and the
    retail game asserts on invalid data (the "communication error"). The IDs are PokeUDS's own, the same for a
    trainer every time."""
    user_id = zlib.crc32(b"PokeUDS user " + trainer[16:20]) or 1
    player_id = zlib.crc32(b"PokeUDS player " + trainer[:20]) or 1
    return struct.pack("<III", DWC_LOGIN_ID << DWC_FLAGS_SHIFT, user_id, player_id)


def player_info(trainer: bytes, mac: bytes, net_id: int) -> bytes:
    """pokeplatinum's CommPlayerInfo (104 bytes): regulation (none), TrainerInfo, friend data (``friend_data``), a
    name buffer left empty, the MAC, the net id, country and region (unset)."""
    info = bytearray(104)
    info[32:64] = trainer
    info[64:76] = friend_data(trainer)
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
    if len(party) < 8:
        return []
    _, count = struct.unpack_from("<II", party, 0)
    return [party[8 + PARTY_SIZE * i:8 + PARTY_SIZE * (i + 1)] for i in range(min(count, 6))
            if len(party) >= 8 + PARTY_SIZE * (i + 1)]


def describe_record(encrypted: bytes) -> str:
    from ... import species

    try:
        s = pk45.summary(pk45.plain(encrypted, 4), 4)
    except ValueError:
        return "a record PokeUDS cannot read"
    name = species.name(s.species)
    nick = f" '{s.nickname}'" if s.nickname.upper() != name.upper() else ""
    return f"{name}{nick} Lv {s.level}, OT {s.ot_name} {s.tid:05d}" + (" (shiny)" if s.shiny else "")


class Session:
    """PokeUDS's side of one DS's visit, as the host (net id 0; the DS is 1).

    ``offer`` is the encrypted party record PokeUDS trades (in its party's first slot; ``filler`` fills a second slot,
    since a party of one cannot trade); after a trade the slot holds the next of ``queued``, or once that is empty
    what the DS sent. ``on_event(kind, detail)``: "joined", "proposal", "trade room", "party", "chose", "traded"
    (detail: the DS's encrypted record), "quit", "left".

    With a ``remote`` (``remote.Remote``) there is no ``offer``: PokeUDS's party, pick and answers are the remote
    partner's (``tick`` plays them as they come), and ``check(record) -> (reason or None, what)`` passes each of the
    partner's Pokemon first. More events then: "waiting" (a trade proposal held for a partner), "no partner",
    "partner party" (detail: what PokeUDS's party now holds), "refused" (detail: the reasons), "partner chose"
    (detail: the record), "partner declined", "partner quit", "partner gone" (detail: why)."""

    def __init__(self, trainer: bytes, mac: bytes, ds_mac: bytes, offer: bytes | None, *, queued=(),
                 filler: bytes | None = None, on_event=None, remote=None, check=None) -> None:
        self.trainer, self.mac, self.ds_mac = trainer, mac, ds_mac
        if offer is None and remote is None:
            raise ValueError("a Session needs an offer, or a remote partner")
        self.party = [offer, filler or offer] if offer is not None else []
        self.queued = list(queued)
        self.remote, self.check = remote, check
        self.last_trade: tuple[bytes, bytes] | None = None     # (what the DS sent, what it received)
        self._held: float | None = None          # online: when the DS proposed a trade that waits for a partner
        self._round_reset()
        self.our_slot = 0
        self.on_event = on_event or (lambda kind, detail=None: None)
        self.writer = comm.Writer()
        self.ds = comm.Stream(handler=self._handle)
        self.relay: collections.deque[bytes] = collections.deque()
        self._relay_seq: int | None = None
        self.ds_seen = False                     # the DS has sent data: its slot says connected from then on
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
        self.ds_seen = True
        seq = buffer[0] >> 4
        if seq == self._relay_seq:
            return                                   # the same buffer again: the DS did not hear our ACK
        self._relay_seq = seq
        self.relay.append(bytes(buffer))
        self.ds.feed_buffer(buffer)                  # each message goes to _handle as it is read

    def next_slots(self) -> list[bytes | None]:
        """The slots of the next new CMD: PokeUDS's next buffer and the DS's next one to relay (b"" when nothing; None,
        "not connected", until the DS's first buffer with data: melonDS's Platinum kept it so through the DS's empty
        replies)."""
        ours = self.writer.next_buffer() or b""
        theirs = self.relay.popleft() if self.relay else (b"" if self.ds_seen else None)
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
            self._quit_sent = False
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
            if proposal == ACTIVITY_TRADE and self.remote is not None and not self.remote.ready():
                self._held = time.monotonic()        # answered by tick once a partner is there
                self.on_event("waiting")
            elif proposal == ACTIVITY_TRADE:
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
            self.on_event("party", [describe_record(r) for r in self.ds_party])
            if self.remote is not None:              # the partner's party answers it, once it is here (tick)
                self._round_reset(keep_quit=True)
                self._party_due = True
                self.remote.send("party", m.data)
                self.tick()
            else:
                self._send(22, party_struct(self.party))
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
                if self.remote is not None:          # PokeUDS chooses when the partner does (tick)
                    self._picks = (self._picks + 1) & 0xFF
                    self._ds_answer = 0
                    self.remote.send("pick", bytes([self._picks, self.ds_choice]))
                    self.tick()
                    return
                self._send(23, bytes([self.our_slot]))
                self._send(24, bytes([STATUS_CHOSE]))
                self._send(23, bytes([self.our_slot]))
            elif status == STATUS_CONFIRMED and self.ds_choice is not None:
                if self.remote is not None:          # PokeUDS says yes once the partner has (tick)
                    self._ds_answer = STATUS_CONFIRMED
                    self.remote.send("answer", bytes([self._picks, STATUS_CONFIRMED]))
                    self.tick()
                    return
                self._send(24, bytes([STATUS_CONFIRMED]))
                self._traded()
            elif status == STATUS_DECLINED:
                self._send(24, bytes([STATUS_DECLINED]))
                self.ds_choice = None
                if self.remote is not None:
                    self._ds_answer = STATUS_DECLINED
                    self._partner_chose = False
                    self.remote.send("answer", bytes([self._picks, STATUS_DECLINED]))
            elif status == STATUS_QUIT:
                if not self._quit_sent:
                    self._quit_ds()
                if self.remote is not None:
                    self.remote.send("quit", b"\x01")
                self.on_event("quit", self.trades)

    def _traded(self) -> None:
        """Both said yes: each side takes the other's chosen Pokemon."""
        got = self.ds_party[self.ds_choice]
        self.received.append(got)
        self.last_trade = (got, self.party[self.our_slot])
        if self.remote is None:
            # PokeUDS's party for the room's next opening: the next offer, else what it received.
            self.party[self.our_slot] = self.queued.pop(0) if self.queued else got
        self.trades += 1
        self.on_event("traded", got)

    def _quit_ds(self) -> None:
        """PokeUDS leaves the trade room (the DS did, or the partner did)."""
        self._quit_sent = True
        self._send(23, bytes([SLOT_QUIT]))
        self._send(24, bytes([STATUS_QUIT]))
        self._send(23, bytes([SLOT_QUIT]))

    # -- a remote partner (Touch Trade, online) ------------------------------------------------------------------------

    def _round_reset(self, keep_quit: bool = False) -> None:
        """What one round of the trade room (up to one completed trade) knows about both sides."""
        self._party_due = False                  # the DS's party went to the partner; theirs is not here yet
        self._slots: dict[int, int] = {}         # the partner's party slot -> PokeUDS's
        self._picks = 0                          # the DS's picks this round
        self._ds_answer = 0                      # its answer to its last pick: 0, STATUS_CONFIRMED or STATUS_DECLINED
        self._their_pick = b""                   # the partner's last pick and answer, as received
        self._their_answer = b""
        self._partner_chose = False              # PokeUDS's cursor said it chose (the partner's pick)
        if not keep_quit:
            self._quit_sent = False

    def tick(self) -> None:
        """Play what the remote partner did since the last tick: called after every exchange (Host), and after
        each of the DS's moves. Without a remote it does nothing."""
        r = self.remote
        if r is None:
            return
        if self._held is not None:               # the DS proposed a trade before a partner was there
            if r.ready():
                self._held = None
                self.agreed = True
                self._send(103, bytes([ACTIVITY_TRADE]))
            elif r.gone() or time.monotonic() - self._held > HOLD_PROPOSAL:
                self._held = None
                self._send(103, bytes([ACTIVITY_DECLINED]))
                self.on_event("no partner", r.gone())
            return
        if self.ds.table != "trade" or self._quit_sent:
            return
        if why := r.gone():
            self._quit_ds()
            self.on_event("partner gone", why)
            return
        if self._party_due:
            data = r.get("party")
            if data is None:
                return
            self._party_due = False
            if not self._partner_party(data):
                return
        # The partner's answer to the pick already shown goes first: a no and the next pick can come together.
        self._partner_answer(r.get("answer"))
        pick = r.get("pick")
        if pick and len(pick) == 2 and pick != self._their_pick:
            self._their_pick, self._their_answer = pick, b""
            slot = self._slots.get(pick[1])
            if slot is None:                     # a Pokemon this DS was never shown (refused, or not in the party)
                self._partner_chose = False
                self.on_event("refused", [f"the partner chose slot {pick[1] + 1}, which this DS was not shown"])
            else:
                self.our_slot, self._partner_chose = slot, True
                self._send(23, bytes([slot]))
                self._send(24, bytes([STATUS_CHOSE]))
                self._send(23, bytes([slot]))
                self.on_event("partner chose", self.party[slot])
            self._partner_answer(r.get("answer"))
        if self._ds_answer == STATUS_CONFIRMED and self._partner_chose and self.ds_choice is not None \
                and self._their_answer[1:] == bytes([STATUS_CONFIRMED]):
            self._send(24, bytes([STATUS_CONFIRMED]))
            self._traded()
            r.next_round()
            self._round_reset(keep_quit=True)
            self.ds_choice = None
            return
        if r.get("quit"):
            self._quit_ds()
            self.on_event("partner quit")

    def _partner_answer(self, answer: bytes | None) -> None:
        """The partner's yes or no to its pick (``_their_pick``): a no sends the DS back to choose, unless the DS
        said no itself."""
        if not answer or len(answer) != 2 or answer == self._their_answer or not self._their_pick \
                or answer[0] != self._their_pick[0]:
            return
        self._their_answer = answer
        if answer[1] == STATUS_DECLINED:
            was_shown, self._partner_chose = self._partner_chose, False
            if self._ds_answer != STATUS_DECLINED and was_shown:     # the DS's own no was answered already
                self._send(24, bytes([STATUS_DECLINED]))
                self.ds_choice = None
                self.on_event("partner declined")

    def _partner_party(self, data: bytes) -> bool:
        """The partner's party becomes PokeUDS's, less what fails ``check``; False if nothing is left (PokeUDS
        leaves the room)."""
        records, refused = party_records(data), []
        party, slots = [], {}
        for i, record in enumerate(records):
            reason, _ = self.check(record) if self.check else (None, "")
            if reason:
                refused.append(f"slot {i + 1}: {reason}")
            else:
                slots[i] = len(party)
                party.append(record)
        if refused:
            self.remote.refuse("; ".join(refused))
            self.on_event("refused", refused)
        if not party:
            self._quit_ds()
            return False
        self.party, self._slots = party, slots
        self._send(22, party_struct(party))
        self.on_event("partner party", [describe_record(r) for r in party])
        return True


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


def cmd_mpdu(mac: bytes, seq: int, slots: list[bytes | None], client_mask: int = 0x0002, *,
             empty: bool = False, mp_seq: int = 1) -> bytes:
    """A CMD: the 802.11 header, then the polled clients, the 192 bytes and the MP sequence number (``mp_seq``: new
    data's, the same again on a resend); ``empty``, an empty CMD (MP header 0x8000) instead, as a host's first one
    after an association is."""
    header = struct.pack("<HH", 0x0228, CMD_DURATION) + MP_BROADCAST + mac + mac + _seq_control(seq)
    if empty:
        return header + struct.pack("<HHH", REPLY_TIME_US, client_mask, comm.PARENT_EMPTY)
    return header + comm.cmd_body(slots, REPLY_TIME_US, client_mask, mp_seq)


# -- on the board ------------------------------------------------------------------------------------------------------

class SessionLog:
    """A run's record, as melonDS's bridge keeps one: ds-trade-<time>.log (the events and the reasons a DS gives) and
    ds-trade-<time>.pcap (every frame the board heard and every one PokeUDS sent, 802.11, no FCS). Read the pcap with
    ``python -m pokeuds.games.ds.gen4comm``."""

    def __init__(self, folder: Path) -> None:
        stamp = time.strftime("%Y%m%d-%H%M%S")
        folder.mkdir(parents=True, exist_ok=True)
        self.text_path = folder / f"ds-trade-{stamp}.log"
        self.pcap_path = folder / f"ds-trade-{stamp}.pcap"
        self._lock = threading.Lock()
        self._start = time.perf_counter()
        self._text = open(self.text_path, "w", encoding="utf-8")
        self._pcap = open(self.pcap_path, "wb")
        self._pcap.write(struct.pack("<IHHiIII", 0xA1B2C3D4, 2, 4, 0, 0, 65535, 105))

    def line(self, text: str) -> None:
        with self._lock:
            self._text.write(f"{time.perf_counter() - self._start:10.4f} {text}\n")
            self._text.flush()

    def frame(self, mpdu: bytes) -> None:
        now = time.time()
        with self._lock:
            self._pcap.write(struct.pack("<IIII", int(now), int(now % 1 * 1e6), len(mpdu), len(mpdu)) + mpdu)

    def close(self) -> None:
        with self._lock:
            self._text.close()
            self._pcap.close()


class Host(union.UnionRoomHost):
    """The Union Room host on the board, and a Session for the DS that joins: authentication, association, then a CMD
    at a time (``NIFI_CMD``, the board's MP ACK once the reply is heard), each one new after the DS answered the last
    and the same again when it did not.

    As melonDS's bridge did (the setup a retail DS has traded through): the beacons come from here, not the board's
    timer, and every frame PokeUDS sends takes its sequence number from one counter, a CMD two (its ACK, sent by the
    board, takes the one after). A beacon's timestamp is a whole number of beacon intervals from the first, less 936 us
    as a retail Platinum host's are: a joined DS sleeps between beacons and wakes when that says the next one comes."""

    INTERVAL = 0.008                         # at least this long between CMDs (melonDS's settled near 70 a second)
    REPORT_TIMEOUT = 0.05
    FIRST_CMD_DELAY = 0.02                   # after the association response: melonDS's first CMD came 15 ms after it
    BEACON_LEAD_US = 936                     # a retail host's beacon timestamps are this far before a TBTT
    VBLANK_US = 16715
    BEACON_INTERVAL_TU = union.BEACON_INTERVAL_TU
    DTIM_ALTERNATE = False                   # Gen 4: count 0 always, as it has traded; gen5trade: as a retail Black

    def __init__(self, radio, *, offer: bytes | None, queued=(), filler: bytes | None = None, on_event=None,
                 remote=None, check=None, **trainer) -> None:
        super().__init__(radio, on_event=on_event, **trainer)
        self.offer, self.queued, self.filler = offer, list(queued), filler
        self.remote, self.check = remote, check     # a Touch Trade's or an online trade's partner (Session)
        self.trainer_info = self.info[0x10:0x30]
        self.events = on_event or (lambda kind, detail=None: None)
        self.session: Session | None = None
        self.ds_mac: bytes | None = None
        self._inbox: queue.Queue = queue.Queue()
        self._seq = 0                            # the last sequence number used, for every frame sent from here
        self._seq_lock = threading.Lock()
        self._cmd_seq = 0
        self._beacon_thread: threading.Thread | None = None
        self._mp_seq = 0                         # the full CMDs' own count, in their last 4 bytes
        self._stop = threading.Event()
        self._thread: threading.Thread | None = None
        self.stats = collections.Counter()
        self.associated_at = 0.0
        self.log = None                          # a SessionLog, when the run keeps one
        self._trainer = trainer
        self._beacon_epoch: float | None = None   # set by _beacons: perf_counter() where its TSF starts

    # The reader thread: everything goes to the inbox, the host thread acts on it.
    def _intercept(self, frame) -> None:
        if frame.type == EVT_NIFI_TX:
            p = frame.payload
            if len(p) >= 18 and p[0] == 1:          # {kind, result, seq, queued, done, reply_us, fail}: 18 bytes
                _, result, seq, queued, done, reply_us = struct.unpack_from("<BBHIII", p, 0)
                if self.log:
                    self.log.line(f"CMD {seq} report: result {result}, sent {done - queued if done else -1} us after "
                                  f"queued, reply {'at ' + str(reply_us) if reply_us else 'none'}")
                self._inbox.put(("tx", seq, result, reply_us))
            return
        if frame.type != union.EVT_NIFI_RX:
            self._dispatch(frame)
            return
        p = frame.payload
        if len(p) < 16 + 24:
            return
        mpdu = p[16:-4] if p[3] & 0x02 else p[16:]
        if self.log:
            self.log.frame(mpdu)
        if mpdu[0] == 0x80:
            super()._intercept(frame)            # Union Room DSes heard hosting
        elif mpdu[4:10] == self.mac:
            self._inbox.put(("rx", mpdu))

    def start(self) -> None:
        super().start()
        self.radio.set_beacon(None)              # the board's own beacons off: they come from _beacons
        self._beacon_thread = threading.Thread(target=self._beacons, name="gen4-beacons", daemon=True)
        self._beacon_thread.start()
        self._thread = threading.Thread(target=self._run, name="gen4-host", daemon=True)
        self._thread.start()

    def stop(self) -> None:
        self._stop.set()
        for t in (self._thread, self._beacon_thread):
            if t:
                t.join(2)
        super().stop()

    def _next_seq(self, count: int = 1) -> int:
        """The next sequence number, and ``count`` - 1 more kept for frames the board sends after it."""
        with self._seq_lock:
            first = (self._seq + 1) & 0x0FFF
            self._seq = (self._seq + count) & 0x0FFF
            return first

    def _beacons(self) -> None:
        interval = self.BEACON_INTERVAL_TU * 1024
        vtsf_at = 24 + 12 + 4 + 3 + 7 + 2 + 6     # Nintendo's element (after its tag and length) + 6
        epoch, k = time.perf_counter(), 0
        self._beacon_epoch = epoch               # the TSF's origin, for anything timed to it (gen5trade's CMDs)
        while not self._stop.is_set():
            k += 1
            due = epoch + k * interval / 1e6
            while (left := due - time.perf_counter()) > 0.002:
                time.sleep(left - 0.002)
            while time.perf_counter() < due:
                pass
            now = time.perf_counter()
            if now - due > interval / 1e6:       # fell behind (a stall): the next TBTT on the schedule
                k = int((now - epoch) * 1e6 // interval)
                continue
            tsf = int((now - epoch) * 1e6) + interval - self.BEACON_LEAD_US
            frame = bytearray(self.frame)
            struct.pack_into("<Q", frame, 24, tsf)
            if self.DTIM_ALTERNATE and frame[43] == 5:   # the TIM's DTIM count, 1 and 0 in turn (period 2)
                frame[45] = k % 2
            frame[22:24] = _seq_control(self._next_seq())
            struct.pack_into("<H", frame, vtsf_at, ((tsf - tsf % self.VBLANK_US) >> 6) & 0xFFFF)
            self.radio._send(CMD_TX_FRAME, bytes([0, TX_RATE_2M]) + bytes(frame))   # as melonDS's bridge sent its
            if self.log:
                self.log.frame(bytes(frame))

    def wait(self, timeout: float | None = None) -> bool:
        """Until the DS leaves (or ``timeout``); true if it left."""
        return self._stop.wait(timeout)

    def _tx_frame(self, mpdu: bytes) -> None:
        if self.log:
            self.log.frame(mpdu)
        self.radio._send(CMD_TX_FRAME, bytes([0, TX_RATE_2M]) + mpdu)

    def _beacon_for(self, *, players: int, group=(), activity: int = 0) -> None:
        """The beacon's user info as a real host keeps it: the players connected, and who joined to talk."""
        t = self._trainer
        info = union.user_info(t["name"], t["tid"], t["sid"], female=t["female"], look=t["look"],
                               game=t.get("game", "platinum"), players=players, group=group, activity=activity)
        self.frame = self.frame[:len(self.frame) - len(info)] + info     # _beacons sends it from the next one

    def _management(self, mpdu: bytes) -> None:
        kind, ds = mpdu[0], mpdu[10:16]
        if kind == 0xB0 and len(mpdu) >= 30 and struct.unpack_from("<H", mpdu, 26)[0] == 1:
            self._tx_frame(auth_response(self.mac, ds, self._next_seq()))
            self.events("authenticated", ds.hex(":"))
        elif kind == 0x00:
            self._tx_frame(assoc_response(self.mac, ds, self._next_seq()))
            if self.session is None or self.ds_mac != ds:
                self.ds_mac = ds
                self.session = self._new_session(ds)
                self.associated_at = time.perf_counter()   # the beacon says 2 players once it has joined, as melonDS's did
            self.events("associated", ds.hex(":"))
        elif kind in (0xC0, 0xA0) and ds == self.ds_mac:      # deauthentication, disassociation
            reason = struct.unpack_from("<H", mpdu, 24)[0] if len(mpdu) >= 26 else -1
            how = "deauthentication" if kind == 0xC0 else "disassociation"
            self.events("disconnected", f"{ds.hex(':')} ({how}, reason {reason})")
            if self.log:
                self.log.line(f"disconnected: {how}, reason {reason}")
            self._stop.set()

    def _new_session(self, ds: bytes):
        """The protocol for the DS that just associated (gen5trade.Host has its own)."""
        return Session(self.trainer_info, self.mac, ds, self.offer, queued=self.queued, filler=self.filler,
                       on_event=self._session_event, remote=self.remote, check=self.check)

    def _session_event(self, kind: str, detail=None) -> None:
        if kind == "joined" and self.session and self.session.ds_info:
            ti = self.session.ds_info[32:64]          # the DS's TrainerInfo: its ID, gender and look in the beacon
            self._beacon_for(players=2, group=[(struct.unpack_from("<I", ti, 16)[0], ti[27] | ti[24] << 7)],
                             activity=0x0B)
        if self.log:
            shown = describe_record(detail) if kind in ("traded", "partner chose") else detail
            self.log.line(f"event {kind}" + (f": {shown}" if shown is not None else ""))
        self.events(kind, detail)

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
                self._reply(mpdu)
            elif (mpdu[0] & 0x0C) == 0x00:
                self._management(mpdu)

    def _reply(self, mpdu: bytes) -> None:
        """A DS's reply to a CMD: its buffer, to the session (gen5trade.Host reads its own)."""
        if self.session and len(mpdu) >= 24 + 2 + comm.SLOT and \
                struct.unpack_from("<H", mpdu, 24)[0] == comm.CHILD_HEADER:
            self.session.from_ds(mpdu[26:26 + comm.SLOT])
            self.stats["buffers"] += 1

    def _run(self) -> None:
        frame: bytes | None = None
        replied = True
        last = 0.0
        while not self._stop.is_set():
            self._drain()
            if self.session is not None:
                self.session.tick()                     # the remote partner's moves (Touch Trade, online)
            if self.session is None or time.perf_counter() - self.associated_at < self.FIRST_CMD_DELAY:
                time.sleep(0.002)
                continue
            # Every CMD has its own 802.11 sequence number (a real host's never repeat); its data is new only after
            # the DS answered the last one. The first is empty, the rest full (every slot says where its machine is).
            self._cmd_seq = self._next_seq(2)           # and the board's ACK the one after
            if frame is None:
                frame = cmd_mpdu(self.mac, self._cmd_seq, [], empty=True)
            elif replied:
                self._mp_seq = (self._mp_seq + 1) & 0xFFFF
                frame = cmd_mpdu(self.mac, self._cmd_seq, self.session.next_slots(), mp_seq=self._mp_seq)
            else:
                frame = frame[:22] + _seq_control(self._cmd_seq) + frame[24:]
            while time.perf_counter() - last < self.INTERVAL:
                pass
            last = time.perf_counter()
            self.radio._send(CMD_NIFI_CMD, struct.pack("<BHH", ACK_MODE_REPLY, ACK_DELAY_US, ACK_COUNT) + frame)
            if self.log:
                self.log.frame(frame)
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


def save_received(encrypted: bytes, folder: Path) -> Path:
    """The DS's Pokemon as a .pk4 (the 136-byte box record, decrypted) in ``folder``, where the bank finds it."""
    record = pk45.plain(encrypted, 4)[:pk45.STORED_SIZE]
    s = pk45.summary(record, 4)
    path = folder / f"{time.strftime('%Y%m%d-%H%M%S')}_dppt_hgss_{s.species:03d}_{s.pid:08x}.pk4"
    path.write_bytes(record)
    return path


def run(radio, offers: list[bytes], *, output: str | Path, name: str, tid: int, sid: int, female: bool = False,
        look: int | None = None, game: str = "platinum", channel: int = 7, log_folder: str | Path | None = None,
        remote=None, check=None, touch: bool = False) -> int:
    """A Union Room session with PokeUDS hosting, until the DS leaves (or Ctrl+C, or the app's Stop): each trade
    takes the next of ``offers`` and saves what the DS sends in ``output``. What happens is printed and, for the
    app, sent as ``pokeuds.status`` events. The run's log and pcap (SessionLog) go in ``log_folder`` (default:
    ``output``/ds-logs).

    With a ``remote`` there are no ``offers``: PokeUDS plays the remote's party to the DS (``Session``), a Touch
    Trade (``touch``, ``remote.MirrorRemote``) or an online partner's (``remote.PartnerRemote``, its Pokemon passed
    through ``check``). Nothing is saved then: the DS's Pokemon went to the partner, or came back to it."""
    from ... import screen, status

    if not offers and remote is None:
        raise ValueError("choose a .pk4 to offer")
    key = {"heartgold": "hgss", "soulsilver": "hgss", "platinum": "pt"}.get(game, "dp")     # the board screen's title
    look = look if look is not None else union.DEFAULT_LOOK[female]
    out = Path(output)
    out.mkdir(parents=True, exist_ok=True)
    trades = 0
    host: Host | None = None

    def say(text: str) -> None:
        print(text, flush=True)

    def note(text: str) -> None:
        say(text)
        status.emit("note", text=text)

    def offered(what: str) -> None:
        if hasattr(remote, "offered"):
            remote.offered(what)

    def event(kind: str, detail=None) -> None:
        nonlocal trades
        if kind == "associated":
            status.emit("ds", state="connected")
            say(f"a DS joined: {detail}")
        elif kind == "joined":
            note(f"{detail} is talking to {name}")
        elif kind == "proposal":
            note("the DS asks for a trade" + ("" if remote is not None and not remote.ready() else ": accepted")
                 if detail == ACTIVITY_TRADE else
                 "the DS ends the chat" if detail == ACTIVITY_DECLINED else
                 f"the DS asks for activity {detail}: PokeUDS only trades, so it declines")
        elif kind == "waiting":
            note(f"no online partner yet: the DS waits up to {HOLD_PROPOSAL:.0f} s for one before PokeUDS declines")
        elif kind == "no partner":
            note("no online partner came, so PokeUDS declined the trade" + (f" ({detail})" if detail else "")
                 + ": talk to it again once your partner's PokeUDS is running")
        elif kind == "trade room":
            status.emit("ds", state="trade room")
            if remote is None and trades < len(offers):
                screen.offer(key, lambda r=offers[trades]: screen.of_pk45(r, 4))
            say("in the trade room: choose a Pokemon on the DS"
                + ("; PokeUDS shows the DS its own party and picks what it picks" if touch else
                   "; PokeUDS's party is your partner's, once their DS is in the trade room too" if remote else ""))
        elif kind == "party":
            note("the DS's party: " + "; ".join(detail))
        elif kind == "partner party" and not touch:
            note("your partner's party: " + "; ".join(detail))
        elif kind == "refused":
            note("left out of your partner's party: " + "; ".join(detail))
        elif kind == "chose":
            note(f"the DS offers its Pokemon in slot {detail + 1}")
        elif kind == "partner chose":
            screen.offer(key, lambda r=detail: screen.of_pk45(r, 4))
            if touch:
                return
            what = describe_record(detail)
            note(f"your partner offers {what}")
            offered(what)
        elif kind == "partner declined" and not touch:
            note("your partner said no: both choose again")
            offered("")
        elif kind == "traded":
            trades += 1
            screen.traded(key, lambda r=detail: screen.of_pk45(r, 4))
            summary = describe_record(detail)
            if remote is None:
                path = save_received(detail, out)
                say(f"[done] trade {trades} complete: {summary} -> {path}")
                status.emit("received", trade=trades, path=str(path), summary=summary, files=[str(path)])
                if trades < len(offers):
                    note(f"next in the queue: {describe_record(offers[trades])}")
                return
            if touch:
                summary = f"{summary}, back to the DS: a trade evolution happens there"
            else:
                got = host.session.last_trade[1] if host and host.session and host.session.last_trade else None
                summary = (f"{describe_record(got)} for " if got else "") + summary
                offered("")
            say(f"[done] trade {trades} complete: {summary} (nothing kept)")
            status.emit("received", trade=trades, path="", summary=summary, files=[])
        elif kind == "quit":
            note("the DS left the trade room")
        elif kind == "partner quit":
            note("your partner left the trade room, so PokeUDS leaves it too")
        elif kind == "partner gone":
            note(f"your partner is gone ({detail}): PokeUDS leaves the trade room")
        elif kind == "disconnected":
            say(f"the DS left: {detail}")

    host = Host(radio, offer=offers[0] if offers else None, queued=offers[1:], name=name, tid=tid, sid=sid,
                female=female, look=look, game=game, channel=channel, on_event=event, remote=remote, check=check)
    host.log = SessionLog(Path(log_folder) if log_folder else out / "ds-logs")
    what = ("a Touch Trade (the DS's own party)" if touch else "an online partner's party" if remote is not None else
            f"{describe_record(offers[0])} (and {len(offers) - 1} more)")
    host.log.line(f"offering {what} as {name} ({look}) on channel {channel}")
    try:
        host.start()
        status.emit("radio", description=radio.describe())
        status.emit("ds", state="hosting", channel=channel)
        say(f"{radio.describe()}: {name} is in the Union Room on channel {channel}, offering {what}. Talk to them "
            "on the DS and choose Trade.")
        while not host.wait(0.5):
            pass
        status.emit("stopped", reason="session-ended")
    except KeyboardInterrupt:
        status.emit("stopped", reason="user")
    finally:
        host.stop()
        if remote is not None:
            remote.close("the DS left")
        summary = f"CMDs {host.stats['cmds']}, unanswered {host.stats['missed']}, DS buffers {host.stats['buffers']}"
        host.log.line(summary)
        host.log.close()
        say(f"{summary}; log {host.log.text_path}, pcap {host.log.pcap_path}")
    return 0


def _main() -> None:
    from ...app.settings import Settings
    from ...radio.esp32 import Esp32Radio

    settings = Settings.load()
    trainer = settings.trainer or {}
    parser = argparse.ArgumentParser(prog="python -m pokeuds.games.ds.gen4trade",
                                     description="Trade with a Gen 4 DS in its Union Room, PokeUDS hosting "
                                                 "(pokeuds ds trade does the same, for the app).")
    parser.add_argument("--offer", required=True, action="append",
                        help="a .pk4 PokeUDS offers; repeat it to queue more, one per trade")
    parser.add_argument("--port", default=settings.port if settings.radio == "esp32" else "")
    parser.add_argument("--channel", type=int, default=7, choices=(1, 7, 13))
    parser.add_argument("--name", default=(settings.trainer_name or "POKEUDS")[:7])
    parser.add_argument("--tid", type=int, default=int(trainer.get("tid", 12345)))
    parser.add_argument("--sid", type=int, default=int(trainer.get("sid", 54321)))
    # A male Psychic unless --female, whatever the saved trainer is (for testing, for now).
    parser.add_argument("--female", action="store_true")
    parser.add_argument("--look", type=int, help="the trainer class shown (default Psychic, or Ace Trainer for --female)")
    parser.add_argument("--game", default="platinum", choices=sorted(union.GAMES))
    parser.add_argument("--output", default=settings.output or ".", help="where the received .pk4 goes")
    parser.add_argument("-v", "--verbose", action="store_true", help="every message from the DS")
    args = parser.parse_args()
    logging.basicConfig(level=logging.DEBUG if args.verbose else logging.INFO, format="%(message)s")
    radio = Esp32Radio(args.port or None)
    try:
        run(radio, [offer_record(p) for p in args.offer], output=args.output, name=args.name, tid=args.tid,
            sid=args.sid, female=args.female, look=args.look, game=args.game, channel=args.channel)
    finally:
        radio.close()


if __name__ == "__main__":
    _main()
