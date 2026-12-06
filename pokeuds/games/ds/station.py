"""The DS Download Station protocol: what a host DS sends to serve a demo (HaxxStation's path).

A DS Download Station is not a game's Download Play host. `wmb-asm`'s ``station.c`` (MIT, yellowstar)
parses its frames; this module mirrors that parser for PokeUDS. The WMB transport is the same
(authentication, association, Command frames to 03:09:BF:00:00:00, ACKs to ...:03, replies to
...:10), but the command bodies are the station's:

- type 0x1E, sequence 0..N (and 0xFFFF to end): the station's menu, itself LZO-compressed: the first
  packet begins with the 8-byte LZO magic, the compressed size, and the compressed ``MenuItem`` list.
- type 0x1F, sequence 0: the LZO header of the selected demo, with the LZO magic, compressed size and
  decompressed size.
- type 0x1F, sequence 1..N: that demo's compressed data.
- The client asks with a reply body starting 0x04: ``"menu"``, then the demo's id (the 8-character
  ``id`` from the menu item).

Each host body is ``06 01 02 00 | size/2 | type | sequence:u16 | data | next:u16 | client id:u16``.
The captured MPDU ends ``02 00 | crc32``; the CRC covers the whole frame up to those four bytes.
The firmware rewrites the 802.11 header, so it must recompute that CRC; this module stores the body
without the trailing six bytes.

A one-time capture of the working host DS is still the source: the menu and the demo's compressed
data are the station's, not something PokeUDS should rebuild by hand.
"""

from __future__ import annotations

import base64
import json
import struct
import zlib
from dataclasses import dataclass, field
from pathlib import Path

from . import wmb

MAGIC = b"\x06\x01\x02\x00"
LZO_MAGIC = bytes.fromhex("4c5a4f6e002ff171")
HOST_DA = b"\x03\x09\xbf\x00\x00\x00"
REPLY_DA = b"\x03\x09\xbf\x00\x00\x10"
ACK_DA = b"\x03\x09\xbf\x00\x00\x03"
# After the demo's 0xFFFE end the station sends this shorter type-0x11 frame, then disconnects; the
# stock DS waits for it before leaving Download Play. The 0x81 data-reply from the DS triggers it.
FINISH = bytes.fromhex("0601020003110000480002000200")
ACK_BODY = bytes.fromhex("2a000000")
MENU_TYPE = 0x1E
DEMO_TYPE = 0x1F
MENU_END = 0xFFFF
DEMO_END = 0xFFFE

PROGRAM_FORMAT = "pokeuds-dlstation"
PROGRAM_VERSION = 1


def _fc(mpdu: bytes) -> int:
    return struct.unpack_from("<H", mpdu, 0)[0] if len(mpdu) >= 2 else 0


def _is_data(mpdu: bytes, subtype: int | None = None) -> bool:
    fc = _fc(mpdu)
    return (fc >> 2) & 3 == 2 and (subtype is None or (fc >> 4) & 0xF == subtype)


@dataclass
class HostFrame:
    kind: int
    seq: int
    data: bytes
    client_id: int
    body: bytes          # from offset 24, without the trailing 02 00 + CRC32


def is_ds_beacon(mpdu: bytes) -> bool:
    """Any beacon carrying Nintendo's DS vendor element (00:09:BF), whatever the station advert layout."""
    if len(mpdu) < 36:
        return False
    fc = _fc(mpdu)
    if (fc >> 2) & 3 != 0 or (fc >> 4) & 0xF != 8:
        return False
    offset = 36
    while offset + 2 <= len(mpdu):
        tag, length = mpdu[offset], mpdu[offset + 1]
        offset += 2
        data = mpdu[offset:offset + length]
        if len(data) < length:
            return False
        if tag == 0xDD and data[:3] == b"\x00\x09\xbf":
            return True
        offset += length
    return False


