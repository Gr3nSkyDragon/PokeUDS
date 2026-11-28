"""The Gen 4 games' link layer over DS multiplayer (MP): how Diamond, Pearl, Platinum, HeartGold and SoulSilver pack
their messages into the host's polls (CMDs) and the clients' replies. From pokeplatinum's communication_system.c
(the parallel transmission used in the Union Room and the trade room) and checked against captures.

On the air (after the 802.11 header):
- A CMD from the host: reply_time u16, client_mask u16, then the MP header u16 (0x9E60: 192 bytes follow, then the
  MP sequence number u16 and the clients the data is for u16; 0x8000: nothing follows) and 192 bytes: five 38-byte slots, one per machine (net ID 0, the host, to 4). A slot is 0xFF when that
  machine is not connected, 0x0E when it is and has sent nothing new, or that machine's own 38-byte buffer as the host
  last took it: the host relays every machine's data to every other.
- A reply from a client: the MP header u16 (0x8E13), the client's 38-byte buffer and its MP sequence number u16.
- A machine's buffer: a flags byte (bit 0: the previous buffer did not hold everything queued; bit 1: nothing to
  send; bits 4-7: a sequence number counting the buffers with data), then 37 bytes of its message stream.

The stream: messages ``[cmd u8][data]``, with 0xEE filling the gaps where a command would start. The data's size is
the command's (``SIZES``), or for a variable one a big-endian u16 before it. Commands 0-21 are the system's; from
22 on they belong to the screen that is open (the Union Room's field table, then the trade room's), so a stream is
read with one table and switched as the screens change.
"""

from __future__ import annotations

import struct
from dataclasses import dataclass, field

SLOT = 38
SLOTS = 5
PARENT_SIZE = 192                    # the host's send buffer: five slots, then two bytes of 0xEE
DATA = SLOT - 1
PARENT_HEADER = 0x9E60
PARENT_EMPTY = 0x8000
CHILD_HEADER = 0x8E13
FLAG_MORE = 0x01
FLAG_EMPTY = 0x02
ABSENT, IDLE, FILL = 0xFF, 0x0E, 0xEE
VARIABLE = -1

# pokeplatinum src/unk_02032798.c Unk_020E5D64 (sizes from the functions it names).
SYSTEM = {0: 0, 1: 0, 2: 0, 3: 104, 4: 104, 5: 0, 6: 6, 7: 6, 10: 1, 11: 1, 12: 1, 13: 0, 14: 0, 15: 0, 16: 1,
          17: 1, 18: 2, 19: 2, 20: 70, 21: 0}
SYSTEM_NAMES = {3: "player info", 4: "player info (all)", 5: "player info done", 6: "FREAK", 7: "FREAK answer",
                10: "net id 10", 11: "net id 11", 12: "net id 12", 13: "cmd 13", 14: "cmd 14", 15: "cmd 15",
                16: "sync", 17: "sync answer", 18: "cmd 18", 19: "cmd 19", 20: "temp data", 21: "disconnect"}
# src/unk_02099500.c Unk_020F68A4: the field's table, Union Room entries (the rest are the Underground's).
UNION = {22: 5, 23: 4, 88: 1644, 94: 1, 95: 1, 98: 32, 99: 1, 100: 1, 101: 1, 102: 0, 103: 1, 104: 0, 105: 1644,
         107: 1}
UNION_NAMES = {22: "location", 23: "location and init", 88: "trainer card (field)", 94: "cmd 94", 95: "cmd 95",
               99: "activity proposal", 101: "party selection result", 102: "restart", 103: "activity answer",
               104: "chat ended", 105: "trainer card"}
# src/applications/trade_room/comm.c sTradeRoomCommHandlers (Party 1424, PalPad 136, ChatotCry 1004, ribbons 14).
TRADE = {22: 1424, 23: 1, 24: 1, 25: 1, 26: 1, 27: 1, 28: 136, 29: 1004, 30: 0, 31: 1, 32: 14}
TRADE_NAMES = {22: "party", 23: "cursor", 24: "status", 25: "cmd 25", 26: "cmd 26", 27: "party received",
               28: "PalPad", 29: "Chatot cry", 30: "cmd 30", 31: "stagger delay", 32: "ribbons"}
TABLES = {"union": (UNION, UNION_NAMES), "trade": (TRADE, TRADE_NAMES)}

