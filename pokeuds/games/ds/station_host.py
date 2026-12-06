"""Drive the DS Download Station protocol from PokeUDS over the raw ESP32 radio.

The board stays a dumb 802.11 radio: PokeUDS sends the station's beacons, answers the DS's
authentication and association, and replays the learned menu and demo frames when the DS asks
for them. After the demo the DS sends a 0x81 data-reply; the station answers with its 0x11 finish
frame and then drops the link, which is what takes Download Play off "Downloading".
"""

from __future__ import annotations

import time
from pathlib import Path

from .station import (ACK_BODY, FINISH, REPLY_DA, StationProgram, ack_mpdu, assoc_response,
                      auth_response, beacon_frame, captured_beacon, deauth, host_mpdu, parse_request)

BEACON_INTERVAL = 0.1024
FRAME_GAP = 0.002        # seconds between the station's data frames
REQUEST_AGAIN = 1.0      # a repeated request within this is the client retrying, not a new download
FINISH_DELAY = 0.5       # stay associated this long after the first finish reply, then deauth


def _send(radio, mpdu: bytes, rate: int = 4) -> None:
    """``rate`` is the ESP32's 500 kbit/s unit: 2 = 1 Mbit/s, 4 = 2 Mbit/s."""
    if hasattr(radio, "send_at"):
        radio.send_at(mpdu, rate)
    else:
        radio.send(mpdu)


def _log(log, line: str) -> None:
    if log:
        log.write(f"{time.monotonic():.6f} {line}\n")
        log.flush()


def send(program_path: str, radio_spec: str = "esp32", seconds: float = 600.0,
         log_path: str | None = None) -> int:
    """Load a station program, open the radio, and host it until ``seconds`` pass."""
    from ...radio import open_radio

    try:
        program = StationProgram.load(program_path)
    except (ValueError, OSError) as exc:
        print(f"error: {exc}")
        return 1
    log = None
    if log_path:
        log = Path(log_path).open("w", encoding="utf-8")
        print(f"logging every received and sent frame to {log_path}")
    try:
        radio = open_radio(radio_spec)
    except (RuntimeError, OSError) as exc:
        print(f"error: {exc}")
        if log:
            log.close()
        return 1
    try:
        run(radio, program, seconds, log)
        return 0
    except KeyboardInterrupt:
        return 0
    finally:
        radio.close()
        if log:
            log.close()


