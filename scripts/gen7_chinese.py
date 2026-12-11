"""Write pokeuds/app/data/gen7_zh.json: the characters Sun/Moon and Ultra Sun/Ultra Moon keep their Chinese text in,
and the symbols Gen 6 and 7 keep among the same private codes.

    python scripts/gen7_chinese.py

The Gen 7 games store a Chinese name's characters in a private block of codes (from U+E800) and turn them into the
real ones only on screen; PKHeX.Core does the same (StringConverter7ZH). This asks the PKHeX helper to read a record
holding each private code in its nickname and keeps what it says each one is, so the bank (pokeuds.pkx) can show
those names without PKHeX. Needs the helper (docs/pkhex.md).
"""

import json
import struct
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from pokeuds import pkhex, pkx  # noqa: E402

OUT = Path(__file__).resolve().parents[1] / "pokeuds" / "app" / "data" / "gen7_zh.json"
# The Chinese block (PKHeX's runs 0xE800-0xEE26; probed past its end so nothing is missed), and the symbols Gen 6 and 7
# keep among the private codes too (the gender signs of Nidoran's names, 0xE08E and 0xE08F).
RANGES = ((0xE000, 0xE100), (0xE800, 0xF000))


def main() -> int:
    helper = pkhex.shared()
    template = bytearray(pkx.to_stored(helper.build("usum", 25).data))
    template[0xE3] = 9                                      # Chinese (Simplified)
    table: dict[str, str] = {}
    starts = [(start, last) for first, last in RANGES for start in range(first, last, 12)]
    for start, last in starts:
        codes = list(range(start, min(start + 12, last)))
        record = bytearray(template)
        record[0x40:0x5A] = b"\0" * 26
        for i, code in enumerate(codes):
            struct.pack_into("<H", record, 0x40 + 2 * i, code)
        nickname = helper.check("usum", pkx.fix_checksum(bytes(record))).summary["nickname"]
        if len(nickname) != len(codes):
            raise SystemExit(f"U+{start:04X}: PKHeX read {len(nickname)} characters for {len(codes)}")
        for code, shown in zip(codes, nickname):
            if not 0xE000 <= ord(shown) <= 0xF8FF:
                table[chr(code)] = shown
    OUT.parent.mkdir(parents=True, exist_ok=True)
    OUT.write_text(json.dumps(table, ensure_ascii=False, separators=(",", ":")) + "\n", encoding="utf-8")
    print(f"wrote {len(table)} characters to {OUT}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
