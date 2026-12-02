"""The Gen 5 games' link layer over DS multiplayer (MP): how Black, White, Black 2 and White 2 pack their messages into
the host's polls (CMDs) and the clients' replies. Read from a retail Black (host) and White (client) Union Room trade
(PokeUDS gen5-trade.wmbcap, 2026-11-30, channel 13); compare ``gen4comm``.

On the air (after the 802.11 header), the same MP frames as Gen 4 with bigger buffers; each MP header's low byte is
the size that follows in halfwords:
- A CMD from the host: reply_time u16 (590 us), client_mask u16, the MP header u16 (0x9DE3: 454 bytes follow, then
  the MP sequence number and the clients the data is for; 0x8000 or 0x0000: nothing) and 454 bytes: a 4-byte head
  (``1f 00 03 00``) and five 90-byte slots, one per machine (net ID 0, the host, to 4). It is a data set of Nintendo's
  WM data sharing: the head two bitmaps, the machines the set covers (0x1F) and those whose packet it holds (0x03,
  host and DS 1); slot 0 is the host's packet, slot 1 the DS's, relayed. It goes in lockstep: the host sends a set
  only after an empty CMD brought the DS's packet for it (a reply 0x8D2D; 0x8000 while the DS has not stepped,
  loading a screen), one set per DS packet, the same set again (same MP sequence) until the DS answers it.
- A reply from a client: the MP header u16 (0x8D2D), its 90-byte packet and its MP sequence number u16.
- A packet (90 bytes): crc u16, length u8 (of the data, at most 83), to u8 (a bitmap: 0x03 from the host, 0x01 from
  a client), fragment u8 (1 the first of a message, 2 the rest; 0xFF nothing to send), sequence u16, then the data
  and zeros. The crc is CRC-16/CCITT-FALSE (binascii.crc_hqx with 0xFFFF) over the slot's other 88 bytes, padding
  included. A packet is sent until the next replaces it; a resend has the same sequence number.
- The data is a stream of messages: command u16 and size u16, both big-endian, a destination u8 (0xFF: everyone),
  then ``size`` bytes. A message longer than one packet continues in the next ones (fragment 2).

Commands seen (the high byte names the screen's table, the low one the command):
- 0x00: the system's. 0x0003 [MAC, net id, 0x14, 0] a machine's address, at joining; 0x0004 [host MAC, member
  MAC, net id, 1, 0x14, 0x14] the host's list, one per member, itself included; 0x0007 [id, group, 0xFF, 1]: a
  machine reaches a sync point; 0x0008 [id, group]: the host says everyone has (Gen 4's 16 and 17).
- 0x14 (the Union Room): 0x1403 [MAC, net id, 0] the joined DS asks in, 0x1404 [1, 0, 0, 0] the host lets it;
  0x1405 (32 bytes) a player's info: name (UTF-16, 8 characters with 0xFFFF end), then its trainer ID among other
  fields; 0x1401 [activity, 0, 0, 0] the host proposes (0x18: trade; 0 at the end: done); 0x1402 [1, 0, 0, 0] the
  client agrees; 0x1400 () the chat ends.
- 0x0C (the trade room): 0x0C10 [x, 0] each side on entering; 0x0C0E (726 bytes = 24 boxes x 30 + 6, one byte a
  slot, 0-10, changing with the Pokemon a slot holds (Black's slot 17: 2 with an Articuno, 1 with an Emboar); White
  sent all zeros, twice, and the trade went through); 0x0C0C [x, y] the cursor, as it
  moves; 0x0C13, 0x0C14, 0x0C15 [0] then 0x0C07, 0x0C08, 0x0C09 (220 bytes, an encrypted party record): the first,
  second and third Pokemon a side puts on offer, each acknowledged by 0x0C17 (); 0x0C0B [slot, 0, 0, 0] an offer
  taken back (slot 0-2), offered again with its 0x0C1x and 0x0C0x; 0x0C0F [1] trade, [2] leave; 0x0C0A [1] (from both,
  every time: not a slot; "ready"?); then each side picks one of the PARTNER's offers, the Pokemon it wants:
  0x0C16 (220 bytes, not a Pokemon: RAM addresses, the same every time from the same game, Black's and White's
  differing) then 0x0C01, that Pokemon's record, acknowledged by 0x0C17; 0x0C00 the phase: 0x0A trade chosen, 0x0B
  pick sent, 0x0D yes to the trade, 0x0E no (both pick and answer again), 0x04 leaving; 0x0C03 [0, 1 or 2] the trade
  done (the value unexplained); 0x0C12 (40 bytes) each player's info again after it. Each side ends with the
  Pokemon it picked; the room then opens again (0x0C10, box views, new offers).

  gen5-trade3.wmbcap (White hosting): trade 1 White picked Black's offer 1, Black White's offer 2; trade 2 White
  Black's offer 3, Black White's offer 1, Black answering no (0x0E) once before yes.

Joining (gen5-trade2.wmbcap): the host's beacon names the DS it calls (that DS's MAC in the Nintendo element's user
data, bytes 8-13; its own once the other has joined; user data byte 4 0x14 in the Union Room (the C-Gear's beacons,
same GGID, have 0x03), 6 the players, 17 the game: 0x14 White, 0x15 Black, 19-20 the activity). The named DS,
beaconing on another channel, joined 3.4 s later (4 s in gen5-trade3): authentication, association (its SSID the
32-byte WM one, GGID 0x1380 first), then the first CMD 20 ms after. The host proposes the activity and the DS's
player answers; nothing moves on screen (the request just shows). The DS that walks up hosts and proposes, the one
it talks to joins: Black's player walked up in gen5-trade and gen5-trade2 (Black hosted), White's in gen5-trade3
(White hosted). So PokeUDS, which can only host, calls the DS, as a Gen 7 PokeUDS invites (Gen 4's DS walks up to
PokeUDS and joins it instead); a player who walks up to PokeUDS's trainer makes their DS host, which PokeUDS cannot
join.

    python -m pokeuds.games.ds.gen5comm gen5-trade.wmbcap
"""