def parse_host_frame(mpdu: bytes) -> HostFrame | None:
    """A station host frame (Command to 03:09:BF:00:00:00, body 06 01 02 00 ...), or None."""
    if len(mpdu) < 24 + 8 or not _is_data(mpdu, 2) or mpdu[4:10] != HOST_DA:
        return None
    body = mpdu[24:]
    if body[:4] != MAGIC:
        return None
    size = body[4] * 2 - 2
    if size < 0 or 8 + size + 4 > len(body):
        return None
    kind = body[5]
    seq = struct.unpack_from("<H", body, 6)[0]
    data = body[8:8 + size]
    client_id = 0
    at = 8 + size + 2
    if at + 2 <= len(body):
        client_id = struct.unpack_from("<H", body, at)[0]
    return HostFrame(kind, seq, data, client_id, body)


def validate_host_frame(mpdu: bytes) -> bool:
    """``station.c``'s CheckDLFrame: frame control, the 03:09:BF:00:00:00 flow, the body; its CRC only
    when the frame carries the ``02 00`` marker (the captured station frames do not)."""
    if len(mpdu) < 24 + 8 or not _is_data(mpdu, 2) or mpdu[4:10] != HOST_DA:
        return False
    body = mpdu[24:]
    if body[:4] != MAGIC:
        return False
    size = body[4] * 2 - 2
    if size < 0 or 8 + size + 4 > len(body):
        return False
    if body[-6:-4] == b"\x02\x00":
        crc = struct.unpack_from("<I", body, len(body) - 4)[0]
        return zlib.crc32(mpdu[:-4]) & 0xFFFFFFFF == crc
    return True


def parse_request(mpdu: bytes) -> str | None:
    """The client's request string ("menu"/"demomenu" or a demo id), or None for another frame."""
    if len(mpdu) < 24 + 4 or not _is_data(mpdu):
        return None
    if mpdu[16:22] != REPLY_DA or mpdu[24] != 0x04:
        return None
    if mpdu[25] == 0x81 or mpdu[26] in (0xFF, 0x09, 0x08, 0x07, 0x00):
        return None
    raw = mpdu[26:34].split(b"\x00", 1)[0]
    if not raw or not all(32 <= b < 127 for b in raw):
        return None
    try:
        return raw.decode("ascii")
    except UnicodeDecodeError:
        return None


