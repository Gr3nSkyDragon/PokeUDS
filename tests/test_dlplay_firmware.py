"""Packing a Download Play sender's assets into the firmware's assets.bin (DSGBA001)."""

import hashlib
import os
import struct
from pathlib import Path

import pytest

from pokeuds.games.ds import dlplay_firmware as df


def _station(signature_at: int = 0x84) -> bytes:
    """A minimal station client: a signature marker at the offset its u32 at 0x80 points to."""
    blob = bytearray(signature_at + 136)
    struct.pack_into("<I", blob, 0x80, signature_at)
    blob[signature_at:signature_at + 4] = b"ac\x01\x00"
    return bytes(blob)


def _parse(packed: bytes) -> list[bytes]:
    assert packed[:8] == df.MAGIC
    out = []
    for i in range(5):
        offset, size = struct.unpack_from("<II", packed, 8 + i * 8)
        assert offset % 4 == 0
        out.append(packed[offset:offset + size])
    return out


def test_pack_blobs_layout_round_trips():
    blobs = [_station(), b"menu-data!!", b"g" * 300, b"i" * 512, b"p" * 32]
    packed = df._pack_blobs(blobs)
    assert _parse(packed) == blobs
    # Every blob is 4-byte aligned and the header carries exactly five entries.
    for i in range(5):
        offset, _ = struct.unpack_from("<II", packed, 8 + i * 8)
        assert offset % 4 == 0


def test_pack_rejects_bad_icon_and_signature():
    base = [_station(), b"menu", b"game", b"i" * 512, b"p" * 32]
    with pytest.raises(ValueError):
        df._pack_blobs([base[0], base[1], base[2], b"i" * 500, base[4]])   # icon wrong size
    broken = bytearray(_station())
    broken[0x84:0x88] = b"\x00\x00\x00\x00"                                 # signature removed
    with pytest.raises(ValueError):
        df._pack_blobs([bytes(broken), base[1], base[2], base[3], base[4]])


# The strongest check: reproduce the reference sender's known-good assets.bin byte-for-byte, when the
# reference tree is present on this machine.
# The local trees and dumps these checks read come from the environment, so no machine's paths are in the repo:
# POKEUDS_TEST_DSPLAYGBA (the DSPlayGBA tree), POKEUDS_TEST_SENDER_TREE (dlplay-sender's source),
# POKEUDS_TEST_GBA_BIOS and POKEUDS_TEST_STATION (the player's dumps). Unset, the checks are skipped.
def _env(name: str) -> Path:
    return Path(os.environ.get(name) or "/nonexistent")


_REF = _env("POKEUDS_TEST_DSPLAYGBA")
_SENDER = _REF / "out/DSPlayGBA-Sender-v4.nds"
_ASSETS = _REF / "esp32-s3-sender-main/main/assets.bin"


@pytest.mark.skipif(not (_SENDER.exists() and _ASSETS.exists()),
                    reason="reference DSPlayGBA tree not present")
def test_matches_reference_assets_bin():
    packed = df.pack_assets(_SENDER.read_bytes())
    good = _ASSETS.read_bytes()
    assert hashlib.sha256(packed).hexdigest() == hashlib.sha256(good).hexdigest()
    assert packed == good


SENDER_TREE = _env("POKEUDS_TEST_SENDER_TREE")


@pytest.mark.skipif(not (SENDER_TREE / "partitions.csv").is_file(), reason="the sender firmware's source is not here")
def test_assets_partition_matches_the_firmware():
    rows = [line.split(",") for line in (SENDER_TREE / "partitions.csv").read_text().splitlines()
            if line.strip() and not line.startswith("#")]
    assets = next(row for row in rows if row[0].strip() == "assets")
    assert int(assets[3], 16) == df.ASSETS_OFFSET and int(assets[4], 16) == df.ASSETS_SIZE


def test_sender_image_env_override(tmp_path, monkeypatch):
    image = tmp_path / "sender.bin"
    image.write_bytes(b"\xe9")
    monkeypatch.setenv("POKEUDS_DLPLAY_SENDER", str(image))
    assert df.sender_image() == image
    monkeypatch.delenv("POKEUDS_DLPLAY_SENDER")
    assert df.sender_image() == df.DATA / df.SENDER_IMAGE


def test_the_included_sender_is_a_merged_s3_image(monkeypatch):
    from pokeuds.app import board

    monkeypatch.delenv("POKEUDS_DLPLAY_SENDER", raising=False)
    board.check_image(df.sender_image())


def test_the_included_hypervisor_has_an_empty_bios_slot():
    import json

    meta = json.loads((df.DATA / f"{df.HYPERVISOR}.json").read_text(encoding="utf-8"))
    image = (df.DATA / f"{df.HYPERVISOR}.nds").read_bytes()
    assert hashlib.sha256(image).hexdigest() == meta["template_sha256"]
    assert not any(image[meta["bios_offset"]:meta["bios_offset"] + df.GBA_BIOS_SIZE])
    bios = bytes(range(256)) * 64
    built = df.hypervisor(bios)
    assert built[meta["bios_offset"]:meta["bios_offset"] + df.GBA_BIOS_SIZE] == bios
    assert len(built) == len(image)
    with pytest.raises(ValueError):
        df.hypervisor(b"short")


def test_build_assets_refuses_another_station():
    with pytest.raises(ValueError, match="Download Station"):
        df.build_assets(bytes(df.GBA_BIOS_SIZE), b"not the station")


def test_firmware_problem_wants_a_distribution(tmp_path, monkeypatch):
    monkeypatch.delenv("POKEUDS_DLPLAY_SENDER", raising=False)
    plain = tmp_path / "plain.bin"
    plain.write_bytes(df.sender_image().read_bytes())
    assert "no distribution" in df.firmware_problem(plain)
    built = tmp_path / "built.bin"
    sender = df.sender_image().read_bytes()
    built.write_bytes(sender + b"\xff" *(df.ASSETS_OFFSET - len(sender)) + df.MAGIC + bytes(40))
    assert df.firmware_problem(built) == ""


# The whole chain against the distribution that downloaded to a real DS (2026-12-01), when the user's files are here.
BIOS = _env("POKEUDS_TEST_GBA_BIOS")
STATION = _env("POKEUDS_TEST_STATION")
PROVEN = _REF / "esp32-s3-sender-main/main/assets.bin"


@pytest.mark.skipif(not (BIOS.is_file() and STATION.is_file() and PROVEN.is_file()),
                    reason="the BIOS, station dump or proven assets are not on this machine")
def test_build_firmware_matches_the_proven_distribution(monkeypatch):
    monkeypatch.delenv("POKEUDS_DLPLAY_SENDER", raising=False)
    image = df.build_firmware(BIOS, STATION, say=lambda text: None)
    assert image[df.ASSETS_OFFSET:] == PROVEN.read_bytes()
    assert image[:len(df.sender_image().read_bytes())] == df.sender_image().read_bytes()
