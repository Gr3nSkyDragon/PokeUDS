"""HaxxStation's Download Station patch, the part the ESP32 sender needs (a port of Gericom's dspatch).

dspatch (Gericom; exploit by Gericom, shutterbug2000 and Apache Thunder; used with Gericom's permission)
replaces the DS Download Station's demos with homebrew a stock DS will boot. The ESP32 sender serves five
files of the patched station, and only two of them come out of dspatch's work on the homebrew:

- ``ds_demo/rom0000d``: the homebrew re-written as a Download Play image (``NDS.Write(true)``), with the
  ARM9 pointed at a stub over the client's RSA check (``rsa_GetDecodedHash``, 0x02332C40) that loads the
  real ARM9 and returns "valid".
- ``ds_demo/demomenu``: the station's menu, with the homebrew as its only demo.

The other three are the station's own client (``mb/ds_demo_client.srl``, untouched) and HaxxStation's
icon and palette (below). This follows ``DownloadStationPatcher.cs``, ``DS/DemoMenu.cs`` and
``Nitro/NDS.cs`` byte for byte, quirks included (the banner keeps only its first title, written six
times; anything after the 0x160-byte header is dropped).
"""

from __future__ import annotations

import struct

STATION_SHA1 = "f18b55f3e1259c03e10d0ecb549693b42905ceb5"   # DS Download Station Volume 1 (USA)
RSA_STUB_ADDRESS = 0x02332C40                                # rsa_GetDecodedHash in the station client
HEADER_BYTES = 0x4000

ICON = bytes.fromhex(
    "000000000000000000000000906166666966666661c8cccc66cccc6c66cccc6c00000000000000000000000066666666"
    "66666666cccccccc66666666666666660000000000000000000000006666160966666696cccc8c16c6cccc66c6cccc66"
    "000000000000000000000000000000000000000000000000000000000000000066cccc6c66cccc6c66cccc6c66cccc6c"
    "66cccc6c668ccc6c4565418589e2c027666666666666666666666666666666666666666666666666271654b7d5e09d14"
    "c6cccc66c6cccc66c6cccc66c6cccc66c6cccc66c699cc665c11c56642ee2444000000000000000000000a0000200e00"
    "0079000b00017008d0042e00b0075d0000000000d900770c248752146614c96c66accc6c66ccc16c661c166c66ccc16c"
    "000000008021a700418847416666666666666666f3636666363f6666363f66660d00d099008800001844819976cc5744"
    "c6cccc66c66ccc66c6c6c666c66ccc6690098900b0074d00d0041000000180050078000e00100d000000080000000000"
    "66cccc6c66cccc6c66cccc6c61c8cccc68666666806166660000000000000000f363ff6f6666666666666666cccccccc"
    "66666666666666660000000000000000c6cccc66c6cccc66c6cccc66cccc8c1666666686666616080000000000000000"
    "0000000000000000000000000000000000000000000000000000000000000000")
PALETTE = bytes.fromhex(
    "1f7c4204830cc508c618e71c000029258c2dad35ce390f3e1042514694523523")
EXPLOIT = bytes.fromhex(
    "44309fe52c0093e52c109fe5010040e028109fe5010080e024109fe524209fe528e09fe53eff2fe124e09fe53eff2fe1"
    "0100a0e31ce09fe51eff2fe100ae11000040000000000002206d110040e83f0208bb320224af3202783a3202")
ARM7_FIX = bytes.fromhex(
    "2c009fe58e0780e21c109fe51c209fe50130d0e40130c1e4012052e2fbffffca00009fe510ff2fe10000000000000000"
    "0000000038000000")


def crc16(data: bytes, start: int = 0, length: int | None = None) -> int:
    """The DS's CRC-16 (reflected 0xA001, start 0xFFFF)."""
    result = 0xFFFF
    end = len(data) if length is None else start + length
    for byte in data[start:end]:
        result ^= byte
        for _ in range(8):
            result = (result >> 1) ^ 0xA001 if result & 1 else result >> 1
    return result


def _ascii_text(text: str) -> bytes:
    """.NET's Encoding.ASCII.GetBytes: each character past 0x7F becomes '?'."""
    return "".join(c if ord(c) < 0x80 else "?" for c in text).encode("ascii")