@dataclass
class StationProgram:
    """The station's menu and one demo, as host command bodies the ESP32 can replay."""

    menu: list[bytes] = field(default_factory=list)
    demo: list[bytes] = field(default_factory=list)
    demo_id: str = ""
    title: str = ""
    advert: bytes = b""
    beacons: list[bytes] = field(default_factory=list)
    handshake: list[bytes] = field(default_factory=list)
    handshake_acks: list[bytes] = field(default_factory=list)
    # The station's type-0x1D answers to the client's menu and demo requests (in request order): the
    # Download Station client waits for one before the menu (or demo) frames it asked for arrive.
    answers: list[bytes] = field(default_factory=list)
    game_id: bytes = b""
    stream: bytes = b""
    channel: int = 1
    source: str = ""

    def check(self) -> None:
        if not self.menu:
            raise ValueError("no menu packets: was the station's demo list opened on the DS?")
        if not self.demo:
            raise ValueError("no demo packets: was the demo picked and downloaded?")
        if not self.beacons and len(self.advert) != wmb.ADVERT_SIZE:
            raise ValueError("no station beacon in the capture: the DS cannot list the station")
        frames = [parse_host_frame_from_body(body) for body in self.menu + self.demo]
        menu = {frame.seq for frame in frames if frame is not None and frame.kind == MENU_TYPE}
        demo_all = {frame.seq for frame in frames if frame is not None and frame.kind == DEMO_TYPE}
        menu.discard(DEMO_END)
        demo_all.discard(MENU_END)
        demo = demo_all - {DEMO_END}
        if 0 not in menu:
            raise ValueError("the menu's first packet (sequence 0) is missing")
        if MENU_END not in menu:
            raise ValueError("the menu's end packet (sequence 0xFFFF) is missing")
        if 0 not in demo:
            raise ValueError("the demo's first packet (sequence 0) is missing")
        if DEMO_END not in demo_all:
            raise ValueError("the demo's end packet (sequence 0xFFFE) is missing")
        missing_menu = [n for n in range(max(menu - {MENU_END}) + 1) if n not in menu]
        missing_demo = [n for n in range(max(demo) + 1) if n not in demo]
        if missing_menu:
            raise ValueError(f"menu packets missing: {len(missing_menu)} "
                             f"({', '.join(map(str, missing_menu[:8]))}"
                             + (f" and {len(missing_menu) - 8} more" if len(missing_menu) > 8 else "") + ")")
        if missing_demo:
            raise ValueError(f"demo packets missing: {len(missing_demo)} "
                             f"({', '.join(map(str, missing_demo[:8]))}"
                             + (f" and {len(missing_demo) - 8} more" if len(missing_demo) > 8 else "")
                             + "); capture again and pass every capture to `station learn` to fill the gaps")

    def to_json(self) -> dict:
        return {"format": PROGRAM_FORMAT, "version": PROGRAM_VERSION, "demo_id": self.demo_id,
                "title": self.title, "source": self.source, "channel": self.channel,
                "game_id": self.game_id.hex(), "stream": self.stream.hex(),
                "advert": base64.b64encode(self.advert).decode("ascii"),
                "beacons": [base64.b64encode(b).decode("ascii") for b in self.beacons],
                "handshake": [base64.b64encode(b).decode("ascii") for b in self.handshake],
                "handshake_acks": [base64.b64encode(b).decode("ascii") for b in self.handshake_acks],
                "answers": [base64.b64encode(b).decode("ascii") for b in self.answers],
                "menu": [base64.b64encode(b).decode("ascii") for b in self.menu],
                "demo": [base64.b64encode(b).decode("ascii") for b in self.demo]}

    @classmethod
    def from_json(cls, raw: dict) -> "StationProgram":
        if raw.get("format") != PROGRAM_FORMAT:
            raise ValueError("not a PokeUDS station program")
        program = cls(menu=[base64.b64decode(b) for b in raw.get("menu") or []],
                      demo=[base64.b64decode(b) for b in raw.get("demo") or []],
                      demo_id=raw.get("demo_id") or "", title=raw.get("title") or "",
                      advert=base64.b64decode(raw.get("advert") or ""),
                      beacons=[base64.b64decode(b) for b in raw.get("beacons") or []],
                      handshake=[base64.b64decode(b) for b in raw.get("handshake") or []],
                      handshake_acks=[base64.b64decode(b) for b in raw.get("handshake_acks") or []],
                      answers=[base64.b64decode(b) for b in raw.get("answers") or []],
                      game_id=bytes.fromhex(raw.get("game_id") or ""),
                      stream=bytes.fromhex(raw.get("stream") or ""),
                      channel=int(raw.get("channel") or 1), source=raw.get("source") or "")
        program.check()
        return program

    def save(self, path: str | Path) -> Path:
        path = Path(path)
        path.write_text(json.dumps(self.to_json(), indent=1), encoding="utf-8")
        return path

    @classmethod
    def load(cls, path: str | Path) -> "StationProgram":
        return cls.from_json(json.loads(Path(path).read_text(encoding="utf-8")))


def parse_host_frame_from_body(body: bytes) -> HostFrame | None:
    if len(body) < 8 or body[:4] != MAGIC:
        return None
    size = body[4] * 2 - 2
    if size < 0 or 8 + size > len(body):
        return None
    kind = body[5]
    seq = struct.unpack_from("<H", body, 6)[0]
    at = 8 + size + 2
    client_id = struct.unpack_from("<H", body, at)[0] if at + 2 <= len(body) else 0
    return HostFrame(kind, seq, body[8:8 + size], client_id, body)


