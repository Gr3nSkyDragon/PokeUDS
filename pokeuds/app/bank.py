"""The bank: the Pokemon the app keeps between trades.

Each record is a file in its generation's folder inside the bank folder (``default_folder``, or Settings' bank
folder); what the app knows about it is a ``.json`` of the same name in the hidden ``.info`` folder at the top, so the
bank shows only Pokemon:

    Gen 6/20261104-153012_025_Sparky_1a2b3c4d.pk6    the record, as PKHeX writes it (decrypted, stored): Gen 1 .pk1,
                                                     Gen 2 .pk2, Gen 3 .pk3, Gen 4 .pk4, Gen 5 .pk5, Gen 6 .pk6, Gen 7 .pk7,
                                                     Gen 8 .pk8 (a Sword/Shield
                                                     copy the Escape Rope made)
    Gen 2/20261104-153012_155_Cynda_1a2b3c4d.mail    a Gen 2 Pokemon's mail, when it holds one (beside its .pk2,
                                                     where the trade reads it)
    .info/20261104-153012_025_Sparky_1a2b3c4d.json   {"source", "created", "origin", "game", "note", "legal", ...}
    .info/received.json                              the received files already deposited
    .gts/                                            the GTS's listings and offers (pokeuds.app.gts)

A bank from before ``.info`` (the ``.json`` beside each record) is tidied into it, and one from before the generation
folders (every record at the top) sorted into them, the first time it is opened. A record's ``.info`` is named by its
id, which sorting does not change, so it stays where it is.

Records are kept once: a Pokemon already banked is not added again, even when a trade changed what a
trade changes (``identity``): the same Abra traded to a 3DS and back carries the 3DS player as its handler,
their memories and a new checksum, and is still the same Abra. What a trade receives lands in the output
folder first (pokeuds.received) and is deposited from there.
"""

from __future__ import annotations

import hashlib
import json
import os
import re
import shutil
import struct
import sys
import time
from dataclasses import dataclass, field
from pathlib import Path

from .. import gbpk, pk3, pk45, pk8, pkx, species
from .settings import data_dir, system_data_dir

EXTENSIONS = (".pk1", ".pk2", ".pk3", ".pk4", ".pk5", ".pk6", ".pk7", ".pk8")
IMPORTABLE = EXTENSIONS + (".ek3", ".ek4", ".ek5", ".ek6", ".ek7", ".ek8")
SOURCES = {"received": "Received", "imported": "Imported", "built": "Built", "converted": "Converted",
           "gift": "Mystery Gift", "migrated": "Migrated", "gts": "GTS", "save": "Save file"}
_UNSAFE = re.compile(r"[^\w\-]+", re.UNICODE)
# The game language's tag, as the games' summary screens show it, by PKHeX's LanguageID (what Gen 3-8 records hold) and
# by the bank's names for a Game Boy game's language (pokeuds.games.vc.LANGUAGES).
LANGUAGE_TAGS = {1: "JPN", 2: "ENG", 3: "FRE", 4: "ITA", 5: "GER", 7: "SPA", 8: "KOR", 9: "CHS", 10: "CHT"}
GB_LANGUAGE_TAGS = {"jp": "JPN", "en": "ENG", "fr": "FRE", "it": "ITA", "de": "GER", "es": "SPA", "kr": "KOR"}
LANGUAGE_NAMES = {"JPN": "Japanese", "ENG": "English", "FRE": "French", "ITA": "Italian", "GER": "German",
                  "SPA": "Spanish", "KOR": "Korean", "CHS": "Chinese (Simplified)", "CHT": "Chinese (Traditional)"}


PORTABLE = "Bank"           # the packaged Windows app's bank, beside PokeUDS.exe
PORTABLE_ON = ("win32",)    # a Mac app bundle is replaced whole by an update and is often read-only
INFO = ".info"              # inside a bank: the records' .json and received.json, hidden
SEEN = "received.json"
# Each format in its own folder, named as the Bank page's filters name the generations. One folder per format, not
# per filter: the Game Boy filter holds two formats, and a .mail goes with a .pk2 only.
FOLDERS = {"pk1": "Gen 1", "pk2": "Gen 2", "pk3": "Gen 3", "pk4": "Gen 4", "pk5": "Gen 5", "pk6": "Gen 6", "pk7": "Gen 7",
           "pk8": "Gen 8"}
_portable: dict[Path, Path | None] = {}
_tidied: set[Path] = set()


_RECEIVED_LANGUAGE = re.compile(r"_(?:rby|gsc|timecapsule)-([a-z]{2})_trade\d+_")


def received_language(name: str) -> str:
    """The language of the Virtual Console title a received file came from ("de", "jp"...), which pokeuds.vc.trade
    keeps in the file's name; "" when the name carries none (older files, or PokeUDS hosted)."""
    found = _RECEIVED_LANGUAGE.search(name)
    return found.group(1) if found else ""


def language_of(path: str | Path) -> str:
    """The game language of a .pk1/.pk2 file: a Japanese record by its size, else what the bank keeps beside it
    (``.info``), else what a received file's name says; "" when nothing does. A record does not hold its own."""
    path = Path(path)
    try:
        if len(path.read_bytes()) in (gbpk.PK1_SIZE_JP, gbpk.PK2_SIZE_JP):
            return "jp"
    except OSError:
        return ""
    for meta in (path.parent.parent / INFO / f"{path.stem}.json", path.parent / INFO / f"{path.stem}.json",
                 path.with_suffix(".json")):
        try:
            language = json.loads(meta.read_text(encoding="utf-8")).get("language", "")
        except (OSError, ValueError, AttributeError):
            continue
        if isinstance(language, str) and language:
            return language
    return received_language(path.name)


def default_folder() -> Path:
    """Where the bank lives when Settings names no folder.

    The packaged Windows app keeps it in ``Bank`` beside PokeUDS.exe: the release zip holds no such folder, so an
    update unzipped over the app's folder leaves it as it is. From source, in the Mac app (whose bundle an update
    replaces), with ``POKEUDS_DATA`` set, or when the exe's folder cannot be written (Program Files), it is
    ``<data>/bank`` (on a Mac, ``~/Library/Application Support/PokeUDS/bank``)."""
    if getattr(sys, "frozen", False) and sys.platform in PORTABLE_ON and not os.environ.get("POKEUDS_DATA"):
        from .home import install_folder

        if (folder := portable_folder(install_folder())) is not None:
            return folder
    return data_dir() / "bank"


