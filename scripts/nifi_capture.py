"""Capture a real DS-to-DS Download Play / Download Station session with the board's own receive timestamps.

``pokeuds wmb capture`` records frames in the board's 3DS mode, whose events carry no receive time, so its ``t`` is
the PC's clock, which USB delivers in ~20 ms batches. The board's NiFi capture mode (NIFI_START) reports every DS
frame with the radio's microsecond timestamp (``rx_us``), precise enough to see when a real host sends its CMDs and
MP ACKs relative to the client's replies. Output: JSONL, one frame a line, {t, ch, rssi, rate, mpdu, rx_us, cb_us}, as
``wmb capture`` writes plus the two board times (``cb_us`` is the board's esp_timer at the capture callback).

    python scripts/nifi_capture.py --out real-timed.wmbcap [--radio esp32:COM5] [--seconds 150] [--channel 13]
    python scripts/nifi_capture.py --out gen5-trade.wmbcap --union [--radio esp32:COM7] [--seconds 1200]

Start the station on the host DS first; the script hops channels 1, 7 and 13 until it hears a DS beacon, then stays.

``--union`` is for a Union Room (Gen 4/5) trade between two DSes. Each DS there hosts in short bursts between scans of
channels 1, 7 and 13, so the first beacon says little about where the trade will run. The script instead hops until it
hears a session starting or under way (``session_frame``: a Gen 5 beacon naming the DS it talks to, a join, an MP
CMD), stays on that channel while they keep coming, and hops again after 3 s without one. Ctrl+C ends any capture early and still writes what it has.
"""
from __future__ import annotations

import argparse
import json
import os
import struct
import sys
import threading
import time
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from pokeuds.games.ds import union, wmb  # noqa: E402
from pokeuds.radio import open_radio  # noqa: E402

CMD_NIFI_START = 0x20       # {channel:u8, flags:u8, mac[6]}
EVT_NIFI_TX = 0xA1
FEATURE_NIFI = 0x08
CHANNELS = (1, 7, 13)
MP_CMD = bytes.fromhex("0309bf000000")   # an MP CMD's receiver address: a host polling its joined clients
UNION_IDLE_S = 3.0
GEN5_GGID = 0x1380
GEN5_UNION_ROOM = 0x14      # user data byte 4: the Union Room (the C-Gear's beacons, same GGID, have 0x03 there)


def session_frame(mpdu: bytes) -> str:
    """What says a Union Room session is starting or under way on this channel, or "": an MP CMD (a host polling a
    joined DS), an authentication or association (a DS joining), or a Gen 5 beacon naming the trainer its DS talks
    to (in Gen 5 the DS that walks up hosts, and names the other DS in its beacon until that one joins)."""
    if len(mpdu) < 24:
        return ""
    if (mpdu[0] & 0x0C) == 0x08 and mpdu[4:10] == MP_CMD:
        return "cmd"
    if mpdu[0] in (0xB0, 0x00, 0x10):
        return "join"
    if mpdu[0] == 0x80:
        i = 36
        while i + 2 <= len(mpdu):
            tag, length = mpdu[i], mpdu[i + 1]
            element = mpdu[i + 2:i + 2 + length]
            if tag == 0xDD and element[:3] == b"\x00\x09\xbf" and len(element) >= 24 + 14 \
                    and struct.unpack_from("<I", element, 12)[0] == GEN5_GGID and element[24 + 4] == GEN5_UNION_ROOM \
                    and any(element[24 + 8:24 + 14]):
                return "invite"
            i += 2 + length
    return ""


