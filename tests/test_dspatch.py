"""The Python port of dspatch's demo patch and menu (pokeuds/games/ds/dspatch.py)."""

import struct

from pokeuds.games.ds import dlplay_firmware as df
from pokeuds.games.ds import dspatch


def _homebrew(sub_ram: int = 0x037F8000) -> bytes:
    """A tiny .nds: header, ARM9, ARM7, an empty FNT (root only), an empty FAT, no banner."""
    rom = bytearray(0x200)
    rom[0:12] = b"TESTHOMEBREW"
    rom[12:16] = b"TEST"
    arm9, arm7 = b"\x01" * 0x40, b"\x02" * 0x20
    rom += arm9
    arm7_at = len(rom)
    rom += arm7
    fnt_at = len(rom)
    rom += struct.pack("<IHH", 8, 0, 1) + b"\0"
    while len(rom) % 4:
        rom.append(0)
    fat_at = len(rom)
    struct.pack_into("<4I", rom, 0x20, 0x200, 0x02000000, 0x02000000, len(arm9))
    struct.pack_into("<4I", rom, 0x30, arm7_at, sub_ram, sub_ram, len(arm7))
    struct.pack_into("<4I", rom, 0x40, fnt_at, 9, fat_at, 0)
    struct.pack_into("<I", rom, 0x80, len(rom))
    return bytes(rom)


def test_crc16_is_the_ds_one():
    assert dspatch.crc16(b"123456789") == 0x4B37          # CRC-16/MODBUS check value


def test_patch_points_the_arm9_at_the_rsa_stub():
    out = dspatch.patch_demo(_homebrew())
    arm9_offset, entry, load, size = struct.unpack_from("<4I", out, 0x20)
    assert (arm9_offset, load, size) == (0x180, dspatch.RSA_STUB_ADDRESS, 0x100)
    assert entry == 0x02000000                               # the entry address is left alone
    assert out[0x180:0x180 + 0x3C] == dspatch.EXPLOIT[:0x3C]
    real_arm7, real_arm9, real_load, real_size = struct.unpack_from("<4I", out, 0x180 + 0x3C)
    assert (real_arm9, real_load, real_size) == (0x4000, 0x02000000, 0x40)
    assert struct.unpack_from("<H", out, 0x15E)[0] == dspatch.crc16(out, 0, 0x15E)
    assert out[0x14] == 0x0B                                  # multiboot device size


def test_an_arm7_in_wram_gets_the_copy_stub():
    out = dspatch.patch_demo(_homebrew(sub_ram=0x037F8000))
    arm7_at, entry, ram, size = struct.unpack_from("<4I", out, 0x30)
    assert (entry, ram, size) == (0x02380000, 0x02380000, len(dspatch.ARM7_FIX) + 0x20)
    assert out[arm7_at:arm7_at + 0x28] == dspatch.ARM7_FIX[:0x28]
    assert struct.unpack_from("<3I", out, arm7_at + 0x28) == (0x037F8000, 0x037F8000, 0x20)


def test_menu_has_three_entries_and_names_rom0000d():
    menu = dspatch.demo_menu(_homebrew())
    assert len(menu) == 3980 and menu[0] == 3
    first = menu[4:4 + 1324]
    assert first[544:544 + 19] == b"Bannerless Homebrew"
    assert first[-10:] == b"rom0000d\0\0"
    assert menu[-4:] == bytes(4)


def test_a_menu_and_demo_pack_into_assets():
    homebrew = _homebrew()
    station = bytearray(0x84 + 136)
    struct.pack_into("<I", station, 0x80, 0x84)
    station[0x84:0x88] = b"ac\x01\x00"
    packed = df._pack_blobs([bytes(station), dspatch.demo_menu(homebrew), dspatch.patch_demo(homebrew),
                             dspatch.ICON, dspatch.PALETTE])
    assert packed[:8] == df.MAGIC