def portable_folder(app_folder: Path) -> Path | None:
    """``app_folder/Bank``, made the first time, with the records of the old ``<data>/bank`` copied into it once
    (the old folder is left as it was). None when the folder cannot be written."""
    if app_folder in _portable:
        return _portable[app_folder]
    folder = app_folder / PORTABLE
    try:
        fresh = not folder.exists()
        folder.mkdir(parents=True, exist_ok=True)
        probe = folder / ".write-test"
        probe.write_bytes(b"")
        probe.unlink()
        legacy = system_data_dir() / "bank"
        if fresh and legacy.is_dir() and legacy.resolve() != folder.resolve():
            for item in legacy.iterdir():
                if item.is_file() and not (folder / item.name).exists():
                    shutil.copy2(item, folder / item.name)
                elif item.is_dir() and (item.name == INFO or item.name in FOLDERS.values()):
                    shutil.copytree(item, folder / item.name, dirs_exist_ok=True)
    except OSError:
        folder = None
    _portable[app_folder] = folder
    return folder


@dataclass(frozen=True)
class Entry:
    id: str
    path: Path
    extension: str           # "pk1", "pk2", "pk3", "pk4", "pk5", "pk6", "pk7", "pk8"
    generation: int
    dex: int
    species: str
    nickname: str
    level: int | None
    shiny: bool
    ot: str
    tid: int
    held_item: int
    source: str              # a SOURCES key
    created: float
    origin: str = ""         # the file it came from
    note: str = ""
    legal: bool | None = None
    report: str = ""
    has_mail: bool = False
    meta: dict = field(default_factory=dict, compare=False, repr=False)
    form: int = 0            # Gen 3-8: the form (Alolan, Unown's letter...), for its sprite
    language: str = ""       # the game language's tag (LANGUAGE_TAGS: "JPN", "ENG"...); "" when not known
    identity: str = field(default="", compare=False, repr=False)    # the same Pokemon after a trade (``identity``)
    sha256: str = field(default="", compare=False, repr=False)      # of the file as it is

    @property
    def when(self) -> str:
        return time.strftime("%Y-%m-%d %H:%M", time.localtime(self.created))

    def own_name(self) -> str:
        """The name the Pokemon carries, in its own language, then the species in English when that differs: a
        Japanese Sentret never nicknamed is "オタチ (Sentret)", an English Pikachu named Sparky "Sparky (Pikachu)", one
        not nicknamed "Pikachu" (an all-capitals Gen 1-3 name too)."""
        if not self.nickname or self.nickname.upper() == self.species.upper():
            return self.species
        return f"{self.nickname} ({self.species})"

    def describe(self) -> str:
        level = f" Lv {self.level}" if self.level else ""
        return f"{self.own_name()}{level}, OT {self.ot} {self.shown_tid()}"

    def shown_tid(self) -> str:
        """The trainer ID as the game shows it: five digits, six from Gen 7 on."""
        return f"{self.tid:06d}" if self.generation >= 7 else f"{self.tid:05d}"

    def data(self) -> bytes:
        return self.path.read_bytes()


# -- reading records ------------------------------------------------------------------------------

@dataclass
class Parsed:
    content: bytes           # what the bank writes: a .pk1/.pk2 as is, a Gen 3-8 record decrypted and stored
    extension: str
    generation: int
    dex: int
    nickname: str
    level: int | None
    shiny: bool
    ot: str
    tid: int
    held_item: int
    form: int = 0
    family: str = "intl"     # a Game Boy record's language family (pokeuds.vc.gbtext); "intl" for Gen 6-8
    language: str = ""       # LANGUAGE_TAGS' tag: from the record for Gen 3-8, from what the bank knows for Gen 1/2


