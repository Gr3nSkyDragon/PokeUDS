"""Console keys from an ``aes_keys.txt`` file (the format Citra and Azahar read).

UDS needs one console key: the normal key of AES keyslot 0x2D, which turns a game's passphrase
into the network's CCMP key (``pokeuds.uds.crypto.ccmp_key``). The file may give it directly as
``slot0x2DKeyN``, or as ``slot0x2DKeyX`` + ``slot0x2DKeyY`` together with ``generatorConstant``,
from which the normal key is derived the way the 3DS key scrambler does:

    NormalKey = ((KeyX ROL 2) XOR KeyY) + C) ROL 87        (128-bit arithmetic)

Keys are console secrets. They are read from the user's own file and never stored by this project.
"""

from __future__ import annotations

import re
from dataclasses import dataclass, field
from pathlib import Path

UDS_KEYSLOT = 0x2D
MASK128 = (1 << 128) - 1


def _rol128(value: int, shift: int) -> int:
    shift %= 128
    return ((value << shift) | (value >> (128 - shift))) & MASK128


def scramble(key_x: bytes, key_y: bytes, constant: bytes) -> bytes:
    x = int.from_bytes(key_x, "big")
    y = int.from_bytes(key_y, "big")
    c = int.from_bytes(constant, "big")
    normal = _rol128((((_rol128(x, 2) ^ y) + c) & MASK128), 87)
    return normal.to_bytes(16, "big")


@dataclass
class KeyFile:
    entries: dict[str, bytes] = field(default_factory=dict)

    @classmethod
    def load(cls, path: str | Path) -> "KeyFile":
        return cls.parse(Path(path).expanduser().read_text(encoding="utf-8", errors="replace"))

    @classmethod
    def parse(cls, text: str) -> "KeyFile":
        entries: dict[str, bytes] = {}
        for raw in text.splitlines():
            line = raw.split("#", 1)[0].strip()
            if not line or "=" not in line:
                continue
            name, value = (part.strip() for part in line.split("=", 1))
            try:
                key = bytes.fromhex(value)
            except ValueError:
                continue
            if len(key) >= 16:
                entries[name.lower()] = key[:16]
        return cls(entries)

    def get(self, name: str) -> bytes | None:
        return self.entries.get(name.lower())

    def normal_key(self, slot: int) -> bytes | None:
        prefix = f"slot0x{slot:02x}key"
        normal = self.get(prefix + "n")
        if normal:
            return normal
        key_x, key_y = self.get(prefix + "x"), self.get(prefix + "y")
        constant = self.get("generatorconstant")
        if key_x and key_y and constant:
            return scramble(key_x, key_y, constant)
        return None

    def uds_key(self) -> bytes:
        key = self.normal_key(UDS_KEYSLOT)
        if key is None:
            raise KeyError(
                "aes_keys.txt has no keyslot 0x2D key: add slot0x2DKeyN, or slot0x2DKeyX, "
                "slot0x2DKeyY and generatorConstant")
        return key


# --- Azahar's keys -------------------------------------------------------------------------------------------------
# Azahar builds its default keys into the program from src/core/hw/default_keys.h: one array, default_keys_enc, of a
# keys file encrypted with AES-CBC under an all-zero key and IV (its key.cpp decrypts it the same way at start). So
# the keys are in Azahar itself (azahar.exe, Azahar.app, the binary of a Linux install, the Android app's library) as
# well as in that header. A user keys file (sysdata/keys.txt) is plain text in the format above, with section lines
# such as ":AES" that parse skips.
AZAHAR_FILE = "azahar_aes_keys.txt"
_ARRAY = re.compile(r"default_keys_enc\s*\[\s*\]\s*=\s*\{([^}]*)\}")
# The end of a key line (a long hex value, then the line's end): a decrypted program has none by chance.
_KEY_LINE = re.compile(rb"[0-9a-fA-F]{24,}\r?\n")
_PROGRAM_LIMIT = 512 * 1024 * 1024            # larger than any Azahar build, small enough to read whole


def _text(path: Path) -> str | None:
    """The file as text, or None when it is a program (binary)."""
    data = path.read_bytes()[:65536]
    if b"\0" in data:
        return None
    return path.read_text(encoding="utf-8", errors="replace")


def _printable(byte: int) -> bool:
    return 32 <= byte < 127 or byte in (9, 10, 13)


