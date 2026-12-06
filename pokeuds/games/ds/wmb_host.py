"""Broadcast a learned DS Download Play program from the ESP32.

The board becomes the Download Station: it advertises the program, answers the console's
authentication and association, then replays the station's captured command bodies as the console
asks for them. PokeUDS streams each data packet the board requests over USB, so the program is never
stored on the board.

Every state change and every packet request/reply is timestamped to ``--log`` so the firmware's
timing can be compared with the DS.
"""

from __future__ import annotations

import time
from pathlib import Path

from .wmb import WmbProgram

PREFETCH = 64             # matches the firmware's 64-slot packet cache
STATE_NAMES = {0: "idle", 1: "waiting for the DS", 2: "name", 3: "RSA", 4: "sending data", 5: "final",
               6: "done"}


def send(program_path: str, radio_spec: str = "esp32", seconds: float = 300.0, channel: int = 1,
         log_path: str | None = None) -> int:
    """Host ``program_path`` from the ESP32 until the console is done or ``seconds`` pass."""
    from ...radio import open_radio

    try:
        program = WmbProgram.load(program_path)
    except (ValueError, OSError) as exc:
        print(f"error: {exc}")
        return 1
    log = None
    start = time.monotonic()

    def emit(message: str) -> None:
        if log is not None:
            log.write(f"{time.monotonic() - start:9.3f} {message}\n")
            log.flush()

    if log_path:
        log = Path(log_path).open("w", encoding="utf-8")
        print(f"logging the WMB host to {log_path}; every state and packet is timestamped")
    try:
        radio = open_radio(radio_spec)
    except (RuntimeError, OSError) as exc:
        print(f"error: {exc}")
        if log:
            log.close()
        return 1
    if not hasattr(radio, "wmb_start"):
        radio.close()
        if log:
            log.close()
        print("error: DS Download Play hosting needs the ESP32 radio (the USB adapter cannot host it)")
        return 1
    started = False
    try:
        radio.wmb_start(channel)
        started = True
        emit(f"start channel={channel}")
        radio.wmb_meta(program)
        emit(f"meta total={program.total} name={len(program.name)} rsa={len(program.rsa)} "
             f"final={len(program.final)} advert={len(program.advert)}")
        radio.wmb_ack(getattr(program, "ack", b"\x2d\x00\x00\x00"))
        emit(f"ack body={getattr(program, 'ack', b'').hex()}")
        prefetch = min(PREFETCH, program.total)
        for number in range(prefetch):
            radio.wmb_packet(number, program.packet(number))
        emit(f"prefetched {prefetch} packets")
        print(f"hosting {program.title or 'the program'} on channel {channel}: {program.total} data packets. "
              f"On the DS: Download Play, then pick the station.")
        deadline = time.monotonic() + seconds
        sent = 0
        last_state = None
        done = False
        rx_seen = 0
        while time.monotonic() < deadline and not done:
            for rx in getattr(radio, "wmb_rx", [])[rx_seen:]:
                seen = rx["data"]
                fc = seen[0] | (seen[1] << 8) if len(seen) >= 2 else 0
                a1 = seen[4:10].hex(":") if len(seen) >= 10 else ""
                a2 = seen[10:16].hex(":") if len(seen) >= 16 else ""
                emit(f"rx len={rx['length']} fc={fc:04x} a1={a1} a2={a2} {seen.hex(' ')}")
            rx_seen = len(getattr(radio, "wmb_rx", []))
            wanted = radio.wmb_want(0.05)
            if wanted is not None and wanted < program.total:
                emit(f"want {wanted}")
                body = program.packet(wanted)
                if body is not None:
                    radio.wmb_packet(wanted, body)
                    sent += 1
                    emit(f"sent {wanted} ({len(body)} bytes)")
                    if sent % 25 == 0:
                        print(f"  {sent} packets sent to the board (the DS asked for {wanted})")
            while (event := radio.wmb_event(0)) is not None:
                state = event["state"]
                emit(f"state {STATE_NAMES.get(state, state)} packet={event['packet']} "
                     f"total={event['total']}")
                if state != last_state:
                    print(f"  {STATE_NAMES.get(state, state)}"
                          + (f" ({event['packet']}/{event['total']})" if state == 4 else ""))
                    last_state = state
                if state == 6:
                    done = True
                    break
        emit(f"done={done} sent={sent}")
        if done:
            print("the DS has the program")
        else:
            print(f"stopped hosting after {seconds:.0f} s ({sent} packets sent)")
        return 0
    except RuntimeError as exc:
        emit(f"error: {exc}")
        print(f"error: {exc}")
        return 1
    finally:
        if started:
            try:
                radio.wmb_stop()
                emit("stop")
            except Exception:
                pass
        radio.close()
        if log:
            log.close()