def main() -> None:
    ap = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    ap.add_argument("--out", required=True)
    ap.add_argument("--radio", default="esp32")
    ap.add_argument("--seconds", type=float, default=150.0)
    ap.add_argument("--channel", type=int, choices=CHANNELS)
    ap.add_argument("--union", action="store_true",
                    help="Union Room trade: stay where a session starts (an invite, a join, MP CMDs), hop again 3 s after the last sign of it")
    args = ap.parse_args()
    out = Path(args.out)
    if out.exists():
        raise SystemExit(f"error: {out} exists; pick a new name (a good capture is worth keeping)")

    radio = open_radio(args.radio)
    if not radio.features & FEATURE_NIFI:
        raise SystemExit("error: this board's firmware has no NiFi capture (the uds line with CONFIG_UDS_NIFI)")
    frames: list[dict] = []
    lock = threading.Lock()
    heard = threading.Event()
    seen = {"channel": None, "cmd_t": 0.0, "cmd_ch": None, "cmds": 0}
    plain = radio._dispatch

    def intercept(frame) -> None:
        if frame.type == EVT_NIFI_TX:
            return
        if frame.type != union.EVT_NIFI_RX:
            plain(frame)
            return
        p = frame.payload
        if len(p) < 16 + 10:
            return
        mpdu = p[16:-4] if p[3] & 0x02 else p[16:]
        rx_us, cb_us = struct.unpack_from("<II", p, 6)
        line = {"t": time.monotonic(), "ch": p[0], "rssi": struct.unpack_from("b", p, 1)[0], "rate": p[2],
                "mpdu": mpdu.hex(), "rx_us": rx_us, "cb_us": cb_us}
        with lock:
            frames.append(line)
        if kind := session_frame(mpdu):
            seen["cmd_t"], seen["cmd_ch"] = line["t"], p[0]
            seen["cmds"] += kind == "cmd"
        if not args.union and not heard.is_set() and wmb.is_ds_beacon(mpdu):
            seen["channel"] = p[0]
            heard.set()

    radio._dispatch = intercept
    mac = bytes([0x02]) + os.urandom(5)          # locally administered: no console's
    channels = [args.channel] if args.channel else list(CHANNELS)
    try:
        result = union._command(radio, CMD_NIFI_START, bytes([channels[0], 0]) + mac)
        if result != 0:
            raise SystemExit(f"error: the board refused NiFi capture ({result})")
        if args.union:
            print(f"capturing on channels {', '.join(map(str, channels))} for {args.seconds:.0f} s (Ctrl+C to stop "
                  "early): take both DSes into the Union Room, talk, and trade")
        else:
            print(f"capturing on channels {', '.join(map(str, channels))} for {args.seconds:.0f} s: start the station "
                  "on the host DS, then have the stock DS download from it and go on into the Download Station")
        began = time.monotonic()
        hop = 0
        locked = None
        while time.monotonic() - began < args.seconds:
            if args.union and len(channels) > 1:
                now = time.monotonic()
                fresh = now - seen["cmd_t"] < UNION_IDLE_S
                if locked is None and fresh:
                    locked = seen["cmd_ch"]
                    radio.set_channel(locked)
                    print(f"\n  {now - began:5.0f} s: a session on channel {locked}: staying there")
                elif locked is not None and not fresh:
                    print(f"\n  {now - began:5.0f} s: nothing of the session for {UNION_IDLE_S:.0f} s on channel "
                          f"{locked}: hopping")
                    locked = None
                if locked is None:
                    hop = (hop + 1) % len(channels)
                    radio.set_channel(channels[hop])
                time.sleep(0.5)
                with lock:
                    n = len(frames)
                print(f"  {time.monotonic() - began:5.0f} s, {n} frames, {seen['cmds']} CMDs, "
                      f"channel {locked or '(hopping)'}   ", end="\r")
                continue
            if not heard.is_set() and len(channels) > 1:
                hop = (hop + 1) % len(channels)
                radio.set_channel(channels[hop])
                heard.wait(0.5)
                if heard.is_set():
                    radio.set_channel(seen["channel"])
                    print(f"DS host heard on channel {seen['channel']}: staying there")
                continue
            time.sleep(1.0)
            with lock:
                n = len(frames)
            print(f"  {time.monotonic() - began:5.0f} s, {n} frames", end="\r")
        print()
    except KeyboardInterrupt:
        print("\nstopped early: writing what was captured")
    finally:
        try:
            union._command(radio, union.CMD_STOP, b"")
        except (TimeoutError, RuntimeError):
            pass
        radio._dispatch = plain
        radio.close()
    with lock:
        out.write_text("".join(json.dumps(f) + "\n" for f in frames), encoding="utf-8")
    print(f"wrote {len(frames)} frames to {out}")


if __name__ == "__main__":
    main()
