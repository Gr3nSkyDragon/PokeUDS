"""DS Download Play (Wireless MultiBoot, WMB): the HaxxStation program, and learning a station's frames.

A stock DS accepts a Download Play program only when Nintendo signed it. HaxxStation gets around
that with the Download Station ROM: ``dspatch`` replaces one of its demos with a crafted program
whose ARM9 is a stub loaded over the Download Play client's RSA check (``rsa_GetDecodedHash``,
0x02332C40). The stub returns "valid" and boots the real program. A DS running that patched station
then broadcasts the program to stock consoles over DS Download Play.

PokeUDS makes the ESP32 take the place of that host DS. It cannot derive the station's WMB
packetisation from the .nds (the station sends the crafted demo, not the file's ARM9/ARM7 sections),
so it learns it once: the host DS runs the station while PokeUDS captures the 802.11 frames, and the
station's own WMB command bodies are kept in a :class:`WmbProgram`. The firmware then replays them
with the client's replies driving the transfer, which is exactly what the station does.

The learned file is local (it embeds the user's own GBARunner3 build), never shipped:

- ``advert``: the 0x358-byte Download Play advertisement (icon, name, description).
- ``name``, ``rsa``, ``final``: the station's Command 01h/03h/05h bodies.
- ``packets``: each Command 04h body by packet number, as captured.
- ``total``: the number of data packets.

The 802.11/WMB layouts are GBATEK's "DS Wifi Nintendo DS Download Play" and "DS Wifi Nintendo
Beacons"; the frame builders mirror Gericom's Download Station and Juglak's WMB host.
"""

from __future__ import annotations

import base64
import json
import os
import shutil
import struct
import subprocess
from collections import Counter
from dataclasses import dataclass, field
from pathlib import Path

DS_OUI = b"\x00\x09\xbf"
MULTIBOOT_TYPE = 0x0B
ADVERT_SIZE = 0x358
HEADER_SIZE = 0x160
RSA_SIZE = 0xE4
DATA_CHUNK = 0x1F8

CMD_DA = b"\x03\x09\xbf\x00\x00\x00"     # host -> client commands
ACK_DA = b"\x03\x09\xbf\x00\x00\x03"     # host's command acknowledgements
REPLY_DA = b"\x03\x09\xbf\x00\x00\x10"   # client -> host replies

STATION_SHA1 = "f18b55f3e1259c03e10d0ecb549693b42905ceb5"
STATION_ID = b"DDS_VOL1_US"

WMB_PROGRAM_FORMAT = "pokeuds-wmb"
WMB_PROGRAM_VERSION = 1

# The station's own bodies, from the reference host (bytes from the command header down; the
# firmware prepends the 802.11 header). Used when a capture starts after one of them went by.
NAME_BODY = bytes([0x06, 0x01, 0x02, 0x00, 0x03, 0x11, 0x01, 0x00, 0x00, 0x00, 0x00, 0x00, 0x02, 0x00])
FINAL_BODY = bytes([0x06, 0x01, 0x02, 0x00, 0x03, 0x11, 0x05, 0x00, 0x00, 0x00, 0x00, 0x00, 0x02, 0x00])
ACK_BODY = bytes([0x00, 0x00, 0x00, 0x00])

# HTTP-style channel order a DS uses; a WMB station picks 1, 7 or 13.
WMB_CHANNELS = (1, 7, 13)


# -- 802.11 / WMB parsing ----------------------------------------------------------------------

def frame_type(mpdu: bytes) -> tuple[int, int]:
    fc = struct.unpack_from("<H", mpdu, 0)[0] if len(mpdu) >= 2 else 0
    return (fc >> 2) & 3, (fc >> 4) & 0xF


def addresses(mpdu: bytes) -> tuple[bytes, bytes, bytes]:
    return mpdu[4:10], mpdu[10:16], mpdu[16:22]


