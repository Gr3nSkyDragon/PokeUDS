"""Host the DS Download Station from PokeUDS through the board's NiFi host mode.

The board (firmware 2.1 with ``UDS_HELLO_FEATURE_NIFI_HOST``) is the radio: its hardware owns the
BSSID, answers the DS's 802.11 ACKs, beacons nothing of its own, and sends one Command and its MP ACK
at a time (``NIFI_CMD``) while it reports every frame it hears (``NIFI_RX``). PokeUDS builds every
Command from the learned station program and paces the transfer from the DS's replies, which is what
melonDS's bridge does with the same firmware -- and the only way the Download Station client's
replies can be answered in time.

The station's own opening and the two-stage download are replayed as captured:

- **Stage 1**: after the association, eight ``0x11 01`` start bodies, one ``0x11 00`` idle, three
  ``0x11 03`` RSA bodies and an idle command; then the numbered ``0x11 04`` data packets (0..1159),
  each one sent when the client's ``04 81 09`` reply names it; then the ``0x11 05`` final body until
  the client's ``04 81 0B``.
- The DS reboots into the downloaded station client and joins again. **Stage 2** repeats an opening
  (``0x11 01``/``0x11 00``/RSA), then the client asks for its menu with a ``04 8D`` request: the
  station answers with a ``0x1D`` body, the client confirms (``04 8E``), and the ``0x1E`` menu frames
  follow; the demo request (``04 8D`` with the demo's id) leads to the ``0x1F`` demo frames.

Every Command is one exchange: the board sends it, acknowledges the DS's reply a fixed 20 us after the
station's own reply time, and reports whether a reply was heard. Stage 1 keeps the station's 262 us
reply time (the capture's own); stage 2 raises it to 502 us, the window the real host's 802.11 duration
0x0200 gives, for its 36-byte replies. In stage 2 the ACK is handed to the radio with the Command
(``NIFI_ACK_WITH_CMD``), because the downloaded HaxxStation client takes a reply-driven ACK for a
missing one and repeats ``04 8d demomenu`` forever -- the stall melonDS reached before that change.

Stage 2's delivery mirrors a working from-scratch sender (DSPlayGBA's ``download_play.c``): the menu's
``0x1D`` size answer is resent until the client confirms it with a ``0x8E`` (it keeps asking until then),
each menu/demo packet advances only once the client has answered it -- the first packet and the
``0xFFFF``/``0xFFFE`` end marker several times, the rest twice -- and a delivered menu is never replayed,
since the client drops the sequence numbers it has already seen (replaying them is the "looking for
software" loop). Stage 1's opening, data and final exchanges are unchanged. See ``docs/wmb.md``.
"""

from __future__ import annotations

import queue
import struct
import threading
import time
from pathlib import Path

from ... import util
from . import station, union

CMD_NIFI_HOST = 0x21
CMD_NIFI_CMD = 0x23
CMD_STOP = 0x03
EVT_NIFI_RX = 0xA0
EVT_NIFI_TX = 0xA1
FEATURE_NIFI_HOST = 1 << 4

RATE_1M = 2                 # 500 kbit/s units: the DS authenticates and associates at 1 Mbit/s
RATE_2M = 4
ACK_MODE_REPLY = 2
ACK_MODE_FIXED = 1
ACK_MODE_OPTIMISTIC = 0x80
ACK_MODE_WITH_CMD = 0x40
ACK_DELAY_US = 2000
ACK_COUNT = 0x000A          # melonDS's working Download Play run: 100 us, so the client stays awake
CMD_MIN_GAP = 0.0035        # a retail DS answered 3% of CMDs under 3.25 ms after the previous one, 85-97% at 3.5 ms+
REPLY_WAIT = 0.0025         # with no reply, send the next Command after this instead of waiting for the report
STAGE2_REPLY_GAP = 0.0045   # and after its reply, all of them at 4.5 ms+ (melonDS's Stage2ReplyGapUs)
BEACON_TSF_LEAD_US = 5000   # melonDS's beacon clock sends each slot's TSF ~5 ms before the beacon goes out
ASSOC_QUIET = 0.100         # no beacon this soon after an association response (melonDS's AssocQuietMs)
DEFAULT_REPLY_TIME_US = 502
BEACON_LEAD_US = 936        # a real host's beacon carries a TSF this far before a TBTT
BEACON_INTERVAL_TU = 200
CMD_TIMEOUT = 0.05
RETRY_QUIET = 0.02
FRAME_WAIT = 0.010
OPENING_DELAY = 0.040      # a retail station's first Command came 40.6 ms after its association
OPENING_BURST = False      # send the opening as a burst (the capture's 13 Commands ~3 ms apart);
                           # test18 did and the DS answered nothing, so the per-reply path is the default
OPENING_GAP = 0.001

