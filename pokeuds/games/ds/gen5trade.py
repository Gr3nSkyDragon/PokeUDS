"""A Gen 5 Union Room trade with a real DS (Black, White, Black 2, White 2): PokeUDS hosts and calls the DS.

In Gen 5 the DS that walks up to another hosts and proposes, and the one it talks to joins (gen5comm, Joining). PokeUDS
can only host, so it does the calling: it hears a DS's Union Room beacon, names that DS in its own beacon, the DS
joins it, and PokeUDS proposes a trade. On the DS the request just shows up; its player says yes.

What PokeUDS says is what a retail Black host said to a retail White (and White hosting Black) in three captures
(gen5comm), in the same order:

- joining: the DS's address (0x0003) answered with the host's list (0x0004) and the host's own address; its 0x1403
  answered 0x1404; both players' info (0x1405), then PokeUDS's proposal, a trade (0x1401 0x18).
- the syncs: every sync point the DS reaches (0x0007) PokeUDS reaches too, and says both have (0x0008). The steps
  PokeUDS takes come after a sync, as the host's did: the trade room after 16:08, its offers after 12:08, its pick
  after 1A:08, its yes after 1E:08, the pick again after a no (19:08), the trade done after 0D:08.
- the trade room: an empty box view (726 zeros, as a retail White sends); up to three offers (0x0C13-15 then
  0x0C07-09, each waiting for the DS's 0x0C17), the queue's first three, made up with distinct fodder (a retail game
  offers exactly three different Pokemon: Session, make_fodder); each of the DS's
  offers acknowledged. Then PokeUDS picks the DS's FIRST offer (0x0C16, then 0x0C01 that Pokemon), says yes
  (0x0C00 0x0D) and acknowledges the DS's pick, the one of PokeUDS's offers it wants. After the trade each side has
  what it picked; the room opens again with the queue's next offers, and leaving (0x0C00 0x04, 0x0C0F 2) ends with
  the infos, 0x1401 0, 0x1400.

On the air (Host): two CMDs a frame as a retail host sends them, an empty one (the DS answers with its packet) and a
full one (PokeUDS's packet in slot 0, the DS's last relayed in slot 1; the DS answers empty).

A Touch Trade and an online trade (``remote``) offer someone else's Pokemon instead of the queue: the DS's own
three (``remote.MirrorRemote``) or a far-away player's DS's (``remote.PartnerRemote``). The DS's offers, its choice,
its pick and its answer go to the remote; PokeUDS offers the partner's three, picks the one of the DS's offers the
partner's DS picked, and answers as the partner's DS did. Where it must wait for the partner, it waits at the sync
the DS is at (the menu's, the pick's, the answer's), as a slow player's DS would make it wait (Session.tick).

    python -m pokeuds.games.ds.gen5trade --offer my.pk5 [--port COM5] [--channel 13] [--name LUCAS]
"""

from __future__ import annotations

import argparse
import logging
import os
import struct
import threading
import time
from collections import deque
from pathlib import Path

from ... import pk45
from . import gen4trade as g4
from . import gen5comm as comm
from . import union

log = logging.getLogger(__name__)

PARTY_SIZE = pk45.PARTY_SIZES[5]          # 220
VERSIONS = {"white": 0x14, "black": 0x15, "white2": 0x16, "black2": 0x17}
LANGUAGE_ENGLISH = 2
NAME_LIMIT = 7
CHANNEL = 13                              # every retail session captured ran there
BEACON_INTERVAL_TU = 210
CMD_DURATION = 0x0348
MP_CLIENTS = 0x0002
HEAD = bytes.fromhex("1f000300")          # a data set's head: the machines it covers, those whose packet it holds (0 and 1)
BOX_VIEW = bytes(726)
ENTERED = 0x08                            # 0x0C10's byte (a retail White sent 0x18)
DEAUTH = bytes([0xC0, 0, 0, 0])          # a deauthentication frame's first 4 bytes
TX_DONE = 0x87                            # the board's report on a unicast frame sent: {acked, length u16, first bytes}
# 0x0C16, sent before each pick: a retail Black's, the same in every capture (RAM addresses, most likely).
TRADE_STATE = bytes.fromhex(
    "00851e020de71d02c4851e025dcd1d0201000000f92f1702c4851e0298942502acf724020000000000800000701603024cf724021c1403"
    "024cf72402d8612102000000001120010248692102b51e01024cf724027016030254a30a021c14030254a30a0204020004000000000756"
    "0002000000006f510002b04f0002000000000000000000000000000000000000ffff7d59dbfd000000005bddf97b000000000000000000"
    "00000000000000000000000000000000000000000000000000000000000000000000000000000000000000000000000000000000000000")
assert len(TRADE_STATE) == PARTY_SIZE
AFTER_TRADE_TAIL = bytes([0x00, 0x01, 0x10, 0x02])    # 0x0C12's last 4 bytes, a retail Black's

# Syncs (id, group) the steps follow.
S_JOINED, S_ROOM, S_OFFERS, S_MENU, S_PICKED, S_ANSWER, S_ANSWERED, S_AGAIN, S_DONE = (
    (0x02, 0x14), (0x16, 0x08), (0x12, 0x08), (0x1A, 0x08), (0x1C, 0x08), (0x1E, 0x08), (0x1D, 0x08), (0x19, 0x08),
    (0x0D, 0x08))
PHASE_TRADE, PHASE_PICKED, PHASE_YES, PHASE_NO, PHASE_LEAVE = 0x0A, 0x0B, 0x0D, 0x0E, 0x04
OFFER_ANNOUNCE = (0x0C13, 0x0C14, 0x0C15)
OFFER = (0x0C07, 0x0C08, 0x0C09)
CHOICE_TRADE, CHOICE_LEAVE = 1, 2
NO_SLOT = 0xFF                            # a pick of a Pokemon PokeUDS never offered (the remote's pick block)


# -- names, infos, beacons ---------------------------------------------------------------------------------------------

def encode_name(name: str, size: int) -> bytes:
    """A Gen 5 name: UTF-16 with a 0xFFFF end, zeros after (``size`` bytes)."""
    if not name or len(name) > NAME_LIMIT or any(ord(c) < 0x20 or ord(c) > 0xFFFD for c in name):
        raise ValueError(f"{name!r}: a Gen 5 trainer name is 1 to {NAME_LIMIT} characters")
    return (name.encode("utf-16-le") + b"\xff\xff").ljust(size, b"\0")


def trainer_id(tid: int, sid: int) -> int:
    return (tid & 0xFFFF) | (sid & 0xFFFF) << 16


def player_info(name: str, tid: int, sid: int, version: int) -> bytes:
    """0x1405 (32 bytes): name, trainer ID, language, version, as a retail Black's."""
    info = bytearray(32)
    info[0:16] = encode_name(name, 16)
    struct.pack_into("<I", info, 16, trainer_id(tid, sid))
    info[26], info[27] = LANGUAGE_ENGLISH, version
    return bytes(info)


def user_data(*, name: str, tid: int, sid: int, version: int, mac: bytes, players: int = 1, target: bytes = bytes(6),
              step: int = 0, activity: bytes = b"\0\0", members=()) -> bytes:
    """The Union Room beacon's 112 bytes (gen5comm, Joining): who the host is, who it calls (``target``), the
    players and members joined, the activity; the crc first."""
    u = bytearray(112)
    struct.pack_into("<H", u, 2, comm.GGID & 0xFFFF)
    u[4] = 0x14
    u[6] = players
    u[8:14] = target
    u[14], u[15], u[16], u[17] = step, 0x11, version, LANGUAGE_ENGLISH
    u[18:20] = activity
    field = bytearray(encode_name(name, 16))
    field[14:16] = b"\xff\xff"                                      # the field's last character is always 0xFFFF
    u[20:36] = field
    u[44:48] = bytes.fromhex("5c5a0000")                           # a retail Black's (unknown)
    for i, (member, net_id) in enumerate([(mac, 0), *members][:5]):
        u[48 + 8 * i:56 + 8 * i] = member + bytes([net_id, 0x02])
    u[88:100] = bytes.fromhex("700c00003e411c61bac875da")          # a retail Black's (unknown)
    struct.pack_into("<I", u, 100, trainer_id(tid, sid))
    struct.pack_into("<H", u, 0, comm.crc(bytes(u[2:])))
    return bytes(u)