def parse(path: str | Path, raw: bytes | None = None, language: str = "") -> Parsed:
    """Read a .pk1-.pk8 (or an .ek3-.ek8), or raise ValueError saying why it is not one. ``language`` is a Game
    Boy record's game language, which tells a Korean one (the size tells a Japanese one)."""
    path = Path(path)
    raw = Path(path).expanduser().read_bytes() if raw is None else raw
    ext = path.suffix.lower()
    if ext in (".pk1", ".pk2"):
        record = gbpk.Record.from_file(raw, "kr" if language == "kr" else None)
        if record.dex == 0:
            raise ValueError(f"{path.name}: not a real species (index {record.data[0]:#04x})")
        if f".{record.extension}" != ext:
            raise ValueError(f"{path.name}: the file holds a Generation {record.generation} Pokemon")
        shiny = record.generation == 2 and _gen2_shiny(record.data[21:23])   # Gen 1 has no shininess
        tag = GB_LANGUAGE_TAGS.get(language) or {"jp": "JPN", "kr": "KOR"}.get(record.family, "")
        return Parsed(raw, ext[1:], record.generation, record.dex, record.nickname_text(), record.level,
                      shiny, record.ot_text(), record.ot_id, record.held_item, family=record.family, language=tag)
    if ext in (".pk3", ".ek3"):
        try:
            plain = pk3.plain(raw)
        except ValueError as exc:
            raise ValueError(f"{path.name}: {exc}") from None
        s = pk3.summary(plain)
        if not s.species:
            raise ValueError(f"{path.name}: not a real Generation 3 species")
        level = s.level or species.level_for_exp(s.species, s.exp)
        return Parsed(plain[:pk3.STORED_SIZE], "pk3", 3, s.species, s.nickname, level, s.shiny, s.ot_name, s.tid,
                      s.held_item, form=s.form, language=LANGUAGE_TAGS.get(plain[0x12], ""))
    if ext in (".pk4", ".pk5", ".ek4", ".ek5"):
        gen = pk45.generation_of(ext)
        try:
            plain = pk45.plain(raw, gen)
        except ValueError as exc:
            raise ValueError(f"{path.name}: {exc}") from None
        s = pk45.summary(plain, gen)
        if not 0 < s.species <= pk45.MAX_SPECIES[gen]:
            raise ValueError(f"{path.name}: species {s.species} does not exist in Generation {gen}")
        level = s.level or species.level_for_exp(s.species, s.exp)
        return Parsed(plain[:pk45.STORED_SIZE], f"pk{gen}", gen, s.species, s.nickname, level, s.shiny, s.ot_name,
                      s.tid, s.held_item, form=s.form, language=LANGUAGE_TAGS.get(plain[0x17], ""))
    if ext in (".pk6", ".pk7", ".ek6", ".ek7"):
        if len(raw) not in pkx.SIZES:
            raise ValueError(f"{path.name}: {len(raw)} bytes is not a Generation 6/7 record (232 or 260)")
        plain = raw if pkx.checksum_valid(raw) else pkx.decrypt(raw)
        if not pkx.checksum_valid(plain):
            raise ValueError(f"{path.name}: checksum fails both as plain and as encrypted data")
        s = pkx.summary(plain)
        gen = 6 if ext in (".pk6", ".ek6") else 7
        fmt = pkx.PK6 if gen == 6 else pkx.PK7
        if not 0 < s.species <= fmt.max_species:
            raise ValueError(f"{path.name}: species {s.species} does not exist in Generation {gen}")
        level = s.level or species.level_for_exp(s.species, int.from_bytes(plain[0x10:0x14], "little"))
        return Parsed(pkx.to_stored(plain), f"pk{gen}", gen, s.species, pkx.shown(s.nickname), level, s.shiny, pkx.shown(s.ot_name),
                      s.tid if gen == 6 else _g7_tid(plain), s.held_item, form=plain[0x1D] >> 3,
                      language=LANGUAGE_TAGS.get(s.language, ""))
    if ext in (".pk8", ".ek8"):
        if len(raw) not in pk8.SIZES:
            raise ValueError(f"{path.name}: {len(raw)} bytes is not a Sword/Shield record (328 or 344)")
        try:
            plain = pk8.plain(raw)
        except ValueError as exc:
            raise ValueError(f"{path.name}: {exc}") from None
        s = pk8.summary(plain)
        # The bank holds the Pokemon the 3DS games know: a Galar newcomer has no place in any of them.
        if not 0 < s.species <= pkx.PK7.max_species:
            raise ValueError(f"{path.name}: the bank keeps Sword/Shield Pokemon of the 3DS games' species "
                             f"(1-{pkx.PK7.max_species}), not species {s.species}")
        level = s.level or species.level_for_exp(s.species, s.exp)
        return Parsed(pk8.to_stored(plain), "pk8", 8, s.species, s.nickname, level, s.shiny, s.ot_name,
                      s.shown_tid, s.held_item, form=s.form, language=LANGUAGE_TAGS.get(s.language, ""))
    raise ValueError(f"{path.name}: not a Pokemon file ({', '.join(IMPORTABLE)})")


# What a trade writes into a record, blanked when telling whether two records are the same Pokemon.
# Gen 6/7 (the stored record): the checksum; the handling trainer's name, gender, the current-handler flag,
# the geolocations, the handler's friendship, affection and memory, Amie fullness and enjoyment
# (0x78-0xAF); the original trainer's friendship, affection and memory (0xCA-0xD0).
TRADE_FIELDS_PKX = ((0x06, 0x08), (0x78, 0xB0), (0xCA, 0xD1))
# Sword/Shield (the stored record): the checksum; the handling trainer (0xA8-0xCD); fullness and enjoyment; the
# original trainer's friendship and memory (0x112-0x118).
TRADE_FIELDS_PK8 = ((0x06, 0x08), (0xA8, 0xCE), (0xDC, 0xDE), (0x112, 0x119))
# Gen 2 (.pk2 file: 01 species FF, then the party struct): friendship, which a trade sets anew.
TRADE_FIELDS_PK2 = ((3 + 27, 3 + 28),)


def identity(parsed: Parsed) -> str:
    """A digest that is the same for a Pokemon before and after it went through trades: the record without
    what a trade writes into it (TRADE_FIELDS_*). Anything else, a level, a move, an evolution, still counts."""
    blank = {"pk6": TRADE_FIELDS_PKX, "pk7": TRADE_FIELDS_PKX, "pk8": TRADE_FIELDS_PK8,
             "pk2": TRADE_FIELDS_PK2}.get(parsed.extension, ())
    data = bytearray(parsed.content)
    for start, end in blank:
        data[start:end] = bytes(end - start)
    return hashlib.sha256(parsed.extension.encode() + bytes(data)).hexdigest()


def _gen2_shiny(dvs: bytes) -> bool:
    """pokecrystal CheckShininess: Defense, Speed and Special DVs 10, Attack 2, 3, 6, 7, 10, 11, 14 or 15."""
    atk, dfn, spd, spc = dvs[0] >> 4, dvs[0] & 15, dvs[1] >> 4, dvs[1] & 15
    return dfn == 10 and spd == 10 and spc == 10 and atk in (2, 3, 6, 7, 10, 11, 14, 15)


def _g7_tid(plain: bytes) -> int:
    """Gen 7 shows a six-digit trainer ID: (SID << 16 | TID) mod 1,000,000."""
    tid, sid = struct.unpack_from("<HH", plain, 0x0C)
    return ((sid << 16) | tid) % 1_000_000


# -- the folder -----------------------------------------------------------------------------------

# Bank folder -> record path -> (the stamps of its files, the entry read from them). The pages list the bank at every
# redraw, so ``Bank.entries`` reads again only what changed.
_held: dict[Path, dict[str, tuple[tuple, Entry]]] = {}


def _places(folder: Path) -> list[Path]:
    """Where a bank folder's records are: in its generation folders, and at the top (a bank not sorted yet, or a plain
    folder of Pokemon files such as the received folder). Nothing deeper: ``.gts`` holds records that left the bank."""
    return [folder, *(folder / name for name in FOLDERS.values())]


def _listing(folder: Path) -> dict[str, os.DirEntry]:
    """What a folder holds, by name; nothing when it cannot be read."""
    try:
        with os.scandir(folder) as found:
            return {file.name: file for file in found}
    except OSError:
        return {}


def _is_record(file: os.DirEntry) -> bool:
    return os.path.splitext(file.name)[1].lower() in EXTENSIONS and file.is_file()


def _stamp(file: os.DirEntry | None) -> tuple | None:
    """What changes when the file does: its time, size and number. None when there is no file."""
    try:
        st = file.stat() if file else None
    except OSError:             # gone since the folder was listed
        st = None
    return st and (st.st_mtime_ns, st.st_size, st.st_ino)


