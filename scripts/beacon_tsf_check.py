"""Where a DS host's beacons sit on their own TSF grid, from a second board's capture (scripts/nifi_capture.py, JSONL
with rx_us), and where the DSes' join frames fall on it.

A DS times its wake-ups from the TSF the beacons carry on the air (the radio writes its own counter into each one): a
retail host's beacon reads 204 us past a TBTT (TSF a multiple of the interval), and a DS's authentication and
association land just after a TBTT. A host whose beacons sit elsewhere on that grid has the DS waking where nothing
comes. PokeUDS's Gen 5 host in TSF mode should show beacons a few hundred us past their TBTT, steadily.

    python scripts/beacon_tsf_check.py capture.wmbcap [--host 00:09:bf:00:00:01]
"""

from __future__ import annotations

import argparse
import json
import statistics
import struct


def read(path: str):
    """(rx_us unwrapped, mpdu) for each frame with the sniffer's radio clock."""
    offset, previous = 0, None
    with open(path, encoding="utf-8") as f:
        for line in f:
            try:
                frame = json.loads(line)
            except ValueError:
                continue
            if "rx_us" not in frame:
                continue
            rx = frame["rx_us"]
            if previous is not None and rx < previous - (1 << 31):
                offset += 1 << 32
            previous = rx
            yield rx + offset, bytes.fromhex(frame["mpdu"])


def main() -> None:
    ap = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    ap.add_argument("capture")
    ap.add_argument("--host", help="the host's MAC (default: every beaconing host with a Nintendo element)")
    args = ap.parse_args()
    want = bytes.fromhex(args.host.replace(":", "")) if args.host else None
    beacons: dict[bytes, list[tuple[int, int, int]]] = {}
    joins: list[tuple[int, int, bytes]] = []
    for rx, f in read(args.capture):
        if len(f) < 24:
            continue
        fc = f[0] | f[1] << 8
        if f[0] == 0x80 and len(f) >= 34 and b"\xdd" in f[36:] and (want is None or f[10:16] == want):
            beacons.setdefault(bytes(f[10:16]), []).append(
                (rx, struct.unpack_from("<Q", f, 24)[0], struct.unpack_from("<H", f, 32)[0] * 1024))
        elif fc & 0xFF in (0xB0, 0x00) and len(f) >= 16:
            joins.append((rx, fc, bytes(f[4:10])))
    if not beacons:
        raise SystemExit("no host beacons with the sniffer's rx_us in that capture")
    for mac, b in beacons.items():
        interval = b[0][2]
        phase = [tsf % interval for _, tsf, _ in b]
        past = [p if p < interval / 2 else p - interval for p in phase]
        gaps = [(b[i + 1][0] - b[i][0]) / 1000 for i in range(len(b) - 1)]
        print(f"{mac.hex(':')}: {len(b)} beacons, interval {interval / 1024:.0f} TU; on-air TSF past its TBTT: median "
              f"{statistics.median(past):.0f} us, spread {max(past) - min(past):.0f} us (retail: 204, spread 0); "
              f"air gaps median {statistics.median(gaps):.1f} ms")
        for rx, fc, to in joins:
            if to != mac:
                continue
            before = [x for x in b if x[0] <= rx]
            if not before:
                continue
            brx, btsf, _ = before[-1]
            tsf = btsf + (rx - brx)
            print(f"   DS frame {fc:#06x}: {(rx - brx) / 1000:6.1f} ms after the beacon on air, "
                  f"{(tsf % interval) / 1000:6.1f} ms past a TBTT of its TSF")


if __name__ == "__main__":
    main()