def is_ds_beacon(mpdu: bytes) -> bool:
    kind, subtype = frame_type(mpdu)
    if kind != 0 or subtype != 8 or len(mpdu) < 36:
        return False
    return multiboot_ie(mpdu) is not None


def multiboot_ie(mpdu: bytes) -> bytes | None:
    """The NI (Nintendo) vendor element's data of a DS multiboot beacon, or None."""
    offset = 36
    while offset + 2 <= len(mpdu):
        tag, length = mpdu[offset], mpdu[offset + 1]
        offset += 2
        data = mpdu[offset:offset + length]
        if len(data) < length:
            return None
        if tag == 0xDD and length >= 0x18 + 0x70 and data[:4] == DS_OUI + b"\x00" and data[0x13] == MULTIBOOT_TYPE:
            return data
        offset += length
    return None


def beacon_advert(mpdu: bytes) -> tuple[bytes, int, bytes, bytes] | None:
    """(snippet data, snippet number, game id, stream code) from a DS multiboot beacon; None for another beacon."""
    ie = multiboot_ie(mpdu)
    if ie is None:
        return None
    payload = ie[0x18:0x18 + 0x70]
    number = payload[7]
    size = struct.unpack_from("<H", payload, 12)[0]
    if number > 9 or size > 0x62 or 14 + size > len(payload):
        return None
    return payload[14:14 + size], number, ie[0x0C:0x10], ie[0x10:0x12]


def cmd_body(mpdu: bytes) -> bytes | None:
    """The WMB command body (from offset 24) of a host command frame, or None."""
    kind, _ = frame_type(mpdu)
    if kind != 2 or len(mpdu) < 24 + 7:
        return None
    a1, _, _ = addresses(mpdu)
    if a1 != CMD_DA:
        return None
    return mpdu[24:]


def reply_body(mpdu: bytes) -> bytes | None:
    """The payload of a client reply frame (to 03:09:BF:00:00:10), or None."""
    kind, _ = frame_type(mpdu)
    if kind != 2 or len(mpdu) < 24 + 3:
        return None
    a1, _, _ = addresses(mpdu)
    if a1 != REPLY_DA:
        return None
    return mpdu[24:]


def command(body: bytes) -> int:
    return body[6] if len(body) >= 7 else -1


def packet_number(body: bytes) -> int | None:
    if len(body) < 11 or command(body) != 4:
        return None
    return struct.unpack_from("<H", body, 9)[0]


def reply_type(body: bytes) -> int:
    return body[2] if len(body) >= 3 else -1


def advert_title(advert: bytes) -> str:
    """The advertisement's game name (48 UCS-2 characters at 0x238)."""
    if len(advert) < 0x238 + 96:
        return ""
    return advert[0x238:0x238 + 96].decode("utf-16-le", "replace").split("\x00", 1)[0].strip()


def advert_description(advert: bytes) -> str:
    if len(advert) < 0x298 + 192:
        return ""
    return advert[0x298:0x298 + 192].decode("utf-16-le", "replace").split("\x00", 1)[0].strip()


# -- the learned program -----------------------------------------------------------------------