from __future__ import annotations

import binascii
import json
import struct
from dataclasses import dataclass

SLOT = 90
SLOTS = 5
HEAD = 4
PARENT_SIZE = HEAD + SLOT * SLOTS        # 454
PARENT_HEADER = 0x9DE3
CHILD_HEADER = 0x8D2D
REPLY_TIME_US = 590
PACKET_DATA = SLOT - 7                   # 83
FRAG_FIRST, FRAG_MORE, FRAG_NONE = 1, 2, 0xFF
TO_FROM_HOST, TO_FROM_CLIENT = 0x03, 0x01
GGID = 0x1380

TABLES = {0x00: "system", 0x14: "union", 0x0C: "trade"}
NAMES = {
    0x0007: "sync", 0x0008: "sync done",
    0x1400: "chat ended", 0x1401: "activity proposal", 0x1402: "activity answer", 0x1405: "player info",
    0x0C00: "phase", 0x0C01: "picked (the partner's offer it wants)", 0x0C03: "trade done", 0x0C07: "offer 1", 0x0C08: "offer 2",
    0x0C09: "offer 3", 0x0C0A: "ready?", 0x0C0B: "offer taken back", 0x0C0C: "cursor", 0x0C0E: "box view",
    0x0C0F: "menu choice", 0x0C10: "entered", 0x0C12: "player info (after)", 0x0C13: "offering 1",
    0x0C14: "offering 2", 0x0C15: "offering 3", 0x0C16: "trade state", 0x0C17: "got it",
}
ACTIVITY_TRADE = 0x18


def crc(slot_tail: bytes) -> int:
    """A packet's crc: CRC-16/CCITT-FALSE over the slot's 88 bytes after the crc itself."""
    return binascii.crc_hqx(slot_tail, 0xFFFF)


@dataclass
class Packet:
    to: int
    frag: int
    seq: int
    data: bytes = b""

    def pack(self) -> bytes:
        """The 90-byte slot, crc included."""
        if len(self.data) > PACKET_DATA:
            raise ValueError(f"a packet holds at most {PACKET_DATA} bytes")
        tail = struct.pack("<BBBH", len(self.data), self.to, self.frag, self.seq) + self.data
        tail = tail.ljust(SLOT - 2, b"\0")
        return struct.pack("<H", crc(tail)) + tail

    @classmethod
    def unpack(cls, slot: bytes) -> "Packet | None":
        """A slot's packet, or None if it holds nothing or its crc fails."""
        if len(slot) < SLOT:
            return None
        length, to, frag, seq = struct.unpack_from("<BBBH", slot, 2)
        if frag == FRAG_NONE or not length or length > PACKET_DATA:
            return None
        if struct.unpack_from("<H", slot, 0)[0] != crc(slot[2:SLOT]):
            return None
        return cls(to, frag, seq, bytes(slot[7:7 + length]))


def idle(to: int) -> bytes:
    """An empty slot, as a machine with nothing to send fills it: crc and length 0, ``to``, fragment 0xFF."""
    return bytes([0, 0, 0, to, FRAG_NONE]).ljust(SLOT, b"\0")


def message(cmd: int, data: bytes = b"", to: int = 0xFF) -> bytes:
    return struct.pack(">HHB", cmd, len(data), to) + data