def beacon(mac: bytes, channel: int, user: bytes, tgid: int) -> bytes:
    """The whole beacon MPDU (no FCS; Host stamps the timestamp, vtsf and sequence number on each)."""
    frame = bytearray(b"\x80\x00\x00\x00" + b"\xff" * 6 + mac + mac + b"\0\0")
    frame += bytes(8) + struct.pack("<HH", BEACON_INTERVAL_TU, 0x0021)
    frame += bytes([1, 2, 0x82, 0x84, 3, 1, channel, 5, 5, 0, 2, 0, 0, 0])
    wm = (bytes.fromhex("0009bf000a00") + b"\0\0" + bytes.fromhex("01000100") + struct.pack("<IH", comm.GGID, tgid)
          + bytes([len(user), 0x01]) + struct.pack("<HH", comm.PARENT_SIZE, comm.SLOT))
    element = wm + user
    return bytes(frame + bytes([0xDD, len(element)]) + element)


def union_beacon(mpdu: bytes) -> dict | None:
    """A Gen 5 Union Room beacon's host: its MAC, name, version and whom it calls; None for any other frame (a Gen 4
    beacon, a C-Gear one)."""
    if len(mpdu) < 36 or mpdu[0] != 0x80:
        return None
    i = 36
    while i + 2 <= len(mpdu):
        tag, length = mpdu[i], mpdu[i + 1]
        element = mpdu[i + 2:i + 2 + length]
        if tag == 0xDD and element[:3] == b"\x00\x09\xbf" and len(element) >= 24 + 104:
            u = element[24:]
            if struct.unpack_from("<I", element, 12)[0] != comm.GGID or u[4] != 0x14:
                return None
            return {"mac": mpdu[10:16], "name": pk45._text(bytes(u[20:36]), 5), "version": u[16],
                    "players": u[6], "target": bytes(u[8:14])}
        i += 2 + length
    return None


# -- records -------------------------------------------------------------------------------------------------------------

def describe_record(encrypted: bytes) -> str:
    from ... import species

    try:
        s = pk45.summary(pk45.plain(encrypted, 5), 5)
    except ValueError:
        return "a record PokeUDS cannot read"
    name = species.name(s.species)
    nick = f" '{s.nickname}'" if s.nickname.upper() != name.upper() else ""
    return f"{name}{nick} Lv {s.level}, OT {s.ot_name} {s.tid:05d}" + (" (shiny)" if s.shiny else "")


def species_of(encrypted: bytes) -> int:
    try:
        return pk45.summary(pk45.plain(encrypted, 5), 5).species
    except ValueError:
        return 0


def offer_record(path: str) -> bytes:
    """The Pokemon to trade from a .pk5, as the 220-byte encrypted party record the games send. PKHeX computes the
    party stats a box record (136 bytes) lacks."""
    record = pk45.plain(Path(path).read_bytes(), 5)
    if len(record) == pk45.STORED_SIZE or not any(record[0x88:]):
        from ... import pkhex

        record = pkhex.shared().check("bw_b2w2", record[:pk45.STORED_SIZE]).data
    if len(record) != PARTY_SIZE:
        raise ValueError(f"{path}: not a Gen 5 record PokeUDS can send")
    return pk45.encrypt(record)


# The fodder (the user's choice): the queue always holds at least one Pokemon, so two make up any three.
FODDER = ((63, "Wrapper"), (359, "Optimism"))      # an Abra and an Absol, nicknamed
FODDER_LEVEL = 5


def make_fodder(i: int, name: str, tid: int, sid: int) -> bytes:
    """The i-th fodder Pokemon for PokeUDS's three offers (Session): an Abra named Wrapper or an Absol named
    Optimism, level 5, built legal by PKHeX with PokeUDS's trainer as OT (a new PID each time), as an encrypted party
    record. pkhex.HelperMissing when PKHeX is not set up."""
    from ... import pkhex

    species, nickname = FODDER[i % len(FODDER)]
    built = pkhex.shared().build("bw_b2w2", species, level=FODDER_LEVEL, nickname=nickname,
                                 trainer={"ot": name[:NAME_LIMIT], "tid": tid & 0xFFFF, "sid": sid & 0xFFFF, "gender": 0})
    record = pk45.plain(built.data, 5)
    if len(record) != PARTY_SIZE:
        raise ValueError(f"PKHeX built a {len(record)}-byte record for the fodder, not a party one")
    return pk45.encrypt(record)


def save_received(encrypted: bytes, folder: Path) -> Path:
    """The DS's Pokemon as a .pk5 (the 136-byte box record, decrypted) in ``folder``, where the bank finds it."""
    record = pk45.plain(encrypted, 5)[:pk45.STORED_SIZE]
    s = pk45.summary(record, 5)
    path = folder / f"{time.strftime('%Y%m%d-%H%M%S')}_bw_b2w2_{s.species:03d}_{s.pid:08x}.pk5"
    path.write_bytes(record)
    return path


# -- the protocol ----------------------------------------------------------------------------------------------------------

class Writer:
    """PokeUDS's message stream, cut into packets of up to 83 bytes: fragment 1 when a packet starts a message, 2
    when it goes on with one (gen5comm)."""

    def __init__(self, to: int = comm.TO_FROM_HOST) -> None:
        self.to, self.seq = to, 0
        self._stream = bytearray()
        self._pos = 0                            # bytes taken so far, counted from the start
        self._starts: deque[int] = deque()       # where each queued message starts, counted the same way

    def send(self, cmd: int, data: bytes = b"") -> None:
        self._starts.append(self._pos + len(self._stream))
        self._stream += comm.message(cmd, data)

    @property
    def pending(self) -> int:
        return len(self._stream)

    def next_packet(self) -> comm.Packet | None:
        if not self._stream:
            return None
        first = bool(self._starts) and self._starts[0] == self._pos
        chunk = bytes(self._stream[:comm.PACKET_DATA])
        del self._stream[:len(chunk)]
        self._pos += len(chunk)
        while self._starts and self._starts[0] < self._pos:
            self._starts.popleft()
        self.seq = (self.seq + 1) & 0xFFFF
        return comm.Packet(self.to, comm.FRAG_FIRST if first else comm.FRAG_MORE, self.seq, chunk)


