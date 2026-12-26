"""Pokemon sprites for the app's previews: PokeAPI's sprite repository, fetched when first shown and kept.

The same source pokeldn's app uses (``sprites.front_default`` / ``front_shiny`` of PokeAPI's Pokemon):
https://github.com/PokeAPI/sprites, ``sprites/pokemon/<id>.png`` and ``sprites/pokemon/shiny/<id>.png``. Nothing
is bundled; each sprite is downloaded once into ``<data>/sprites`` and read from there after. Settings can turn
downloading off; the cache is still read.

Most of a sprite's wait was its connection (690 ms, 310 on one already open; 2026-12), so connections are kept
(``_Lines``). A reply that takes longer than HURRY is asked for again on a new connection, and the first of the two
counts. ``stock`` downloads a whole game's sprites behind the page, so that later ones are here before they are shown.

A sprite is never needed: ``cached`` and ``get`` return PNG bytes or None and never raise. ``get`` blocks (a few
tries of up to TIMEOUT each), so it runs on a worker thread. A slow or failed download is tried again; only after
OFFLINE_AFTER failures in a row is the network left alone, for OFFLINE_COOLDOWN, so one bad reply does not blank
every sprite. A sprite PokeAPI does not have (404) is not asked for again for MISSING_TTL. Only a small, plain PNG is kept, rebuilt from
the chunks that draw it, so nothing else in a downloaded file reaches the image decoder.
"""

from __future__ import annotations

import http.client
import os
import queue
import ssl
import struct
import threading
import time
import urllib.error
import urllib.parse
import urllib.request
import zlib
from collections import deque
from pathlib import Path
from typing import Iterable

from .settings import data_dir

BASE = os.environ.get("POKEUDS_SPRITE_BASE", "https://raw.githubusercontent.com/PokeAPI/sprites/master/sprites/pokemon")
TIMEOUT = 8.0
TRIES = 3                      # per download: a timeout, a reset or a 5xx/429 is tried again after RETRY_PAUSE
RETRY_PAUSE = 0.7
HURRY = 0.45                   # seconds a reply may take before a second connection asks for the same sprite
SLOTS = 6                      # downloads at once for sprites on show
STOCKERS = 6                   # and for those fetched ahead (stock), which wait while one on show is on its way
STOCK_FAILURES = 3             # fetched ahead: this many failures end the run (a limit, no network)
IDLE = 45.0                    # seconds an unused connection is kept
OFFLINE_AFTER = 4              # downloads failed in a row before the network is left alone for a while
OFFLINE_COOLDOWN = 15.0
MISSING_TTL = 7 * 86400.0
MAX_BYTES = 200_000
MAX_SIDE = 256
PNG = b"\x89PNG\r\n\x1a\n"
DRAWING_CHUNKS = (b"IHDR", b"PLTE", b"tRNS", b"IDAT", b"IEND")

# Game form numbers (PKHeX's, as Gen 6/7 records and cards hold them) -> PokeAPI's file for that form, for the
# forms that look different. A form not here shows the species' default sprite. From pokeldn's table, limited
# to the Pokemon and forms of Generations 1-7.
FORM_SPRITES: dict[tuple[int, int], int | str] = {
    **{(201, n): f"201-{name}" for n, name in enumerate((*"bcdefghijklmnopqrstuvwxyz", "exclamation", "question"),
                                                        start=1)},
    (351, 1): 10013, (351, 2): 10014, (351, 3): 10015,                          # Castform
    (386, 1): 10001, (386, 2): 10002, (386, 3): 10003,                          # Deoxys
    (412, 1): "412-sandy", (412, 2): "412-trash", (413, 1): 10004, (413, 2): 10005,
    (421, 1): "421-sunshine", (422, 1): "422-east", (423, 1): "423-east",
    (479, 1): 10008, (479, 2): 10009, (479, 3): 10010, (479, 4): 10011, (479, 5): 10012,   # Rotom
    (487, 1): 10007, (492, 1): 10006,                                           # Giratina, Shaymin
    (550, 1): 10016, (555, 1): 10017,                                           # Basculin, Darmanitan
    (641, 1): 10019, (642, 1): 10020, (645, 1): 10021, (646, 1): 10023, (646, 2): 10022, (647, 1): 10024,
    (649, 1): "649-douse", (649, 2): "649-shock", (649, 3): "649-burn", (649, 4): "649-chill",
    (678, 1): 10025, (681, 1): 10026,                                           # Meowstic, Aegislash
    (710, 1): 10027, (710, 2): 10028, (710, 3): 10029, (711, 1): 10030, (711, 2): 10031, (711, 3): 10032,
    (716, 0): "716-neutral", (716, 1): "716-active",                            # Xerneas
    # Alolan forms
    (19, 1): 10091, (20, 1): 10092, (26, 1): 10100, (27, 1): 10101, (28, 1): 10102, (37, 1): 10103,
    (38, 1): 10104, (50, 1): 10105, (51, 1): 10106, (52, 1): 10107, (53, 1): 10108, (74, 1): 10109,
    (75, 1): 10110, (76, 1): 10111, (88, 1): 10112, (89, 1): 10113, (103, 1): 10114, (105, 1): 10115,
    (744, 1): 10151, (745, 1): 10126, (745, 2): 10152, (746, 1): 10127,          # Rockruff, Lycanroc, Wishiwashi
    (778, 1): 10143, (800, 1): 10155, (800, 2): 10156, (801, 1): 10147,          # Mimikyu, Necrozma, Magearna
    **{(s, n): f"{s}-{name}" for s in (493, 773) for n, name in enumerate((
        "fighting", "flying", "poison", "ground", "rock", "bug", "ghost", "steel", "fire",
        "water", "grass", "electric", "psychic", "ice", "dragon", "dark", "fairy"), start=1)},
    **{(s, n): f"{s}-{name}" for s in (585, 586) for n, name in enumerate(("summer", "autumn", "winter"), start=1)},
}