def learn_station(frames, source: str = "") -> StationProgram:
    """A :class:`StationProgram` from captured frames: the advertisement, menu, demo and request."""
    menu: dict[int, bytes] = {}
    demo: dict[int, bytes] = {}
    menu_data: dict[int, bytes] = {}
    demo_data: dict[int, bytes] = {}
    conflict = None
    snippets: dict[int, bytes] = {}
    beacons: list[bytes] = []
    beacon_keys: set[bytes] = set()
    handshake: list[bytes] = []
    handshake_acks: list[bytes] = []
    answers: list[bytes] = []
    menu_seen = False
    demo_id = ""
    game_id = b""
    stream = b""
    channel = 1
    for item in frames:
        mpdu = getattr(item, "mpdu", item[0] if isinstance(item, tuple) else item)
        frame_channel = getattr(item, "channel", item[1] if isinstance(item, tuple) and len(item) > 1 else 0)
        if is_ds_beacon(mpdu):
            key = mpdu[36:]
            if key not in beacon_keys:
                beacon_keys.add(key)
                beacons.append(mpdu)
            if frame_channel:
                channel = frame_channel
        advert = wmb.beacon_advert(mpdu)
        if advert is not None:
            data, number, gid, code = advert
            snippets.setdefault(number, data)
            if not game_id and gid != b"\0\0\0\0":
                game_id, stream = gid, code
            if frame_channel:
                channel = frame_channel
            continue
        body = mpdu[24:]
        handshake_frame = parse_host_frame_from_body(body) if body[:4] == MAGIC else None
        if handshake_frame is not None and handshake_frame.kind == 0x11 and not menu_seen:
            handshake.append(handshake_frame.body)
            continue
        answer = parse_host_frame(mpdu)
        if answer is not None and answer.kind == 0x1D:
            # The station's answer to a client request: the client waits for it before the menu or
            # demo frames. Its sequence numbers go past the data range, so it is taken before the
            # data-frame filters below.
            if answer.body not in answers:
                answers.append(answer.body)
            continue
        if int.from_bytes(mpdu[0:2], "little") == 0x0218 and not menu_seen:
            handshake_acks.append(mpdu[24:28])
            continue
        frame = parse_host_frame(mpdu)
        if frame is not None:
            if not validate_host_frame(mpdu):
                continue
            if frame.seq > 7981 and frame.seq not in (MENU_END, DEMO_END):
                continue  # station.c ignores data sequences beyond 7981; other traffic mimics the magic
            if parse_host_frame_from_body(frame.body) is None:
                continue  # the body itself is not a station frame (foreign traffic with the same magic)
            if frame.kind == MENU_TYPE:
                if frame.seq == DEMO_END:
                    continue
                if frame.seq in menu_data and menu_data[frame.seq] != frame.data and conflict is None:
                    conflict = ("menu", frame.seq)
                menu_data.setdefault(frame.seq, frame.data)
                menu.setdefault(frame.seq, frame.body)
            elif frame.kind == DEMO_TYPE:
                if frame.seq == MENU_END:
                    continue
                if frame.seq in demo_data and demo_data[frame.seq] != frame.data and conflict is None:
                    conflict = ("demo", frame.seq)
                demo_data.setdefault(frame.seq, frame.data)
                demo.setdefault(frame.seq, frame.body)
            continue
        request = parse_request(mpdu)
        if request:
            if "menu" in request.lower():
                menu_seen = True
            elif "menu" not in request.lower():
                demo_id = request
    advert = b"".join(snippets[n] for n in range(9)) if all(n in snippets for n in range(9)) else b""
    if conflict is not None:
        kind, seq = conflict
        raise ValueError(f"the captures are from different station programs: {kind} packet {seq} differs. "
                         "Use only captures of the same station .nds")
    program = StationProgram(menu=[menu[n] for n in sorted(menu)], demo=[demo[n] for n in sorted(demo)],
                             demo_id=demo_id, advert=advert, beacons=beacons, game_id=game_id,
                             stream=stream, channel=channel, source=source, handshake=handshake,
                             handshake_acks=handshake_acks, answers=answers)
    program.check()
    return program