def _keys_in_program(data: bytes) -> str | None:
    """Azahar's key text from a program's bytes: decrypting the whole file in CBC mode gives every block of the key
    blob but its first right (each block depends only on the one before), at one of 16 alignments; the first block
    is the one before that run, decrypted alone."""
    from Crypto.Cipher import AES

    for shift in range(16):
        body = data[shift:shift + (len(data) - shift) // 16 * 16]
        plain = AES.new(bytes(16), AES.MODE_CBC, iv=bytes(16)).decrypt(body)
        found = _KEY_LINE.search(plain)
        if found is None:
            continue
        start, end = found.start(), found.end()
        while start > 0 and _printable(plain[start - 1]):
            start -= 1
        while end < len(plain) and _printable(plain[end]):
            end += 1
        start = -(-start // 16) * 16          # the blob starts a block; printable bytes before that are chance
        text = plain[start:end].decode("ascii", errors="replace")
        if start >= 16:                       # its first block, decrypted alone (the IV is zero)
            head = AES.new(bytes(16), AES.MODE_ECB).decrypt(body[start - 16:start])
            if all(_printable(b) for b in head):
                text = head.decode("ascii") + text
        return text
    return None


def _program_files(path: Path):
    """The program files to look in: Azahar.app's binaries, an Android package's libraries, or the file itself."""
    if path.is_dir():                                           # Azahar.app (a folder on a Mac)
        folder = path / "Contents" / "MacOS"
        for entry in sorted(folder.iterdir() if folder.is_dir() else [], key=lambda f: -f.stat().st_size):
            if entry.is_file():
                yield entry.name, entry.read_bytes()
        return
    import zipfile

    if zipfile.is_zipfile(path):                                # an Azahar APK: its native libraries
        with zipfile.ZipFile(path) as package:
            for info in sorted(package.infolist(), key=lambda i: -i.file_size):
                if info.filename.endswith(".so") and info.file_size <= _PROGRAM_LIMIT:
                    yield info.filename, package.read(info)
        return
    if path.stat().st_size > _PROGRAM_LIMIT:
        raise ValueError(f"{path.name} is too large to be Azahar")
    yield path.name, path.read_bytes()


def read_azahar(path: str | Path) -> KeyFile:
    """The keys in Azahar: its program (azahar.exe, Azahar.app, a Linux binary, an Azahar APK), its source's
    default_keys.h, or an Azahar or Citra keys file."""
    path = Path(path).expanduser()
    text = None if path.is_dir() else _text(path)
    if text is None:
        for _name, data in _program_files(path):
            found = _keys_in_program(data)
            if found is not None:
                return KeyFile.parse(found)
        return KeyFile()
    array = _ARRAY.search(text)
    if array is None:
        return KeyFile.parse(text)
    blob = bytes(int(value, 0) & 0xFF for value in re.findall(r"0[xX][0-9a-fA-F]+|\d+", array.group(1)))
    if not blob or len(blob) % 16:
        raise ValueError(f"{path.name}: default_keys_enc is not whole AES blocks")
    from Crypto.Cipher import AES

    plain = AES.new(bytes(16), AES.MODE_CBC, iv=bytes(16)).decrypt(blob)
    pad = plain[-1]
    if 1 <= pad <= 16 and plain.endswith(bytes([pad]) * pad):
        plain = plain[:-pad]
    return KeyFile.parse(plain.decode("utf-8", errors="replace"))


def installed_azahar() -> list[Path]:
    """Where an installed Azahar's program usually is on this computer, those that exist: the Windows installer's,
    a Mac's Applications folder, a Linux package or Flatpak."""
    import os
    import shutil
    import sys

    places: list[Path] = []
    if sys.platform == "win32":
        for base in (os.environ.get("ProgramFiles"), os.environ.get("ProgramW6432"), os.environ.get("ProgramFiles(x86)"),
                     os.path.join(os.environ.get("LOCALAPPDATA", ""), "Programs")):
            if base:
                places.append(Path(base) / "Azahar" / "azahar.exe")
    elif sys.platform == "darwin":
        places += [Path("/Applications/Azahar.app"), Path.home() / "Applications" / "Azahar.app"]
    elif sys.platform.startswith("linux"):
        found = shutil.which("azahar")
        if found:
            places.append(Path(found))
        places += [Path("/var/lib/flatpak/app/org.azahar_emu.Azahar/current/active/files/bin/azahar"),
                   Path.home() / ".local/share/flatpak/app/org.azahar_emu.Azahar/current/active/files/bin/azahar"]
    seen, out = set(), []
    for place in places:
        if place.exists() and str(place).lower() not in seen:
            seen.add(str(place).lower())
            out.append(place)
    return out


def import_azahar(source: str | Path, target: str | Path) -> Path:
    """Write the keyslot 0x2D normal key from Azahar's keys (``read_azahar``) to ``target``, an aes_keys.txt holding
    only that key. KeyError if they have none."""
    key = read_azahar(source).normal_key(UDS_KEYSLOT)
    if key is None:
        raise KeyError(f"{Path(source).name} has no keyslot 0x2D key")
    target = Path(target)
    target.parent.mkdir(parents=True, exist_ok=True)
    target.write_text(f"# The keyslot 0x2D key, imported by PokeUDS from Azahar's {Path(source).name}\n"
                      f"slot0x2DKeyN={key.hex().upper()}\n", encoding="utf-8")
    return target