def sprite_key(species: int, form: int = 0) -> int | str | None:
    """PokeAPI's file name for a species and game form; None for no species."""
    if not 0 < species <= 1025:
        return None
    return FORM_SPRITES.get((species, form), species)


def of_game(last: int, current: int = 0, shiny: bool = True) -> list[tuple[int | str, bool]]:
    """The (key, shiny) of every Pokemon up to number ``last``, for ``stock``: those nearest ``current`` first, the
    normal ones before the shiny, the forms at the end."""
    species = sorted(range(1, last + 1), key=lambda n: abs(n - current)) if current else list(range(1, last + 1))
    forms = list(dict.fromkeys(name for (n, _), name in FORM_SPRITES.items() if n <= last))
    return [(key, colour) for keys in (species, forms) for colour in ((False, True) if shiny else (False,)) for key in keys]


def clean(data: bytes) -> bytes | None:
    """``data`` as a plain PNG, rebuilt from its drawing chunks alone; None for anything else: not a PNG, damaged,
    animated, too large, or bigger than MAX_SIDE either way."""
    if len(data) > MAX_BYTES or not data.startswith(PNG):
        return None
    chunks: dict[bytes, bytes] = {}
    pos = len(PNG)
    try:
        while pos < len(data):
            size, kind = struct.unpack_from(">I4s", data, pos)
            end = pos + 12 + size
            if end > len(data) or (pos == len(PNG) and kind != b"IHDR") or kind in (b"acTL", b"fcTL", b"fdAT"):
                return None
            body = data[pos + 8:pos + 8 + size]
            if zlib.crc32(kind + body) != struct.unpack_from(">I", data, end - 4)[0]:
                return None
            if kind in DRAWING_CHUNKS:
                if kind in chunks and kind != b"IDAT":
                    return None
                chunks[kind] = chunks.get(kind, b"") + body
            elif not kind[0] & 0x20:                      # an unknown critical chunk: not a PNG we can trust
                return None
            pos = end
            if kind == b"IEND":
                break
        width, height = struct.unpack_from(">II", chunks[b"IHDR"])
    except (struct.error, KeyError):
        return None
    if b"IEND" not in chunks or b"IDAT" not in chunks or not (0 < width <= MAX_SIDE and 0 < height <= MAX_SIDE):
        return None
    return PNG + b"".join(struct.pack(">I", len(chunks[k])) + k + chunks[k] + struct.pack(">I", zlib.crc32(k + chunks[k]))
                          for k in DRAWING_CHUNKS if k in chunks)


