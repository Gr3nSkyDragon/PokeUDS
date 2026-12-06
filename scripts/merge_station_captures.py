"""Merge current-program station captures into a learnable program.

Usage: python scripts/merge_station_captures.py CURRENT1.wmbcap [CURRENT2.wmbcap ...]

Only captures of the same station .nds may be passed. The old `gbarunner3.wmbcap` (the previous
program) is used **only** for the menu and the structural end packets; its menu is byte-identical on
every overlap with the current one, while its demo is a different program and is never used.
"""
import argparse
import struct
import sys
from pathlib import Path

from pokeuds.games.ds import station, wmb

OLD = Path("gbarunner3.wmbcap")
OUT = Path("gbarunner3.station")


def collect(path):
    menu, demo, beacons, beacons_seen, channel = {}, {}, [], set(), 13
    handshake, handshake_acks = [], []
    menu_seen = False
    for mpdu, frame_channel, rssi in wmb.read_capture(path):
        if station.is_ds_beacon(mpdu):
            if not beacons:
                channel = frame_channel or channel
            key = mpdu[36:]
            if key not in beacons_seen:
                beacons_seen.add(key)
                beacons.append(mpdu)
            continue
        body = mpdu[24:]
        handshake_frame = (station.parse_host_frame_from_body(body)
                           if body[:4] == station.MAGIC else None)
        if handshake_frame is not None and handshake_frame.kind == 0x11 and not menu_seen:
            handshake.append(handshake_frame.body)
            continue
        if int.from_bytes(mpdu[0:2], "little") == 0x0218 and not menu_seen:
            handshake_acks.append(mpdu[24:28])
            continue
        request = station.parse_request(mpdu)
        if request and "menu" in request.lower():
            menu_seen = True
        frame = station.parse_host_frame(mpdu)
        if frame is None or not station.validate_host_frame(mpdu):
            continue
        if frame.seq > 7981 and frame.seq not in (station.MENU_END, station.DEMO_END):
            continue
        if station.parse_host_frame_from_body(frame.body) is None:
            continue
        if frame.kind == station.MENU_TYPE and frame.seq != station.DEMO_END:
            menu.setdefault(frame.seq, frame)
        elif frame.kind == station.DEMO_TYPE and frame.seq != station.MENU_END:
            demo.setdefault(frame.seq, frame)
    return menu, demo, beacons, channel, handshake, handshake_acks


def demo_body(seq, chunk, template):
    """A demo body shaped like the captured frames, with this chunk as its payload."""
    half = (len(chunk) + 2) // 2
    client = template.body[8 + 126 + 2:8 + 126 + 4]
    footer = template.body[8 + 126 + 4:]
    body = (template.body[:4] + bytes([half, template.body[5]]) + struct.pack("<H", seq) + chunk
            + struct.pack("<H", (seq + 1) & 0xFFFF) + client + footer)
    return station.HostFrame(station.DEMO_TYPE, seq, chunk, int.from_bytes(client, "little"), body)


def main(paths, demo_file=None):
    old_menu, _, _, _, _, _ = collect(OLD)
    menu, demo, beacons, channel = {}, {}, [], 13
    handshake, handshake_acks = [], []
    conflicts = []
    for path in paths:
        m, d, b, ch, hs, hacks = collect(path)
        if not channel:
            channel = ch
        if hs and (not handshake or len(hs) < len(handshake)):
            handshake, handshake_acks = hs, hacks
        for seq, frame in m.items():
            if seq in menu and menu[seq].data != frame.data:
                conflicts.append(("menu", seq))
            menu.setdefault(seq, frame)
        for seq, frame in d.items():
            if seq in demo and demo[seq].data != frame.data:
                conflicts.append(("demo", seq))
            demo.setdefault(seq, frame)
        beacons += b
    if conflicts:
        print("captures are from different programs; first conflict:", conflicts[0])
        return 1
    menu_data = {seq: frame.data for seq, frame in menu.items()}
    old_overlap = [seq for seq in menu_data if seq in old_menu]
    if any(old_menu[seq].data != menu_data[seq] for seq in old_overlap):
        print("the old capture has a different menu; not using it")
        return 1
    for seq in range(133):
        if seq not in menu and seq in old_menu:
            menu[seq] = old_menu[seq]
    if station.MENU_END not in menu and station.MENU_END in old_menu:
        menu[station.MENU_END] = old_menu[station.MENU_END]
    if station.DEMO_END not in demo:
        _, old_demo, _, _, _, _ = collect(OLD)
        if station.DEMO_END in old_demo:
            demo[station.DEMO_END] = old_demo[station.DEMO_END]

    if demo_file:
        data = Path(demo_file).read_bytes()
        bad = [seq for seq, frame in demo.items()
               if seq <= 7981 and data[seq * 126:(seq + 1) * 126] != frame.data]
        if bad:
            print(f"the demo file does not match the captures at packets {bad[:8]}; "
                  "it is not the station program they were recorded from")
            return 1
        template = next((frame for frame in demo.values() if len(frame.data) == 126), None)
        if template is None:
            print("no full demo packet in the captures to use as a body template")
            return 1
        for seq in range(1989):
            if seq in demo:
                continue
            chunk = data[seq * 126:(seq + 1) * 126]
            if not chunk:
                print(f"the demo file is too short for packet {seq}")
                return 1
            demo[seq] = demo_body(seq, chunk, template)
        print(f"filled missing demo packets from {demo_file}")

    missing = [n for n in range(1989) if n not in demo]
    print(f"menu {len(menu) - 1} + end, demo {len(demo) - (station.DEMO_END in demo)} + end, "
          f"missing {missing[:20]}{' ...' if len(missing) > 20 else ''} ({len(missing)})")
    if missing:
        print("not complete; capture the same program again and add the new capture to the command")
        return 1

    seen = set()
    unique_beacons = []
    for beacon in beacons:
        key = beacon[36:]
        if key not in seen:
            seen.add(key)
            unique_beacons.append(beacon)
    program = station.StationProgram(
        menu=[menu[n].body for n in sorted(menu)],
        demo=[demo[n].body for n in sorted(demo)],
        demo_id="rom0000d",
        beacons=unique_beacons,
        channel=channel,
        handshake=handshake,
        handshake_acks=handshake_acks,
    )
    program.check()
    program.save(OUT)
    print(f"wrote {OUT}: {len(program.menu)} menu, {len(program.demo)} demo, "
          f"{len(program.beacons)} beacons, channel {program.channel}")
    return 0


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("captures", nargs="+")
    parser.add_argument("--demo-file", help="the station's extracted rom0000d, to fill missing packets")
    args = parser.parse_args()
    raise SystemExit(main(args.captures, args.demo_file))