def inspect_station(frames) -> list[dict]:
    """What a capture holds, per station, for the DS Download Station protocol."""
    stations: dict[bytes, dict] = {}
    for item in frames:
        mpdu = getattr(item, "mpdu", item[0] if isinstance(item, tuple) else item)
        frame = parse_host_frame(mpdu)
        if frame is not None:
            if not validate_host_frame(mpdu):
                continue
            if frame.seq > 7981 and frame.seq not in (MENU_END, DEMO_END):
                continue  # station.c ignores data sequences beyond 7981; other traffic mimics the magic
            if parse_host_frame_from_body(frame.body) is None:
                continue  # the body itself is not a station frame (foreign traffic with the same magic)
            address = mpdu[10:16]
            station = stations.setdefault(address, {"bssid": address, "menu": set(), "demo": set(),
                                                    "requests": set(), "frames": 0})
            if frame.kind == MENU_TYPE:
                if frame.seq != DEMO_END:
                    station["menu"].add(frame.seq)
            elif frame.kind == DEMO_TYPE:
                if frame.seq != MENU_END:
                    station["demo"].add(frame.seq)
            else:
                continue
            station["frames"] += 1
            continue
        request = parse_request(mpdu)
        if request:
            station = stations.setdefault(mpdu[4:10], {"bssid": mpdu[4:10], "menu": set(), "demo": set(),
                                                       "requests": set(), "frames": 0})
            station["requests"].add(request)
    out = []
    for station in stations.values():
        menu = sorted(station["menu"] - {MENU_END})
        demo = sorted(n for n in station["demo"] if n != DEMO_END)
        demo_missing = [n for n in range((max(demo) + 1) if demo else 0) if n not in demo]
        menu_missing = [n for n in range((max(menu) + 1) if menu else 0) if n not in menu]
        out.append({"bssid": station["bssid"].hex(), "menu_packets": len(menu),
                    "menu_last": max(menu) if menu else None,
                    "menu_missing": menu_missing, "menu_missing_count": len(menu_missing),
                    "menu_end": MENU_END in station["menu"], "demo_packets": len(demo),
                    "demo_last": max(demo) if demo else None,
                    "demo_missing": demo_missing, "demo_missing_count": len(demo_missing),
                    "demo_end": DEMO_END in station["demo"],
                    "requests": sorted(station["requests"]), "frames": station["frames"]})
    out.sort(key=lambda s: -s["frames"])
    return out


# -- the host's frames -------------------------------------------------------------------------

def _header(fc: int, duration: int, a1: bytes, a2: bytes, a3: bytes, seq: int) -> bytes:
    return struct.pack("<HH", fc, duration) + a1 + a2 + a3 + struct.pack("<H", (seq & 0x0FFF) << 4)


def host_mpdu(body: bytes, mac: bytes, seq: int) -> bytes:
    """A station host frame: 802.11 Data+CF-Poll from ``mac`` and the captured body.

    The station's own frames end with its footer, not a CRC32; a body that does carry the optional
    ``02 00`` + CRC32 trailer gets the CRC recomputed for the new header."""
    frame = _header(0x0228, 0x0200, HOST_DA, mac, mac, seq) + body
    if len(body) >= 6 and body[-6:-4] == b"\x02\x00":
        frame = _header(0x0228, 0x0200, HOST_DA, mac, mac, seq) + body[:-4]
        frame += struct.pack("<I", zlib.crc32(frame) & 0xFFFFFFFF)
    return frame


def ack_mpdu(body: bytes, mac: bytes, seq: int) -> bytes:
    """The station's short acknowledgement frame (FC 0x0218, flow 03:09:BF:00:00:03)."""
    return _header(0x0218, 0x0200, ACK_DA, mac, mac, seq) + body


def auth_response(client: bytes, mac: bytes, seq: int) -> bytes:
    return _header(0x00B0, 0x00A2, client, mac, mac, seq) + b"\x00\x00\x02\x00\x00\x00"


