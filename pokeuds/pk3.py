"""Generation 3 Pokemon records (``.pk3``: Ruby, Sapphire, Emerald, FireRed, LeafGreen), read for the bank.

A record is 80 bytes in a box and 100 in a party. Decrypted (as PKHeX writes a .pk3) the 48 bytes after the 32-byte
header are four 12-byte blocks in order: growth, moves, EVs, the rest. Encrypted (an .ek3, or straight from a save) they
are shuffled by ``PID % 24`` and XORed with ``PID ^ OTID``. The checksum at 0x1C is the 16-bit sum of the 48 bytes' words.

Gen 3 numbers its species its own way from Treecko on (``national``), and writes names in one of two character tables,
Japanese or Western. Offsets and tables follow PKHeX (PK3.cs, SpeciesConverter.cs, StringConverter3.cs).
"""

from __future__ import annotations

import struct
from dataclasses import dataclass

from .pkx import BLOCK_POSITION

STORED_SIZE, PARTY_SIZE = 80, 100
SIZES = (STORED_SIZE, PARTY_SIZE)
HEADER, BLOCK = 32, 12
UNOWN = 201

# The game's number -> the National Dex, for 277-411 (1-251 are the same in both).
_LATE = (
    252, 253, 254, 255, 256, 257, 258, 259, 260, 261, 262, 263, 264, 265, 266, 267, 268, 269, 270, 271, 272, 273, 274, 275,
    290, 291, 292, 276, 277, 285, 286, 327, 278, 279, 283, 284, 320, 321, 300, 301, 352, 343, 344, 299, 324, 302, 339, 340,
    370, 341, 342, 349, 350, 318, 319, 328, 329, 330, 296, 297, 309, 310, 322, 323, 363, 364, 365, 331, 332, 361, 362, 337,
    338, 298, 325, 326, 311, 312, 303, 307, 308, 333, 334, 360, 355, 356, 315, 287, 288, 289, 316, 317, 357, 293, 294, 295,
    366, 367, 368, 359, 353, 354, 336, 335, 369, 304, 305, 306, 351, 313, 314, 345, 346, 347, 348, 280, 281, 282, 371, 372,
    373, 374, 375, 376, 377, 378, 379, 382, 383, 384, 380, 381, 385, 386, 358,
)
_JAPANESE = (
    '\u3000\u3042\u3044\u3046\u3048\u304a\u304b\u304d\u304f\u3051\u3053\u3055\u3057\u3059\u305b\u305d'
    '\u305f\u3061\u3064\u3066\u3068\u306a\u306b\u306c\u306d\u306e\u306f\u3072\u3075\u3078\u307b\u307e'
    '\u307f\u3080\u3081\u3082\u3084\u3086\u3088\u3089\u308a\u308b\u308c\u308d\u308f\u3092\u3093\u3041'
    '\u3043\u3045\u3047\u3049\u3083\u3085\u3087\u304c\u304e\u3050\u3052\u3054\u3056\u3058\u305a\u305c'
    '\u305e\u3060\u3062\u3065\u3067\u3069\u3070\u3073\u3076\u3079\u307c\u3071\u3074\u3077\u307a\u307d'
    '\u3063\u30a2\u30a4\u30a6\u30a8\u30aa\u30ab\u30ad\u30af\u30b1\u30b3\u30b5\u30b7\u30b9\u30bb\u30bd'
    '\u30bf\u30c1\u30c4\u30c6\u30c8\u30ca\u30cb\u30cc\u30cd\u30ce\u30cf\u30d2\u30d5\u30d8\u30db\u30de'
    '\u30df\u30e0\u30e1\u30e2\u30e4\u30e6\u30e8\u30e9\u30ea\u30eb\u30ec\u30ed\u30ef\u30f2\u30f3\u30a1'
    '\u30a3\u30a5\u30a7\u30a9\u30e3\u30e5\u30e7\u30ac\u30ae\u30b0\u30b2\u30b4\u30b6\u30b8\u30ba\u30bc'
    '\u30be\u30c0\u30c2\u30c5\u30c7\u30c9\u30d0\u30d3\u30d6\u30d9\u30dc\u30d1\u30d4\u30d7\u30da\u30dd'
    '\u30c3\uff10\uff11\uff12\uff13\uff14\uff15\uff16\uff17\uff18\uff19\uff01\uff1f\u3002\u30fc\u30fb'
    '\u2026\u300e\u300f\u300c\u300d\u2642\u2640\u5186\uff0e\xd7\uff0f\uff21\uff22\uff23\uff24\uff25'
    '\uff26\uff27\uff28\uff29\uff2a\uff2b\uff2c\uff2d\uff2e\uff2f\uff30\uff31\uff32\uff33\uff34\uff35'
    '\uff36\uff37\uff38\uff39\uff3a\uff41\uff42\uff43\uff44\uff45\uff46\uff47\uff48\uff49\uff4a\uff4b'
    '\uff4c\uff4d\uff4e\uff4f\uff50\uff51\uff52\uff53\uff54\uff55\uff56\uff57\uff58\uff59\uff5a\u25ba'
    '\uff1a\xc4\xd6\xdc\xe4\xf6\xfc\u2191\u2193\u2190\u2192\uff0b????'
)
_WESTERN = (
    ' \xc0\xc1\xc2\xc7\xc8\xc9\xca\xcb\xcc\u3053\xce\xcf\xd2\xd3\xd4'
    '\u0152\xd9\xda\xdb\xd1\xdf\xe0\xe1\u306d\xe7\xe8\xe9\xea\xeb\xec\u307e'
    '\xee\xef\xf2\xf3\xf4\u0153\xf9\xfa\xfb\xf1\xba\xaa?&+\u3042'
    '\u3043\u3045\u3047\u3049\u3083=;\u304c\u304e\u3050\u3052\u3054\u3056\u3058\u305a\u305c'
    '\u305e\u3060\u3062\u3065\u3067\u3069\u3070\u3073\u3076\u3079\u307c\u3071\u3074\u3077\u307a\u307d'
    '\u3063\xbf\xa1??\u30aa\u30ab\u30ad\u30af\u30b1\xcd%()\u30bb\u30bd'
    '\u30bf\u30c1\u30c4\u30c6\u30c8\u30ca\u30cb\u30cc\xe2\u30ce\u30cf\u30d2\u30d5\u30d8\u30db\xed'
    '\u30df\u30e0\u30e1\u30e2\u30e4\u30e6\u30e8\u30e9\u30ea\u2191\u2193\u2190\uff0b\u30f2\u30f3\u30a1'
    '\u30a3\u30a5\u30a7\u30a9?<>\u30ac\u30ae\u30b0\u30b2\u30b4\u30b6\u30b8\u30ba\u30bc'
    '\u30be\u30c0\u30c2\u30c5\u30c7\u30c9\u30d0\u30d3\u30d6\u30d9\u30dc\u30d1\u30d4\u30d7\u30da\u30dd'
    '\u30c30123456789!?.-\xb7'
    "\u2026\u201c\u201d\u2018'\u2642\u2640$,\xd7/ABCDE"
    'FGHIJKLMNOPQRSTU'
    'VWXYZabcdefghijk'
    'lmnopqrstuvwxyz\u25ba'
    ':\xc4\xd6\xdc\xe4\xf6\xfc?????????'
)


