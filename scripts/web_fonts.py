"""Fill gui/web/assets/fonts with the Japanese, Korean and Chinese fonts the phone apps draw text with.

    python scripts/web_fonts.py            # fetch what is missing, drop what Flet no longer asks for
    python scripts/web_fonts.py --check    # exits 1 when the folder does not match the installed Flet

The Android and iOS apps show the interface through Flet's web client, offline (gui/main.py, no_cdn), which draws
every letter itself: it cannot use the phone's own fonts. For a character Roboto lacks it fetches a piece of a Noto
font from ``assets/fonts/<family>/<version>/<file>.woff2`` on the app's own server, and without the piece shows a
box. Flet's client (flet_web's main.dart.js) lists every piece it may ask for; this mirrors the pieces of the CJK
families (Noto Sans JP, KR, SC, TC and HK) and of the symbol and emoji ones (Noto Sans Symbols, Symbols 2 and Math,
Noto Color Emoji), about 15 MB in all, from Google Fonts into gui/web, which gui/main.py
serves in web mode, so Japanese, Korean and Chinese names and translations show on a phone with no network. The
desktop app draws with the computer's fonts and does not carry them (scripts/build_exe.py leaves gui/web out).

The pieces' names change with Flet's version: run this after updating Flet (tests/test_web_fonts.py fails until
then). The fonts are under the SIL Open Font License 1.1; each family's OFL.txt is kept beside its pieces.
"""

from __future__ import annotations

import argparse
import hashlib
import json
import re
import sys
import urllib.request
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
FONTS = ROOT / "gui" / "web" / "assets" / "fonts"
FAMILIES = ("notosansjp", "notosanskr", "notosanssc", "notosanstc", "notosanshk",
            # the symbols the games put in names and the interface may show (♪, ☆, ♂...), and emoji
            "notosanssymbols", "notosanssymbols2", "notosansmath", "notocoloremoji")
SOURCE = "https://fonts.gstatic.com/s/"
LICENSE = "https://raw.githubusercontent.com/google/fonts/main/ofl/{family}/OFL.txt"
MANIFEST = "fonts.json"          # Flet's version and each piece's SHA-256


def flet_version() -> str:
    import flet_web.version

    return flet_web.version.version


def wanted() -> list[str]:
    """Every CJK piece the installed Flet's web client may ask for, as paths under assets/fonts."""
    import flet_web

    script = (Path(flet_web.__file__).parent / "web" / "main.dart.js").read_text(encoding="utf-8", errors="replace")
    pattern = r'"((?:' + "|".join(FAMILIES) + r')/v\d+/[A-Za-z0-9_\-]+(?:\.\d+)?\.woff2)"'
    return sorted(set(re.findall(pattern, script)))


def fetch(url: str) -> bytes:
    request = urllib.request.Request(url, headers={"User-Agent": "pokeuds-web-fonts"})
    with urllib.request.urlopen(request, timeout=60) as response:
        return response.read()


def problems() -> list[str]:
    """What is missing or left over in gui/web/assets/fonts for the installed Flet."""
    want = set(wanted())
    have = {p.relative_to(FONTS).as_posix() for p in FONTS.rglob("*.woff2")} if FONTS.exists() else set()
    out = [f"missing {name}" for name in sorted(want - have)] + [f"not asked for {name}" for name in sorted(have - want)]
    out += [f"no licence for {family}" for family in FAMILIES if not (FONTS / family / "OFL.txt").exists()]
    return out


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument("--check", action="store_true", help="only say whether the folder matches the installed Flet")
    args = parser.parse_args()
    if args.check:
        found = problems()
        for line in found[:20]:
            print(line)
        print(f"{len(found)} problems" if found else f"gui/web/assets/fonts matches Flet {flet_version()}")
        return 1 if found else 0
    want = wanted()
    if not want:
        raise SystemExit("found no CJK font pieces in flet_web's main.dart.js: has the format changed?")
    for path in FONTS.rglob("*.woff2") if FONTS.exists() else []:
        if path.relative_to(FONTS).as_posix() not in want:
            path.unlink()
    todo = [name for name in want if not (FONTS / name).exists()]

    def get(name: str) -> None:
        target = FONTS / name
        target.parent.mkdir(parents=True, exist_ok=True)
        target.write_bytes(fetch(SOURCE + name))

    with ThreadPoolExecutor(8) as pool:
        list(pool.map(get, todo))
    for family in FAMILIES:
        if not (FONTS / family / "OFL.txt").exists():
            (FONTS / family / "OFL.txt").write_bytes(fetch(LICENSE.format(family=family)))
    for folder in [p for p in FONTS.rglob("*") if p.is_dir()]:
        if not any(folder.iterdir()):
            folder.rmdir()
    pieces = {name: hashlib.sha256((FONTS / name).read_bytes()).hexdigest() for name in want}
    (FONTS / MANIFEST).write_text(json.dumps({"flet": flet_version(), "pieces": pieces}, indent=1) + "\n",
                                  encoding="utf-8")
    size = sum((FONTS / name).stat().st_size for name in want)
    print(f"{len(want)} pieces ({size / 1e6:.1f} MB) for Flet {flet_version()}, {len(todo)} fetched, in {FONTS}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
