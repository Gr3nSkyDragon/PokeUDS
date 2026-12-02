"""The Gen 4 Union Room (Diamond, Pearl, Platinum, HeartGold, SoulSilver): PokeUDS's trainer in a real DS's room.

A DS in the Union Room hosts in short bursts between scans of channels 1, 7 and 13, and shows every Union Room host it
hears as a trainer standing in the room. What it shows comes from the host's beacon: Nintendo's vendor element (OUI
00:09:BF) carries the game's GGID (0x333 for all five games) and 92 bytes of the game's own user info, laid out as
pokeplatinum's ``UnkStruct_0203330C`` (src/unk_02033200.c, sub_02033AA8):

    0x00 u32  trainer ID (TID | SID << 16)
    0x04 u8   comm type (9: COMM_TYPE_UNION; a scanning DS keeps only hosts of its own type)
    0x05 u8   contest regulation (0; must match too)
    0x06 u8   players connected to the host (sub_02033DDC)
    0x08      EasyChatSentence (8 bytes)
    0x10      TrainerInfo (32 bytes): name (8 Gen 4 characters), id u32, money u32, gender, language, badges,
              appearance, game code, flags (story cleared, National Dex)
    0x30      UnionRoomGameInfo (32 bytes): the trainer IDs and looks of a group, and the host's activity
    0x54 u8   paused connection

PokeUDS builds that beacon for its own trainer (``beacon``) and the ESP32 sends it on its own timer in NiFi host mode
(esp32-uds-bridge's nifi branch, firmware with HELLO feature 0x10). Nothing past the beacon is answered yet: a DS that
walks up to the trainer and talks asks to join (authentication), which ``host`` reports and leaves unanswered.

    python -m pokeuds.games.ds.union [--port COM5] [--channel 7] [--name LUCAS] [--look 11] [--game platinum]
"""

from __future__ import annotations

import argparse
import logging
import os
import struct
import threading
import time

from ... import pk45

log = logging.getLogger(__name__)

GGID = 0x333
COMM_TYPE_UNION = 9
# TrainerInfo.gameCode: the game a trainer plays (pokeplatinum's GAME_VERSION; HeartGold and SoulSilver share them).
GAMES = {"heartgold": 7, "soulsilver": 8, "diamond": 10, "pearl": 11, "platinum": 12}
# TrainerInfo.appearance: the trainer class the room shows (pokeplatinum src/appearance.c).
LOOKS = {
    0: {3: "School Kid", 5: "Bug Catcher", 11: "Ace Trainer", 31: "Roughneck", 50: "Ruin Maniac", 51: "Black Belt",
        62: "Rich Boy", 70: "Psychic"},
    1: {6: "Lass", 7: "Battle Girl", 13: "Beauty", 14: "Ace Trainer", 35: "Idol", 37: "Socialite", 42: "Cowgirl",
        63: "Lady"},
}
DEFAULT_LOOK = {False: 70, True: 14}        # PokeUDS's trainer: a Psychic (the women's looks have none: Ace Trainer)
LANGUAGE_ENGLISH = 2
BEACON_INTERVAL_TU = 51          # what the games use

# NiFi host mode (esp32-uds-bridge nifi branch, main/uds_wire.h). These numbers are also the 2.2 firmware's Download
# Play (WMB) commands and events: a board tells which it is by its HELLO features (NIFI_HOST is 0x10, WMB's 0x08).
CMD_NIFI_HOST = 0x21             # {channel:u8, flags:u8, mac[6], beacon_interval_tu:u16} -> STATUS
CMD_STOP = 0x03
CMD_SET_BEACON = 0x07            # {mpdu...}: the template the board sends
EVT_NIFI_RX = 0xA0               # {channel, rssi, rate, flags, match, rx_state, rx_ts:u32, cb_us:u32, sig_len:u16, mpdu+FCS}
FEATURE_NIFI_HOST = 0x10
# TSF mode (uds_wire.h, firmware with FEATURE_NIFI_TSF): the radio writes its own TSF counter into every beacon it sends, and
# a DS times its wake-ups from that, so the board times the beacons on it (NIFI_HOST's beacon_mode) and holds a CMD flagged
# ACK_AT_VBLANK for the point past the counter's vblank (cmd_offset_us); each beacon is reported as EVT_NIFI_BEACON.
FEATURE_NIFI_TSF = 0x40          # 0x20 is the unreleased Download Play firmware's
BEACON_TSF = 0x01                # beacon_mode: TSF mode; bits 1-2 the counter (0 the station's)
ACK_AT_VBLANK = 0x10
EVT_NIFI_BEACON = 0xA5           # {seq:u16, counter:u8, flags:u8, tsf:u64, target:u64, esp_us:u32, counters:4 x u32}