@dataclass(frozen=True)
class Summary:
    pid: int
    species: int                  # National Dex
    held_item: int
    tid: int
    sid: int
    exp: int
    nickname: str
    ot_name: str
    form: int
    version: int
    shiny: bool
    egg: bool
    level: int | None             # a party record's; a box record's comes from its experience


def national(index: int) -> int:
    """The National Dex number of a Gen 3 species index, 0 for one that is no Pokemon."""
    if 1 <= index <= 251:
        return index
    return _LATE[index - 277] if 277 <= index < 277 + len(_LATE) else 0


def checksum(data: bytes) -> int:
    return sum(struct.unpack_from("<24H", data, HEADER)) & 0xFFFF


def checksum_valid(data: bytes) -> bool:
    return len(data) in SIZES and struct.unpack_from("<H", data, 0x1C)[0] == checksum(data)


def fix_checksum(data: bytes) -> bytes:
    out = bytearray(data)
    struct.pack_into("<H", out, 0x1C, checksum(out))
    return bytes(out)


def _xor(data: bytearray) -> None:
    key = struct.unpack_from("<I", data, 0)[0] ^ struct.unpack_from("<I", data, 4)[0]
    for offset in range(HEADER, STORED_SIZE, 4):
        struct.pack_into("<I", data, offset, struct.unpack_from("<I", data, offset)[0] ^ key)