class Session:
    """PokeUDS's side of one DS's visit, as the host (net id 0; the DS is 1). ``offers`` is the trade queue of
    encrypted party records, the first three offered each time; after a trade the one the DS took leaves it, and once
    it is empty PokeUDS offers what it received.

    The game offers exactly three, and never the same Pokemon twice (a player picks three from their boxes), so when
    the queue holds fewer PokeUDS makes up the three with fodder: ``fodder(i)`` gives the i-th (0-2) as an encrypted
    party record (``make_fodder``: an Abra named Wrapper and an Absol named Optimism, level 5, built legal by PKHeX;
    the queue never empties, so two make up any three). If the DS picks one,
    that is what it gets, and a new one takes its place.

    ``on_event(kind, detail)``: "joined" (the DS's name), "proposal", "agreed", "declined", "trade room", "ds offer"
    (record), "offered" (PokeUDS's records), "picked" (the DS's record PokeUDS takes), "ds picked" (PokeUDS's record the
    DS takes), "said no", "traded" (the record PokeUDS received), "left".

    With a ``remote`` (``remote.Remote``, Gen 5 blocks: remote.SIZES5) ``offers`` may be empty: PokeUDS's offers, pick
    and answers are the remote partner's (``tick`` plays them as they come), and ``check(record) -> (reason or None,
    what)`` passes each of the partner's Pokemon first. One that fails is refused (the partner is told why) and a
    fodder Pokemon stands in for it in that slot, since the game shows three; if the DS picks a stand-in, PokeUDS (and
    so the partner) says no and both pick again. More events then: "partner offers" (the partner's records shown),
    "refused" (the reasons), "partner said no", "partner left" (the partner chose to leave the room), "partner gone"
    (why; PokeUDS drops the DS unless it can leave the room with it: ``aborted``)."""

    def __init__(self, name: str, tid: int, sid: int, version: int, mac: bytes, ds_mac: bytes, offers,
                 on_event=None, fodder=None, remote=None, check=None) -> None:
        if not offers and remote is None:
            raise ValueError("a Session needs a Pokemon to offer, or a remote partner")
        self.remote, self.check = remote, check
        self.aborted = ""                        # the partner left mid-trade: the Host drops the DS (why)
        self._held: list[tuple[int, int]] = []   # syncs the DS reached that wait for the partner (remote)
        self._ticking = self._tick_again = False
        self.name, self.tid, self.sid, self.version = name, tid, sid, version
        self.mac, self.ds_mac = mac, ds_mac
        self.pool = list(offers)
        self._make_fodder = fodder or (lambda i: make_fodder(i, name, tid, sid))
        self.fodder: list[bytes | None] = [None] * len(FODDER)   # built when first needed, renewed once given
        self.on_event = on_event or (lambda kind, detail=None: None)
        self.writer = Writer()
        self.ds = comm.Stream()
        self.connected = False                   # the DS's address came: the CMD head says both are there
        self.ds_info: bytes | None = None
        self.ending = False                      # the DS chose to leave the room (or declined): the talk ends next
        self.received: list[bytes] = []
        self.trades = 0
        self.last_trade: tuple[bytes, bytes] | None = None     # (what PokeUDS received, what the DS took)
        self.done = False
        self._timed: deque[tuple[float, int, bytes]] = deque()   # (when, command, data): _later
        self._round()

    def _round(self) -> None:
        """What one opening of the trade room knows."""
        self.ds_offers: dict[int, bytes] = {}
        self.shown: list[bytes] = []             # PokeUDS's three offers this time
        self._to_offer: deque[int] = deque()
        self._awaiting = ""                      # what the DS's next 0x0C17 acknowledges: "offer", "pick"
        self._timed.clear()
        self.choice = 0                          # 0x0C0F: 1 trade, 2 leave
        self._menu_synced = False                # 1A:08 done: the choice may come after it, in the same packet
        self.our_pick: bytes | None = None
        self.ds_pick: bytes | None = None
        self.ds_answer = 0
        self._sent_phase: set[int] = set()
        # A remote partner's round (tick).
        self._offers_open = 0.0                  # when 12:08 came (PokeUDS may offer from then on), 0 before
        self._partner_raw: bytes | None = None   # the partner's offers block as last read
        self._partner_offers: list[bytes | None] = [None] * 3   # the partner's DS's offers, as read
        self._want: list[bytes | None] = [None] * 3   # what PokeUDS means to show in each slot
        self._sent: list[bytes | None] = [None] * 3   # what the DS has been shown there (acknowledged)
        self._standin: set[int] = set()          # slots where fodder stands in for a refused Pokemon
        self._offering: tuple[int, bytes] | None = None   # (slot, record): the offer that waits for the DS's 0x0C17
        self._next_offer_at = 0.0
        self._ds_choice = 0                      # the DS's choice, from its phase (1 trade, 2 leave)
        self._partner_choice = 0
        self._our_choice = 0                     # PokeUDS's: the DS's own without a remote, else the partner's
        self._choice_echoed = False
        self._picks = 0                          # the DS's picks this round
        self._used_pick = 0                      # the partner's last pick PokeUDS played
        self._forced_no = False                  # PokeUDS's pick is no real one: it says no
        self._ds_wants_standin = False           # the DS picked a stand-in: PokeUDS says no
        self._answer_open = False                # 1E:08 done: PokeUDS's answer may go
        self._ready_sent = False                 # 0x0C0A sent this round

    # -- the air --------------------------------------------------------------------------------------------------------

    def from_ds(self, packet: comm.Packet | None) -> None:
        for m in self.ds.feed(packet):
            log.debug("DS: %s", m.describe())
            self._handle(m)

    def next_slot(self) -> bytes:
        """Slot 0 of the next new full CMD: PokeUDS's next packet, or the idle slot."""
        while self._timed and time.perf_counter() >= self._timed[0][0]:
            _, cmd, data = self._timed.popleft()
            self._send(cmd, data)
        p = self.writer.next_packet()
        return p.pack() if p else comm.idle(comm.TO_FROM_HOST)

    # -- the conversation ---------------------------------------------------------------------------------------------

    def _send(self, cmd: int, data: bytes = b"") -> None:
        self.writer.send(cmd, data)

    # How long after the room's sync a host enters and shows its boxes: retail 2.9 and 3.6 s, melonDS 2.4 and 3.5 s. Until
    # then the DS is loading the room; PokeUDS sent both with the sync's answer.
    ENTER_DELAY, BOX_DELAY = 2.5, 3.5
    # A player's pace for the offers. Between an offer's 0x0C17 and the next one's announcement the real games take 1.1 s or
    # more, and an offer's record follows its announcement by 0.17-0.53 s. PokeUDS announced each the moment the last was
    # acknowledged, and a retail Black then showed its first two as empty slots, with only the third to pick.
    FIRST_OFFER_DELAY, OFFER_GAP, RECORD_DELAY = 2.0, 2.0, 0.4

    def _later(self, delay: float, cmd: int, data: bytes) -> None:
        if delay <= 0:
            self._send(cmd, data)
        else:
            self._timed.append((time.perf_counter() + delay, cmd, data))
            self._timed = deque(sorted(self._timed, key=lambda t: t[0]))   # stable: as queued when the times are equal

    def _phase(self, phase: int) -> None:
        if phase not in self._sent_phase:
            self._sent_phase.add(phase)
            self._send(0x0C00, bytes([phase]))

    def _info(self) -> bytes:
        return player_info(self.name, self.tid, self.sid, self.version)

    # -- a remote partner (Touch Trade, online) ------------------------------------------------------------------------

    def _waits(self, sync: tuple[int, int]) -> bool:
        """Whether the DS's ``sync`` waits for the partner: the menu's until PokeUDS knows its choice, the pick's until
        PokeUDS has picked, the answer's until it has answered."""
        if self.remote is None or self.aborted:
            return False
        if sync == S_MENU:
            return not self._our_choice
        if sync == S_PICKED:
            return PHASE_PICKED not in self._sent_phase and not self.ending
        if sync == S_ANSWERED:
            return not {PHASE_YES, PHASE_NO} & self._sent_phase
        return False

    def tick(self) -> None:
        """Play what the remote partner did since the last tick, and let go the syncs that waited for it: called by
        the Host every frame and after each of the DS's moves. Without a remote it does nothing."""
        if self.remote is None or self.done or self.aborted:
            return
        if self._ticking:
            self._tick_again = True
            return
        self._ticking = True
        try:
            self._tick_again = True
            while self._tick_again and not self.aborted:
                self._tick_again = False
                self._tick()
        finally:
            self._ticking = False

    def _tick(self) -> None:
        r = self.remote
        choice = r.get("choice")
        if choice and not self._partner_choice:
            self._partner_choice = choice[0]
            if choice[0] == CHOICE_LEAVE:
                self.on_event("partner left")
        why = r.gone()
        if why and not self._partner_choice and self._ds_choice == CHOICE_TRADE and not self._our_choice:
            self._partner_choice = CHOICE_LEAVE           # at the menu: PokeUDS leaves the room with the DS
            self.on_event("partner gone", why)
        elif why and not self.ending and not (self._partner_choice == CHOICE_LEAVE and all(self._sent)):
            # Mid-trade, or before this DS has the three offers it needs to reach the menu: nothing to do but drop
            # the DS (Host). Otherwise it reaches the menu, and PokeUDS leaves the room with it.
            self.aborted = why
            self._held.clear()
            self.on_event("partner gone", why)
            return
        if self._ds_choice == CHOICE_TRADE and self._partner_choice and not self._our_choice:
            self._our_choice = self._partner_choice
            if self._our_choice == CHOICE_TRADE:
                self._phase(PHASE_TRADE)
            else:
                self.ending = True
                self._timed.clear()
                self._phase(PHASE_LEAVE)
        self._partner_offered()
        self._partner_pick()
        self._partner_answer()
        while self._held and not self._waits(self._held[0]):
            self._reach(self._held.pop(0))

    def _share_offers(self) -> None:
        """The DS's offers as they stand, to the partner (zeros for a slot it does not offer)."""
        if self.remote is not None:
            self.remote.send("offers", b"".join(self.ds_offers.get(i, bytes(PARTY_SIZE)) for i in range(3)))

    def _partner_offered(self) -> None:
        """The partner's offers, once this DS's room is ready for PokeUDS's: each checked, a refused one's slot
        given to a stand-in."""
        if not self._offers_open or self.ending:
            return
        data = self.remote.get("offers")
        if data and len(data) == 3 * PARTY_SIZE and data != self._partner_raw:
            self._partner_raw = data
            refused = []
            for i in range(3):
                record = data[i * PARTY_SIZE:(i + 1) * PARTY_SIZE]
                record = record if any(record) else None
                if record == self._partner_offers[i]:
                    continue
                self._partner_offers[i] = record
                self._standin.discard(i)
                reason = (self.check(record)[0] if self.check else None) if record is not None else None
                if reason:
                    refused.append(f"offer {i + 1}: {reason}")
                    record = self._stand_in(i)
                    if record is not None:
                        self._standin.add(i)
                self._want[i] = record
            if refused:
                self.remote.refuse("; ".join(refused))
                self.on_event("refused", refused)
            self.on_event("partner offers", [r for r in self._partner_offers if r is not None])
        self._offer_due()

    def _stand_in(self, i: int) -> bytes | None:
        try:
            return self._make_fodder(i)
        except Exception as error:               # no PKHeX: the slot stays empty
            log.warning("no stand-in for a refused offer: %s", error)
            return None

    def _offer_due(self) -> None:
        """The next slot whose offer is not what PokeUDS means to show: taken back (0x0C0B), then offered at a
        player's pace, one at a time."""
        if self._offering is not None or self.ending or not self._offers_open:
            return
        for i in range(3):
            if self._want[i] == self._sent[i]:
                continue
            if self._sent[i] is not None:
                self._send(0x0C0B, bytes([i, 0, 0, 0]))
                self._sent[i] = None
            if self._want[i] is None:
                continue
            self._offering, self._awaiting = (i, self._want[i]), "offer"
            delay = max(0.0, self._next_offer_at - time.perf_counter())
            self._later(delay, OFFER_ANNOUNCE[i], b"\x00")
            self._later(delay + self.RECORD_DELAY, OFFER[i], self._want[i])
            return

    def _partner_pick(self) -> None:
        """PokeUDS picks the one of the DS's offers that the partner's DS picked (after the menu, the DS's choice and
        0x0C0A). One the DS does not offer (taken back since): its first, and PokeUDS says no to it."""
        if not (self._menu_synced and self._ready_sent and self.our_pick is None and not self.ending):
            return
        pick = self.remote.get("pick")
        if not pick or len(pick) != 2 or pick[0] == self._used_pick or not self.ds_offers:
            return
        self._used_pick = pick[0]
        record = self.ds_offers.get(pick[1])
        self._forced_no = record is None
        if record is None:
            log.warning("the partner picked offer %s, which this DS does not offer: PokeUDS says no", pick[1] + 1)
            record = self.ds_offers[min(self.ds_offers)]
        self.our_pick, self._awaiting = record, "pick"
        self._send(0x0C16, TRADE_STATE)
        self._send(0x0C01, record)
        self.on_event("picked", record)

    def _partner_answer(self) -> None:
        """After 1E:08, PokeUDS answers as the partner's DS did to the pick PokeUDS played; no at once when its own
        pick or the DS's is no real one."""
        if not self._answer_open or self.our_pick is None or {PHASE_YES, PHASE_NO} & self._sent_phase:
            return
        if self._forced_no or self._ds_wants_standin:
            self._phase(PHASE_NO)
            return
        answer = self.remote.get("answer")
        if not answer or len(answer) != 2 or answer[0] != self._used_pick:
            return
        yes = answer[1] == PHASE_YES
        self._phase(PHASE_YES if yes else PHASE_NO)
        if not yes:
            self.on_event("partner said no")

    def _handle(self, m: comm.Message) -> None:
        c, d = m.cmd, m.data
        if c == 0x0003 and len(d) >= 7:               # the DS's address: the members, then the host's own
            self.connected = True
            ds_entry = self.mac + d[0:6] + bytes([d[6], 0x01, 0x14, 0x14])
            self._send(0x0004, ds_entry)
            self._send(0x0003, self.mac + bytes([0x00, 0x14, 0x00]))
            self._send(0x0004, self.mac + self.mac + bytes([0x00, 0x01, 0x14, 0x14]))
            self._send(0x0004, ds_entry)
        elif c == 0x1403:
            self._send(0x1404, bytes([1, 0, 0, 0]))
        elif c == 0x0007 and len(d) >= 2:              # the DS reached a sync point: so does PokeUDS, and says both have
            sync = (d[0], d[1])
            if self._held or self._waits(sync):        # in order: one held keeps the rest behind it
                self._held.append(sync)
                self.tick()
            else:
                self._reach(sync)
        elif c == 0x1405:
            self.ds_info = d
            if self.ending:
                self._send(0x1401, bytes(4))
                self._send(0x1400)
            else:
                self.on_event("joined", pk45._text(d[0:16], 5))
                self._send(0x1401, bytes([0x18, 0, 0, 0]))
                self.on_event("proposal")
        elif c == 0x1402 and d:
            if d[0] == 1:
                self.on_event("agreed")
            else:
                self.ending = True
                self._send(0x1400)
                self.on_event("declined")
        elif c == 0x1400:
            self.done = True
            self.on_event("left", self.trades)
        elif c in OFFER and len(d) == PARTY_SIZE:
            self.ds_offers[OFFER.index(c)] = d
            self._send(0x0C17)
            self.on_event("ds offer", d)
            self._share_offers()
        elif c == 0x0C0B and d:
            self.ds_offers.pop(d[0], None)
            self._share_offers()
        elif c == 0x0C17:                             # the DS has PokeUDS's last offer or pick
            if self._awaiting == "offer" and self.remote is not None:
                self._awaiting = ""
                if self._offering is not None:
                    slot, record = self._offering
                    self._sent[slot] = record
                self._offering = None
                self._next_offer_at = time.perf_counter() + self.OFFER_GAP
                self._offer_due()
            elif self._awaiting == "offer":
                self._offer_next(self.OFFER_GAP)
            elif self._awaiting == "pick":
                self._awaiting = ""
                self._phase(PHASE_PICKED)
                self.tick()                           # 1C:08 may be waiting for this
        elif c == 0x0C00 and d:
            phase = d[0]
            if phase == PHASE_TRADE:
                self._ds_choice = CHOICE_TRADE
                if self.remote is None:
                    self._our_choice = CHOICE_TRADE
                    self._phase(PHASE_TRADE)
                else:                                 # PokeUDS says it once the partner has chosen (tick)
                    self.remote.send("choice", bytes([CHOICE_TRADE]))
            elif phase == PHASE_LEAVE:
                self._ds_choice = CHOICE_LEAVE
                self._our_choice = self._our_choice or CHOICE_LEAVE
                self.ending = True
                self._timed.clear()               # no more offers: the DS is leaving
                self._phase(PHASE_LEAVE)
                if self.remote is not None:
                    self.remote.send("choice", bytes([CHOICE_LEAVE]))
            elif phase in (PHASE_YES, PHASE_NO):
                self.ds_answer = phase
                if phase == PHASE_NO:
                    self.on_event("said no")
                if self.remote is not None:           # a stand-in picked: the partner hears no
                    self.remote.send("answer", bytes([self._picks & 0xFF,
                                                      PHASE_NO if self._ds_wants_standin else phase]))
                    self.tick()
        elif c == 0x0C0F and d:
            self.choice = d[0]
            if d[0] == CHOICE_LEAVE:
                self.ending = True
            if self.remote is None:
                self._our_choice = d[0]
            self._echo_choice()
            if self._menu_synced:
                self._chosen()
        elif c == 0x0C01 and len(d) == PARTY_SIZE:     # the DS's pick: the one of PokeUDS's offers it wants
            self.ds_pick = d
            self._send(0x0C17)
            self.on_event("ds picked", d)
            if self.remote is not None:
                slot = next((i for i, r in enumerate(self._sent) if r == d), None)
                self._ds_wants_standin = slot is None or slot in self._standin
                self._picks += 1
                self.remote.send("pick", bytes([self._picks & 0xFF, NO_SLOT if slot is None else slot]))
                self.tick()
        elif c == 0x0C12:
            got, given = self.last_trade or (b"", b"")
            # The species received, then the one given (both games' 0x0C12, all three captures).
            self._send(0x0C12, self._info() + struct.pack("<HH", species_of(got), species_of(given)) + AFTER_TRADE_TAIL)

    def _reach(self, sync: tuple[int, int]) -> None:
        """PokeUDS reaches ``sync`` too, says both have, and takes its steps."""
        self._send(0x0007, bytes([sync[0], sync[1], 0xFF, 0x01]))
        self._send(0x0008, bytes(sync))
        self._synced(sync)

    def _synced(self, sync: tuple[int, int]) -> None:
        """The steps the host takes once both have reached ``sync``."""
        if sync == S_JOINED:
            self._send(0x1405, self._info())
        elif sync == S_ROOM:
            self._round()
            self._later(self.ENTER_DELAY, 0x0C10, bytes([ENTERED, 0]))
            self._later(self.BOX_DELAY, 0x0C0E, BOX_VIEW)
            self.on_event("trade room", self.trades)
        elif sync == S_OFFERS and self.remote is not None and not self.ending:
            self._offers_open = time.perf_counter()
            self._next_offer_at = self._offers_open + self.FIRST_OFFER_DELAY
            self.tick()
        elif sync == S_OFFERS and not self.shown and not self.ending:
            self.shown = self._three()
            self._to_offer = deque(range(len(self.shown)))
            self._offer_next(self.FIRST_OFFER_DELAY)
            self.on_event("offered", self.shown)
        elif sync == S_MENU:
            self._menu_synced = True
            self._echo_choice()
            self._chosen()
        elif sync == S_ANSWER and self.remote is not None:
            self._answer_open = True                  # PokeUDS answers as the partner does (tick)
            self.tick()
        elif sync == S_ANSWER:
            self._phase(PHASE_YES)
        elif sync == S_AGAIN:                         # after a no: both pick again
            self._sent_phase -= {PHASE_PICKED, PHASE_YES, PHASE_NO}
            self.ds_answer = 0
            if self.remote is not None:               # PokeUDS picks when the partner's DS picks again (tick)
                self.our_pick, self._awaiting = None, ""
                self._answer_open = self._forced_no = self._ds_wants_standin = False
                self.tick()
            else:
                self._pick()
        elif sync == S_DONE and self.our_pick is not None:
            self._send(0x0C03, b"\x00")
            self._traded()

    def _three(self) -> list[bytes]:
        """This round's three offers: the queue's first three, distinct Pokemon (by PID), made up with fodder."""
        shown: list[bytes] = []
        for record in self.pool:
            if len(shown) < 3 and all(record[:4] != r[:4] for r in shown):
                shown.append(record)
        for i in range(len(self.fodder)):
            if len(shown) == 3:
                break
            if self.fodder[i] is None:
                try:
                    self.fodder[i] = self._make_fodder(i)
                except Exception as error:         # no PKHeX: a queue of three is short after its first trade
                    log.warning("no fodder: %s", error)
                    break
            shown.append(self.fodder[i])
        for record in self.received:               # then what the DS gave
            if len(shown) < 3 and all(record[:4] != r[:4] for r in shown):
                shown.append(record)
        return shown

    def _chosen(self) -> None:
        """After the menu's sync and the DS's choice, whichever came last: a trade, so PokeUDS picks (with a remote,
        once the partner's DS has: tick)."""
        if self.choice == CHOICE_TRADE and self._our_choice == CHOICE_TRADE and self.our_pick is None \
                and not self._ready_sent:
            self._ready_sent = True
            self._send(0x0C0A, b"\x01")
            if self.remote is None:
                self._pick()
            else:
                self.tick()

    def _echo_choice(self) -> None:
        """PokeUDS's own 0x0C0F, after the DS's: the same choice, or with a remote the partner's (known once the menu's
        sync is let go)."""
        if self.choice and self._our_choice and not self._choice_echoed:
            self._choice_echoed = True
            self._send(0x0C0F, bytes([self._our_choice]))

    def _offer_next(self, delay: float) -> None:
        if not self._to_offer:
            self._awaiting = ""
            return
        i = self._to_offer.popleft()
        self._awaiting = "offer"
        self._later(delay, OFFER_ANNOUNCE[i], b"\x00")
        self._later(delay + self.RECORD_DELAY, OFFER[i], self.shown[i])

    def _pick(self) -> None:
        """PokeUDS takes the DS's first offer (the lowest slot it still offers)."""
        if not self.ds_offers:
            return
        self.our_pick = self.ds_offers[min(self.ds_offers)]
        self._awaiting = "pick"
        self._send(0x0C16, TRADE_STATE)
        self._send(0x0C01, self.our_pick)
        self.on_event("picked", self.our_pick)

    def _traded(self) -> None:
        got, given = self.our_pick, self.ds_pick
        self.received.append(got)
        self.last_trade = (got, given)
        if self.remote is not None:                   # nothing kept: the next round is the partner's again
            self.trades += 1
            self.remote.next_round()
            self.on_event("traded", got)
            return
        if given in self.pool:
            self.pool.remove(given)
        elif given in self.fodder:                    # the DS took a fodder: a new one next time
            self.fodder[self.fodder.index(given)] = None
        if not self.pool:
            self.pool = [got]                         # the queue is done: PokeUDS offers what it received
        self.trades += 1
        self.on_event("traded", got)


