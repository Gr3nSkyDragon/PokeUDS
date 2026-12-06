"""The standalone ESP32 Download Play sender: its distribution, and putting both on the board.

The sender is ShinyGati's DSPlayGBA firmware (MIT), moved to ESP-IDF 6.1 as
``dlplay-sender``. Flashed in place of PokeUDS's bridge firmware, the board hosts
DS Download Play on its own: the Download Station client, the demo menu, then the hypervisor. The radio
work runs on the board because only there can the MP ACK follow a DS's reply in time; nothing goes over
USB while it hosts.

PokeUDS includes the sender and the hypervisor (GBARunner3, its BIOS left out); the user gives their own
GBA BIOS and DS Download Station dump. ``build_firmware`` puts the BIOS back in the hypervisor, makes
dspatch's demo menu and patched demo (``dspatch.py``), takes the station's client from the dump, and
packs the five files the sender's ``main.c`` (``load_assets``) expects into its ``assets`` partition:

    DSGBA001 | 40 bytes reserved | then five (offset u32, size u32) entries at 8..47, each pointing at
    a 4-byte-aligned blob: station client, demo menu, demo program, icon (512), palette (32).

The format and file set match the reference sender (DSPlayGBA) exactly, so an ``assets.bin`` built here
is byte-identical to one the reference build produces from the same sender ``.nds``.
"""

from __future__ import annotations

import os
import struct
import time
from pathlib import Path

MAGIC = b"DSGBA001"
# The sender's NiTRO filesystem paths, in the order load_assets reads them: the five entries of
# assets.bin are station, menu, game, icon, palette.
ASSET_PATHS = ("mb/ds_demo_client.srl", "ds_demo/demomenu", "ds_demo/rom0000d",
               "mb/icon.nbfc", "mb/icon.nbfp")
ICON_SIZE = 512
PALETTE_SIZE = 32

# The sender firmware's flash layout (dlplay-sender/partitions.csv): the merged image at 0x0 and the
# `assets` partition, 2 MB at 0x200000.
ASSETS_OFFSET = 0x200000
ASSETS_SIZE = 0x200000
SENDER_IMAGE = "dlplay-sender-esp32s3.bin"
SENDER_CHIP = "ESP32-S3"
LOG_BAUD = 115200


def extract_nds_files(image: bytes) -> dict[str, bytes]:
    """Every file in an NDS image, keyed by its full ``dir/name`` path (the FNT/FAT walk)."""
    if len(image) < 0x50:
        raise ValueError("not an NDS image (too short)")
    names, size = struct.unpack_from("<II", image, 0x40)          # FNT offset, size
    allocation, allocation_size = struct.unpack_from("<II", image, 0x48)  # FAT offset, size
    if names + size > len(image) or allocation + allocation_size > len(image):
        raise ValueError("NDS filesystem is outside the file")
    files: dict[str, bytes] = {}
    visited: set[int] = set()

    def walk(directory: int, prefix: str) -> None:
        if directory in visited:
            raise ValueError("cyclic NDS directory")
        visited.add(directory)
        entry = names + 8 * (directory & 0xFFF)
        offset, file_id, _parent = struct.unpack_from("<IHH", image, entry)
        cursor = names + offset
        while cursor < names + size and image[cursor]:
            flags = image[cursor]
            cursor += 1
            count = flags & 127
            name = image[cursor:cursor + count].decode("ascii")
            cursor += count
            path = prefix + name
            if flags & 128:                                       # a subdirectory
                child = struct.unpack_from("<H", image, cursor)[0]
                cursor += 2
                walk(child, path + "/")
            else:
                start, end = struct.unpack_from("<II", image, allocation + file_id * 8)
                if start > end or end > len(image):
                    raise ValueError("invalid NDS file allocation")
                files[path] = image[start:end]
                file_id += 1

    walk(0xF000, "")
    return files