@dataclass
class WmbProgram:
    """One station's Download Play program, as the frames the station itself sent."""

    advert: bytes
    name: bytes = NAME_BODY
    rsa: bytes = b""
    final: bytes = FINAL_BODY
    packets: dict[int, bytes] = field(default_factory=dict)
    total: int = 0
    game_id: bytes = b""
    stream: bytes = b""
    # The four bytes every ACK to the DS carries: the station's command count and unanswered mask.
    ack: bytes = b"\x2d\x00\x00\x00"
    host_mac: bytes = b""
    source: str = ""

    @property
    def title(self) -> str:
        return advert_title(self.advert)

    @property
    def description(self) -> str:
        return advert_description(self.advert)

    def packet(self, number: int) -> bytes | None:
        return self.packets.get(number)

    def summary(self) -> str:
        size = sum(len(p) for p in self.packets.values())
        return (f"{self.title or '(untitled)'}: {self.total} data packets, {size} bytes of command "
                f"bodies, advertisement {len(self.advert)} bytes, RSA {len(self.rsa)} bytes")

    def to_json(self) -> dict:
        return {
            "format": WMB_PROGRAM_FORMAT,
            "version": WMB_PROGRAM_VERSION,
            "title": self.title,
            "description": self.description,
            "source": self.source,
            "host_mac": self.host_mac.hex(),
            "game_id": self.game_id.hex(),
            "stream": self.stream.hex(),
            "advert": base64.b64encode(self.advert).decode("ascii"),
            "name": base64.b64encode(self.name).decode("ascii"),
            "rsa": base64.b64encode(self.rsa).decode("ascii"),
            "final": base64.b64encode(self.final).decode("ascii"),
            "total": self.total,
            "packets": {str(k): base64.b64encode(v).decode("ascii") for k, v in sorted(self.packets.items())},
        }

    @classmethod
    def from_json(cls, raw: dict) -> "WmbProgram":
        if raw.get("format") != WMB_PROGRAM_FORMAT:
            raise ValueError("not a PokeUDS WMB program")
        if int(raw.get("version", 0)) > WMB_PROGRAM_VERSION:
            raise ValueError("this WMB program was made by a newer PokeUDS")
        packets = {int(k): base64.b64decode(v) for k, v in (raw.get("packets") or {}).items()}
        program = cls(advert=base64.b64decode(raw["advert"]),
                      name=base64.b64decode(raw.get("name") or base64.b64encode(NAME_BODY)),
                      rsa=base64.b64decode(raw.get("rsa") or ""),
                      final=base64.b64decode(raw.get("final") or base64.b64encode(FINAL_BODY)),
                      packets=packets,
                      total=int(raw.get("total") or (max(packets) + 1 if packets else 0)),
                      game_id=bytes.fromhex(raw.get("game_id") or ""),
                      stream=bytes.fromhex(raw.get("stream") or ""),
                      host_mac=bytes.fromhex(raw.get("host_mac") or ""),
                      source=raw.get("source") or "")
        program.check()
        return program

    def check(self) -> None:
        if len(self.advert) != ADVERT_SIZE:
            raise ValueError(f"the advertisement is {len(self.advert)} bytes, not {ADVERT_SIZE}")
        if not self.rsa:
            raise ValueError("the station's RSA command was not captured (start the capture before the DS picks the demo)")
        if not self.packets:
            raise ValueError("no data packets were captured")
        missing = [n for n in range(self.total) if n not in self.packets]
        if missing:
            raise ValueError(f"data packets missing: {', '.join(map(str, missing[:8]))}"
                             + (" ..." if len(missing) > 8 else ""))

    def save(self, path: str | Path) -> Path:
        path = Path(path)
        path.write_text(json.dumps(self.to_json(), indent=1), encoding="utf-8")
        return path

    @classmethod
    def load(cls, path: str | Path) -> "WmbProgram":
        return cls.from_json(json.loads(Path(path).read_text(encoding="utf-8")))