# -- on the board ----------------------------------------------------------------------------------------------------------

class Host(g4.Host):
    """The Gen 5 Union Room host on the board: the Gen 4 host's beacons, join answers, CMD reports and log, with a
    Gen 5 beacon that calls the first Union Room DS heard (or ``target``), and two CMDs a frame."""

    BEACON_INTERVAL_TU = BEACON_INTERVAL_TU
    DTIM_ALTERNATE = True                    # a retail Black's TIM counts 1, 0, 1, 0 (DTIM period 2)
    FRAME = 1 / 59.83

    def __init__(self, radio, *, offers: list[bytes], name: str, tid: int, sid: int, version: str = "black",
                 channel: int = CHANNEL, on_event=None, target: bytes | None = None, fodder=None, remote=None,
                 check=None) -> None:
        super().__init__(radio, offer=None, name=name, tid=tid, sid=sid, female=False, look=union.DEFAULT_LOOK[False],
                         channel=channel, on_event=on_event, remote=remote, check=check)
        self._said_waiting = False
        self.offers = list(offers)
        self.fodder = fodder                     # Session's fodder(i); None: make_fodder (PKHeX)
        self.name5, self.tid, self.sid = name, tid, sid
        self.version = VERSIONS[version]
        self.target = target
        self.tgid = int.from_bytes(__import__("os").urandom(2), "little")
        self._ds_packets: deque[bytes] = deque()  # the DS's packets not yet in a set, oldest first
        self._ds_count: int | None = None         # the count of the last one: the same again is a repeat
        self._sets = 0                            # data sets sent
        self.tsf = False                         # the board times the beacons and CMDs on its radio's TSF (start)
        self._board_beacons = 0
        self._set_beacon()

    # TSF mode (union.FEATURE_NIFI_TSF). The radio writes its own TSF counter into every beacon it sends, whatever the frame
    # held, and a DS times its wake-ups from that (every DS join sniffed from melonDS_Nifi came 0.3-1.5 ms past a TBTT of the
    # host's on-air TSF, wherever the beacon itself was; a retail host's beacon reads 204 us past its TBTT). PokeUDS's own
    # beacons were on the PC's clock, an arbitrary distance from those TBTTs, and so were its CMDs: the DS woke where nothing
    # came (6 of the 8 joins before this got no reply; whether this was why is not settled). So with firmware that has it, the board sends the beacons just after its counter's
    # TBTTs (and, with POKEUDS_TSF_CMD=1, holds each CMD for its vblank). POKEUDS_TSF=0 turns it off; POKEUDS_TSF_COUNTER picks
    # another of the radio's four counters (0, the station's, unless a sniffer shows the beacons carry another).
    TSF_CMD_OFFSET_US = 600                  # a retail Black's empty CMD reached the air 0.5-1.5 ms after its vblank

    def _host_payload(self) -> bytes:
        payload = bytes([self.channel, 0]) + self.mac + struct.pack("<H", self.BEACON_INTERVAL_TU)
        if not self.tsf:
            return payload
        counter = int(os.environ.get("POKEUDS_TSF_COUNTER", "0")) & 3
        return payload + bytes([0, 0, union.BEACON_TSF | counter << 1]) + struct.pack("<H", self.TSF_CMD_OFFSET_US)

    def start(self) -> None:
        r = self.radio
        if getattr(r, "serial", None) is None and hasattr(r, "open"):
            r.open()
        self.tsf = bool(getattr(r, "features", 0) & union.FEATURE_NIFI_TSF) and os.environ.get("POKEUDS_TSF", "1") != "0"
        if not self.tsf:
            super().start()                      # PC beacons, as Gen 4's
            return
        union.UnionRoomHost.start(self)          # NIFI_HOST in TSF mode, and the template: the board sends it
        if self.log:
            self.log.line(f"TSF mode: the board sends the beacons on its radio's TSF counter "
                          f"{int(os.environ.get('POKEUDS_TSF_COUNTER', '0')) & 3}"
                          + (f" and holds each CMD for {self.TSF_CMD_OFFSET_US} us past its vblank"
                             if self.HOLD_FOR_VBLANK else ""))
        self._thread = threading.Thread(target=self._run, name="gen5-host", daemon=True)
        self._thread.start()

    def _set_beacon(self, **fields) -> None:
        fields.setdefault("target", self.target or bytes(6))
        user = user_data(name=self.name5, tid=self.tid, sid=self.sid, version=self.version, mac=self.mac, **fields)
        self.frame = beacon(self.mac, self.channel, user, self.tgid)
        if self.tsf:
            # Not awaited: this runs on the reader thread too (calling a DS), which is the one that would read the STATUS.
            self.radio._beacon = self.frame
            self.radio._send(union.CMD_SET_BEACON, self.frame)

    def _board_beacon(self, p: bytes) -> None:
        """EVT_NIFI_BEACON: logged for the first few, then every 100th."""
        if len(p) < 40 or not self.log:
            return
        seq, counter, flags, tsf, target, esp_us = struct.unpack_from("<HBBQQI", p, 0)
        counters = struct.unpack_from("<4I", p, 24)
        self._board_beacons += 1
        if self._board_beacons <= 5 or self._board_beacons % 100 == 0 or flags & 2:
            self.log.line(f"board beacon {seq}: counter {counter} at {tsf} ({tsf - target:+d} us from its TBTT"
                          f"{', after a skipped slot' if flags & 2 else ''}); counters {' '.join(map(str, counters))}")

    JOIN_FRAMES = {0xB0: "authentication", 0x00: "association request", 0x10: "association response",
                   0xC0: "deauthentication", 0xA0: "disassociation"}

    def _intercept(self, frame) -> None:
        if frame.type == union.EVT_NIFI_BEACON:
            self._board_beacon(frame.payload)
            return
        if frame.type == TX_DONE and self.log:
            # The board's report on a unicast frame PokeUDS sent (the join answers): did the DS acknowledge it?
            p = frame.payload
            if len(p) >= 4:
                what = self.JOIN_FRAMES.get(p[3], f"frame {p[3]:#04x}")
                self.log.line(f"board: our {what} {'acknowledged' if p[0] else 'NOT acknowledged'} by the DS")
        if frame.type == union.EVT_NIFI_RX:
            p = frame.payload
            if len(p) >= 16 + 24 and self.log:
                mpdu = p[16:-4] if p[3] & 0x02 else p[16:]
                if mpdu[0] in self.JOIN_FRAMES and mpdu[10:16] != self.mac:
                    # Signal decided Gen 4's joins: the DS's join frames, with their rssi and channel.
                    self.log.line(f"DS {self.JOIN_FRAMES[mpdu[0]]}: rssi {struct.unpack_from('b', p, 1)[0]} dBm, "
                                  f"channel {p[0]}" + (" (retry)" if mpdu[1] & 0x08 else ""))
            if len(p) >= 16 + 36:
                mpdu = p[16:-4] if p[3] & 0x02 else p[16:]
                if mpdu[0] == 0x80:
                    if self.log:
                        self.log.frame(mpdu)
                    info = union_beacon(mpdu)
                    if info and info["mac"] != self.mac and self.target is None and self.session is None                             and self.remote is not None and not self.remote.ready():
                        if not self._said_waiting:          # online: the DS is called once a partner is there
                            self._said_waiting = True
                            self.events("waiting", info)
                    elif info and info["mac"] != self.mac and self.target is None and self.session is None:
                        self.target = info["mac"]
                        self._set_beacon(activity=b"\x05\x00")
                        self.events("calling", info)
                    return
        super()._intercept(frame)

    def _new_session(self, ds: bytes):
        self._set_beacon(players=2, step=1, activity=b"\x05\x00")
        return Session(self.name5, self.tid, self.sid, self.version, self.mac, ds, self.offers,
                       on_event=self._session_event, fodder=self.fodder, remote=self.remote, check=self.check)

    def _session_event(self, kind: str, detail=None) -> None:
        ds = self.ds_mac or bytes(6)
        if kind == "joined":
            self._set_beacon(players=2, step=2, target=self.mac, activity=b"\x07\x01", members=[(ds, 1)])
        elif kind == "agreed":
            self._set_beacon(players=2, step=2, target=self.mac, activity=b"\x23\x18", members=[(ds, 1)])
        if self.log:
            shown = describe_record(detail) if kind in ("traded", "ds offer", "picked", "ds picked") else \
                "; ".join(describe_record(r) for r in detail) if kind in ("offered", "partner offers") else detail
            self.log.line(f"event {kind}" + (f": {shown}" if shown is not None else ""))
        self.events(kind, detail)

    def _reply(self, mpdu: bytes) -> None:
        """A DS's reply: 0x8D2D (or 0x0D2D) carries its packet for a data set, an idle one too, and its count. The same
        count again is a repeat (it did not hear the MP ACK: 14-23% of the replies to the board, 0.03% between retail
        DSes) and nothing new: PokeUDS took repeats for new steps, its sets ran ahead of the DS's, and the DS left.
        0x8000 or 0: nothing (it has not stepped)."""
        if not self.session or len(mpdu) < 28 + comm.SLOT or \
                struct.unpack_from("<H", mpdu, 24)[0] & 0x7FFF != comm.CHILD_HEADER & 0x7FFF:
            return
        count, = struct.unpack_from("<H", mpdu, 26 + comm.SLOT)
        if count == self._ds_count:
            self.stats["repeats"] += 1
            return
        self._ds_count = count
        slot = bytes(mpdu[26:26 + comm.SLOT])
        self._ds_packets.append(slot)
        packet = comm.Packet.unpack(slot)
        if packet:
            self.session.from_ds(packet)
            self.stats["buffers"] += 1

    def _drop(self, why: str) -> None:
        """The online partner left mid-trade: PokeUDS deauthenticates the DS (it shows a communication error; nothing
        was traded) and the run ends."""
        if self.ds_mac:
            self._tx_frame(DEAUTH + self.ds_mac + self.mac + self.mac + g4._seq_control(self._next_seq())
                           + struct.pack("<H", 3))
        if self.log:
            self.log.line(f"dropped the DS: {why}")
        self.events("disconnected", f"PokeUDS let the DS go ({why})")
        self._stop.set()

    def _cmd(self, body: bytes) -> bool:
        """One CMD (``body`` after the 802.11 header) and the board's MP ACK; True if the DS replied."""
        self._cmd_seq = self._next_seq(2)                # and the board's ACK the one after
        frame = (struct.pack("<HH", 0x0228, CMD_DURATION) + g4.MP_BROADCAST + self.mac + self.mac
                 + g4._seq_control(self._cmd_seq) + body)
        mode = g4.ACK_MODE_REPLY | (union.ACK_AT_VBLANK if self.tsf and self.HOLD_FOR_VBLANK else 0)
        self.radio._send(g4.CMD_NIFI_CMD, struct.pack("<BHH", mode, g4.ACK_DELAY_US, g4.ACK_COUNT) + frame)
        if self.log:
            self.log.frame(frame)
        self.stats["cmds"] += 1
        report = self._drain(until_tx=self._cmd_seq, timeout=self.REPORT_TIMEOUT)
        replied = bool(report and report[0] == 0 and report[1])
        if not replied:
            self.stats["missed"] += 1
        self._drain()
        return replied

    HOLD_FOR_VBLANK = os.environ.get("POKEUDS_TSF_CMD", "0") == "1"   # off: melonDS's whole trade went through without it
    FRAME_BUDGET = 0.0115                    # no CMD begins later than this in a frame: each takes about 4 ms
    CMDS_A_FRAME = 4

    @staticmethod
    def _bit15(header: int, first: bool) -> int:
        """The CMD's MP header: bit 15 clear on a frame's first CMD, set on the others."""
        return header & 0x7FFF if first else header | 0x8000

    def _data_set(self, slot0: bytes, relay: bytes, received: int = 0x03) -> bytes:
        """One data set (Nintendo's WM data sharing): the head (the machines the set covers, then those whose packet it
        holds: host and DS, 0x03; the host alone, 0x01, in the first two) and every machine's packet, PokeUDS's and the
        DS's. ``_send_set`` puts it in a CMD."""
        head = bytearray(HEAD)
        head[2] = received
        return bytes(head) + slot0 + relay + bytes(comm.SLOT * 3)

    def _send_set(self, data: bytes, first: bool) -> bool:
        return self._cmd(struct.pack("<HHH", comm.REPLY_TIME_US, MP_CLIENTS, self._bit15(comm.PARENT_HEADER, first))
                         + data + struct.pack("<HH", self._mp_seq, MP_CLIENTS))

    def _poll(self, first: bool) -> bool:
        return self._cmd(struct.pack("<HHH", comm.REPLY_TIME_US, MP_CLIENTS, self._bit15(0x0000, first)))

    def _next_set(self, s: "Session") -> bytes | None:
        """The next data set, or None until the DS's packet for it is in. Sets 1 and 2 go without one (head 0x01, slot 1
        zeros); set k after them holds the DS's packet k - 2, every one of 23,931 sets in two retail captures and
        melonDS's whole trade."""
        if self._sets < 2:
            relay, received = bytes(comm.SLOT), 0x01
        elif self._ds_packets:
            relay, received = self._ds_packets.popleft(), 0x03
        else:
            return None
        self._sets += 1
        self._mp_seq = self._sets & 0xFFFF
        return self._data_set(s.next_slot() if self._sets > 2 else comm.idle(comm.TO_FROM_HOST), relay, received)

    def _run(self) -> None:
        """A DS frame at a time, as the retail hosts and melonDS's whole trade with a retail Black: one new set a frame
        at most, sent again until the DS answers it, and polls (empty CMDs) until the DS's packet for the next one is in.
        A DS that has not stepped (loading the trade room) answers polls with nothing and gets no set."""
        pending: bytes | None = None             # the set sent, until the DS has answered it
        due = time.perf_counter()
        while not self._stop.is_set():
            self._drain()
            s = self.session
            if s is not None:
                s.tick()                         # the remote partner's moves (Touch Trade, online)
                if s.aborted:
                    self._drop(s.aborted)
                    return
            if s is None or time.perf_counter() - self.associated_at < self.FIRST_CMD_DELAY:
                time.sleep(0.002)
                due = time.perf_counter()
                continue
            while (wait := due - time.perf_counter()) > 0.003:
                time.sleep(wait - 0.002)
            while time.perf_counter() < due:
                pass
            start = time.perf_counter()
            due = max(due + self.FRAME, start + 0.001)
            new = False
            for k in range(self.CMDS_A_FRAME):
                if self._stop.is_set() or (k and time.perf_counter() - start > self.FRAME_BUDGET):
                    break
                if pending is None and not new:
                    pending = self._next_set(s)
                    new = pending is not None
                if pending is not None:
                    if self._send_set(pending, k == 0):
                        pending = None
                elif self._ds_packets or self._sets < 2:
                    break                        # the next set is ready: it goes in the next frame
                else:
                    self._poll(k == 0)