# The Union Room's activities (pokeplatinum include/constants/union_room.h's UR_ACTIVITY_*, as seen on the air).
ACTIVITY_TRADE = 3
# The syncs (command 16 from each machine, 18 the host's progress, 17 the host's "everyone is here") seen around a
# Union Room trade: 100 after joining, 3 once the trade is agreed, 80 as the trade room opens.
SYNC_JOINED, SYNC_TRADE_AGREED, SYNC_TRADE_ROOM = 0x64, 0x03, 0x50
SYNC_TRADE_ROOM_PARTIES = 0x51       # the parties go after this one
SYNC_TRADE_ROOM_LEFT = 19            # the trade room's last (StartSync(19) as it closes)


def name(cmd: int, table: str) -> str:
    if cmd < 22:
        return SYSTEM_NAMES.get(cmd, f"system {cmd}")
    return TABLES[table][1].get(cmd, f"{table} {cmd}")


def size(cmd: int, table: str) -> int | None:
    if cmd < 22:
        return SYSTEM.get(cmd)
    return TABLES[table][0].get(cmd)


# -- frames -----------------------------------------------------------------------------------------------------------

def parent_slots(payload: bytes) -> list[bytes]:
    """The five 38-byte slots of a CMD's 192 bytes (after the MP header)."""
    return [payload[i * SLOT:(i + 1) * SLOT] for i in range(SLOTS)]


def parent_payload(slots: list[bytes | None]) -> bytes:
    """The 192 bytes from up to five slots: None for a machine not connected (0xFF), b"" for one with nothing new."""
    out = bytearray()
    for i in range(SLOTS):
        s = slots[i] if i < len(slots) else None
        # A machine not connected (0xFF) or with nothing new (0x0E) is that byte and the buffer's 0xEE fill.
        out += bytes([ABSENT]) + bytes([FILL]) * DATA if s is None else (bytes([IDLE]) + bytes([FILL]) * DATA if not s
                                                                        else s.ljust(SLOT, bytes([FILL])))
    return bytes(out).ljust(PARENT_SIZE, bytes([FILL]))     # the send buffer's last 2 bytes stay 0xEE


def cmd_body(slots: list[bytes | None], reply_time_us: int, client_mask: int, mp_seq: int = 1) -> bytes:
    """A CMD's body: reply time, the clients polled, the MP header, the 192 bytes, then the MP sequence number and
    the clients the data is for (a real host's every full CMD ends so: its header says they follow)."""
    return (struct.pack("<HHH", reply_time_us, client_mask, PARENT_HEADER) + parent_payload(slots)
            + struct.pack("<HH", mp_seq, client_mask))


def buffer_has_data(buf: bytes) -> bool:
    return bool(buf) and buf[0] not in (ABSENT, IDLE) and not buf[0] & FLAG_EMPTY


# -- streams ----------------------------------------------------------------------------------------------------------

@dataclass
class Message:
    cmd: int
    data: bytes
    table: str
    at: float = 0.0              # when its last byte arrived (the frame's time)

    def describe(self) -> str:
        n = name(self.cmd, self.table)
        body = self.data[:24].hex(" ") + (" ..." if len(self.data) > 24 else "")
        return f"{n} ({self.cmd}, {len(self.data)} bytes){': ' + body if self.data else ''}"


@dataclass
class Stream:
    """One machine's messages, rebuilt from its buffers in order. ``table`` is the screen's command table; an unknown
    command stops the stream (``error``) rather than guess its size."""

    table: str = "union"
    messages: list[Message] = field(default_factory=list)
    error: str = ""
    # Called with each message as it is read, before the next one: a handler that changes ``table`` (a screen
    # opening) has the rest of the buffer read with the new one.
    handler: object = None
    _pending: bytearray = field(default_factory=bytearray)
    _seq: int | None = None

    def feed_buffer(self, buf: bytes, at: float = 0.0) -> list[Message]:
        """A machine's 38-byte buffer (from a reply, or its slot in a CMD). A buffer with the same sequence number
        as the last one is a resend and adds nothing."""
        if not buffer_has_data(buf):
            return []
        seq = buf[0] >> 4
        if seq == self._seq:
            return []
        self._seq = seq
        return self.feed(buf[1:SLOT], at)

    def feed(self, data: bytes, at: float = 0.0) -> list[Message]:
        if self.error:
            return []
        self._pending += data
        out = []
        while self._pending:
            if self._pending[0] == FILL:
                del self._pending[0]
                continue
            cmd = self._pending[0]
            n = size(cmd, self.table)
            if n is None:
                self.error = f"unknown command {cmd} in the {self.table} table: {bytes(self._pending[:16]).hex(' ')}"
                break
            head = 1
            if n == VARIABLE:
                if len(self._pending) < 3:
                    break
                n, head = self._pending[1] << 8 | self._pending[2], 3
            if len(self._pending) < head + n:
                break
            msg = Message(cmd, bytes(self._pending[head:head + n]), self.table, at)
            del self._pending[:head + n]
            self.messages.append(msg)
            out.append(msg)
            if self.handler:
                self.handler(msg)
        return out