# Stage 2 (Download Station) delivery, ported from a working from-scratch sender (DSPlayGBA's
# download_play.c, the FIX94-derived flow). Its lessons, all stage-2 only:
#  - A frame counts as delivered only once the client has answered it; each one is resent an answered
#    number of times (the first packet and the end marker most, since they carry the header and the
#    termination), instead of advancing on a single reply.
#  - The menu's 0x1D answer (its size) is resent until the client confirms it with a 0x8E; the client
#    repeats its 0x8D request forever until that lands -- the "looking for software" stall.
#  - A delivered menu is never replayed: its sequence numbers are ones the client has already seen and
#    now drops, so a restart with them loops. Only start over after a long stall.
ANSWER_CONFIRM_SENDS = 32   # resend the 0x1D menu/demo answer until confirmed, up to this many answered sends
FRAME_SENDS_KEY = 32        # answered resends of the first packet and the end marker
FRAME_SENDS = 2             # answered resends of every other menu/demo packet
STREAM_RESTART_STALL = 5.0  # only replay a delivered menu after this long stalled

DATA_TYPE = 0x11
MENU_TYPE = station.MENU_TYPE
DEMO_TYPE = station.DEMO_TYPE
REQUEST_KINDS = (0x8D, 0x8E)


def _seq(body: bytes) -> int:
    return struct.unpack_from("<H", body, 6)[0] if len(body) >= 8 else -1


def _is_data(body: bytes) -> bool:
    return len(body) >= 11 and body[5] == DATA_TYPE and _seq(body) == 4


def _uniq(bodies) -> list[bytes]:
    seen, out = set(), []
    for body in bodies:
        if body not in seen:
            seen.add(body)
            out.append(body)
    return out


def _set_tim(frame: bytes, client: bool) -> bytes:
    """Set or clear the client's AID bit in a beacon's TIM element.

    A DS in power save reads the TIM to know whether the host has traffic for it; the captured
    station's TIM says "nothing", and a client told that may sleep between beacons -- through every
    Command the host sends, which is what the logs show. While a DS is joined, its AID bit (AID 1,
    bit 1 of the partial virtual bitmap) says there is traffic, so it stays up for the Commands."""
    out = bytearray(frame)
    offset = 36
    while offset + 2 <= len(out):
        tag, length = out[offset], out[offset + 1]
        if offset + 2 + length > len(out):
            break
        if tag == 0x05 and length >= 4:                 # TIM
            bitmap = offset + 2 + 3                     # after count, period, bitmap control
            if bitmap < len(out):
                out[bitmap] = (out[bitmap] | 0x02) if client else (out[bitmap] & ~0x02)
            break
        offset += 2 + length
    return bytes(out)


def beacon_templates(program: station.StationProgram) -> list[bytes]:
    """The station's beacons, one per advertisement snippet 0..9.

    A capture holds every beacon it heard, so ``program.beacons`` repeats the same ten snippets
    hundreds of times. Cycling that list would show the DS each snippet only every few minutes; the
    real host sends 0..9 in order, so this keeps one template per snippet (preferring the 208 TU
    beacons, the interval the station on channel 13 used)."""
    from . import wmb

    by_number: dict[int, bytes] = {}
    for beacon in program.beacons:
        advert = wmb.beacon_advert(beacon)
        if advert is None:
            continue
        _data, number, _game_id, _stream = advert
        if number not in by_number or _interval_of(beacon) == 208:
            by_number[number] = beacon
    if len(by_number) == 10:
        return [by_number[number] for number in range(10)]
    # No parseable advertisement (another station layout): keep one of each distinct set of tags.
    return _uniq(program.beacons)


def _interval_of(beacon: bytes) -> int:
    return struct.unpack_from("<H", beacon, 32)[0] if len(beacon) >= 34 else 0


def split(program: station.StationProgram):
    """(stage-1 opening, data bodies by packet number, final body, stage-2 opening)."""
    handshake = list(program.handshake)
    data = {}
    for body in handshake:
        if _is_data(body):
            data.setdefault(struct.unpack_from("<H", body, 9)[0], body)
    first = next((i for i, body in enumerate(handshake) if _is_data(body)), len(handshake))
    last = max((i for i, body in enumerate(handshake) if _is_data(body)), default=-1)
    opening = handshake[:first]
    tail = _uniq(handshake[last + 1:]) if last >= 0 else []
    final = next((body for body in tail if _seq(body) == 5), None)
    opening2 = [body for body in tail if _seq(body) != 5]
    if final is None:
        final = next((body for body in handshake if _seq(body) == 5), None)
    if not opening2:
        opening2 = opening
    return opening, data, final, opening2


def _reply_type(mpdu: bytes) -> int | None:
    body = mpdu[24:]
    return body[2] if len(body) > 2 else None


def _request(mpdu: bytes) -> tuple[int, str] | None:
    """The client's request (its 0x04 8D/8E body), or None for another frame."""
    body = mpdu[24:]
    if len(body) < 4 or body[0] != 0x04 or body[1] not in REQUEST_KINDS:
        return None
    raw = body[2:10].split(b"\x00", 1)[0]
    if not raw or not all(32 <= byte < 127 for byte in raw):
        return None
    return body[1], raw.decode("ascii")