def pack_assets(sender_nds: bytes) -> bytes:
    """The firmware's ``assets.bin`` (DSGBA001) from a Download Play sender ``.nds``."""
    files = extract_nds_files(sender_nds)
    missing = [path for path in ASSET_PATHS if path not in files]
    if missing:
        raise ValueError(f"the sender .nds is missing {', '.join(missing)}: was it built by "
                         "`pokeuds wmb build` from a Download Station image?")
    return _pack_blobs([files[path] for path in ASSET_PATHS])


def _pack_blobs(blobs: list[bytes]) -> bytes:
    """Pack the five asset blobs (station, menu, game, icon, palette) into DSGBA001."""
    station = blobs[0]
    end = struct.unpack_from("<I", station, 0x80)[0] if len(station) >= 0x84 else len(station)
    if station[end:end + 4] != b"ac\x01\x00" or end + 136 > len(station):
        raise ValueError("the Download Station client is missing its signature")
    if len(blobs[3]) != ICON_SIZE or len(blobs[4]) != PALETTE_SIZE:
        raise ValueError(f"the icon must be {ICON_SIZE} bytes and the palette {PALETTE_SIZE}")
    packed = bytearray(MAGIC + bytes(40))
    for index, data in enumerate(blobs):
        while len(packed) % 4:
            packed.append(0)
        struct.pack_into("<II", packed, 8 + index * 8, len(packed), len(data))
        packed.extend(data)
    return bytes(packed)


# -- building the firmware ------------------------------------------------------------------------

DATA = Path(__file__).resolve().parents[2] / "app" / "data" / "dlplay"
HYPERVISOR = "gbarunner3-slot2ram-v4"          # ShinyGati's Slot-2 RAM-boot GBARunner3, its BIOS zeroed
GBA_BIOS_SIZE = 0x4000
GBA_BIOS_SHA1 = "300c20df6731a33952ded8c436f7f186d25d3492"   # the BIOS as dumped from a GBA or GBA SP
STATION_CLIENT = "mb/ds_demo_client.srl"


def sender_image() -> Path:
    """The sender's merged image: $POKEUDS_DLPLAY_SENDER (a development build), else the one PokeUDS includes."""
    override = os.environ.get("POKEUDS_DLPLAY_SENDER", "")
    return Path(override) if override else DATA / SENDER_IMAGE


def bios_problem(bios: bytes) -> str:
    """Why ``bios`` cannot be the GBA BIOS; "" when it can."""
    if len(bios) != GBA_BIOS_SIZE:
        return f"a GBA BIOS is {GBA_BIOS_SIZE} bytes; this file is {len(bios)}"
    return ""


def hypervisor(bios: bytes) -> bytes:
    """The included hypervisor with ``bios`` put back where its build had the BIOS."""
    import hashlib
    import json

    problem = bios_problem(bios)
    if problem:
        raise ValueError(problem)
    meta = json.loads((DATA / f"{HYPERVISOR}.json").read_text(encoding="utf-8"))
    image = bytearray((DATA / f"{HYPERVISOR}.nds").read_bytes())
    if hashlib.sha256(image).hexdigest() != meta["template_sha256"]:
        raise ValueError(f"PokeUDS's copy of {HYPERVISOR}.nds is damaged; reinstall PokeUDS")
    at, size = meta["bios_offset"], meta["bios_size"]
    if any(image[at:at + size]):
        raise ValueError(f"{HYPERVISOR}.nds has no empty BIOS slot at {at}")
    image[at:at + size] = bios
    return bytes(image)


def build_assets(bios: bytes, station: bytes) -> bytes:
    """The sender's distribution (DSGBA001): the station's client, then dspatch's menu and patched hypervisor."""
    import hashlib

    from . import dspatch

    if hashlib.sha1(station).hexdigest() != dspatch.STATION_SHA1:
        raise ValueError("this is not the DS Download Station Volume 1 (USA) dump (SHA-1 "
                         f"{dspatch.STATION_SHA1.upper()})")
    client = extract_nds_files(station).get(STATION_CLIENT)
    if client is None:
        raise ValueError(f"the Download Station dump has no {STATION_CLIENT}")
    program = hypervisor(bios)
    assets = _pack_blobs([client, dspatch.demo_menu(program), dspatch.patch_demo(program),
                          dspatch.ICON, dspatch.PALETTE])
    if len(assets) > ASSETS_SIZE:
        raise ValueError(f"the distribution is {len(assets)} bytes; the board holds {ASSETS_SIZE}")
    return assets