# A Union Room beacon from a Platinum game, minus what ``beacon`` writes: the 802.11 header, fixed fields (interval 51
# TU, capability 0x0021), rates (1 and 2 Mbit/s), the channel, a TIM, then Nintendo's element.
_TEMPLATE = bytes.fromhex(
    "80000000ffffffffffff000000000000000000000000000000000000000000003300210001028284030107050500020000"
    "00dd740009bf000a000000010001003303000001005c01c0002600")
_HEADER_END = len(_TEMPLATE)     # where the user info starts
USER_INFO_SIZE = 0x5C


def user_info(name: str, tid: int, sid: int, *, female: bool, look: int, game: str = "platinum",
              players: int = 1, group=(), activity: int = 0) -> bytes:
    """The 92 bytes of a Union Room host's beacon user info (the layout above). ``players`` counts the host (a host
    alone says 1, as a real one does while it hosts); ``group`` is the joined players' (trainer ID, look | gender << 7)
    and ``activity`` the host's (0x0B once a player has joined to talk), as UnionRoom_UpdateMemberInfo writes them."""
    gender = 1 if female else 0
    if look not in LOOKS[gender]:
        raise ValueError(f"look {look} is not a {'female' if female else 'male'} Union Room trainer: "
                         + ", ".join(f"{k} {v}" for k, v in LOOKS[gender].items()))
    trainer_id = (tid & 0xFFFF) | (sid & 0xFFFF) << 16
    info = bytearray(USER_INFO_SIZE)
    struct.pack_into("<IBBBB", info, 0x00, trainer_id, COMM_TYPE_UNION, 0, players, 0)
    info[0x08:0x10] = bytes.fromhex("ffff ffff ffff ffff")        # no Easy Chat sentence
    trainer = bytearray(32)
    trainer[0:16] = pk45.encode_g4(name, 8)
    struct.pack_into("<II", trainer, 16, trainer_id, 0)
    trainer[24:30] = bytes([gender, LANGUAGE_ENGLISH, 0xFF, look, GAMES[game], 0x03])
    info[0x10:0x30] = trainer
    for i, (member_id, look_gender) in enumerate(list(group)[:4]):
        struct.pack_into("<I", info, 0x30 + 4 * i, member_id)
        info[0x30 + 0x18 + i] = look_gender
    info[0x30 + 0x1C] = activity
    return bytes(info)


def mac_for(tid: int, sid: int) -> bytes:
    """A stable address for the trainer, under Nintendo's OUI as a DS's is."""
    return bytes([0x00, 0x09, 0xBF, sid & 0xFF, tid >> 8 & 0xFF, tid & 0xFF])


def beacon(mac: bytes, channel: int, info: bytes, tgid: int) -> bytes:
    """The whole beacon MPDU (no FCS; the board stamps the timestamp and sequence number on each one it sends)."""
    frame = bytearray(_TEMPLATE)
    frame[10:16] = frame[16:22] = mac                # transmitter and BSSID
    frame[24 + 12 + 4 + 2] = channel                 # the DS Parameter Set
    vendor = 24 + 12 + 4 + 3 + 7 + 2                 # Nintendo's element, after its tag and length
    struct.pack_into("<H", frame, vendor + 16, tgid & 0xFFFF)
    return bytes(frame) + info