def _ascii(raw: bytes) -> bytes:
    """.NET's Encoding.ASCII: bytes past 0x7F read as '?'."""
    return bytes(b if b < 0x80 else 0x3F for b in raw)


def _pad(text: bytes, length: int, terminated: bool = True) -> bytes:
    """DemoMenu's createString, as bytes: cut to fit (leaving room for a NUL when terminated), NUL-padded."""
    room = length - (1 if terminated else 0)
    return text[:room].ljust(length, b"\0")


class _Reader:
    def __init__(self, data: bytes) -> None:
        self.data, self.pos = data, 0

    def take(self, count: int) -> bytes:
        out = self.data[self.pos:self.pos + count]
        self.pos += count
        return out

    def u8(self) -> int:
        return self.take(1)[0]

    def u16(self) -> int:
        return struct.unpack("<H", self.take(2))[0]

    def u32(self) -> int:
        return struct.unpack("<I", self.take(4))[0]


class _Banner:
    def __init__(self, r: _Reader) -> None:
        self.version, self.reserved_a = r.u8(), r.u8()
        r.u16()                                                    # its CRC, made again on write
        self.reserved_b = r.take(28)
        self.image, self.palette = r.take(512), r.take(32)
        # Encoding.Unicode, 128 characters each, NULs removed.
        self.names = [r.take(256).decode("utf-16-le", "replace").replace("\0", "") for _ in range(6)]

    @staticmethod
    def _name(text: str) -> bytes:
        return text.ljust(128, "\0").encode("utf-16-le")[:256]

    def write(self) -> bytes:
        crc = crc16(self.image + self.palette + b"".join(self._name(n) for n in self.names))
        out = struct.pack("<BBH", self.version, self.reserved_a, crc) + self.reserved_b + self.image + self.palette
        return out + self._name(self.names[0]) * 6               # dspatch writes the first title six times