def from_station(program, source: str = "") -> "WmbProgram":
    """Convert a DS Download Station program (the 0x1E/0x1F menu/demo and the 0x11 handshake) into
    the firmware's WMB program: the handshake bodies become name/RSA/final, and the menu/demo bodies
    become the numbered data packets the ESP32 streams to the DS."""
    snippets: dict[int, bytes] = {}
    game_id = stream = b""
    for beacon in program.beacons:
        advert = beacon_advert(beacon)
        if advert is None:
            continue
        data, number, gid, code = advert
        snippets.setdefault(number, data)
        if not game_id and gid != b"\0\0\0\0":
            game_id, stream = gid, code
    if len(snippets) < 9:
        raise ValueError("the station beacons do not carry all nine advertisement snippets")
    advert = b"".join(snippets[n] for n in range(9))
    handshake = list(program.handshake)
    if not handshake:
        raise ValueError("the station program has no learned WMB handshake")
    name = next((body for body in handshake if len(body) <= 20 and body.endswith(b"\x02\x00")),
                handshake[0])
    rsa = (next((body for body in handshake if body.startswith(b"\x06\x01\x02\x00\x75\x11")), None)
           or next((body for body in handshake if b"NINTENDO" in body), None)
           or max(handshake, key=len))
    final = next((body for body in reversed(handshake)
                  if body.endswith(b"\x48\x00\x02\x00\x02\x00")), handshake[-1])
    packets: dict[int, bytes] = {}
    for number, body in enumerate(handshake):
        packets[number] = body
    base = len(handshake)
    for number, body in enumerate(program.menu):
        packets[base + number] = body
    base += len(program.menu)
    for number, body in enumerate(program.demo):
        packets[base + number] = body
    out = WmbProgram(advert=advert, name=name, rsa=rsa, final=final, packets=packets,
                     total=len(packets), game_id=game_id, stream=stream,
                     ack=(program.handshake_acks[0] if program.handshake_acks else b"\x2d\x00\x00\x00"),
                     source=source or getattr(program, "source", ""))
    out.check()
    return out


def learn(frames, source: str = "") -> WmbProgram:
    """A :class:`WmbProgram` from captured frames ((mpdu, channel, rssi) or RxFrame, in any order).

    The advertisement is assembled from the station's ten beacon snippets; the command bodies are
    the station's own, deduplicated by packet number (the first of each, so a retransmitted one does
    not replace it)."""
    snippets: dict[int, bytes] = {}
    name = rsa = final = None
    packets: dict[int, bytes] = {}
    game_id = b""
    stream = b""
    host_mac = b""
    for item in frames:
        mpdu = getattr(item, "mpdu", item[0] if isinstance(item, tuple) else item)
        if len(mpdu) < 36:
            continue
        advert = beacon_advert(mpdu)
        if advert is not None:
            data, number, gid, code = advert
            snippets.setdefault(number, data)
            if not game_id and gid != b"\0\0\0\0":
                game_id, stream = gid, code
            continue
        body = cmd_body(mpdu)
        if body is None:
            continue
        if not host_mac:
            host_mac = addresses(mpdu)[1]
        kind = command(body)
        if kind == 1 and name is None:
            name = body
        elif kind == 3 and rsa is None:
            rsa = body
        elif kind == 5 and final is None:
            final = body
        elif kind == 4:
            number = packet_number(body)
            if number is not None:
                packets.setdefault(number, body)

    if not snippets:
        raise ValueError("no DS Download Play beacons in the capture: start the capture while the station's demo "
                         "list is showing, then pick the demo on the DS")
    missing = [n for n in range(9) if n not in snippets]
    if missing:
        raise ValueError(f"the advertisement is incomplete (beacon snippets {', '.join(map(str, missing))} missing); "
                         "capture a little longer while the station advertises")
    advert = b"".join(snippets[n] for n in range(9))[:ADVERT_SIZE].ljust(ADVERT_SIZE, b"\0")
    if not packets:
        raise ValueError("no WMB data packets in the capture: was the demo picked and downloaded?")
    total = max(packets) + 1
    program = WmbProgram(advert=advert, name=name or NAME_BODY, rsa=rsa or b"", final=final or FINAL_BODY,
                         packets=packets, total=total, game_id=game_id,
                         stream=stream, host_mac=host_mac, source=source)
    program.check()
    return program


# -- capture files -----------------------------------------------------------------------------

def capture_lines(frames):
    """The JSON lines of a capture; an ``RxFrame`` or an (mpdu, channel, rssi[, t]) tuple."""
    for item in frames:
        if hasattr(item, "mpdu"):
            mpdu, channel, rssi = item.mpdu, item.channel, item.rssi
            t = getattr(item, "t", None)
        else:
            mpdu = item[0]
            channel = item[1] if len(item) > 1 else 0
            rssi = item[2] if len(item) > 2 else None
            t = item[3] if len(item) > 3 else None
        line = {"ch": channel, "rssi": rssi, "mpdu": mpdu.hex()}
        if t is not None:
            line["t"] = t
        yield json.dumps(line)