class Writer:
    """Our own stream, cut into buffers: ``send`` queues messages, ``next_buffer`` gives the next 38 bytes (the
    flags byte, then 37 bytes of messages and fill), or None when nothing is queued."""

    def __init__(self) -> None:
        self._queue = bytearray()
        self._seq = 0

    def send(self, cmd: int, data: bytes = b"", *, variable: bool = False) -> None:
        self._queue += bytes([cmd]) + (struct.pack(">H", len(data)) if variable else b"") + data

    @property
    def pending(self) -> int:
        return len(self._queue)

    def next_buffer(self) -> bytes | None:
        if not self._queue:
            return None
        chunk = bytes(self._queue[:DATA])
        del self._queue[:DATA]
        self._seq = (self._seq + 1) & 0xF
        flags = self._seq << 4 | (FLAG_MORE if self._queue else 0)
        return bytes([flags]) + chunk.ljust(DATA, bytes([FILL]))


# -- captures ---------------------------------------------------------------------------------------------------------

def read_pcap(path: str):
    """(time, MPDU) of each frame in an 802.11 pcap (linktype 105, or 127 radiotap)."""
    raw = open(path, "rb").read()
    linktype, = struct.unpack_from("<I", raw, 20)
    off = 24
    while off + 16 <= len(raw):
        ts, tu, n, _ = struct.unpack_from("<IIII", raw, off)
        off += 16
        f = raw[off:off + n]
        off += n
        if linktype == 127:
            f = f[struct.unpack_from("<H", f, 2)[0]:]
        yield ts + tu / 1e6, f


def frame_kind(f: bytes) -> str:
    if len(f) < 24:
        return ""
    fc = f[0] | f[1] << 8
    if fc == 0x0228:
        return "cmd"
    if f[0] == 0x18 and f[16:22] == b"\x03\x09\xbf\x00\x00\x10":
        return "reply"
    return ""


def transcript(path: str, *, switch_at_party: bool = True):
    """Each machine's messages from a capture, in time order: (time, net id, Message), plus the streams' errors.

    The host's slots are read for every machine (net id 0 is the host's own); the screens' table switches to the
    trade room's at the first Union Room trade accepted (an activity answer of trade) once both sides have
    synced after it, which is good enough to read one trade."""
    streams = [Stream() for _ in range(SLOTS)]
    events = []
    t0 = None
    accepted = False
    for t, f in read_pcap(path):
        if frame_kind(f) != "cmd" or len(f) < 24 + 6 + 192:
            continue
        t0 = t if t0 is None else t0
        header, = struct.unpack_from("<H", f, 28)
        if header & 0x7FFF != PARENT_HEADER & 0x7FFF:
            continue
        for net_id, slot in enumerate(parent_slots(f[30:30 + 192])):
            for m in streams[net_id].feed_buffer(slot, t - t0):
                events.append((m.at, net_id, m))
                if m.table == "union" and m.cmd == 103 and m.data and m.data[0] == ACTIVITY_TRADE:
                    accepted = True
                if switch_at_party and accepted and net_id == 0 and m.cmd == 17 and m.data == bytes([SYNC_TRADE_ROOM]):
                    # Both games open the trade room once this sync is done, and it registers its own table.
                    for s in streams:
                        s.table = "trade"
                if net_id == 0 and m.cmd == 17 and m.data == bytes([SYNC_TRADE_ROOM_LEFT]):
                    for s in streams:            # the trade room closed: the Union Room's table again
                        s.table = "union"
    return events, [s.error for s in streams]


def _main() -> None:
    import argparse

    parser = argparse.ArgumentParser(description="Read a Gen 4 Union Room capture's messages.")
    parser.add_argument("pcap")
    parser.add_argument("--all", action="store_true", help="every message, not only the ones that are not syncs")
    args = parser.parse_args()
    events, errors = transcript(args.pcap)
    for at, net_id, m in events:
        if args.all or m.cmd not in (16, 17):
            print(f"{at:8.3f}  {'host' if net_id == 0 else f'ds {net_id}'}  {m.describe()}")
    for net_id, e in enumerate(errors):
        if e:
            print(f"stream {net_id} stopped: {e}")


if __name__ == "__main__":
    _main()