def record_files(folder: str | Path) -> list[Path]:
    """The Pokemon files in a bank folder (``_places``)."""
    return [Path(file.path) for place in _places(Path(folder)) for file in _listing(place).values() if _is_record(file)]


def current_path(path: str | Path) -> str:
    """Where a bank record is now: a path saved before its bank was sorted into generation folders (a trade queue's)
    gives the record in its folder. Any other path comes back as it was."""
    p = Path(path)
    ext = p.suffix.lower().lstrip(".")
    if ext not in FOLDERS or p.exists():
        return str(path)
    moved = p.parent / FOLDERS[ext] / p.name
    return str(moved) if moved.is_file() else str(path)


def _move(source: Path, target: Path) -> None:
    """Move a file into place without overwriting: a target holding the same bytes already takes the source's place;
    a different one leaves both as they are."""
    if not target.exists():
        source.replace(target)
    elif target.read_bytes() == source.read_bytes():
        source.unlink()


def _hide(folder: Path) -> None:
    """Windows shows a folder whose name starts with a dot; mark it hidden as well."""
    if sys.platform == "win32":
        try:
            import ctypes

            ctypes.windll.kernel32.SetFileAttributesW(str(folder), 0x02)      # FILE_ATTRIBUTE_HIDDEN
        except (AttributeError, OSError):
            pass