class Rom:
    """An .nds read and written as dspatch's ``NDS`` class does it."""

    def __init__(self, data: bytes) -> None:
        r = _Reader(data)
        self.game_name = _ascii(r.take(12)).replace(b"\0", b"")
        self.game_code = _ascii(r.take(4)).replace(b"\0", b"")
        self.maker_code = _ascii(r.take(2)).replace(b"\0", b"")
        self.product_id, self.device_type, self.device_size = r.u8(), r.u8(), r.u8()
        self.reserved_a = r.take(9)
        self.game_version, self.property = r.u8(), r.u8()
        (self.main_offset, self.main_entry, self.main_ram, self.main_size,
         self.sub_offset, self.sub_entry, self.sub_ram, self.sub_size) = struct.unpack("<8I", r.take(32))
        self.fnt_offset, self.fnt_size, self.fat_offset, self.fat_size = struct.unpack("<4I", r.take(16))
        self.main_ovt_offset, self.main_ovt_size, self.sub_ovt_offset, self.sub_ovt_size = struct.unpack("<4I", r.take(16))
        self.rom_param_a = r.take(8)
        self.banner_offset = r.u32()
        self.secure_crc = r.u16()
        self.rom_param_b = r.take(2)
        self.main_autoload_done, self.sub_autoload_done = r.u32(), r.u32()
        self.rom_param_c = r.take(8)
        self.rom_size, self.header_size = r.u32(), r.u32()
        self.reserved_b = r.take(0x38)
        self.logo = r.take(0x9C)

        self.main_rom = data[self.main_offset:self.main_offset + self.main_size]
        end = self.main_offset + self.main_size
        self.footer = data[end:end + 12] if data[end:end + 4] == struct.pack("<I", 0xDEC00621) else b""
        self.sub_rom = data[self.sub_offset:self.sub_offset + self.sub_size]
        self.fnt = self._read_fnt(data)
        self.main_ovt = [data[self.main_ovt_offset + i * 32:self.main_ovt_offset + i * 32 + 32]
                         for i in range(self.main_ovt_size // 32)]
        self.sub_ovt = [data[self.sub_ovt_offset + i * 32:self.sub_ovt_offset + i * 32 + 32]
                        for i in range(self.sub_ovt_size // 32)]
        fat = [struct.unpack_from("<II", data, self.fat_offset + i * 8) for i in range(self.fat_size // 8)]
        self.files = [data[top:bottom] if bottom >= top else b"" for top, bottom in fat]
        self.banner = _Banner(_Reader(data[self.banner_offset:])) if self.banner_offset else None
        tail = data[self.rom_size:self.rom_size + 0x88]
        self.rsa = tail if self.rom_size + 0x88 <= len(data) else b""   # dspatch keeps whatever is there

    def _read_fnt(self, data: bytes) -> bytes:
        """The FNT as dspatch re-writes it: the directory table, then entries up to the last directory's end."""
        start = self.fnt_offset
        count = struct.unpack_from("<H", data, start + 6)[0]
        pos = start + 8 * count
        ends = 0
        while ends < count:
            length = data[pos]
            if length == 0:
                pos += 1
                ends += 1
            elif length < 0x80:
                pos += 1 + length
            else:
                pos += 3 + (length & 0x7F)
        return data[start:pos]

    def write(self, multiboot: bool = False) -> bytes:
        out = bytearray(HEADER_BYTES)

        def align(fill: int) -> None:
            while len(out) % 0x200:
                out.append(fill)

        def ovt_file(entry: bytes) -> int:
            return struct.unpack_from("<I", entry, 24)[0]

        fat = [[0, 0] for _ in self.files]
        self.header_size = HEADER_BYTES
        self.main_offset, self.main_size = len(out), len(self.main_rom)
        out += self.main_rom + self.footer
        if self.main_ovt:
            align(0)
            self.main_ovt_offset, self.main_ovt_size = len(out), len(self.main_ovt) * 32
            out += b"".join(self.main_ovt)
            for entry in self.main_ovt:
                align(0)
                fid = ovt_file(entry)
                fat[fid] = [len(out), len(out) + len(self.files[fid])]
                out += self.files[fid]
        else:
            self.main_ovt_offset = self.main_ovt_size = 0
        align(0xFF)
        self.sub_offset, self.sub_size = len(out), len(self.sub_rom)
        out += self.sub_rom
        if self.sub_ovt:
            align(0)
            self.sub_ovt_offset, self.sub_ovt_size = len(out), len(self.sub_ovt) * 32
            out += b"".join(self.sub_ovt)
            for entry in self.sub_ovt:
                align(0)
                fid = ovt_file(entry)
                fat[fid] = [len(out), len(out) + len(self.files[fid])]
                out += self.files[fid]
        else:
            self.sub_ovt_offset = self.sub_ovt_size = 0
        align(0xFF)
        self.fnt_offset, self.fnt_size = len(out), len(self.fnt)
        out += self.fnt
        align(0xFF)
        self.fat_offset, self.fat_size = len(out), len(self.files) * 8
        out += bytes(self.fat_size)
        if self.banner is not None:
            align(0xFF)
            self.banner_offset = len(out)
            out += self.banner.write()
        else:
            self.banner_offset = 0
        for i in range(len(self.main_ovt) + len(self.sub_ovt), len(self.files)):
            align(0xFF)
            fat[i] = [len(out), len(out) + len(self.files[i])]
            out += self.files[i]
        while len(out) % 4:
            out.append(0)
        self.rom_size = len(out)
        if multiboot:
            self.device_size = 0x0B
        else:
            capacity = self.rom_size
            for shift in (16, 8, 4, 2, 1):
                capacity |= capacity >> shift
            capacity = (capacity + 1) & 0xFFFFFFFF
            if capacity <= 0x20000:
                capacity = 0x20000
            bits = -18
            while capacity:
                capacity >>= 1
                bits += 1
            self.device_size = max(bits, 0)
        out += self.rsa
        for i, (top, bottom) in enumerate(fat):
            struct.pack_into("<II", out, self.fat_offset + i * 8, top, bottom)
        header = self._header()
        out[:len(header)] = header
        return bytes(out)

    def _header(self) -> bytes:
        h = (self.game_name.ljust(12, b"\0")[:12] + self.game_code.ljust(4, b"\0")[:4]
             + self.maker_code.ljust(2, b"\0")[:2]
             + bytes([self.product_id, self.device_type, self.device_size]) + self.reserved_a
             + bytes([self.game_version, self.property])
             + struct.pack("<8I", self.main_offset, self.main_entry, self.main_ram, self.main_size,
                           self.sub_offset, self.sub_entry, self.sub_ram, self.sub_size)
             + struct.pack("<4I", self.fnt_offset, self.fnt_size, self.fat_offset, self.fat_size)
             + struct.pack("<4I", self.main_ovt_offset, self.main_ovt_size, self.sub_ovt_offset, self.sub_ovt_size)
             + self.rom_param_a + struct.pack("<IH", self.banner_offset, self.secure_crc) + self.rom_param_b
             + struct.pack("<II", self.main_autoload_done, self.sub_autoload_done) + self.rom_param_c
             + struct.pack("<II", self.rom_size, self.header_size) + self.reserved_b + self.logo)
        h += struct.pack("<H", crc16(self.logo))
        return h + struct.pack("<H", crc16(h))


def patch_demo(homebrew: bytes) -> bytes:
    """``ds_demo/rom0000d``: the homebrew as a Download Play image behind the RSA-check stub (AddRom)."""
    rom = Rom(homebrew)
    if rom.sub_ram >= 0x03000000:                          # an ARM7 in WRAM: copy it there from main RAM
        arm7 = bytearray(ARM7_FIX + rom.sub_rom)
        struct.pack_into("<III", arm7, 0x28, rom.sub_entry, rom.sub_ram, rom.sub_size)
        rom.sub_rom = bytes(arm7)
        rom.sub_size = len(arm7)
        rom.sub_ram = rom.sub_entry = 0x02380000
    out = bytearray(rom.write(multiboot=True))
    arm9_offset = struct.unpack_from("<I", out, 0x20)[0]
    arm9_load, arm9_size, arm7_offset = struct.unpack_from("<III", out, 0x28)
    struct.pack_into("<I", out, 0x20, 0x180)                # the stub's 0x100 bytes, at 0x180
    struct.pack_into("<II", out, 0x28, RSA_STUB_ADDRESS, 0x100)
    struct.pack_into("<H", out, 0x15E, crc16(out, 0, 0x15E))
    out[0x180:0x180 + len(EXPLOIT)] = EXPLOIT
    struct.pack_into("<IIII", out, 0x180 + 0x3C, arm7_offset, arm9_offset, arm9_load, arm9_size)
    return bytes(out)


TOUCH_1 = b"HaxxStation by Gericom,"
TOUCH_2 = b"shutterbug2000, Apache Thunder"
DEMO_NAME = b"rom0000d"


def _menu_entry(image: bytes, palette: bytes, text1: bytes, text2: bytes) -> bytes:
    """One DemoMenuEntry: rating 1 (Everyone), guide mode 0x15 (touch only), HaxxStation's credits."""
    buttons = [b""] * 12 + [TOUCH_1, TOUCH_2]               # select ... unknown3, then the two touch lines
    return (image[:512] + palette[:32] + _pad(text1, 0x80) + _pad(text2, 0x80) + bytes([1, 0x15])
            + b"".join(_pad(t, 0x20) for t in buttons) + bytes(0x40) + _pad(DEMO_NAME, 0xA, terminated=False))


def demo_menu(homebrew: bytes) -> bytes:
    """``ds_demo/demomenu`` with the homebrew as its one demo, padded to three entries (ProduceRom)."""
    rom = Rom(homebrew)
    if rom.banner is not None:
        lines = [line for line in rom.banner.names[1].split("\n") if line]
        text1 = lines[0] if lines else "Bannerless Homebrew"
        text2 = lines[1] if len(lines) > 1 else ""
        first = _menu_entry(rom.banner.image, rom.banner.palette,
                            _ascii_text(text1), _ascii_text(text2))
    else:
        first = _menu_entry(bytes(512), bytes(32), b"Bannerless Homebrew", b"")
    blank = _menu_entry(bytes(512), bytes(32), b"", b"")
    return bytes([3, 0, 0, 0]) + first + blank + blank + bytes(4)
