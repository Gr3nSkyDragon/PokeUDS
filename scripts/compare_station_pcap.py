"""Compare PokeUDS's station run with a retail capture or a melonDS nifi pcap, exchange by exchange.

Usage: python scripts/compare_station_pcap.py OURS.pcap [REFERENCE.wmbcap|REFERENCE.pcap] [--limit N]

Each file is read as its frames come: a host Command (Data+CF-Poll to 03:09:BF:00:00:00), then the
reply the client sent within 100 ms. The table shows, per exchange, what PokeUDS sent, what the DS
answered, and the gap between them -- the same view the melonDS bridge's log gives, so a run of ours
can be laid next to timed2.wmbcap or a melonDS nifi-logs pcap.
"""

from __future__ import annotations

import json
import struct
import sys
from pathlib import Path

CMD_DA = b"\x03\x09\xbf\x00\x00\x00"
REPLY_DA = b"\x03\x09\xbf\x00\x00\x10"
LINKTYPE_IEEE802_11 = 105
LINKTYPE_IEEE802_11_RADIOTAP = 127


def read_frames(path: Path) -> list[tuple[float, bytes]]:
    """[(seconds, mpdu)] from a pcap or a PokeUDS .wmbcap (JSON lines)."""
    if path.suffix.lower() == ".wmbcap":
        frames = []
        for line in path.read_text(encoding="utf-8").splitlines():
            if not line.strip():
                continue
            raw = json.loads(line)
            frames.append((float(raw.get("t") or 0.0), bytes.fromhex(raw["mpdu"])))
        return frames
    raw = path.read_bytes()
    if len(raw) < 24:
        raise ValueError(f"{path}: too short for a pcap")
    magic = struct.unpack_from("<I", raw, 0)[0]
    if magic == 0xA1B2C3D4:
        endian = "<"
    elif magic == 0xD4C3B2A1:
        endian = ">"
    else:
        raise ValueError(f"{path}: not a pcap")
    link = struct.unpack_from(endian + "I", raw, 20)[0]
    if link not in (LINKTYPE_IEEE802_11, LINKTYPE_IEEE802_11_RADIOTAP):
        raise ValueError(f"{path}: link type {link}, not 802.11")
    pos, frames = 24, []
    while pos + 16 <= len(raw):
        sec, usec, incl, _orig = struct.unpack_from(endian + "IIII", raw, pos)
        pos += 16
        mpdu = raw[pos:pos + incl]
        pos += incl
        if link == LINKTYPE_IEEE802_11_RADIOTAP and len(mpdu) >= 2:
            header = struct.unpack_from("<H", mpdu, 0)[0]
            mpdu = mpdu[header:]
        frames.append((sec + usec / 1e6, mpdu))
    return frames


def _u16(data: bytes, at: int) -> int:
    return struct.unpack_from("<H", data, at)[0]


def _reply_type(mpdu: bytes) -> str:
    body = mpdu[24:]
    if len(body) < 3:
        return "-"
    if body[0] == 0x04 and body[1] != 0x81:
        text = body[2:10].split(b"\x00", 1)[0]
        return f"req {text.decode('ascii', 'replace')}"
    names = {0x07: "name", 0x08: "rsa", 0x09: "data", 0x0A: "gotall", 0x0B: "final", 0x00: "idle"}
    return names.get(body[2], f"{body[2]:02x}")


def _is_command(mpdu: bytes) -> bool:
    fc = struct.unpack_from("<H", mpdu, 0)[0]
    return fc & 0x000C == 0x0008 and (fc >> 4) & 0xF == 2 and mpdu[4:10] == CMD_DA


def exchanges(frames: list[tuple[float, bytes]]) -> list[dict]:
    host = None
    for _t, mpdu in frames:
        if len(mpdu) >= 24 and _is_command(mpdu):
            host = mpdu[10:16]
            break
    out = []
    for index, (t, mpdu) in enumerate(frames):
        if len(mpdu) < 24 or not _is_command(mpdu):
            continue
        body = mpdu[24:]
        reply, gap = None, None
        for t2, other in frames[index + 1:]:
            if t2 - t > 0.1:
                break
            if len(other) < 24:
                continue
            ofc = struct.unpack_from("<H", other, 0)[0]
            if ofc & 0x0C != 0x08:
                continue
            if other[16:22] == REPLY_DA or (host and other[4:10] == host and other[10:16] != host):
                reply, gap = other, (t2 - t) * 1e6
                break
        out.append({
            "t": t,
            "cmd_len": len(mpdu),
            "type": body[5] if len(body) > 5 else None,
            "seq": _u16(body, 6) if len(body) >= 8 else None,
            "reply_len": len(reply) if reply else None,
            "reply_type": _reply_type(reply) if reply else None,
            "reply_body": reply[24:34].hex() if reply else "",
            "gap_us": gap,
        })
    return out


def show(name: str, rows: list[dict], limit: int | None) -> None:
    print(f"\n== {name}: {len(rows)} exchange(s) ==")
    print("   #   cmd len  type  seq   reply len  reply          gap us   reply body")
    start = rows[0]["t"] if rows else 0.0
    for i, row in enumerate(rows[:limit] if limit else rows):
        print(f"{i:4d} {row['cmd_len']:7d}   {row['type'] or 0:02x}  {row['seq'] or 0:4d}   "
              f"{(row['reply_len'] or 0):8d}  {(row['reply_type'] or '-'):12s} "
              f"{(row['gap_us'] if row['gap_us'] is not None else -1):7.0f}   {row['reply_body']}")


def main(argv: list[str]) -> int:
    limit = None
    paths = []
    i = 0
    while i < len(argv):
        if argv[i] == "--limit" and i + 1 < len(argv):
            limit = int(argv[i + 1])
            i += 2
        else:
            paths.append(argv[i])
            i += 1
    if not paths:
        print(__doc__)
        return 2
    for path in paths:
        p = Path(path)
        try:
            show(p.name, exchanges(read_frames(p)), limit)
        except (ValueError, OSError) as exc:
            print(f"error: {exc}")
            return 1
    return 0


if __name__ == "__main__":
    raise SystemExit(main(sys.argv[1:]))