class Bank:
    def __init__(self, folder: str | Path | None = None) -> None:
        self.folder = Path(folder).expanduser() if folder else default_folder()
        self.info = self.folder / INFO
        self._tidy()                # an older bank's .json files go into .info as soon as the app touches it

    def _info_dir(self) -> Path:
        if not self.info.is_dir():
            self.info.mkdir(parents=True, exist_ok=True)
            _hide(self.info)
        return self.info

    def _place(self, extension: str) -> Path:
        """The generation folder a format's records go in, made when the first one does."""
        folder = self.folder / FOLDERS[extension]
        folder.mkdir(parents=True, exist_ok=True)
        return folder

    def _tidy(self) -> None:
        """Once a run: move an older bank's .json files (beside each record) and received.json into .info, then sort
        the records at the top into their generation folders (``_sort``)."""
        if not self.folder.is_dir():
            return
        key = self.folder.resolve()
        if key in _tidied:
            return
        _tidied.add(key)
        try:
            records = {p.stem for p in self.folder.iterdir() if p.suffix in EXTENSIONS}
            loose = [p for p in self.folder.glob("*.json") if p.stem in records or p.name == SEEN]
            for path in loose:
                target = self._info_dir() / path.name
                if target.exists():
                    path.unlink()           # .info already holds the newer copy
                else:
                    path.replace(target)
            done = self._sort()
        except OSError:
            done = False
        if not done:
            _tidied.discard(key)            # try again next time; the old files are still read meanwhile

    def _sort(self) -> bool:
        """Move each record at the top of the bank into its generation folder, then each Gen 2 mail after its .pk2.
        Its .info stays: it is named by the record's id, which does not change. A file that cannot move now (another
        program has it open) stays where it is, still listed, and is tried again the next time the bank is opened; a
        different file of the same name in the folder already is never overwritten. -> True when nothing is left to
        try."""
        done = True
        for path in sorted(self.folder.iterdir()):
            if path.suffix in EXTENSIONS and path.is_file():
                try:
                    _move(path, self._place(path.suffix[1:]) / path.name)
                except OSError:
                    done = False
        for mail in sorted(self.folder.glob("*.mail")):
            target = self.folder / FOLDERS["pk2"] / mail.name
            if target.with_suffix(".pk2").is_file() and not mail.with_suffix(".pk2").exists():
                try:
                    _move(mail, target)
                except OSError:
                    done = False
        return done

    # listing

    def entries(self) -> list[Entry]:
        """Newest first. A record whose files are as they were at the last look is not read again: its entry is the
        same object."""
        self._tidy()
        before, held, found = _held.get(self.folder, {}), {}, []
        info = _listing(self.info)
        for place in _places(self.folder):
            files = _listing(place)
            for file in filter(_is_record, files.values()):
                stem = os.path.splitext(file.name)[0]
                about = info.get(f"{stem}.json") or files.get(f"{stem}.json")
                stamps = (_stamp(file), _stamp(about), f"{stem}.mail" in files)
                known, entry = before.get(file.path, (None, None))
                if known != stamps:
                    entry = self._entry(Path(file.path))
                if entry is None:
                    continue
                found.append(entry)
                if entry.meta or about is None:         # otherwise its .info could not be read now: try again next time
                    held[file.path] = (stamps, entry)
        _held[self.folder] = held
        return sorted(found, key=lambda e: (e.created, e.id), reverse=True)

    def find(self, entry_id: str) -> Entry | None:
        for ext in EXTENSIONS:
            for path in (self.folder / FOLDERS[ext[1:]] / f"{entry_id}{ext}", self.folder / f"{entry_id}{ext}"):
                if path.exists():
                    return self._entry(path)
        return None

    def _entry(self, path: Path) -> Entry | None:
        meta = self._meta(path)
        try:
            raw = path.read_bytes()
            parsed = parse(path, raw, str(meta.get("language", "")))
        except (OSError, ValueError):
            return None
        return Entry(path.stem, path, parsed.extension, parsed.generation, parsed.dex, species.name(parsed.dex),
                     parsed.nickname, parsed.level, parsed.shiny, parsed.ot, parsed.tid, parsed.held_item,
                     meta.get("source", "imported"), float(meta.get("created", path.stat().st_mtime)),
                     meta.get("origin", ""), meta.get("note", ""), meta.get("legal"), meta.get("report", ""),
                     path.with_suffix(".mail").exists(), meta, form=parsed.form, language=parsed.language,
                     identity=identity(parsed), sha256=hashlib.sha256(raw).hexdigest())

    def _meta_path(self, path: Path) -> Path:
        return self.info / f"{path.stem}.json"

    def _meta(self, path: Path) -> dict:
        # .info's copy, else the old place beside the record (a bank _tidy could not move yet)
        for candidate in (self._meta_path(path), path.with_suffix(".json")):
            try:
                meta = json.loads(candidate.read_text(encoding="utf-8"))
                return meta if isinstance(meta, dict) else {}
            except FileNotFoundError:
                continue
            except (OSError, ValueError):
                return {}
        return {}

    def _write_meta(self, path: Path, meta: dict) -> None:
        target = self._info_dir() / f"{path.stem}.json"
        tmp = target.with_suffix(".json.tmp")
        tmp.write_text(json.dumps(meta, indent=2, ensure_ascii=False), encoding="utf-8")
        tmp.replace(target)
        path.with_suffix(".json").unlink(missing_ok=True)       # an old copy beside the record would go stale
        _held.get(self.folder, {}).pop(str(path), None)         # two writes in one clock tick can stamp the same

    def _digests(self) -> dict[str, str]:
        """identity -> entry id, for everything in the bank (the oldest entry, when there are duplicates)."""
        return {entry.identity: entry.id for entry in self.entries()}

    def duplicates(self, entries: list[Entry] | None = None) -> list[tuple[Entry, Entry]]:
        """(duplicate, kept): entries (all of the bank's, newest first, unless given) holding a Pokemon an older entry
        already holds (banked before duplicates were caught), each with that oldest entry."""
        groups: dict[str, list[Entry]] = {}
        for entry in reversed(self.entries() if entries is None else entries):
            groups.setdefault(entry.identity, []).append(entry)
        return [(e, group[0]) for group in groups.values() for e in group[1:]]

    def remove_duplicates(self) -> list[tuple[Entry, Entry]]:
        """Remove every duplicate ``duplicates`` lists, keeping the oldest of each Pokemon. -> what it removed."""
        pairs = self.duplicates()
        for duplicate, _ in pairs:
            self.remove(duplicate)
        return pairs

    # adding

    def deposit(self, content: bytes, extension: str, *, source: str, origin: str = "", mail: bytes | None = None,
                note: str = "", extra: dict | None = None, digests: dict | None = None) -> tuple[Entry, bool]:
        """Keep a record; returns (entry, added). A Pokemon already in the bank (``identity``) is not added again."""
        extra = dict(extra or {})
        parsed = parse(Path(f"x.{extension}"), content, extra.get("language", ""))
        if parsed.family == "jp" and not extra.get("language"):
            extra["language"] = "jp"            # a Japanese record says so by its size
        digest = hashlib.sha256(parsed.content).hexdigest()
        key = identity(parsed)
        digests = self._digests() if digests is None else digests
        if key in digests and (existing := self.find(digests[key])):
            return existing, False
        stamp = time.strftime("%Y%m%d-%H%M%S")
        nick = _UNSAFE.sub("", parsed.nickname)[:12] or "unnamed"
        entry_id = f"{stamp}_{parsed.dex:03d}_{nick}_{digest[:8]}"
        path = self._place(parsed.extension) / f"{entry_id}.{parsed.extension}"
        path.write_bytes(parsed.content)
        if mail and parsed.extension == "pk2":
            path.with_suffix(".mail").write_bytes(mail)
        self._write_meta(path, {"source": source, "created": time.time(), "origin": origin, "note": note,
                                "digest": digest, **extra})
        digests[key] = entry_id
        return self._entry(path), True

    def import_file(self, path: str | Path, source: str = "imported") -> tuple[Entry, bool]:
        path = Path(path).expanduser()
        parsed = parse(path)
        mail = path.with_suffix(".mail")
        return self.deposit(parsed.content, parsed.extension, source=source, origin=str(path),
                            mail=mail.read_bytes() if parsed.extension == "pk2" and mail.exists() else None)

    def sync_received(self, folder: str | Path) -> list[Entry]:
        """Deposit every Pokemon in the received folder that the bank does not hold yet."""
        root = Path(folder).expanduser()
        seen = set(self._seen(root))
        arrived = [Path(file.path) for file in _listing(root).values() if _is_record(file) and file.name not in seen]
        if not arrived:
            return []
        digests = self._digests()
        added = []
        for path in sorted(arrived, key=lambda p: p.stat().st_mtime):
            try:
                parsed = parse(path)
                mail = path.with_suffix(".mail")
                language = received_language(path.name)
                entry, new = self.deposit(parsed.content, parsed.extension, source="received", origin=str(path),
                                          mail=mail.read_bytes() if mail.exists() else None, digests=digests,
                                          extra={"language": language} if language else None)
            except (OSError, ValueError):
                continue
            seen.add(path.name)
            if new:
                added.append(entry)
        self._write_seen(root, seen)
        return added

    def _seen_path(self) -> Path:
        self._tidy()
        return self.info / SEEN

    def _seen(self, root: Path) -> list[str]:
        """Received files already looked at, so one deleted from the bank is not brought back."""
        try:
            return json.loads(self._seen_path().read_text(encoding="utf-8")).get(str(root), [])
        except (OSError, ValueError, AttributeError):
            return []

    def _write_seen(self, root: Path, names: set[str]) -> None:
        try:
            data = json.loads(self._seen_path().read_text(encoding="utf-8"))
            data = data if isinstance(data, dict) else {}
        except (OSError, ValueError):
            data = {}
        data[str(root)] = sorted(names)
        self._info_dir()
        self._seen_path().write_text(json.dumps(data, indent=1), encoding="utf-8")

    # changing

    def set_note(self, entry: Entry, note: str) -> Entry:
        meta = self._meta(entry.path)
        meta["note"] = note
        self._write_meta(entry.path, meta)
        return self._entry(entry.path)

    def set_legality(self, entry: Entry, legal: bool, report: str, encounter: str = "") -> Entry:
        meta = self._meta(entry.path)
        meta.update(legal=legal, report=report, encounter=encounter)
        self._write_meta(entry.path, meta)
        return self._entry(entry.path)

    def remove(self, entry: Entry) -> None:
        for suffix in (entry.path.suffix, ".json", ".mail"):
            entry.path.with_suffix(suffix).unlink(missing_ok=True)
        self._meta_path(entry.path).unlink(missing_ok=True)

    def export(self, entry: Entry, folder: str | Path) -> Path:
        """Copy the record (and its mail) out under a readable name."""
        target_dir = Path(folder).expanduser()
        target_dir.mkdir(parents=True, exist_ok=True)
        name = _UNSAFE.sub("", entry.nickname or entry.species)[:12] or "pokemon"
        target = target_dir / f"{entry.dex:03d}_{name}.{entry.extension}"
        n = 2
        while target.exists():
            target = target_dir / f"{entry.dex:03d}_{name}_{n}.{entry.extension}"
            n += 1
        shutil.copyfile(entry.path, target)
        if entry.has_mail:
            shutil.copyfile(entry.path.with_suffix(".mail"), target.with_suffix(".mail"))
        return target

    def convert(self, entry: Entry) -> tuple[Entry, bool]:
        """Through the Time Capsule: a .pk1 to the .pk2 Gen 2 would make of it, or back.

        A .pk2 must be a Gen 1 species knowing only Gen 1 moves; its held item and mail do not cross."""
        record = gbpk.Record.from_file(entry.data())
        if record.generation == 1:
            out = gbpk.gen1_to_gen2(record)
        else:
            if problems := gbpk.gen1_compatible(record):
                raise ValueError("Cannot go through the Time Capsule: " + "; ".join(problems))
            out = gbpk.gen2_to_gen1(record)
        return self.deposit(out.to_file(), out.extension, source="converted", origin=entry.id,
                            note=f"Time Capsule copy of {entry.id}")