def _is_confirm(mpdu: bytes) -> bool:
    """The client's 0x8E, its acceptance of the station's 0x1D answer (whatever payload it carries)."""
    body = mpdu[24:]
    return len(body) >= 2 and body[0] == 0x04 and body[1] == 0x8E


class Log:
    """A run's record: one line per send, reply, join and phase."""

    def __init__(self, path: str | Path) -> None:
        self.path = Path(path)
        self._file = self.path.open("w", encoding="utf-8")
        self._start = time.perf_counter()
        self._lock = threading.Lock()

    def line(self, text: str) -> None:
        with self._lock:
            self._file.write(f"{time.perf_counter() - self._start:10.4f} {text}\n")
            self._file.flush()

    def close(self) -> None:
        self._file.close()


class Pcap:
    """The run's frames in the bridge's pcap layout (802.11, no FCS): every Command and beacon
    PokeUDS sent, and every frame the board heard. Read it next to ``timed2.wmbcap`` or a melonDS
    ``nifi-logs`` pcap with ``scripts/compare_station_pcap.py``."""

    def __init__(self, path: str | Path) -> None:
        self.path = Path(path)
        self._file = self.path.open("wb")
        self._file.write(struct.pack("<IHHiIII", 0xA1B2C3D4, 2, 4, 0, 0, 65535, 105))
        self._lock = threading.Lock()

    def frame(self, mpdu: bytes) -> None:
        now = time.time()
        with self._lock:
            self._file.write(struct.pack("<IIII", int(now), int(now % 1 * 1e6), len(mpdu), len(mpdu)) + bytes(mpdu))
            self._file.flush()

    def close(self) -> None:
        self._file.close()