def run(radio, program: StationProgram, seconds: float = 600.0, log=None) -> int:
    """Be the station on ``radio`` (already open) until ``seconds`` pass. Returns the frames sent."""
    from ...util import random_mac

    mac = random_mac()
    radio.start(program.channel, mac)
    seq = 0
    sent = 0
    snippet = 0
    next_beacon = 0.0
    client = b""
    last_request = ""
    last_request_at = 0.0
    demo_sent = False
    finish_at = None
    handshake_i = 0
    handshake_at = None
    deadline = time.monotonic() + seconds
    print(f"station on channel {program.channel} as {':'.join(f'{b:02X}' for b in mac)}: "
          f"{len(program.menu)} menu and {len(program.demo)} demo frames. On the DS: Download Play, "
          f"the station, then the demo.")
    _log(log, f"station channel={program.channel} mac={mac.hex(':')} menu={len(program.menu)} "
              f"demo={len(program.demo)} beacons={len(program.beacons)}")
    while time.monotonic() < deadline:
        now = time.monotonic()
        if handshake_at is not None and now >= handshake_at:
            _log(log, f"TX handshake init len={len(program.handshake[0])}")
            _send(radio, host_mpdu(program.handshake[0], mac, seq), 2); seq += 1; sent += 1
            handshake_i = 1
            handshake_at = None
        if finish_at is not None and now >= finish_at:
            _log(log, f"TX deauth client={client.hex(':')} seq={seq}")
            _send(radio, deauth(client, mac, seq), 2); seq += 1; sent += 1
            finish_at = None
        if now >= next_beacon:
            if program.beacons:
                frame = captured_beacon(program.beacons[snippet % len(program.beacons)], mac, seq,
                                        int(now * 1_000_000), program.channel)
            else:
                frame = beacon_frame(program, snippet, mac, seq, int(now * 1_000_000))
            _send(radio, frame)
            seq += 1
            sent += 1
            snippet = (snippet + 1) % 10
            next_beacon = now + BEACON_INTERVAL
        frame = radio.recv(0.02)
        if frame is None:
            continue
        mpdu = frame.mpdu
        if len(mpdu) < 24:
            continue
        fc = int.from_bytes(mpdu[0:2], "little")
        kind, subtype = (fc >> 2) & 3, (fc >> 4) & 0xF
        if kind == 0 and subtype == 8:
            continue  # beacons are already known; do not flood the log
        _log(log, f"RX fc={fc:04x} a1={mpdu[4:10].hex(':')} a2={mpdu[10:16].hex(':')} "
                  f"a3={mpdu[16:22].hex(':')} len={len(mpdu)} body={mpdu[24:24 + 64].hex()}")
        if kind == 0 and subtype == 11 and (mpdu[4:10] == mac or mpdu[16:22] == mac):
            _log(log, f"TX auth client={mpdu[10:16].hex(':')}")
            _send(radio, auth_response(mpdu[10:16], mac, seq), 2); seq += 1; sent += 1
            continue
        if kind == 0 and subtype == 0 and (mpdu[4:10] == mac or mpdu[16:22] == mac):
            client = mpdu[10:16]
            _log(log, f"TX assoc client={client.hex(':')}")
            _send(radio, assoc_response(client, mac, seq), 2); seq += 1; sent += 1
            if program.handshake:
                # Give the DS a moment to finish association before the first WMB 0x11.
                handshake_at = time.monotonic() + 0.02
                handshake_i = 0
            continue
        request = parse_request(mpdu)
        if not request:
            # The host has to drive the WMB handshake with its 0x11 frames before the DS asks
            # for the menu; only after the demo does the same 0x81 reply become the finish.
            if not demo_sent and handshake_i == 1:
                # The DS's null frame after the first 0x11: ack it, then send the second 0x11.
                if program.handshake_acks:
                    _log(log, f"TX handshake ack seq={seq}")
                    _send(radio, ack_mpdu(program.handshake_acks[0], mac, seq), 2); seq += 1; sent += 1
                if len(program.handshake) > 1:
                    _log(log, "TX handshake 1")
                    _send(radio, host_mpdu(program.handshake[1], mac, seq), 2); seq += 1; sent += 1
                    handshake_i = 2
                continue
            if not demo_sent and handshake_i < len(program.handshake):
                body = program.handshake[handshake_i]
                _log(log, f"TX handshake {handshake_i} len={len(body)}")
                _send(radio, host_mpdu(body, mac, seq), 2); seq += 1; sent += 1
                ack_index = handshake_i - 1
                ack = (program.handshake_acks[ack_index]
                       if 0 <= ack_index < len(program.handshake_acks) else ACK_BODY)
                _log(log, f"TX handshake ack seq={seq}")
                _send(radio, ack_mpdu(ack, mac, seq), 2); seq += 1; sent += 1
                handshake_i += 1
                continue
            if demo_sent and mpdu[16:22] == REPLY_DA and mpdu[24:26] == b"\x04\x81":
                client = mpdu[10:16]
                _log(log, f"TX finish client={client.hex(':')} seq={seq}")
                _send(radio, host_mpdu(FINISH, mac, seq), 2); seq += 1; sent += 1
                _log(log, f"TX ack seq={seq}")
                _send(radio, ack_mpdu(ACK_BODY, mac, seq), 2); seq += 1; sent += 1
                if finish_at is None:
                    finish_at = time.monotonic() + FINISH_DELAY
                    _log(log, f"finish exchange seen; will deauth in {FINISH_DELAY}s")
            continue
        now = time.monotonic()
        if request == last_request and now - last_request_at < REQUEST_AGAIN:
            _log(log, f"REQ {request!r} ignored (retry within {REQUEST_AGAIN}s)")
            continue
        last_request, last_request_at = request, now
        frames = program.menu if "menu" in request.lower() else program.demo
        if "menu" not in request.lower():
            demo_sent = True
        _log(log, f"REQ {request!r}: TX {len(frames)} frames")
        print(f"  DS asked for {request}: sending {len(frames)} frames")
        for body in frames:
            _send(radio, host_mpdu(body, mac, seq))
            seq += 1
            sent += 1
            time.sleep(FRAME_GAP)
    if client:
        _log(log, f"TX final deauth client={client.hex(':')} seq={seq}")
        _send(radio, deauth(client, mac, seq), 2)
    return sent