# -- trades ---------------------------------------------------------------------------------------

def games_for(entry: Entry) -> list[str]:
    """The catalog keys whose trades take this record (Gen 1 and 2 both reach either VC game)."""
    from .catalog import ENTRIES

    keys = []
    for game in ENTRIES:
        if entry.extension not in game.extensions:
            continue
        if entry.extension == "pk6" and game.key in ("xy", "oras") and entry.dex > pkx.PK6.max_species:
            continue
        keys.append(game.key)
    return keys


# -- importing a save file --------------------------------------------------------------------------

# PKHeX's LanguageID as the bank names a Game Boy game's language (received_language): Gen 1/2 records do not hold it.
SAVE_LANGUAGES = {1: "jp", 2: "en", 3: "fr", 4: "it", 5: "de", 7: "es", 8: "kr"}


@dataclass
class SaveImport:
    game: str                                           # as PKHeX names it ("HeartGold", "Ultra Moon"...)
    trainer: str
    added: list[Entry] = field(default_factory=list)
    already: int = 0                                    # Pokemon the bank holds already (identity)
    skipped: list[str] = field(default_factory=list)    # why each one left out was


def import_save(bank: Bank, path: str | Path, helper=None) -> SaveImport:
    """Every Pokemon in a game's save file (its party and boxes) into the bank, as it is: PKHeX reads the save
    (services/pkhex/Saves.cs), which is not changed. One already banked is not added again; one the bank cannot
    hold (a format it does not keep, a damaged slot) is listed in ``skipped``. Raises ValueError for a file PKHeX
    does not take for a save, and pkhex.HelperMissing without the helper."""
    import base64

    from .. import pkhex

    path = Path(path).expanduser()
    reply = (helper or pkhex.shared()).save(path.read_bytes(), path.name)
    out = SaveImport(str(reply.get("game") or "?"), str(reply.get("trainer") or ""))
    language = SAVE_LANGUAGES.get(int(reply.get("language") or 0), "")
    digests = bank._digests()
    for mon in reply.get("pokemon", []):
        where = f"box {mon['box']}, slot {mon['slot']}" if mon.get("box") else f"party slot {mon['slot']}"
        extension = str(mon.get("extension", ""))
        if f".{extension}" not in EXTENSIONS:
            out.skipped.append(f"{where}: the bank does not keep .{extension} Pokemon")
            continue
        extra = {"save": path.name, "save_game": out.game, "save_slot": where}
        if extension in ("pk1", "pk2") and language:
            extra["language"] = language
        try:
            entry, new = bank.deposit(base64.b64decode(mon["data"]), extension, source="save", origin=str(path),
                                      extra=extra, digests=digests)
        except ValueError as exc:
            out.skipped.append(f"{where}: {exc}")
            continue
        if new:
            out.added.append(entry)
        else:
            out.already += 1
    return out


# -- legality -------------------------------------------------------------------------------------

def pkhex_game(entry: Entry) -> str:
    """The PKHeX helper's game for a record: by format, and for Gen 6/7 by the game it came from."""
    if entry.extension in ("pk1", "pk2"):
        return "rby" if entry.extension == "pk1" else "gsc"
    if entry.extension == "pk8":
        return "swsh"
    if entry.extension == "pk3":
        return "gen3"
    if entry.extension in ("pk4", "pk5"):         # the helper's games for every Gen 4 or Gen 5 game at once
        return "dppt_hgss" if entry.extension == "pk4" else "bw_b2w2"
    version = pkx.summary(entry.data()).version
    if entry.extension == "pk6":
        return "oras" if version in (26, 27) else "xy"
    return "usum" if version in (32, 33) else "sm"


def check(bank: Bank, entry: Entry) -> Entry:
    """Ask PKHeX (services/pkhex) whether the record is legal, and keep the answer with it."""
    from .. import pkhex

    result = pkhex.shared().check(pkhex_game(entry), entry.data())
    return bank.set_legality(entry, result.legal, result.report, result.encounter)


@dataclass
class Checked:
    legal: list[Entry] = field(default_factory=list)
    illegal: list[Entry] = field(default_factory=list)
    failed: list[tuple[Entry, str]] = field(default_factory=list)


def check_all(bank: Bank, entries: list[Entry] | None = None, *, progress=None, stop=None) -> Checked:
    """``check`` every record (or ``entries``), one after another. ``progress(done, total, entry)`` follows it;
    ``stop()`` returning true ends it early. A record PKHeX cannot check is kept in ``failed`` with the reason."""
    todo = bank.entries() if entries is None else entries
    out = Checked()
    for n, entry in enumerate(todo):
        if stop and stop():
            break
        if progress:
            progress(n, len(todo), entry)
        try:
            checked = check(bank, entry)
        except (OSError, ValueError, RuntimeError) as exc:      # a record it refuses, or the helper gone
            out.failed.append((entry, str(exc)))
            if not isinstance(exc, ValueError):
                break
            continue
        (out.legal if checked.legal else out.illegal).append(checked)
    if progress:
        progress(len(todo), len(todo), None)
    return out


# -- migrating to a later generation ----------------------------------------------------------------