class Host:
    """The Download Station on the board, and the two-stage download for the DS that joins."""

    def __init__(self, radio, program: station.StationProgram, *, channel: int | None = None,
                 reply_time: int = DEFAULT_REPLY_TIME_US, on_event=None, log: Log | None = None,
                 pcap: Pcap | None = None) -> None:
        self.radio, self.program = radio, program
        self.pcap = pcap
        self.ds_mac: bytes | None = None
        self.channel = channel or program.channel or 13
        self.reply_time = reply_time
        self.log = log
        self.on_event = on_event or (lambda kind, detail=None: None)
        self.mac = util.random_mac()
        self.beacons = beacon_templates(program)
        interval = 0
        if self.beacons:
            interval = struct.unpack_from("<H", self.beacons[0], 32)[0]
        self.interval_tu = interval or BEACON_INTERVAL_TU
        self.interval_us = self.interval_tu * 1024
        self.opening1, self.data, self.final, self.opening2 = split(program)
        self.answers = list(program.answers)
        # The station's own ACK bodies, in order (a 16-bit count in the first two bytes). A fixed one
        # had the DS answer once or twice and then stop; the capture's change every exchange.
        self.acks = [struct.unpack_from("<H", ack, 0)[0] for ack in program.handshake_acks
                     if len(ack) >= 2] or [ACK_COUNT]
        self._ack_i = 0
        self.idle = self.opening2[-1] if self.opening2 else (self.opening1[-1] if self.opening1 else station.FINISH)
        self._next = 0
        self._next_lock = threading.Lock()
        self._inbox: queue.Queue = queue.Queue(maxsize=4096)
        self._stop = threading.Event()
        self._thread: threading.Thread | None = None
        self._beacon_thread: threading.Thread | None = None
        self._dispatch = None
        self.phase = "idle"
        self.joined: bytes | None = None
        self.joins = 0
        self.stage1_done = False
        self.prelude_i = 0
        self.next_packet = 0
        self.stream: list[bytes] = []
        self.stream_i = 0
        self.pending = ""
        # Stage 2 delivery state (see the module constants). menu_done guards against replaying a
        # delivered menu with sequence numbers the client has already dropped.
        self.menu_done = False
        self._menu_done_at = 0.0
        self._answer_sends = 0
        self._frame_sends = 0
        self._opening_at = 0.0
        self._last_cmd_at = 0.0
        self._last_reply_at = 0.0
        self._assoc_at = 0.0
        self.sent = 0
        self.replies = 0
        self.beacons_sent = 0

    # -- lifecycle ------------------------------------------------------------------------------

    def start(self) -> None:
        radio = self.radio
        if radio.serial is None:
            radio.open()
        if not radio.features & FEATURE_NIFI_HOST:
            raise RuntimeError(f"the board's firmware ({radio.firmware}) has no DS host mode: install the "
                               f"2.1 DS host image (firmware/esp32-uds-bridge-2.1-uds-esp32s3.bin)")
        self._dispatch = radio._dispatch
        radio._dispatch = self._intercept
        result = union._command(radio, CMD_NIFI_HOST,
                                bytes([self.channel, 0]) + self.mac + struct.pack("<H", self.interval_tu))
        if result != 0:
            radio._dispatch = self._dispatch
            raise RuntimeError(f"the board refused DS host mode ({result})")
        radio.set_beacon(None)          # the beacons come from here, one per interval
        self._beacon_thread = threading.Thread(target=self._beacons, name="station-beacons", daemon=True)
        self._beacon_thread.start()
        self._thread = threading.Thread(target=self._run, name="station-host", daemon=True)
        self._thread.start()
        self._say(f"hosting as {self.mac.hex(':')} on channel {self.channel}, beacon every "
                  f"{self.interval_tu} TU; {len(self.data)} data packets, {len(self.program.menu)} menu and "
                  f"{len(self.program.demo)} demo frames")

    def stop(self) -> None:
        self._stop.set()
        for thread in (self._thread, self._beacon_thread):
            if thread:
                thread.join(2)
        try:
            self.radio.set_beacon(None)
            self.radio._command(CMD_STOP)
        except Exception:
            pass
        if self._dispatch is not None:
            self.radio._dispatch = self._dispatch

    def wait(self, seconds: float | None = None) -> bool:
        return self._stop.wait(seconds)

    def _say(self, text: str) -> None:
        print(text, flush=True)

    def _event(self, kind: str, detail=None) -> None:
        if self.log:
            self.log.line(f"event {kind}" + (f": {detail}" if detail is not None else ""))
        self.on_event(kind, detail)

    def _next_seq(self) -> int:
        with self._next_lock:
            self._next = (self._next + 1) & 0x0FFF
            return self._next

    # -- the reader thread ----------------------------------------------------------------------

    def _intercept(self, frame) -> None:
        if frame.type == EVT_NIFI_TX:
            payload = frame.payload
            if len(payload) >= 18:
                kind, result, seq, _queued, done, reply_us = struct.unpack_from("<BBHIII", payload, 0)
                if kind == 1:                      # the CMD's report; the ACK's says nothing new
                    self._put(("tx", seq, result, reply_us, done))
            return
        if frame.type != EVT_NIFI_RX:
            self._dispatch(frame)
            return
        payload = frame.payload
        if len(payload) < 16 + 24:
            return
        mpdu = payload[16:-4] if payload[3] & 0x02 else payload[16:]
        if len(mpdu) >= 24:
            self._record_rx(mpdu)
            self._put(("rx", mpdu))

    def _record_tx(self, mpdu: bytes) -> None:
        if self.pcap:
            self.pcap.frame(mpdu)

    def _record_rx(self, mpdu: bytes) -> None:
        """Every frame the board heard goes in the pcap; the text log keeps the ones addressed to us."""
        if self.pcap:
            self.pcap.frame(mpdu)
        if not self.log:
            return
        fc = struct.unpack_from("<H", mpdu, 0)[0]
        a1, a2, a3 = mpdu[4:10], mpdu[10:16], mpdu[16:22]
        if not (a1 == self.mac or a2 == self.ds_mac or a3 == station.REPLY_DA):
            return
        if (fc >> 2) & 3 == 0 and ((fc >> 4) & 0xF) == 8 and a1 == b"\xff" * 6:
            return                                  # another access point's beacon
        self.log.line(f"air len={len(mpdu)} fc={fc:04x} a1={a1.hex(':')} a2={a2.hex(':')} "
                      f"a3={a3.hex(':')} body={mpdu[24:40].hex()}")

    def _put(self, item) -> None:
        try:
            self._inbox.put_nowait(item)
        except queue.Full:
            pass

    # -- beacons ---------------------------------------------------------------------------------

    def _beacons(self) -> None:
        if not self.beacons:
            return
        interval = self.interval_us / 1e6
        epoch, k = time.perf_counter(), 0
        while not self._stop.is_set():
            k += 1
            due = epoch + k * interval
            while (left := due - time.perf_counter()) > 0.002:
                time.sleep(min(left - 0.002, 0.1))
            while time.perf_counter() < due:
                pass
            now = time.perf_counter()
            if now - due > interval:
                k = int((now - epoch) / interval)
                continue
            if self._assoc_at and now - self._assoc_at < ASSOC_QUIET:
                continue                      # the DS is still opening; a beacon now can break it
            # The slot's TSF, ~5 ms before the beacon goes out, as the bridge's beacon clock has it:
            # a joined DS sleeps until the next beacon its TSF predicts.
            tsf = int((now - epoch) * 1e6) - BEACON_TSF_LEAD_US
            frame = station.captured_beacon(self.beacons[k % len(self.beacons)], self.mac,
                                            self._next_seq(), tsf, self.channel)
            frame = _set_tim(frame, self.joined is not None)
            try:
                self.radio.send_at(frame, RATE_2M)
            except Exception:
                return
            self._record_tx(frame)
            self.beacons_sent += 1
            if self.log and (self.beacons_sent <= 3 or self.beacons_sent % 50 == 0):
                self.log.line(f"beacon {self.beacons_sent} tsf={tsf}")

    # -- exchanges -------------------------------------------------------------------------------

    def _cmd_body(self, body: bytes, stage2: bool = False) -> bytes:
        # The real host's Command duration (0x0200) gives the DS a 502 us reply window; the board's
        # radio does not carry that field, so the body's reply time carries it. melonDS's working run
        # raised every Command this way; with the beacon's TIM bit now keeping the DS awake, its body
        # replies (34 bytes) have the room they need.
        if len(body) >= 2 and self.reply_time:
            body = struct.pack("<H", self.reply_time) + body[2:]
        return body

    def _exchange(self, body: bytes, timeout: float = CMD_TIMEOUT, stage2: bool | None = None,
                  wait: bool = True):
        """Send one Command and return as soon as the DS's reply is heard.

        The next Command must follow the reply within a few milliseconds, as the station's do (the
        opening's Commands are ~3 ms apart, the data's ~7), so this returns on the reply's own event
        rather than waiting for the board's transmit-done report: the board has already queued its ACK
        and the next NIFI_CMD goes out after it."""
        if stage2 is None:
            stage2 = self.stage1_done
        self._drain_now()
        self._pace(stage2)
        patched = self._cmd_body(body, stage2)
        frame = station.host_mpdu(patched, self.mac, self._next_seq())
        seq = struct.unpack_from("<H", frame, 22)[0] >> 4
        reply_time = struct.unpack_from("<H", patched, 0)[0] if len(patched) >= 2 else ACK_DELAY_US
        if stage2:
            # melonDS's Stage2AckWithCmd: the ACK goes to the radio with the Command, so it leaves as
            # soon as the channel is free after the replies. The downloaded HaxxStation client takes a
            # reply-driven ACK for a missing one and repeats its request; this is what fixed that loop.
            mode = ACK_MODE_REPLY | ACK_MODE_OPTIMISTIC | ACK_MODE_WITH_CMD
            delay = 0
        else:
            mode = ACK_MODE_REPLY
            delay = ACK_DELAY_US
        ack_count = ACK_COUNT
        self._ack_i += 1
        self.radio._send(CMD_NIFI_CMD, struct.pack("<BHH", mode, delay, ack_count) + frame)
        self.sent += 1
        self._last_cmd_at = time.monotonic()
        self._record_tx(frame)
        if self.log:
            self.log.line(f"tx seq={seq} len={len(frame)} type={body[5]:02x} bodyseq={_seq(body)} "
                          f"ack={ack_count:04x}")
        replies: list[bytes] = []
        report = None
        if not wait:
            return replies, report               # a burst send: the replies are drained by the caller
        deadline = time.monotonic() + timeout
        reply_deadline = time.monotonic() + REPLY_WAIT
        while True:
            now = time.monotonic()
            left = min(deadline, reply_deadline) - now
            if left <= 0:
                break
            try:
                item = self._inbox.get(timeout=left)
            except queue.Empty:
                break
            if item[0] == "tx":
                if item[1] == seq:
                    report = item
                    # The reply's event can trail the report: give it a moment.
                    replies.extend(self._collect(FRAME_WAIT))
                    break
                continue
            if item[0] != "rx":
                continue
            seen = self._observe(item[1])
            if seen:
                replies.extend(seen)
                replies.extend(self._collect(0.0005))
                break
        if replies:
            first = replies[0]
            fc = struct.unpack_from("<H", first, 0)[0]
            self._log(f"  seq {seq}: reply len={len(first)} fc={fc:04x} body={first[24:40].hex()}"
                      + (f" (+{len(replies) - 1})" if len(replies) > 1 else "")
                      + (f"; CMD done {report[4]} us after queued" if report else ""))
        else:
            self._log(f"  seq {seq}: no reply" + (f" (result {report[2]}, CMD done {report[4]} us after queued)"
                                                  if report else " (no report)"))
        return replies, report

    def _pace(self, stage2: bool) -> None:
        """Hold the next Command back the few milliseconds a retail DS needs (see the constants)."""
        now = time.monotonic()
        wait = 0.0
        if self._last_cmd_at:
            wait = max(wait, self._last_cmd_at + CMD_MIN_GAP - now)
        if stage2 and self._last_reply_at:
            wait = max(wait, self._last_reply_at + STAGE2_REPLY_GAP - now)
        if wait > 0:
            time.sleep(wait)

    def _ack_units(self, stage2: bool) -> int:
        """The MP ACK's count: how long, in 10 us units, the client should sleep until our next Command.

        It has to match our own cadence, not the station's: the capture's ACK counts are 0.1-0.65 ms,
        which told this DS to expect the next Command within a millisecond. Ours comes 3.5 ms later
        (the USB round trip), so the DS woke, found nothing, and dozed until the next beacon -- one
        answered Command per beacon, which is exactly what the logs show."""
        gap_us = (STAGE2_REPLY_GAP if stage2 else CMD_MIN_GAP) * 1e6 + 200
        return min(int(gap_us / 10), 0xFFFF)

    def _collect(self, timeout: float) -> list[bytes]:
        """Frames already heard for this exchange (the reply's event can trail its report)."""
        replies: list[bytes] = []
        deadline = time.monotonic() + timeout
        while True:
            left = deadline - time.monotonic()
            if left <= 0:
                return replies
            try:
                item = self._inbox.get(timeout=left)
            except queue.Empty:
                return replies
            if item[0] == "rx":
                replies.extend(self._observe(item[1]))

    def _drain_now(self) -> list[bytes]:
        replies: list[bytes] = []
        for _ in range(128):
            try:
                item = self._inbox.get_nowait()
            except queue.Empty:
                return replies
            if item[0] == "rx":
                replies.extend(self._observe(item[1]))
        return replies

    def _observe(self, mpdu: bytes) -> list[bytes]:
        fc = struct.unpack_from("<H", mpdu, 0)[0]
        kind, sub = (fc >> 2) & 3, (fc >> 4) & 0xF
        if kind == 0:
            if sub in (0, 11) and (mpdu[4:10] == self.mac or mpdu[16:22] == self.mac):
                self._management(sub, mpdu)
            elif sub == 12 and mpdu[4:10] == self.mac:
                self._left(mpdu)
            return []
        if kind == 2 and len(mpdu) >= 24 and (mpdu[4:10] == self.mac or mpdu[16:22] == station.REPLY_DA):
            # A reply, including the bare null frame (24 bytes, no body) a DS answers the opening with.
            self.replies += 1
            self._last_reply_at = time.monotonic()
            if self.log:
                self.log.line(f"rx len={len(mpdu)} fc={fc:04x} a1={mpdu[4:10].hex(':')} "
                              f"a3={mpdu[16:22].hex(':')} body={mpdu[24:36].hex()}")
            return [mpdu]
        return []

    def _management(self, sub: int, mpdu: bytes) -> None:
        client = mpdu[10:16]
        if sub == 11:
            self.radio.send_at(station.auth_response(client, self.mac, self._next_seq()), RATE_1M)
            self._log(f"auth request from {client.hex(':')}: answered at 1 Mbit/s")
        else:
            self.radio.send_at(station.assoc_response(client, self.mac, self._next_seq()), RATE_1M)
            self._log(f"association request from {client.hex(':')}: answered at 1 Mbit/s")
            self._joined(client)

    def _joined(self, client: bytes) -> None:
        self.joined = client
        self.ds_mac = client
        self.joins += 1
        self.prelude_i = 0
        self.next_packet = 0
        # A fresh join is a clean stage-2 session: the client has forgotten what it was sent, so the
        # menu may be delivered again from the start.
        self.menu_done = False
        self._menu_done_at = 0.0
        self._answer_sends = 0
        self._frame_sends = 0
        self.pending = ""
        self.phase = "opening2" if self.stage1_done else "opening1"
        # A retail station's first 0x11 came 40.6 ms after its association response; the DS's WMB
        # layer is not ready before that.
        self._opening_at = time.monotonic() + OPENING_DELAY
        self._assoc_at = time.monotonic()
        which = "station client's opening" if self.stage1_done else "opening"
        self._say(f"a DS joined ({client.hex(':')}); sending the {which}")
        self._event("joined", client.hex(":"))

    def _left(self, mpdu: bytes) -> None:
        if self.joined is None:
            return
        reason = struct.unpack_from("<H", mpdu, 24)[0] if len(mpdu) >= 26 else -1
        self._log(f"the DS left (reason {reason})")
        self.joined = None
        self.phase = "idle"
        if self.stage1_done and self.stream_i > 0:
            self._event("done", None)
        self._say(f"the DS left (reason {reason})")

    # -- the download ----------------------------------------------------------------------------

    def _run(self) -> None:
        try:
            self._loop()
        except Exception:                    # never die silently: the DS would wait forever
            import traceback

            text = traceback.format_exc()
            self._log(f"host thread stopped:\n{text}")
            print(f"the station host stopped on an error:\n{text}", flush=True)
            self._event("error", text.splitlines()[-1] if text else "")
            self._stop.set()

    def _loop(self) -> None:
        while not self._stop.is_set():
            if self.joined is None:
                self._drain_now()          # authentication and association arrive here
                time.sleep(0.005)
                continue
            phase = self.phase
            if phase in ("opening1", "opening2"):
                self._opening()
            elif phase == "data":
                self._data()
            elif phase == "final":
                self._final()
            elif phase == "wait":
                self._wait_request()
            elif phase == "answer":
                self._answer()
            elif phase in ("menu", "demo"):
                self._stream_frame()
            elif phase == "finish":
                self._finish()
            else:
                self._drain_now()          # a leave, or the next join, while nothing is being sent
                time.sleep(0.01)

    def _opening(self) -> None:
        bodies = self.opening1 if self.phase == "opening1" else self.opening2
        if self.prelude_i == 0 and time.monotonic() < self._opening_at:
            time.sleep(min(0.01, self._opening_at - time.monotonic()))
            return
        if self.prelude_i >= len(bodies):
            self.phase = "data" if self.phase == "opening1" else "wait"
            return
        # The station sends its opening as a burst: the capture's 13 Commands went out ~3 ms apart and
        # the DS's third start (the first addressed to its AID) is answered with the first name chunk.
        # Waiting for each reply and the board's report spread ours over 20-40 ms and the DS answered
        # idle then dozed; but the burst (test18) got no replies at all, so it is off by default.
        if OPENING_BURST:
            while self.prelude_i < len(bodies) and self.joined is not None:
                self._exchange(bodies[self.prelude_i], wait=False)
                self.prelude_i += 1
                time.sleep(OPENING_GAP)
                replies = self._drain_now()
                if replies and self._scan(replies):
                    return
            if self.joined is None:
                return
            self.phase = "data" if self.phase == "opening1" else "wait"
            self._log(f"opening done -> {self.phase}")
            return
        replies, _report = self._exchange(bodies[self.prelude_i])
        if self._scan(replies):
            return
        if replies:
            self.prelude_i += 1
            if self.prelude_i >= len(bodies):
                self.phase = "data" if self.phase == "opening1" else "wait"
                self._log(f"opening done -> {self.phase}")
        else:
            time.sleep(0.0005)              # no reply: the next Command follows in a few ms

    def _data(self) -> None:
        body = self.data.get(self.next_packet)
        if body is None:
            self.phase = "final"
            return
        replies, _report = self._exchange(body)
        if self._scan(replies):
            return
        wanted = None
        for mpdu in replies:
            kind = _reply_type(mpdu)
            if kind == 9 and len(mpdu) >= 24 + 5:
                wanted = struct.unpack_from("<H", mpdu, 27)[0]
            elif kind in (0x0A, 0x0B):
                self.phase = "final"
                return
        if wanted is None:
            time.sleep(0.004)
            return
        if wanted != self.next_packet and self.next_packet % 25 == 0:
            self._log(f"data: the DS wants {wanted} (sent {self.next_packet})")
        self.next_packet = wanted
        if self.next_packet >= len(self.data) or self.next_packet >= self.program_total():
            self.phase = "final"

    def program_total(self) -> int:
        return max(self.data) + 1 if self.data else 0

    def _final(self) -> None:
        replies, _report = self._exchange(self.final)
        if any(_reply_type(mpdu) == 0x0B for mpdu in replies):
            self.stage1_done = True
            self.phase = "idle"
            self._say("stage 1 complete: the DS has the station client and is rebooting into it")
            self._event("stage1-done", None)
        else:
            time.sleep(0.01)

    def _wait_request(self) -> None:
        replies, _report = self._exchange(self.idle)
        if self._scan(replies):
            return
        time.sleep(0.01 if not replies else 0.002)

    def _scan(self, replies: list[bytes]) -> bool:
        """Act on a client request in ``replies``; true when it changed phase (to answer or a stream).

        A 0x8D asks for the menu or a demo: the station answers it (the ``answer`` phase) until the
        client confirms with a 0x8E. A delivered menu is not resent (fix: the client drops its seen
        sequence numbers, so a replay loops) unless the client is still asking long after a stall."""
        for mpdu in replies:
            if _is_confirm(mpdu) and self.pending:
                self._start(self.pending)
                return True
            found = _request(mpdu)
            if found is None:
                continue
            kind, what = found
            menu = "menu" in what.lower()
            self._log(f"request {kind:02x} {what!r}")
            self._event("request", what)
            if kind != 0x8D:
                continue
            want = "menu" if menu else "demo"
            if want == "menu" and self.menu_done:
                if not self._menu_done_at or time.monotonic() - self._menu_done_at < STREAM_RESTART_STALL:
                    continue                      # already delivered; replaying its numbers would loop
                self.menu_done = False
                self._log("menu re-requested long after a stall: sending it again")
            self.pending = want
            self._answer_sends = 0
            self.phase = "answer"
            return True
        return False

    def _answer(self) -> None:
        """Resend the station's 0x1D answer (the menu or demo size) until the client confirms it with a
        0x8E, counting only answered sends. The client repeats its 0x8D request until this lands -- the
        "looking for software" stall the from-scratch sender traced to an unconfirmed size."""
        if not self.answers:
            self._start(self.pending)
            return
        menu = self.pending == "menu"
        answer = self.answers[0] if menu else (self.answers[1] if len(self.answers) > 1 else self.answers[0])
        replies, _report = self._exchange(answer)
        if any(_is_confirm(mpdu) for mpdu in replies):
            self._log(f"{self.pending} size confirmed after {self._answer_sends} answered sends")
            self._start(self.pending)
            return
        if replies:
            self._answer_sends += 1
        if self._answer_sends >= ANSWER_CONFIRM_SENDS:
            self._log(f"{self.pending} size unconfirmed after {self._answer_sends} sends; sending the data anyway")
            self._start(self.pending)
            return
        if not replies:
            time.sleep(0.004)

    def _start(self, kind: str) -> None:
        self.stream = list(self.program.menu if kind == "menu" else self.program.demo)
        self.stream_i = 0
        self._frame_sends = 0
        self.phase = kind
        if not self.stream:
            self.phase = "finish"
            return
        self._say(f"the DS asked for the {kind}: sending {len(self.stream)} frames")
        self._event(kind, len(self.stream))

    def _stream_frame(self) -> None:
        """Send the current menu/demo packet, advancing only once the client has answered it ``needed``
        times (most for the first packet and the end marker). The end marker (0xFFFF/0xFFFE) is part of
        the captured stream, so a confirmed send of it tells the client the message is complete."""
        if self.stream_i >= len(self.stream):
            if self.phase == "menu":
                self.menu_done = True
                self._menu_done_at = time.monotonic()
                self.pending = ""
                self.phase = "wait"
                self._say("the menu is sent; waiting for the DS to pick a demo")
            else:
                self.phase = "finish"
                self._say("the demo is sent; waiting for the DS to boot it")
            return
        body = self.stream[self.stream_i]
        frame = station.parse_host_frame_from_body(body)
        seq = frame.seq if frame else -1
        key = self.stream_i == 0 or seq in (station.MENU_END, station.DEMO_END)
        needed = FRAME_SENDS_KEY if key else FRAME_SENDS
        replies, _report = self._exchange(body)
        if replies:
            self._frame_sends += 1
            if self._frame_sends >= needed:
                self._frame_sends = 0
                self.stream_i += 1
                if self.stream_i % 200 == 0:
                    self._log(f"{self.phase}: {self.stream_i}/{len(self.stream)}")
        else:
            time.sleep(0.004)

    def _finish(self) -> None:
        replies, _report = self._exchange(station.FINISH)
        if not replies:
            time.sleep(0.02)
        return

    def _log(self, text: str) -> None:
        if self.log:
            self.log.line(text)