def describe_beacon(mpdu: bytes) -> dict | None:
    """A Union Room beacon's host, or None for any other frame: name, IDs, look, game, players, channel."""
    if len(mpdu) < 36 or mpdu[0] != 0x80:
        return None
    body, i, channel = mpdu[24:], 12, 0
    while i + 2 <= len(body):
        tag, length = body[i], body[i + 1]
        element = body[i + 2:i + 2 + length]
        if tag == 3 and length:
            channel = element[0]
        if tag == 0xDD and element[:3] == b"\x00\x09\xbf" and len(element) >= 24 + 0x30:
            ggid, = struct.unpack_from("<I", element, 12)
            info = element[24:]
            if ggid != GGID or info[4] != COMM_TYPE_UNION:
                return None
            trainer_id, = struct.unpack_from("<I", info, 0)
            t = info[0x10:0x30]
            game = {v: k for k, v in GAMES.items()}.get(t[28], f"game {t[28]}")
            return {"name": pk45._text(bytes(t[0:16]), 4), "tid": trainer_id & 0xFFFF, "sid": trainer_id >> 16,
                    "female": bool(t[24]), "look": LOOKS[1 if t[24] else 0].get(t[27], t[27]), "game": game,
                    "players": info[6], "channel": channel, "mac": mpdu[10:16].hex(":")}
        i += 2 + length
    return None


# -- on the board -----------------------------------------------------------------------------------------------------

def _command(radio, type_: int, payload: bytes, timeout: float = 3.0) -> int:
    """A command and its STATUS. Esp32Radio._command names the type through its own enum, which has no NiFi types."""
    seq = radio._send(type_, payload, await_status=True)
    deadline = time.monotonic() + timeout
    with radio._status:
        try:
            while seq not in radio._status_results:
                left = deadline - time.monotonic()
                if left <= 0:
                    raise TimeoutError(f"the board did not answer command {type_:#04x}")
                radio._status.wait(left)
            return radio._status_results.pop(seq)
        finally:
            radio._awaiting.discard(seq)


class UnionRoomHost:
    """PokeUDS's trainer on the air: the board in NiFi host mode, sending ``beacon``; what the DSes do comes back as
    events (``on_event``): ``("ds", info)`` the first time a Union Room DS is heard hosting, and ``("join", mac)`` when
    one asks to join PokeUDS (authentication), which nothing answers yet."""

    def __init__(self, radio, *, name: str, tid: int, sid: int, female: bool, look: int, game: str = "platinum",
                 channel: int = 7, on_event=None) -> None:
        self.radio, self.channel = radio, channel
        self.mac = mac_for(tid, sid)
        self.info = user_info(name, tid, sid, female=female, look=look, game=game)
        self.frame = beacon(self.mac, channel, self.info, int.from_bytes(os.urandom(2), "little"))
        self.on_event = on_event or (lambda kind, what: None)
        self.heard: dict[str, dict] = {}
        self.joins: set[str] = set()
        self._dispatch = None

    def start(self) -> None:
        r = self.radio
        if r.serial is None:
            r.open()
        if not r.features & FEATURE_NIFI_HOST:
            raise RuntimeError(f"the board's firmware ({r.firmware}) cannot trade with a DS: install the firmware PokeUDS "
                               "includes, on the Board page")
        self._dispatch = r._dispatch
        r._dispatch = self._intercept           # NiFi frames come as events Esp32Radio reads as Download Play ones
        result = _command(r, CMD_NIFI_HOST, self._host_payload())
        if result != 0:
            raise RuntimeError(f"the board refused DS host mode ({result})")
        r._beacon = None                         # set_beacon skips a template it thinks the board has
        r.set_beacon(self.frame)

    def _host_payload(self) -> bytes:
        """NIFI_HOST's: channel, flags, MAC and the board's beacon interval (gen5trade adds TSF mode)."""
        return bytes([self.channel, 0]) + self.mac + struct.pack("<H", BEACON_INTERVAL_TU)

    def stop(self) -> None:
        r = self.radio
        try:
            _command(r, CMD_STOP, b"")
        except (TimeoutError, RuntimeError):
            pass
        if self._dispatch is not None:
            r._dispatch = self._dispatch

    def _intercept(self, frame) -> None:
        if frame.type != EVT_NIFI_RX:
            if frame.type != 0xA1:               # NIFI_TX: nothing is polled yet
                self._dispatch(frame)
            return
        p = frame.payload
        if len(p) < 16 + 24:
            return
        mpdu = p[16:-4] if p[3] & 0x02 else p[16:]
        fc = mpdu[0]
        if fc == 0x80:
            info = describe_beacon(mpdu)
            if info and info["mac"] not in self.heard and mpdu[10:16] != self.mac:
                self.heard[info["mac"]] = info
                self.on_event("ds", info)
        elif fc == 0xB0 and mpdu[4:10] == self.mac:            # authentication, to PokeUDS
            who = mpdu[10:16].hex(":")
            if who not in self.joins:
                self.joins.add(who)
                self.on_event("join", who)