def _blocks(data: bytes) -> list[bytes]:
    return [bytes(data[HEADER + BLOCK * i:HEADER + BLOCK * (i + 1)]) for i in range(4)]


def decrypt(raw: bytes) -> bytes:
    """An encrypted record (shuffled, XORed) as the decrypted one."""
    out = bytearray(raw)
    _xor(out)
    order = BLOCK_POSITION[struct.unpack_from("<I", out, 0)[0] % 24]
    blocks = _blocks(out)
    out[HEADER:STORED_SIZE] = b"".join(blocks[order[i]] for i in range(4))
    return bytes(out)


def encrypt(plain_record: bytes) -> bytes:
    """A decrypted record as a game keeps it: checksum set, blocks shuffled, XORed."""
    out = bytearray(fix_checksum(plain_record))
    order = BLOCK_POSITION[struct.unpack_from("<I", out, 0)[0] % 24]
    blocks, shuffled = _blocks(out), [b""] * 4
    for i in range(4):
        shuffled[order[i]] = blocks[i]
    out[HEADER:STORED_SIZE] = b"".join(shuffled)
    _xor(out)
    return bytes(out)


def plain(raw: bytes) -> bytes:
    """The decrypted record, from either form; ValueError if it is neither."""
    if len(raw) not in SIZES:
        raise ValueError(f"{len(raw)} bytes is not a Generation 3 record ({STORED_SIZE} or {PARTY_SIZE})")
    if checksum_valid(raw):
        return raw
    out = decrypt(raw)
    if not checksum_valid(out):
        raise ValueError("the checksum fails both as plain and as encrypted data")
    return out


def _text(raw: bytes, japanese: bool) -> str:
    table, chars = (_JAPANESE if japanese else _WESTERN), []
    for code in raw:
        if code == 0xFF:
            break
        chars.append(table[code])
    return "".join(chars).strip("\u3000 ")


def _form(species: int, pid: int) -> int:
    """Unown's letter, which is in its PID. (A Deoxys takes the form of the game it is in: none of its own.)"""
    if species == UNOWN:
        return ((pid >> 24 & 3) << 6 | (pid >> 16 & 3) << 4 | (pid >> 8 & 3) << 2 | pid & 3) % 28
    return 0


def summary(data: bytes) -> Summary:
    pid, = struct.unpack_from("<I", data, 0)
    tid, sid = struct.unpack_from("<HH", data, 4)
    index, item = struct.unpack_from("<HH", data, 0x20)
    exp, = struct.unpack_from("<I", data, 0x24)
    origins, = struct.unpack_from("<H", data, 0x46)
    ivs, = struct.unpack_from("<I", data, 0x48)
    japanese = data[0x12] == 1
    species, version = national(index), origins >> 7 & 15
    return Summary(pid, species, item, tid, sid, exp, _text(data[0x08:0x12], japanese), _text(data[0x14:0x1B], japanese),
                   _form(species, pid), version, (tid ^ sid ^ (pid >> 16) ^ (pid & 0xFFFF)) < 8,
                   bool(ivs >> 30 & 1), data[0x54] if len(data) == PARTY_SIZE else None)