def write_capture(path: str | Path, frames) -> Path:
    """JSONL: one captured frame a line ({t, ch, rssi, mpdu})."""
    path = Path(path)
    path.write_text("".join(line + "\n" for line in capture_lines(frames)), encoding="utf-8")
    return path


def read_capture(path: str | Path):
    """[(mpdu, channel, rssi)] from a :func:`write_capture` file."""
    frames = []
    for line in Path(path).read_text(encoding="utf-8").splitlines():
        if not line.strip():
            continue
        raw = json.loads(line)
        frames.append((bytes.fromhex(raw["mpdu"]), int(raw.get("ch") or 0), raw.get("rssi")))
    return frames


def inspect(frames) -> list[dict]:
    """What a capture holds, one entry per station: beacon snippets, commands, data packets and gaps.

    A diagnostic for `wmb learn` failures: a station with fewer than nine snippets, no RSA command, or
    missing data packets is shown as such before learning."""
    stations: dict[bytes, dict] = {}
    total_frames = 0
    for item in frames:
        total_frames += 1
        mpdu = getattr(item, "mpdu", item[0] if isinstance(item, tuple) else item)
        channel = getattr(item, "channel", item[1] if isinstance(item, tuple) and len(item) > 1 else 0)
        if len(mpdu) < 36:
            continue
        advert = beacon_advert(mpdu)
        if advert is not None:
            data, number, game_id, stream = advert
            address = addresses(mpdu)[2]
            station = stations.setdefault(address, {"bssid": address, "channels": set(), "snippets": set(),
                                                    "commands": Counter(), "packets": Counter(),
                                                    "game_id": b"", "stream": b"", "rsa_len": 0,
                                                    "beacons": 0, "frames": 0})
            station["channels"].add(channel)
            station["snippets"].add(number)
            station["beacons"] += 1
            if game_id != b"\0\0\0\0":
                station["game_id"], station["stream"] = game_id, stream
            continue
        body = cmd_body(mpdu)
        if body is None:
            continue
        address = addresses(mpdu)[1]
        station = stations.setdefault(address, {"bssid": address, "channels": set(), "snippets": set(),
                                                "commands": Counter(), "packets": Counter(),
                                                "game_id": b"", "stream": b"", "rsa_len": 0,
                                                "beacons": 0, "frames": 0})
        station["frames"] += 1
        kind = command(body)
        station["commands"][kind] += 1
        if kind == 3:
            station["rsa_len"] = len(body)
        elif kind == 4:
            number = packet_number(body)
            if number is not None:
                station["packets"][number] += 1

    report = []
    for station in stations.values():
        packets = station["packets"]
        total = max(packets) + 1 if packets else 0
        missing = [n for n in range(total) if n not in packets]
        retransmitted = sum(count - 1 for count in packets.values())
        report.append({
            "bssid": station["bssid"].hex(),
            "channels": sorted(station["channels"]),
            "beacons": station["beacons"],
            "snippets": sorted(station["snippets"]),
            "missing_snippets": [n for n in range(9) if n not in station["snippets"]],
            "game_id": station["game_id"].hex(),
            "stream": station["stream"].hex(),
            "commands": {str(k): v for k, v in sorted(station["commands"].items())},
            "data_packets": len(packets),
            "first_packet": min(packets) if packets else None,
            "last_packet": max(packets) if packets else None,
            "missing": missing,
            "retransmitted": retransmitted,
            "rsa_len": station["rsa_len"],
            "frames": station["frames"],
        })
    report.sort(key=lambda item: -item["frames"])
    return report


# -- the station ROM (dspatch) -----------------------------------------------------------------