def assoc_response(client: bytes, mac: bytes, seq: int) -> bytes:
    return _header(0x0010, 0x00A2, client, mac, mac, seq) + bytes([0x21, 0x00, 0x00, 0x00, 0x01, 0xC0,
                                                                  0x01, 0x02, 0x82, 0x84])


def deauth(client: bytes, mac: bytes, seq: int) -> bytes:
    return _header(0x00C0, 0x00A2, client, mac, mac, seq) + b"\x03\x00"


def captured_beacon(mpdu: bytes, mac: bytes, seq: int, timestamp: int, channel: int) -> bytes:
    """A captured station beacon with our BSSID, a fresh timestamp/sequence and our channel."""
    frame = bytearray(mpdu)
    frame[10:16] = mac
    frame[16:22] = mac
    struct.pack_into("<H", frame, 22, (seq & 0x0FFF) << 4)
    struct.pack_into("<Q", frame, 24, timestamp & 0xFFFFFFFFFFFFFFFF)
    offset = 36
    while offset + 2 <= len(frame):
        tag, length = frame[offset], frame[offset + 1]
        if tag == 0x03 and length == 1 and offset + 2 < len(frame):
            frame[offset + 2] = channel
            break
        offset += 2 + length
    return bytes(frame)


def beacon_frame(program: StationProgram, snippet: int, mac: bytes, seq: int, timestamp: int = 0) -> bytes:
    """The station's DS Download Play beacon, carrying one 0x62-byte (0x48 for the eighth) advert snippet."""
    frame = bytearray(188)
    frame[0:24] = _header(0x0080, 0, b"\xff" * 6, mac, mac, seq)
    struct.pack_into("<Q", frame, 24, timestamp & 0xFFFFFFFFFFFFFFFF)
    struct.pack_into("<H", frame, 32, 200)       # 200 TU
    struct.pack_into("<H", frame, 34, 0x0021)    # ESS, short preamble
    tags = bytes([0x01, 0x02, 0x82, 0x84, 0x03, 0x01, program.channel,
                  0x05, 0x05, 0x00, 0x02, 0x00, 0x00, 0x00, 0xDD, 0x88])
    frame[36:52] = tags
    ie = memoryview(frame)[52:188]
    ie[0:4] = b"\x00\x09\xbf\x00"
    struct.pack_into("<H", ie, 4, 0x000A)
    struct.pack_into("<H", ie, 6, 0x0000)
    ie[8:12] = b"\x01\x00\x40\x00"
    ie[12:16] = program.game_id.ljust(4, b"\0")[:4]
    ie[16:18] = program.stream.ljust(2, b"\0")[:2]
    ie[18] = 0x70
    ie[19] = 0x0B
    struct.pack_into("<H", ie, 20, 0x01FE)
    struct.pack_into("<H", ie, 22, 0x0008)
    payload = ie[24:136]
    payload[0:4] = program.game_id.ljust(4, b"\0")[:4]
    payload[4] = 0x02 if snippet == 9 else 0x00
    payload[6] = 0x01
    payload[7] = snippet
    payload[10] = snippet if snippet < 9 else 0x01
    payload[11] = 0x09
    size = 1 if snippet == 9 else (0x48 if snippet == 8 else 0x62)
    struct.pack_into("<H", payload, 12, size)
    if snippet < 9:
        start = snippet * 0x62
        payload[14:14 + size] = program.advert[start:start + size]
    else:
        payload[14] = 0
    struct.pack_into("<H", payload, 8, _beacon_checksum(payload[10:0x70]))
    return bytes(frame)


def _beacon_checksum(data: bytes) -> int:
    """wmb-asm's computeBeaconChecksum: the negated, folded sum of the 16-bit words."""
    total = sum(struct.unpack_from("<%dH" % (len(data) // 2), data))
    total = (total >> 16) + (total & 0xFFFF) + 1
    return (-total) & 0xFFFF