# Format -> the next generation it can move to, one way, as the games and Nintendo's apps move it: Pal Park takes Gen 3
# to Gen 4, the Poke Transfer Lab Gen 4 to Gen 5, and Poke Transporter Gen 5 to Gen 6 (services/pkhex/MigrateUp.cs);
# Pokemon Bank takes Gen 6 to Gen 7, and Poke Transporter the Virtual Console games' Gen 1/2 straight to Gen 7
# (Migrate.cs). Nothing official reaches Gen 6 from the Game Boy, and nothing comes back. A record goes further one
# step at a time, each step's copy kept.
MIGRATIONS = {"pk1": 7, "pk2": 7, "pk3": 4, "pk4": 5, "pk5": 6, "pk6": 7}
MIGRATION_APPS = {"pk1": "Poke Transporter", "pk2": "Poke Transporter", "pk3": "Pal Park", "pk4": "Poke Transfer Lab",
                  "pk5": "Poke Transporter", "pk6": "Pokemon Bank"}
MIGRATION_GAMES = {4: "dppt_hgss", 5: "bw_b2w2", 6: "xy", 7: "sm"}      # the PKHeX helper's game for each
VC_GAMES = {1: (("red", "Red"), ("blue", "Blue"), ("yellow", "Yellow")),
            2: (("gold", "Gold"), ("silver", "Silver"), ("crystal", "Crystal"))}


def migration_targets(entry: Entry) -> list[int]:
    """Every generation the record can be migrated to, nearest first: a .pk3 to Gen 4, 5, 6 and 7."""
    found, extension = [], entry.extension
    while (target := MIGRATIONS.get(extension)) is not None:
        found.append(target)
        extension = f"pk{target}"
    return found


def migration_target(entry: Entry) -> int | None:
    """The next generation the record can be migrated to, or None."""
    return MIGRATIONS.get(entry.extension)


def migration_for(entry: Entry, game: str) -> int | None:
    """The generation the record must be migrated to for this game (a catalog key) to take it, or None."""
    from .catalog import BY_KEY

    return next((t for t in migration_targets(entry) if f"pk{t}" in BY_KEY[game].extensions), None)


def migration_steps(entry: Entry, target: int) -> list[str]:
    """The formats the record passes through on its way to ``target``, its own first: pk3 to Gen 5 is pk3, pk4."""
    return [entry.extension] + [f"pk{t}" for t in migration_targets(entry) if t < target]


def migrates_to(entry: Entry) -> list[str]:
    """The catalog keys the record reaches once migrated (not those it already reaches as it is)."""
    from .catalog import ENTRIES

    here = games_for(entry)
    return [g.key for g in ENTRIES if g.key not in here and migration_for(entry, g.key) is not None]


def migrated_copy(bank: Bank, entry: Entry, target: int | None = None) -> Entry | None:
    """The copy migrated to ``target`` (by default the next generation) made of this record before, while it is still
    in the bank: its own, or one made from a copy on the way."""
    copy_id = (entry.meta.get("migrated") or {}).get(str(target or migration_target(entry)))
    if copy_id and (copy := bank.find(copy_id)) is not None:
        return copy
    step = migration_target(entry)
    if target is None or step is None or target <= step:
        return None
    halfway = migrated_copy(bank, entry)
    return migrated_copy(bank, halfway, target) if halfway is not None else None


# The moves the copy forgets on the way from Gen 3 to 4 and from Gen 4 to 5 (HM moves: services/pkhex/MigrateUp.cs).
HM_MOVES = {"pk3": frozenset((15, 19, 57, 70, 148, 249, 127, 291)), "pk4": frozenset((15, 19, 57, 70, 249, 127, 431))}


def knows_only_hms(entry: Entry) -> bool:
    """A Gen 3 or 4 record whose moves are all HM moves: migrating replaces them with a default moveset."""
    if entry.extension not in HM_MOVES:
        return False
    try:
        moves = struct.unpack_from("<4H", entry.data(), 0x2C if entry.extension == "pk3" else 0x28)
    except (OSError, struct.error):
        return False
    known = [m for m in moves if m]
    return bool(known) and all(m in HM_MOVES[entry.extension] for m in known)


def _remember_copy(bank: Bank, entry: Entry, target: int, copy: Entry) -> None:
    meta = bank._meta(entry.path)
    meta.setdefault("migrated", {})[str(target)] = copy.id
    bank._write_meta(entry.path, meta)


def migrate(bank: Bank, entry: Entry, *, target: int | None = None, vc_game: str | None = None,
            trainer: dict | None = None, helper=None) -> tuple[Entry, bool]:
    """Move a copy of the record to ``target`` (by default the next generation it can go to), as the games and
    Nintendo's apps would, and keep it in the bank beside the original, which stays as it was. Further than the next
    generation it goes a step at a time, each step's copy kept. A record migrated before gives the copy made then: a
    Pokemon moves once, and a second copy could differ. -> (copy, made now)"""
    step = migration_target(entry)
    if step is None:
        raise ValueError(f"a .{entry.extension} does not migrate anywhere")
    target = target or step
    if target not in migration_targets(entry):
        raise ValueError(f"a .{entry.extension} does not migrate to Generation {target}")
    if (copy := migrated_copy(bank, entry, target)) is not None:
        return copy, False
    if entry.extension in ("pk1", "pk2") and vc_game and vc_game not in dict(VC_GAMES[entry.generation]):
        raise ValueError(f"{vc_game} is not a Generation {entry.generation} game")
    if helper is None:
        from .. import pkhex

        helper = pkhex.shared()
    if target != step:
        halfway, _ = migrate(bank, entry, trainer=trainer, helper=helper)
        copy, made = migrate(bank, halfway, target=target, trainer=trainer, helper=helper)
        _remember_copy(bank, entry, target, copy)
        return copy, made
    # Transporter keeps the language of the game a Gen 1/2 Pokemon came from: hand it over when the bank knows it.
    language = entry.meta.get("language", "") if entry.extension in ("pk1", "pk2") else ""
    built = helper.migrate(MIGRATION_GAMES[target], entry.data(), pkhex_game(entry), vc_game=vc_game, trainer=trainer,
                           **({"language": language} if language else {}))
    app = MIGRATION_APPS[entry.extension]
    copy, _ = bank.deposit(built.data, f"pk{target}", source="migrated", origin=entry.id,
                           note=f"{app} copy of {entry.describe()}",
                           extra={"legal": built.legal, "report": built.report, "encounter": built.encounter,
                                  "migrated_from": entry.id, "vc_game": vc_game or "",
                                  **({"migration_notes": built.notes} if built.notes else {})})
    _remember_copy(bank, entry, target, copy)
    return copy, True