class _Lines:
    """Open HTTPS connections, kept between downloads."""

    def __init__(self) -> None:
        self._idle: list[tuple[float, str, http.client.HTTPSConnection]] = []
        self._lock = threading.Lock()
        self._context: ssl.SSLContext | None = None

    def _take(self, host: str) -> http.client.HTTPSConnection | None:
        with self._lock:
            now = time.monotonic()
            old = [line for line in self._idle if now - line[0] > IDLE]
            self._idle = [line for line in self._idle if now - line[0] <= IDLE]
            found = next((line for line in reversed(self._idle) if line[1] == host), None)
            if found:
                self._idle.remove(found)
        for line in old:
            line[2].close()
        return found[2] if found else None

    def _new(self, host: str) -> http.client.HTTPSConnection:
        with self._lock:
            if self._context is None:
                self._context = ssl.create_default_context()
        return http.client.HTTPSConnection(host, timeout=TIMEOUT, context=self._context)

    def fetch(self, url: str, fresh: bool = False) -> bytes:
        """The file at ``url``; raises what ``urlopen`` does. ``fresh``: not on a kept connection, which may be dead."""
        headers = {"User-Agent": "PokeUDS"}
        parts = urllib.parse.urlsplit(url)
        if parts.scheme != "https" or urllib.request.getproxies().get("https"):      # urllib knows how to use a proxy
            with urllib.request.urlopen(urllib.request.Request(url, headers=headers), timeout=TIMEOUT) as reply:  # noqa: S310
                return reply.read(MAX_BYTES + 1)
        kept = None if fresh else self._take(parts.netloc)
        for line in ([kept] if kept else []) + [None]:
            line, reused = line or self._new(parts.netloc), line is not None
            try:
                line.request("GET", parts.path, headers=headers)
                reply = line.getresponse()
                data = reply.read(MAX_BYTES + 1)
            except (OSError, http.client.HTTPException) as exc:
                line.close()
                if reused and not isinstance(exc, TimeoutError):
                    continue                              # the server had closed it: a new one
                raise exc if isinstance(exc, OSError) else OSError(str(exc)) from exc
            if reply.isclosed() and not reply.will_close:
                with self._lock:
                    self._idle.append((time.monotonic(), parts.netloc, line))
            else:
                line.close()
            if reply.status != 200:
                raise urllib.error.HTTPError(url, reply.status, reply.reason, reply.headers, None)
            return data
        raise OSError("no connection")


LINES = _Lines()