# -- the run ------------------------------------------------------------------------------------------------------------

def run(radio, offers: list[bytes], *, output: str | Path, name: str, tid: int, sid: int, version: str = "black",
        channel: int = CHANNEL, log_folder: str | Path | None = None, target: bytes | None = None,
        fodder=None, remote=None, check=None, touch: bool = False) -> int:
    """A Union Room session with PokeUDS hosting and calling the first DS it hears (or ``target``), until the DS
    leaves (or Ctrl+C, or the app's Stop): PokeUDS offers the queue's first three (made up with fodder, Session),
    takes the DS's first offer and saves it in ``output``. Printed, and sent as ``pokeuds.status`` events for the
    app; the log and pcap go in ``log_folder`` (default ``output``/ds-logs). ``fodder(i)``: Session's (default
    ``make_fodder``, which needs PKHeX: checked before the DS is called, when the queue holds fewer than three).

    With a ``remote`` there are no ``offers``: PokeUDS offers the remote's three and picks what it picks (Session), a
    Touch Trade (``touch``, ``remote.MirrorRemote``: the DS's own three) or an online partner's (``remote.PartnerRemote``,
    each passed through ``check``; a refused one has a fodder stand-in). Nothing is saved then: the DS's Pokemon went to
    the partner, or came back to it. Online, PokeUDS calls the DS only once a partner is there."""
    from ... import screen, status

    if not offers and remote is None:
        raise ValueError("choose a .pk5 to offer")
    key = "b2w2" if version.endswith("2") else "bw"            # the board screen's title
    if remote is None and fodder is None and len({r[:4] for r in offers}) < 3:
        from ... import pkhex

        try:
            built = [make_fodder(i, name, tid, sid) for i in range(len(FODDER))]
        except pkhex.HelperMissing as exc:
            raise ValueError("a Gen 5 trade offers three Pokemon, and PokeUDS makes up a queue of fewer with fodder "
                             f"built by PKHeX, which is not set up ({exc}). Queue three Pokemon, or set up PKHeX") from None
        spare = list(built)
        fodder = lambda i: spare.pop(0) if spare else make_fodder(i, name, tid, sid)   # noqa: E731
    out = Path(output)
    out.mkdir(parents=True, exist_ok=True)
    trades = 0

    def say(text: str) -> None:
        print(text, flush=True)

    def note(text: str) -> None:
        say(text)
        status.emit("note", text=text)

    def offered(what: str) -> None:
        if hasattr(remote, "offered"):
            remote.offered(what)

    online = remote is not None and not touch

    def event(kind: str, detail=None) -> None:
        nonlocal trades
        if kind == "waiting":
            note(f"{detail['name']}'s DS is in the Union Room: PokeUDS calls it once your online partner is there")
        elif kind == "calling":
            status.emit("ds", state="calling", name=detail["name"])
            note(f"PokeUDS's trainer calls {detail['name']} (the DS at {detail['mac'].hex(':')}): accept on the DS")
        elif kind == "associated":
            status.emit("ds", state="connected")
            say(f"a DS joined: {detail}")
        elif kind == "joined":
            note(f"{detail} is talking to {name}")
        elif kind == "proposal":
            note("PokeUDS asks for a trade: say yes on the DS")
        elif kind == "agreed":
            note("the DS agreed to trade")
        elif kind == "declined":
            note("the DS declined the trade")
        elif kind == "trade room":
            status.emit("ds", state="trade room")
            say("in the trade room: offer three Pokemon on the DS, then choose one of PokeUDS's. "
                + ("PokeUDS offers the DS's own three back and picks the one the DS picks." if touch else
                   "PokeUDS offers your partner's three, picks what their DS picks and answers as they do." if online
                   else "PokeUDS takes the DS's first offer."))
        elif kind == "partner offers":
            if touch:
                return
            what = "; ".join(describe_record(r) for r in detail)
            note(f"your partner offers {what}" if detail else "your partner offers nothing yet")
            offered(what)
            if detail:
                screen.offer(key, lambda r=detail[0]: screen.of_pk45(r, 5))
        elif kind == "refused":
            note("refused from your partner's offers (a stand-in takes the slot; picking it means no): "
                 + "; ".join(detail))
        elif kind == "partner said no" and online:
            note("your partner said no: both pick again")
        elif kind == "partner left" and online:
            note("your partner is leaving the trade room, so PokeUDS leaves it too")
        elif kind == "partner gone":
            note(f"your partner is gone ({detail}): PokeUDS ends the trade, and the DS keeps its Pokemon")
        elif kind == "offered":
            note("PokeUDS offers: " + "; ".join(describe_record(r) for r in detail))
            if detail:
                screen.offer(key, lambda r=detail[0]: screen.of_pk45(r, 5))
        elif kind == "ds offer":
            note(f"the DS offers {describe_record(detail)}")
        elif kind == "picked":
            if touch:
                note(f"the DS picked its own {describe_record(detail)}: PokeUDS trades it back")
            else:
                note(f"{'your partner wants' if online else 'PokeUDS takes'} {describe_record(detail)}")
        elif kind == "ds picked":
            if remote is None:
                note(f"the DS takes {describe_record(detail)}")
            elif online:
                note(f"the DS wants your partner's {describe_record(detail)}")
            screen.offer(key, lambda r=detail: screen.of_pk45(r, 5))      # the one that leaves
        elif kind == "said no":
            note("the DS said no: both pick again")
        elif kind == "traded" and remote is not None:
            trades += 1
            screen.traded(key, lambda r=detail: screen.of_pk45(r, 5))
            summary = describe_record(detail)
            if touch:
                summary = f"{summary}, back to the DS: a trade evolution happens there"
            else:
                got = host.session.last_trade[1] if host.session and host.session.last_trade else None
                summary = (f"{describe_record(got)} for " if got else "") + summary
                offered("")
            say(f"[done] trade {trades} complete: {summary} (nothing kept)")
            status.emit("received", trade=trades, path="", summary=summary, files=[])
        elif kind == "traded":
            trades += 1
            screen.traded(key, lambda r=detail: screen.of_pk45(r, 5))
            path = save_received(detail, out)
            summary = describe_record(detail)
            say(f"[done] trade {trades} complete: {summary} -> {path}")
            status.emit("received", trade=trades, path=str(path), summary=summary, files=[str(path)])
        elif kind == "left":
            note("the DS ended the talk")
        elif kind == "disconnected":
            say(f"the DS left: {detail}")

    host = Host(radio, offers=offers, name=name, tid=tid, sid=sid, version=version, channel=channel, on_event=event,
                fodder=fodder, target=target, remote=remote, check=check)
    host.log = g4.SessionLog(Path(log_folder) if log_folder else out / "ds-logs")
    what = ("a Touch Trade (the DS's own offers)" if touch else "an online partner's offers" if remote is not None
            else "; ".join(describe_record(r) for r in offers))
    host.log.line(f"Gen 5: offering {what} as {name} on channel {channel}")
    try:
        host.start()
        status.emit("radio", description=radio.describe())
        status.emit("ds", state="hosting", channel=channel, calls=True)
        say(f"{radio.describe()}: {name} is in the Union Room on channel {channel}. Walk into the Union Room on the "
            "DS and wait: PokeUDS calls the first DS it hears, and the DS asks you to trade. Don't talk to PokeUDS's "
            "trainer (that DS would host, and PokeUDS cannot join it).")
        while not host.wait(0.5):
            pass
        status.emit("stopped", reason="session-ended")
    except KeyboardInterrupt:
        status.emit("stopped", reason="user")
    finally:
        host.stop()
        if remote is not None:
            remote.close("the DS left")
        summary = f"CMDs {host.stats['cmds']}, unanswered {host.stats['missed']}, DS packets {host.stats['buffers']}"
        host.log.line(summary)
        host.log.close()
        say(f"{summary}; log {host.log.text_path}, pcap {host.log.pcap_path}")
    return 0