def reset_board(port: str, settle: float = 2.0) -> None:
    """Hard-reset the board (its EN pin), as unplugging it would.

    A firmware session that ended badly can leave the radio unable to join again until the chip
    restarts (the handbook's "replug the board"), so a new broadcast starts from a clean chip."""
    import serial

    with serial.Serial(port, 115200, timeout=0.2) as link:
        link.setDTR(False)         # GPIO0 high: normal boot, not the ROM loader
        link.setRTS(True)          # EN low: reset
        time.sleep(0.25)
        link.setRTS(False)
        time.sleep(0.15)
    time.sleep(settle)


def send(program_path: str, radio_spec: str = "esp32", seconds: float = 600.0,
         log_path: str | None = None, reset: bool = True, pcap_path: str | None = None,
         channel: int | None = None) -> int:
    """Load a station program and host it from the board until ``seconds`` pass."""
    from ...radio import open_radio

    try:
        program = station.StationProgram.load(program_path)
    except (ValueError, OSError) as exc:
        print(f"error: {exc}")
        return 1
    log = Log(log_path) if log_path else None
    pcap = Pcap(pcap_path) if pcap_path else None
    if log:
        print(f"logging the station host to {log.path}; every send and reply is timestamped")
    if pcap:
        print(f"writing the run's frames to {pcap.path} (802.11; read it with "
              "scripts/compare_station_pcap.py)")
    if reset:
        port = radio_spec.split(":", 1)[1] if ":" in radio_spec else None
        if not port:
            from ...radio.esp32 import find_port
            port = find_port()
        if port:
            try:
                print(f"resetting the board on {port}", flush=True)
                reset_board(port)
            except Exception as exc:
                print(f"warning: could not reset the board on {port}: {exc}")
        else:
            print("warning: no board port to reset; unplug and replug it if the join fails")
    try:
        radio = open_radio(radio_spec)
    except (RuntimeError, OSError) as exc:
        print(f"error: {exc}")
        if log:
            log.close()
        if pcap:
            pcap.close()
        return 1

    def event(kind: str, detail=None) -> None:
        if kind == "joined":
            print(f"  DS {detail} joined", flush=True)
        elif kind == "stage1-done":
            print("  stage 1 done; waiting for the DS to rejoin with the station client", flush=True)

    host = Host(radio, program, channel=channel, on_event=event, log=log, pcap=pcap)
    try:
        host.start()
    except (RuntimeError, TimeoutError) as exc:
        print(f"error: {exc}")
        radio.close()
        if log:
            log.close()
        if pcap:
            pcap.close()
        return 1
    print(f"{radio.describe()}: the station {program.title or ''} is on channel {host.channel} as "
          f"{host.mac.hex(':')}. On the DS: Download Play, then pick the station.", flush=True)
    try:
        host.wait(seconds)
    except KeyboardInterrupt:
        pass
    finally:
        host.stop()
        summary = (f"sent {host.sent} Commands, heard {host.replies} replies, {host.beacons_sent} beacons, "
                   f"{host.joins} join(s)")
        if log:
            log.line(summary)
            log.close()
        if pcap:
            pcap.close()
        print(summary + (f"; log {log.path}" if log else "") + (f", pcap {pcap.path}" if pcap else ""))
        radio.close()
    return 0