def migration_notes(bank: Bank, entry: Entry) -> list[str]:
    """What a migrated copy lost on its way, every step of it: "it forgot Surf, an HM move"."""
    notes: list[str] = []
    seen: set[str] = set()
    while entry is not None and entry.source == "migrated" and entry.id not in seen:
        seen.add(entry.id)
        notes = [str(n) for n in entry.meta.get("migration_notes") or []] + notes
        entry = bank.find(entry.meta.get("migrated_from", ""))
    return notes


# -- the Escape Rope: out of the 3DS games, to Sword/Shield ----------------------------------------

# Pokemon HOME takes a Gen 7 Pokemon (and through Bank a Gen 6 one, through Transporter and Bank a Virtual Console
# one) to Sword/Shield, when Sword/Shield have its species and form. The Escape Rope makes that .pk8 copy here,
# without HOME: the record keeps the game it came from, and with it the origin mark the Switch games show (the Game
# Boy, the pentagon, the clover). Its table of what Sword/Shield have is PKHeX's (scripts/swsh_present.py).
SWSH = "swsh"
SWSH_GEN = 8
SWSH_APP = "Pokemon HOME"
_swsh_present: dict[int, frozenset[int]] | None = None


def origin_mark(entry: Entry) -> str:
    """The mark the Gen 7 and Switch games show for where a .pk7/.pk8 came from, read from its origin game: the Game
    Boy for a Virtual Console Pokemon, the pentagon for a Gen 6 one, the clover for a Gen 7 one. "" for the other
    formats (the 3DS games before Gen 7 show none, and a Game Boy record has no origin game), and for a Pokemon from
    Gen 3 to 5, which has no mark in any game."""
    return _mark(entry) if entry.extension in ("pk7", "pk8") else ""


def coming_mark(entry: Entry) -> str:
    """The mark the record's Gen 7 or Sword/Shield copy will show, "" for none."""
    if entry.extension in ("pk1", "pk2"):
        return "Game Boy (Virtual Console)"
    return _mark(entry) if entry.extension in ("pk6", "pk7", "pk8") else ""


def _mark(entry: Entry) -> str:
    try:
        data = entry.data()
    except OSError:
        return ""
    version = data[pk8.VERSION] if entry.extension == "pk8" else data[0xDF]
    if 35 <= version <= 41:
        return "Game Boy (Virtual Console)"
    if 24 <= version <= 27:
        return "Pentagon (Generation 6)"
    if 30 <= version <= 33:
        return "Clover (Generation 7)"
    if version in (44, 45):
        return "Galar (Sword/Shield)"
    return ""


def swsh_present() -> dict[int, frozenset[int]]:
    """National dex number -> the forms Sword/Shield have, for the species up to Gen 7."""
    global _swsh_present
    if _swsh_present is None:
        raw = json.loads((Path(__file__).parent / "data" / "swsh_present.json").read_text(encoding="utf-8"))
        _swsh_present = {int(k): frozenset(v) for k, v in raw.items()}
    return _swsh_present


def reaches_swsh(entry: Entry) -> bool:
    """A record the Escape Rope takes to Sword/Shield (or a .pk8 already there). A Cosplay Pikachu (a .pk6 Pikachu
    with a form) stays in Gen 6, as Bank keeps it; Gen 1/2 Pokemon have no forms that matter here."""
    if entry.extension == "pk8":
        return True
    if entry.extension not in ("pk1", "pk2", "pk3", "pk4", "pk5", "pk6", "pk7"):
        return False
    form = entry.form if entry.generation >= 3 else 0
    if entry.extension == "pk6" and entry.dex == 25 and form:
        return False
    return form in swsh_present().get(entry.dex, ())


def swsh_copy(bank: Bank, entry: Entry) -> Entry | None:
    """The Sword/Shield copy made of this record (or of its Gen 7 copy) before, while it is still in the bank."""
    copy_id = (entry.meta.get("migrated") or {}).get(str(SWSH_GEN))
    if not copy_id and (gen7 := migrated_copy(bank, entry, 7)) is not None:
        copy_id = (gen7.meta.get("migrated") or {}).get(str(SWSH_GEN))
    return bank.find(copy_id) if copy_id else None


def escape_rope(bank: Bank, entry: Entry, *, vc_game: str | None = None, trainer: dict | None = None,
                helper=None) -> tuple[Entry, bool]:
    """Make a .pk8 copy of the record as Pokemon HOME would bring it to Sword/Shield, and keep it in the bank beside
    the original, which stays as it was. An older record goes through its Gen 7 copy (``migrate``: the one made
    before, else a new one, kept as well), as it would go through Transporter and Bank to HOME. A record roped out
    before gives the copy made then. -> (copy, made now)"""
    if entry.extension == "pk8":
        raise ValueError("this is a Sword/Shield record already")
    if not reaches_swsh(entry):
        raise ValueError(f"{entry.species} cannot go to Sword or Shield (they do not have it)")
    if (copy := swsh_copy(bank, entry)) is not None:
        return copy, False
    if helper is None:
        from .. import pkhex

        helper = pkhex.shared()
    gen7 = entry
    if entry.extension != "pk7":
        gen7, _ = migrate(bank, entry, target=7, vc_game=vc_game, trainer=trainer, helper=helper)
    built = helper.migrate(SWSH, gen7.data(), pkhex_game(gen7), trainer=trainer)
    copy, _ = bank.deposit(built.data, "pk8", source="migrated", origin=gen7.id,
                           note=f"Escape Rope copy of {entry.describe()}",
                           extra={"legal": built.legal, "report": built.report, "encounter": built.encounter,
                                  "migrated_from": gen7.id,
                                  **({"migration_notes": built.notes} if built.notes else {})})
    for record in {gen7.id: gen7, entry.id: entry}.values():
        _remember_copy(bank, record, SWSH_GEN, copy)
    return copy, True