def _main() -> None:
    from ...app.settings import Settings
    from ...radio import open_radio

    settings = Settings.load()
    trainer = settings.trainer or {}
    parser = argparse.ArgumentParser(prog="python -m pokeuds.games.ds.gen5trade",
                                     description="Trade with a Gen 5 DS in its Union Room, PokeUDS hosting and calling "
                                                 "it (pokeuds ds trade bw_b2w2 does the same, for the app).")
    parser.add_argument("--offer", required=True, action="append", help="a .pk5; repeat it to queue more")
    parser.add_argument("--radio", default="esp32")
    parser.add_argument("--channel", type=int, default=CHANNEL, choices=(1, 7, 13))
    parser.add_argument("--name", default=(settings.trainer_name or "POKEUDS")[:NAME_LIMIT])
    parser.add_argument("--tid", type=int, default=int(trainer.get("tid", 12345)))
    parser.add_argument("--sid", type=int, default=int(trainer.get("sid", 54321)))
    parser.add_argument("--as", dest="version", default="black", choices=sorted(VERSIONS))
    parser.add_argument("--output", default=settings.output or ".")
    parser.add_argument("-v", "--verbose", action="store_true")
    args = parser.parse_args()
    logging.basicConfig(level=logging.DEBUG if args.verbose else logging.INFO, format="%(message)s")
    radio = open_radio(args.radio)
    try:
        run(radio, [offer_record(p) for p in args.offer], output=args.output, name=args.name, tid=args.tid,
            sid=args.sid, version=args.version, channel=args.channel)
    finally:
        radio.close()


if __name__ == "__main__":
    _main()