def _main() -> None:
    from ...app.settings import Settings
    from ...radio.esp32 import Esp32Radio

    settings = Settings.load()
    trainer = settings.trainer or {}
    parser = argparse.ArgumentParser(prog="python -m pokeuds.games.ds.union",
                                     description="Put PokeUDS's trainer in a Gen 4 DS's Union Room (beacon only).")
    parser.add_argument("--port", default=settings.port if settings.radio == "esp32" else "",
                        help="the board's serial port (default: Settings', or found by USB id)")
    parser.add_argument("--channel", type=int, default=7, choices=(1, 7, 13))
    parser.add_argument("--name", default=(settings.trainer_name or "POKEUDS")[:7])
    parser.add_argument("--tid", type=int, default=int(trainer.get("tid", 12345)))
    parser.add_argument("--sid", type=int, default=int(trainer.get("sid", 54321)))
    # A male Psychic unless --female, whatever the saved trainer is (for testing, for now).
    parser.add_argument("--female", action="store_true")
    parser.add_argument("--look", type=int, help="the trainer class shown (default Psychic, or Ace Trainer for --female); "
                        + "; ".join(f"{'female' if g else 'male'}: " + ", ".join(f"{k} {v}" for k, v in looks.items())
                                    for g, looks in LOOKS.items()))
    parser.add_argument("--game", default="platinum", choices=sorted(GAMES))
    parser.add_argument("--seconds", type=float, default=0, help="stop after this long (default: until Ctrl+C)")
    args = parser.parse_args()
    logging.basicConfig(level=logging.INFO, format="%(message)s")
    look = args.look if args.look is not None else DEFAULT_LOOK[args.female]

    def event(kind: str, what) -> None:
        if kind == "ds":
            print(f"heard {what['name']} ({what['game']}, ID {what['tid']:05d}, {what['look']}) hosting on channel "
                  f"{what['channel']}: that DS is in the Union Room", flush=True)
        else:
            print(f"{what} asked to join PokeUDS (talked to the trainer); not answered yet", flush=True)

    radio = Esp32Radio(args.port or None)
    host = UnionRoomHost(radio, name=args.name, tid=args.tid, sid=args.sid, female=args.female, look=look,
                         game=args.game, channel=args.channel, on_event=event)
    host.start()
    who = LOOKS[1 if args.female else 0][look]
    print(f"{radio.describe()}: {args.name} ({who}, ID {args.tid:05d}) is in the Union Room on channel {args.channel} "
          f"as {host.mac.hex(':')}. Walk into the Union Room on the DS. Ctrl+C stops.", flush=True)
    done = threading.Event()
    try:
        done.wait(args.seconds or None)
    except KeyboardInterrupt:
        pass
    finally:
        host.stop()
        radio.close()


if __name__ == "__main__":
    _main()