def packets_for(messages: bytes, to: int, first_seq: int) -> list[Packet]:
    """A message stream cut into packets (each message starting a first fragment), numbered from ``first_seq``. The
    games also put several small messages in one packet (White's phase, sync and menu choice went together); whether
    a retail DS takes one message a packet, as here, is untested."""
    out, seq, i = [], first_seq, 0
    while i < len(messages):
        cmd, size, _ = struct.unpack_from(">HHB", messages, i)
        whole = messages[i:i + 5 + size]
        for k in range(0, len(whole), PACKET_DATA):
            out.append(Packet(to, FRAG_FIRST if k == 0 else FRAG_MORE, seq & 0xFFFF, whole[k:k + PACKET_DATA]))
            seq += 1
        i += 5 + size
    return out


@dataclass
class Message:
    cmd: int
    data: bytes
    to: int = 0xFF
    at: float = 0.0

    def describe(self) -> str:
        n = NAMES.get(self.cmd, f"{TABLES.get(self.cmd >> 8, hex(self.cmd >> 8))} {self.cmd & 0xFF:#04x}")
        body = self.data[:24].hex(" ") + (" ..." if len(self.data) > 24 else "")
        return f"{n} ({self.cmd:04x}, {len(self.data)} bytes){': ' + body if self.data else ''}"


class Stream:
    """One machine's messages, rebuilt from its packets in order; a resend (same sequence number) adds nothing."""

    def __init__(self) -> None:
        self.messages: list[Message] = []
        self._buffer = bytearray()
        self._seq: int | None = None

    def feed(self, packet: Packet | None, at: float = 0.0) -> list[Message]:
        if packet is None or packet.seq == self._seq:
            return []
        self._seq = packet.seq
        if packet.frag == FRAG_FIRST:
            self._buffer = bytearray()
        self._buffer += packet.data
        out = []
        while len(self._buffer) >= 5:
            cmd, size, to = struct.unpack_from(">HHB", self._buffer, 0)
            if len(self._buffer) < 5 + size:
                break
            out.append(Message(cmd, bytes(self._buffer[5:5 + size]), to, at))
            del self._buffer[:5 + size]
        self.messages += out
        return out


def parent_slots(payload: bytes) -> list[bytes]:
    """The five 90-byte slots of a CMD's 454 bytes (after the MP header)."""
    return [payload[HEAD + i * SLOT:HEAD + (i + 1) * SLOT] for i in range(SLOTS)]


def read_capture(path: str):
    """(time, MPDU) from a JSONL capture ({t, mpdu} a line) or an 802.11 pcap."""
    with open(path, "rb") as f:
        head = f.read(4)
    if head in (b"\xd4\xc3\xb2\xa1", b"\xa1\xb2\xc3\xd4"):
        from .gen4comm import read_pcap

        yield from read_pcap(path)
        return
    with open(path, encoding="utf-8") as f:
        for line in f:
            if line.strip():
                frame = json.loads(line)
                yield frame["t"], bytes.fromhex(frame["mpdu"])


def transcript(path: str):
    """Each machine's messages from a capture, in time order: (time, net id, Message). Every machine's packets are
    read from the host's CMD slots (net id 0 the host's own)."""
    streams = [Stream() for _ in range(SLOTS)]
    events, t0 = [], None
    for t, f in read_capture(path):
        if len(f) < 30 + PARENT_SIZE or (f[0] | f[1] << 8) != 0x0228:
            continue
        if struct.unpack_from("<H", f, 28)[0] & 0x7FFF != PARENT_HEADER & 0x7FFF:    # 0x1DE3 too (bit 15 clear)
            continue
        t0 = t if t0 is None else t0
        for net_id, slot in enumerate(parent_slots(f[30:30 + PARENT_SIZE])):
            for m in streams[net_id].feed(Packet.unpack(slot), t - t0):
                events.append((m.at, net_id, m))
    return events


def describe_pokemon(data: bytes) -> str:
    """A 220-byte message as the Pokemon it holds, or ""."""
    from ... import pk45, species

    try:
        s = pk45.summary(pk45.plain(data, 5), 5)
    except ValueError:
        return ""
    return f"{species.name(s.species)} Lv {s.level} '{s.nickname}', OT {s.ot_name} {s.tid:05d}"


def _main() -> None:
    import argparse

    parser = argparse.ArgumentParser(description="Read a Gen 5 Union Room capture's messages.")
    parser.add_argument("capture", help="a JSONL capture or an 802.11 pcap")
    parser.add_argument("--all", action="store_true", help="every message, cursor moves and syncs included")
    args = parser.parse_args()
    import sys

    sys.stdout.reconfigure(errors="replace")      # a nickname a Windows console cannot show
    for at, net_id, m in transcript(args.capture):
        if not args.all and m.cmd in (0x0007, 0x0008, 0x0C0C):
            continue
        mon = describe_pokemon(m.data) if len(m.data) == 220 else ""
        print(f"{at:8.3f}  {'host' if net_id == 0 else f'ds {net_id}'}  {m.describe()}" + (f"  = {mon}" if mon else ""))


if __name__ == "__main__":
    _main()