def build_firmware(bios_path: str | Path, station_path: str | Path, say=print) -> bytes:
    """One image to write at 0x0: the sender firmware, 0xFF up to the assets partition, then the distribution."""
    import hashlib

    bios = Path(bios_path).read_bytes()
    if hashlib.sha1(bios).hexdigest() != GBA_BIOS_SHA1:
        say("Note: this BIOS is not the usual GBA dump (SHA-1 300C20DF...); GBARunner3 does not check it, so it "
            "is used as it is.")
    assets = build_assets(bios, Path(station_path).read_bytes())
    sender = sender_image().read_bytes()
    if len(sender) > ASSETS_OFFSET:
        raise ValueError("the sender firmware runs into the assets partition")
    say(f"Built: the sender ({len(sender)} bytes) and GBARunner3 with your BIOS ({len(assets)} bytes of "
        "Download Play files)")
    return sender + b"\xff" * (ASSETS_OFFSET - len(sender)) + assets


def save_firmware(image: bytes, folder: str | Path) -> Path:
    folder = Path(folder)
    folder.mkdir(parents=True, exist_ok=True)
    out = folder / time.strftime("dsgba-sender-%Y%m%d-%H%M%S.bin")
    out.write_bytes(image)
    return out


def firmware_problem(path: str | Path) -> str:
    """Why ``path`` is not a sender firmware PokeUDS built; "" when it is."""
    try:
        data = Path(path).read_bytes()
    except OSError as exc:
        return str(exc)
    if data[ASSETS_OFFSET:ASSETS_OFFSET + len(MAGIC)] != MAGIC:
        return "not a Download Play sender firmware built by PokeUDS (no distribution at 0x200000)"
    try:
        from pokeuds.app import board

        board.check_image(path)
    except Exception as exc:          # esptool.FatalError
        return str(exc)
    return ""


# -- the board -------------------------------------------------------------------------------------

def flash_firmware(port: str, path: str | Path, say=print) -> None:
    """Write a built sender firmware at 0x0 on the ESP32-S3; the board restarts and hosts on its own."""
    import esptool

    from pokeuds.app import board

    problem = firmware_problem(path)
    if problem:
        raise ValueError(problem)
    with esptool.detect_chip(port) as chip:
        if chip.CHIP_NAME != SENDER_CHIP:
            raise esptool.FatalError(f"this is an {chip.CHIP_NAME}; the Download Play sender runs on the "
                                     f"{SENDER_CHIP} only")
        say(f"Writing {Path(path).name} to the {chip.CHIP_NAME} on {port}")
        esptool.main(["--baud", board.FLASH_BAUD, "--after", "hard-reset", "write-flash", "0x0",
                      str(Path(path).resolve())], esp=chip)
    say("Done. The board restarts and hosts Download Play on its own.")


def watch(port: str, seconds: float, say=print, stop=lambda: False) -> int:
    """Print the sender's log lines (its state every 2 s) for ``seconds``; reopens the port across the restart."""
    import serial

    end = time.monotonic() + seconds
    link = None
    lines = 0
    try:
        while time.monotonic() < end and not stop():
            if link is None:
                try:
                    link = serial.Serial(port, LOG_BAUD, timeout=0.5)
                except (serial.SerialException, OSError):
                    time.sleep(0.5)
                    continue
            try:
                raw = link.readline()
            except (serial.SerialException, OSError):
                link.close()
                link = None
                continue
            text = raw.decode("utf-8", "replace").strip()
            if text:
                lines += 1
                say(text)
    except KeyboardInterrupt:
        pass
    finally:
        if link is not None:
            link.close()
    return lines