def station_problem(path: str | Path) -> str:
    """Why ``path`` is not the US DS Download Station Volume 1 dump; "" when it is."""
    import hashlib

    try:
        digest = hashlib.sha1(Path(path).read_bytes()).hexdigest()
    except OSError as exc:
        return str(exc)
    if digest != STATION_SHA1:
        return (f"this dump's SHA-1 is {digest}; dspatch only takes the US DS Download Station Volume 1 dump, "
                f"SHA-1 {STATION_SHA1.upper()}")
    return ""


def payload_problem(path: str | Path) -> str:
    """Why ``path`` is not a DS program dspatch can wrap; "" when it is."""
    try:
        data = Path(path).read_bytes()
    except OSError as exc:
        return str(exc)
    if len(data) < 0x200:
        return "not a .nds (too short for a header)"
    arm9_off, arm9_size = struct.unpack_from("<I", data, 0x20)[0], struct.unpack_from("<I", data, 0x2C)[0]
    arm7_off, arm7_size = struct.unpack_from("<I", data, 0x30)[0], struct.unpack_from("<I", data, 0x3C)[0]
    if not (0x200 <= arm9_off < len(data) and 0 < arm9_size <= len(data) - arm9_off):
        return "not a .nds (its ARM9 lies outside the file)"
    if not (0x200 <= arm7_off < len(data) and 0 < arm7_size <= len(data) - arm7_off):
        return "not a .nds (its ARM7 lies outside the file)"
    return ""


def find_dspatch(explicit: str = "") -> str:
    """dspatch.exe: the chosen one, $POKEUDS_DSPATCH, one beside this app's data, or on PATH."""
    for candidate in (explicit, os.environ.get("POKEUDS_DSPATCH", "")):
        if candidate and Path(candidate).is_file():
            return str(candidate)
    bundled = Path(__file__).resolve().parents[2] / "app" / "data" / "tools" / "dspatch" / "dspatch.exe"
    if bundled.is_file():
        return str(bundled)
    found = shutil.which("dspatch")
    return found or ""


def build_station(station: str | Path, payload: str | Path, out: str | Path, dspatch: str = "") -> Path:
    """Wrap ``payload`` as the station's only demo: the HaxxStation program a DS runs to serve it.

    Validates the station dump and the payload, runs dspatch, and checks that the result is a
    Download Station ROM. Returns the output path."""
    problem = station_problem(station)
    if problem:
        raise ValueError(problem)
    problem = payload_problem(payload)
    if problem:
        raise ValueError(problem)
    tool = find_dspatch(dspatch)
    if not tool:
        raise ValueError("dspatch.exe not found: choose it in Settings (DS Download Play), or set POKEUDS_DSPATCH")
    out = Path(out)
    out.parent.mkdir(parents=True, exist_ok=True)
    result = subprocess.run([tool, "-s", str(station), "-o", str(out), "-i", str(payload)],
                            capture_output=True, text=True, timeout=180,
                            creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0))
    text = (result.stdout or "") + (result.stderr or "")
    if result.returncode != 0 or "Error:" in text:
        out.unlink(missing_ok=True)
        detail = next((line for line in text.splitlines() if "Error:" in line), "").strip()
        raise ValueError(f"dspatch failed{': ' + detail if detail else ''}")
    if not out.is_file() or out.stat().st_size < 0x1000:
        raise ValueError("dspatch wrote no program")
    head = out.read_bytes()[:len(STATION_ID)]
    if head != STATION_ID:
        out.unlink(missing_ok=True)
        raise ValueError("dspatch's output is not a Download Station ROM")
    return out


# -- frame builders (the firmware has the same ones in C) --------------------------------------

def _header(fc: int, a1: bytes, a2: bytes, a3: bytes, seq: int = 0) -> bytes:
    return struct.pack("<HH", fc, 0) + a1 + a2 + a3 + struct.pack("<H", (seq & 0x0FFF) << 4)