class SpriteCache:
    def __init__(self, folder: Path | None = None, base: str = BASE) -> None:
        self.folder = Path(folder) if folder else data_dir() / "sprites"
        self.base = base.rstrip("/")
        self.online = True
        self._offline_until = 0.0
        self._failures = 0                                # downloads failed in a row (any sprite)
        self._memory: dict[tuple[int | str, bool], bytes] = {}
        self._slots = threading.BoundedSemaphore(SLOTS)
        self._lock = threading.Lock()
        self._asked = 0                                   # sprites on show whose download is under way
        self._stock: deque[tuple[int | str, bool]] = deque()
        self._stockers = 0
        self._stock_failures = 0

    def _path(self, key: int | str, shiny: bool) -> Path:
        return self.folder / ("shiny" if shiny else "normal") / f"{key}.png"

    def cached(self, key: int | str | None, shiny: bool = False) -> bytes | None:
        """The sprite already here, or None. Never touches the network; a damaged file is removed."""
        if key is None:
            return None
        if (key, shiny) in self._memory:
            return self._memory[(key, shiny)]
        path = self._path(key, shiny)
        try:
            raw = path.read_bytes()
        except OSError:
            return None
        data = clean(raw)
        if data is None:
            path.unlink(missing_ok=True)
            return None
        self._memory[(key, shiny)] = data
        return data

    def missing(self, key: int | str, shiny: bool = False) -> bool:
        """PokeAPI said it has no such sprite, lately."""
        try:
            return time.time() - self._path(key, shiny).with_suffix(".none").stat().st_mtime < MISSING_TTL
        except OSError:
            return False

    def get(self, key: int | str | None, shiny: bool = False) -> bytes | None:
        """The sprite: from here, else downloaded once. Blocks up to TIMEOUT; call it off the UI thread."""
        if key is None:
            return None
        if (data := self.cached(key, shiny)) is not None:
            return data
        if not self.online or self.missing(key, shiny) or time.monotonic() < self._offline_until:
            return None
        with self._lock:
            self._asked += 1
        try:
            with self._slots:
                if (data := self.cached(key, shiny)) is not None:
                    return data
                return self._download(key, shiny)
        finally:
            with self._lock:
                self._asked -= 1

    def stock(self, wanted: Iterable[tuple[int | str, bool]]) -> None:
        """Download these (key, shiny) in the background, in this order, those not here yet; in place of what an earlier
        call still had to fetch. Quiet: a failure is not tried again, and STOCK_FAILURES of them end the run."""
        if not self.online or time.monotonic() < self._offline_until:
            return
        with self._lock:
            self._stock = deque(wanted)
            self._stock_failures = 0
            new = STOCKERS - self._stockers if self._stock else 0
            self._stockers += new
        for _ in range(new):
            threading.Thread(target=self._stocker, daemon=True, name="sprite-stock").start()

    def _stocker(self) -> None:
        while True:
            with self._lock:
                if not self._stock or not self.online or self._stock_failures >= STOCK_FAILURES:
                    self._stock.clear()
                    self._stockers -= 1
                    return
                wanted = None if self._asked else self._stock.popleft()
            if wanted is None:                            # one on show comes first
                time.sleep(0.05)
                continue
            key, shiny = wanted
            if self._path(key, shiny).exists() or self.missing(key, shiny):
                continue
            try:
                self._keep(key, shiny, LINES.fetch(self._url(key, shiny)))
            except urllib.error.HTTPError as exc:
                if exc.code == 404:
                    self._none(key, shiny)
                else:
                    self._stock_failures += 1
            except (OSError, ValueError):
                self._stock_failures += 1

    def _url(self, key: int | str, shiny: bool) -> str:
        return f"{self.base}/{'shiny/' if shiny else ''}{key}.png"

    @staticmethod
    def _ask(url: str) -> bytes:
        """The file at ``url``, from whichever answers first: a kept connection or, when that takes longer than HURRY,
        a new one as well."""
        answers: queue.SimpleQueue[bytes | Exception] = queue.SimpleQueue()

        def ask(fresh: bool) -> None:
            try:
                answers.put(LINES.fetch(url, fresh))
            except Exception as exc:
                answers.put(exc)

        def start(fresh: bool) -> None:
            threading.Thread(target=ask, args=(fresh,), daemon=True, name="sprite-ask").start()

        start(False)
        try:
            answer = answers.get(timeout=HURRY)
        except queue.Empty:
            start(True)
            answer = answers.get()
            if isinstance(answer, Exception) and getattr(answer, "code", 0) != 404:
                answer = answers.get()                    # one failed: the other may still bring it
        if isinstance(answer, Exception):
            raise answer
        return answer

    def _download(self, key: int | str, shiny: bool) -> bytes | None:
        url = self._url(key, shiny)
        raw = None
        for attempt in range(TRIES):
            if attempt:
                time.sleep(RETRY_PAUSE * attempt)
            try:
                raw = self._ask(url)
                break
            except urllib.error.HTTPError as exc:
                if exc.code == 404:                       # PokeAPI has no such sprite (a 403 or 429 is a limit)
                    self._failures = 0
                    self._none(key, shiny)
                    return None
            except (OSError, ValueError):                 # no network, DNS, a timeout, a reset
                pass
        if raw is None:
            self._failures += 1
            if self._failures >= OFFLINE_AFTER:
                self._offline_until = time.monotonic() + OFFLINE_COOLDOWN
                self._failures = 0
            return None
        self._failures = 0
        return self._keep(key, shiny, raw)

    def _none(self, key: int | str, shiny: bool) -> None:
        """PokeAPI has no such sprite: remembered for MISSING_TTL."""
        path = self._path(key, shiny)
        try:
            path.parent.mkdir(parents=True, exist_ok=True)
            path.with_suffix(".none").touch()
        except OSError:
            pass

    def _keep(self, key: int | str, shiny: bool, raw: bytes) -> bytes | None:
        """A downloaded sprite, cleaned, in memory and on disk; None when it is not a PNG to trust."""
        path = self._path(key, shiny)
        data = clean(raw)
        if data is None:
            return None
        self._memory[(key, shiny)] = data
        try:
            path.parent.mkdir(parents=True, exist_ok=True)
            tmp = path.with_name(f".{key}.{threading.get_ident()}.tmp")
            tmp.write_bytes(data)
            os.replace(tmp, path)
            path.with_suffix(".none").unlink(missing_ok=True)
        except OSError:
            pass                                          # a read-only data folder still shows it this session
        return data

    def clear(self) -> int:
        """Delete every kept sprite; returns how many files went."""
        self._memory.clear()
        removed = 0
        if self.folder.is_dir():
            for path in self.folder.rglob("*"):
                if path.is_file() and path.suffix in (".png", ".none", ".tmp"):
                    path.unlink(missing_ok=True)
                    removed += 1
        return removed


CACHE = SpriteCache()
