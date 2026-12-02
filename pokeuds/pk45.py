"""Generation 4 and 5 Pokemon records (``.pk4``: Diamond, Pearl, Platinum, HeartGold, SoulSilver; ``.pk5``: Black,
White, Black 2, White 2), read for the bank: species, names, level, shininess and the rest the bank lists.

A record is 136 bytes in a box and 236 (Gen 4) or 220 (Gen 5) in a party. Decrypted (as PKHeX writes a .pk4/.pk5) the
128 bytes after the 8-byte header are four 32-byte blocks in order; encrypted (a .ek4/.ek5, or straight from a save)
they are shuffled by ``(PID >> 13) & 31`` and XORed with an LCRNG stream seeded by the checksum, and the party bytes
with one seeded by the PID. The checksum at 0x06 is the 16-bit sum of the words from 0x08 to 0x88.

Names: Gen 5 keeps UTF-16 (with its own codes for the gender signs); Gen 4 has its own character table, of which this
reads the letters, digits, space and common punctuation, and shows anything else as "?". Offsets follow PKHeX (PK4.cs,
PK5.cs, PokeCrypto.cs).
"""

from __future__ import annotations

import struct
from dataclasses import dataclass

from .pkx import BLOCK_POSITION

STORED_SIZE = 136
PARTY_SIZES = {4: 236, 5: 220}
BLOCK_SIZE = 32
MAX_SPECIES = {4: 493, 5: 649}

# Gen 4's character table: the parts names use.
_G4 = {0x01DE: " ", 0x01AB: "!", 0x01AC: "?", 0x01AD: ",", 0x01AE: ".", 0x01AF: "…", 0x01B1: "/", 0x01B3: "’",
       0x01B9: "(", 0x01BA: ")", 0x01BB: "♂", 0x01BC: "♀", 0x01BD: "+", 0x01BE: "-", 0x01C4: ":", 0x01C5: ";"}
_G4.update({0x0121 + i: str(i) for i in range(10)})
_G4.update({0x012B + i: chr(ord("A") + i) for i in range(26)})
_G4.update({0x0145 + i: chr(ord("a") + i) for i in range(26)})
_G5 = {0x246D: "♀", 0x246E: "♂"}


@dataclass(frozen=True)
class Summary:
    pid: int
    species: int
    held_item: int
    tid: int
    sid: int
    exp: int
    nickname: str
    ot_name: str
    form: int
    version: int
    shiny: bool
    level: int | None             # a party record's; a box record's comes from its experience


def generation_of(extension: str) -> int:
    return 4 if extension.lstrip(".").lower() in ("pk4", "ek4") else 5


def sizes(gen: int) -> tuple[int, int]:
    return STORED_SIZE, PARTY_SIZES[gen]


def checksum(data: bytes) -> int:
    return sum(struct.unpack_from("<64H", data, 8)) & 0xFFFF


def checksum_valid(data: bytes) -> bool:
    return len(data) >= STORED_SIZE and struct.unpack_from("<H", data, 6)[0] == checksum(data)


def _crypt(data: bytearray, start: int, end: int, seed: int) -> None:
    for offset in range(start, end, 2):
        seed = (0x41C64E6D * seed + 0x6073) & 0xFFFFFFFF
        struct.pack_into("<H", data, offset, struct.unpack_from("<H", data, offset)[0] ^ (seed >> 16))


def decrypt(raw: bytes) -> bytes:
    """An encrypted record (shuffled, XORed) as the decrypted one."""
    out = bytearray(raw)
    pid, chk = struct.unpack_from("<I", out, 0)[0], struct.unpack_from("<H", out, 6)[0]
    _crypt(out, 8, STORED_SIZE, chk)
    if len(out) > STORED_SIZE:
        _crypt(out, STORED_SIZE, len(out), pid)
    blocks = [bytes(out[8 + BLOCK_SIZE * i:8 + BLOCK_SIZE * (i + 1)]) for i in range(4)]
    order = BLOCK_POSITION[((pid >> 13) & 31) % 24]
    out[8:STORED_SIZE] = b"".join(blocks[order[i]] for i in range(4))
    return bytes(out)


def fix_checksum(data: bytes) -> bytes:
    out = bytearray(data)
    struct.pack_into("<H", out, 6, checksum(out))
    return bytes(out)


def encrypt(plain_record: bytes) -> bytes:
    """A decrypted record (box or party) as a game sends it: checksum set, blocks shuffled, both parts XORed."""
    out = bytearray(fix_checksum(plain_record))
    pid, chk = struct.unpack_from("<I", out, 0)[0], struct.unpack_from("<H", out, 6)[0]
    blocks = [bytes(out[8 + BLOCK_SIZE * i:8 + BLOCK_SIZE * (i + 1)]) for i in range(4)]
    order = BLOCK_POSITION[((pid >> 13) & 31) % 24]
    shuffled = [b""] * 4
    for i in range(4):
        shuffled[order[i]] = blocks[i]
    out[8:STORED_SIZE] = b"".join(shuffled)
    _crypt(out, 8, STORED_SIZE, chk)
    if len(out) > STORED_SIZE:
        _crypt(out, STORED_SIZE, len(out), pid)
    return bytes(out)


def plain(raw: bytes, gen: int) -> bytes:
    """The decrypted record, from either form; ValueError if it is neither."""
    if len(raw) not in sizes(gen):
        raise ValueError(f"{len(raw)} bytes is not a Generation {gen} record ({' or '.join(map(str, sizes(gen)))})")
    if checksum_valid(raw):
        return raw
    out = decrypt(raw)
    if not checksum_valid(out):
        raise ValueError("the checksum fails both as plain and as encrypted data")
    return out


def _text(raw: bytes, gen: int) -> str:
    chars = []
    for (code,) in struct.iter_unpack("<H", raw):
        if code == 0xFFFF or (gen == 5 and code == 0):
            break
        chars.append(_G4.get(code, "?") if gen == 4 else _G5.get(code, chr(code)))
    return "".join(chars)


def encode_g4(text: str, chars: int) -> bytes:
    """A name in Gen 4's characters: ``chars`` 16-bit codes, ended by 0xFFFF and padded with zeros. ValueError for a
    character outside what this module knows (letters, digits, space, common punctuation) or a name too long."""
    codes = {v: k for k, v in _G4.items()}
    if len(text) >= chars:
        raise ValueError(f"{text!r} is longer than {chars - 1} characters")
    try:
        out = [codes[c] for c in text]
    except KeyError as exc:
        raise ValueError(f"{text!r}: Gen 4 names here take letters, digits, spaces and common punctuation, "
                         f"not {exc.args[0]!r}") from None
    out.append(0xFFFF)
    out += [0] * (chars - len(out))
    return struct.pack(f"<{chars}H", *out)


def summary(data: bytes, gen: int) -> Summary:
    pid, = struct.unpack_from("<I", data, 0x00)
    species, item, tid, sid = struct.unpack_from("<HHHH", data, 0x08)
    exp, = struct.unpack_from("<I", data, 0x10)
    shiny = (tid ^ sid ^ (pid >> 16) ^ (pid & 0xFFFF)) < 8
    level = data[0x8C] if len(data) > STORED_SIZE else None
    return Summary(pid, species, item, tid, sid, exp, _text(data[0x48:0x5E], gen), _text(data[0x68:0x78], gen),
                   data[0x40] >> 3, data[0x5F], shiny, level)
