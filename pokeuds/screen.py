"""The ESP32 board's optional screen in its sprite style: pokeldn's trade animations on PokeUDS's trades.

The board's screen has two styles (VC-Adapter ``firmware/esp32-uds-bridge/main/scene.h``): **classic**, the board's own
scenes (a 3DS on each end of a cable, frames rolling along it), and **sprites**, pokeldn's: the Pokemon offered, drawn
from its sprite; the trade sealed (ours recalled into its ball and sent, the exchange while the console runs its
animation, theirs dropping in, wobbling and opening); the Pokemon received, with sparkles; a Mystery Gift's card and its
delivery. The setting is ``board_screen`` (Settings, "Board screen"), or ``POKEUDS_SCREEN=classic|sprites`` for one run.

Classic needs nothing from PokeUDS. For sprites, ``attach`` (the ESP32 radio calls it once the board has answered) puts
the board in that style when its firmware has the DISPLAY command (HELLO feature 0x80), and the trades then call
``offer``, ``traded`` and ``arrived``. A board without a screen, an older firmware or another radio ignores them all.

Every call returns at once and never raises: the work (decoding a record, a sprite read or downloaded once, the serial
write) runs in order on one daemon thread, so a session loop may call it. The screen is a nicety: a trade never waits on
it, and a failure is logged and dropped.

Adapted from pokeldn's ``pokeldn/app/screen.py`` and its PNG reader (``pokeldn/app/sprites.py``), by Decryptu and the
pokeldn contributors, AGPL-3.0 (https://github.com/Decryptu/pokeldn): the same one-bit conversion and the same
commands, so a Pokemon looks the same on both apps' boards.
"""

from __future__ import annotations

import logging
import os
import queue
import struct
import threading
import time
import unicodedata
import zlib

log = logging.getLogger(__name__)

STYLES = ("classic", "sprites")
DEFAULT_STYLE = "classic"

# DISPLAY (uds_wire.h UDS_CMD_DISPLAY): pokeldn's ops and shows, and the style.
OP_SHOW, OP_SPRITE, OP_STYLE = 0, 1, 4
SHOWS = ("auto", "trade", "traded", "gift", "gifted", "arrived")
SLOTS = ("ours", "theirs", "gift")
SPRITE_MAX = 64
TEXT_MAX = 21

# At most 10 characters: the title shares the top row with a 64-pixel sprite.
TITLES = {"rby": "R/B/Y", "gsc": "G/S/C", "timecapsule": "G/S/C", "xy": "X/Y", "oras": "OR/AS", "sm": "S/M",
          "usum": "US/UM", "dp": "D/P", "pt": "Platinum", "hgss": "HG/SS", "bw": "B/W", "b2w2": "B2/W2"}
# Seconds from the moment a trade is sealed (``traded``) to the received Pokemon appearing on the console: the board's
# exchange runs that long, less REVEAL_LEAD, so its ball opens with the console's. pokeldn measured its titles by hand;
# these are estimates, not measured yet (X/Y's whole animation runs about 27 s, games/gen6/session.py). Where the session
# can tell that the console's animation is over it calls ``arrived``, which brings theirs in at once, so a long estimate
# costs little there (Gen 6, Gen 7).
ARRIVAL_S = {"rby": 18.0, "gsc": 18.0, "timecapsule": 18.0, "xy": 24.0, "oras": 24.0, "sm": 22.0, "usum": 22.0,
             "dp": 16.0, "pt": 16.0, "hgss": 16.0, "bw": 18.0, "b2w2": 18.0}
REVEAL_LEAD = 2.5
GIFTED_HOLD_S = 6
GBA_LAST = 386              # FireRed/LeafGreen draw every species to Deoxys, 64x64: the best fit for a one-bit panel
DRAIN_S = 3.0

_lock = threading.Lock()
_board = None               # the open board in the sprite style (an Esp32Radio)
_jobs: queue.Queue = queue.Queue()
_worker: threading.Thread | None = None
_caches: dict[str, object] = {}


def style() -> str:
    """The style chosen: ``POKEUDS_SCREEN``, else the settings' ``board_screen``; classic for anything else."""
    chosen = os.environ.get("POKEUDS_SCREEN", "").strip().lower()
    if not chosen:
        try:
            from .app.settings import Settings

            chosen = Settings.load().board_screen
        except Exception:
            chosen = DEFAULT_STYLE
    return chosen if chosen in STYLES else DEFAULT_STYLE


# -- the board --------------------------------------------------------------------------------------------------------------

def attach(radio) -> bool:
    """The ESP32 radio ``radio`` has opened: put its screen in the chosen style. -> whether the sprite style is on."""
    global _board
    from .radio import esp32_wire as wire

    if not getattr(radio, "features", 0) & wire.FEATURE_DISPLAY:
        return False                       # firmware without the screen's DISPLAY command: classic as ever
    chosen = style()
    try:
        # A HELLO has put the screen back in the classic style already; say so anyway, so the setting always wins.
        radio.display(style_payload(chosen))
    except Exception as exc:
        log.debug("board screen: %s", exc)
        return False
    with _lock:
        _board = radio if chosen == "sprites" else None
    if chosen == "sprites":
        log.info("board screen: sprite style (pokeldn's trade animations)")
    return chosen == "sprites"


def detach(radio) -> None:
    """``radio`` is closing: what is queued for its screen goes first (up to DRAIN_S), then nothing more."""
    global _board
    if _board is not radio:
        return
    drain(DRAIN_S)
    with _lock:
        if _board is radio:
            _board = None


def active() -> bool:
    return _board is not None


def _send(payload: bytes) -> None:
    board = _board
    if board is not None:
        board.display(payload)


def _run() -> None:
    while True:
        job = _jobs.get()
        try:
            job()
        except Exception as exc:          # the screen is a nicety: a trade never stops for it
            log.debug("board screen: %s", exc)


def _submit(job) -> bool:
    global _worker
    if _board is None:
        return False
    with _lock:
        if _worker is None:
            _worker = threading.Thread(target=_run, name="board-screen", daemon=True)
            _worker.start()
    _jobs.put(job)
    return True


def drain(timeout: float = DRAIN_S) -> bool:
    """Wait for the queued work to be sent."""
    done = threading.Event()
    if not _submit(done.set):
        return True
    return done.wait(timeout)


# -- payloads ---------------------------------------------------------------------------------------------------------------

def ascii_text(text: str) -> str:
    """The screen's font is ASCII: accents dropped, anything else a '?'."""
    flat = unicodedata.normalize("NFKD", text or "")
    return "".join(c for c in flat if not unicodedata.combining(c)).encode("ascii", "replace").decode()


def style_payload(name: str) -> bytes:
    return bytes((OP_STYLE, STYLES.index(name)))


def show_payload(show: str, hold_s: int = 0, title: str = "", line: str = "") -> bytes:
    """SHOW: the scene, how long it holds (0: until the next show) and two lines of ASCII text."""
    text = b"".join(t.encode("ascii", "replace")[:TEXT_MAX] + b"\0" for t in (title, line))
    return struct.pack("<BBH", OP_SHOW, SHOWS.index(show), max(0, min(int(hold_s), 0xFFFF))) + text


def sprite_payload(slot: str, rows: list[list[bool]] | None) -> bytes:
    """SPRITE: one-bit rows, MSB first, each padded to whole bytes; none draws the slot's Poke Ball or gift box."""
    rows = rows or []
    height, width = len(rows), len(rows[0]) if rows else 0
    if width > SPRITE_MAX or height > SPRITE_MAX:
        raise ValueError(f"a {width}x{height} sprite is larger than {SPRITE_MAX}x{SPRITE_MAX}")
    bits = bytearray()
    for row in rows:
        for start in range(0, width, 8):
            bits.append(sum(0x80 >> i for i, on in enumerate(row[start:start + 8]) if on))
    return struct.pack("<BBBB", OP_SPRITE, SLOTS.index(slot), width, height) + bytes(bits)


# -- sprites ----------------------------------------------------------------------------------------------------------------

_CHANNELS = {0: 1, 2: 3, 3: 1, 4: 2, 6: 4}
Image = tuple[int, int, list[list[tuple[int, int, int, int]]]]


def pixels(png: bytes) -> Image | None:
    """(width, height, rows of (r, g, b, a)) of a plain PNG (``app.sprites.clean``'s); None for one this does not read
    (16-bit, interlaced, damaged). pokeldn's reader: Pillow is not in the packaged app."""
    from .app.sprites import clean

    data = clean(png)
    if data is None:
        return None
    chunks, pos = {}, 8
    while pos < len(data):
        size, kind = struct.unpack_from(">I4s", data, pos)
        chunks[kind] = chunks.get(kind, b"") + data[pos + 8:pos + 8 + size]
        pos += 12 + size
    try:
        width, height, depth, color, compression, filtering, interlace = struct.unpack(">IIBBBBB", chunks[b"IHDR"])
        depths = {0: (1, 2, 4, 8), 2: (8,), 3: (1, 2, 4, 8), 4: (8,), 6: (8,)}
        if depth not in depths.get(color, ()) or compression or filtering or interlace or width * height > 65536:
            return None
        expected = height * (1 + (width * _CHANNELS[color] * depth + 7) // 8)
        inflater = zlib.decompressobj()
        raw = inflater.decompress(chunks[b"IDAT"], expected + 1)
        if len(raw) != expected:
            return None
    except (KeyError, struct.error, zlib.error):
        return None
    channels = _CHANNELS[color]
    step, stride = max(1, channels * depth // 8), (width * channels * depth + 7) // 8
    trns, palette = chunks.get(b"tRNS", b""), chunks.get(b"PLTE", b"")
    if color == 3 and (not palette or len(palette) % 3 or len(trns) > len(palette) // 3):
        return None
    clear_key = struct.unpack(">H", trns[:2])[0] if color == 0 and len(trns) >= 2 else None
    rgb_key = struct.unpack(">HHH", trns[:6]) if color == 2 and len(trns) >= 6 else None
    previous = bytearray(stride)
    rows = []
    for y in range(height):
        start = y * (stride + 1)
        kind, line = raw[start], bytearray(raw[start + 1:start + 1 + stride])
        if kind > 4:
            return None
        for i in range(stride):
            a = line[i - step] if i >= step else 0
            b, c = previous[i], previous[i - step] if i >= step else 0
            if kind == 1:
                line[i] = (line[i] + a) & 0xFF
            elif kind == 2:
                line[i] = (line[i] + b) & 0xFF
            elif kind == 3:
                line[i] = (line[i] + (a + b) // 2) & 0xFF
            elif kind == 4:
                p = a + b - c
                pa, pb, pc = abs(p - a), abs(p - b), abs(p - c)
                line[i] = (line[i] + (a if pa <= pb and pa <= pc else b if pb <= pc else c)) & 0xFF
        previous = line
        row = []
        for x in range(width):
            if color == 6:
                row.append(tuple(line[x * 4:x * 4 + 4]))
            elif color == 4:
                row.append((line[x * 2],) * 3 + (line[x * 2 + 1],))
            elif color == 2:
                rgb = tuple(line[x * 3:x * 3 + 3])
                row.append(rgb + (0 if rgb == rgb_key else 255,))
            else:
                bit = x * depth
                value = (line[bit // 8] >> (8 - depth - bit % 8)) & ((1 << depth) - 1)
                if color == 3:
                    if value * 3 + 3 > len(palette):
                        return None
                    row.append(tuple(palette[value * 3:value * 3 + 3]) + (trns[value] if value < len(trns) else 255,))
                else:
                    grey = value * 255 // ((1 << depth) - 1)
                    row.append((grey, grey, grey, 0 if value == clear_key else 255))
        rows.append(row)
    return width, height, rows


def _luma(p) -> int:
    return (299 * p[0] + 587 * p[1] + 114 * p[2]) // 1000


def to_bits(png: bytes, size: int = SPRITE_MAX) -> list[list[bool]] | None:
    """A sprite as one-bit rows at most ``size`` square: cropped to its visible pixels, scaled down by area when larger,
    lit where it is brighter than its own outline, dark along its inner lines (pokeldn's conversion)."""
    image = pixels(png)
    if image is None:
        return None
    rows = image[2]
    seen = [(x, y) for y, row in enumerate(rows) for x, p in enumerate(row) if p[3]]
    if not seen:
        return None
    x0, x1 = min(x for x, _ in seen), max(x for x, _ in seen) + 1
    y0, y1 = min(y for _, y in seen), max(y for _, y in seen) + 1
    rows = [row[x0:x1] for row in rows[y0:y1]]
    height, width = len(rows), len(rows[0])
    if max(height, width) > size:
        f = max(height, width) / size
        scaled = []
        for ty in range(int(height / f)):
            row = []
            for tx in range(int(width / f)):
                box = [rows[y][x] for y in range(int(ty * f), max(int(ty * f) + 1, int((ty + 1) * f)))
                       for x in range(int(tx * f), max(int(tx * f) + 1, int((tx + 1) * f)))]
                shown = sorted(_luma(p) for p in box if p[3])
                # A dark third keeps an outline that crosses the box.
                row.append((shown[len(shown) // 3],) * 3 + (255,) if len(shown) * 2 >= len(box) else (0, 0, 0, 0))
            scaled.append(row)
        rows = scaled
    # The threshold follows the sprite: a dark Pokemon (Umbreon, Darkrai) keeps its body lit.
    lumas = sorted(_luma(p) for row in rows for p in row if p[3])
    if not lumas:
        return None
    cut = min(60, max(20, lumas[len(lumas) // 8] + 6))
    bits = [[bool(p[3]) and _luma(p) > cut for p in row] for row in rows]
    # Inner lines (eyes, mouth, limbs): a lit pixel well darker than its brightest neighbour goes dark.
    height, width = len(rows), len(rows[0])
    lines = [row[:] for row in bits]
    for y in range(height):
        for x in range(width):
            if not bits[y][x]:
                continue
            here = _luma(rows[y][x])
            near = [_luma(rows[j][i]) for i, j in ((x + 1, y), (x - 1, y), (x, y + 1), (x, y - 1))
                    if 0 <= i < width and 0 <= j < height and rows[j][i][3]]
            if near and max(near) - here > 40 and here < 0.72 * max(near):
                lines[y][x] = False
    return lines


def _cache(name: str):
    """The sprite caches: FireRed/LeafGreen's (to Deoxys) and PokeAPI's default set, both under <data>/sprites."""
    if name not in _caches:
        from .app import sprites
        from .app.settings import data_dir

        if name == "gba":
            base = sprites.BASE.rstrip("/") + "/versions/generation-iii/firered-leafgreen"
            _caches[name] = sprites.SpriteCache(data_dir() / "sprites" / "screen-gba", base)
        else:
            _caches[name] = sprites.CACHE
    return _caches[name]


def sprite_bits(species: int, form: int = 0, size: int = SPRITE_MAX) -> list[list[bool]] | None:
    """The species' sprite as one-bit rows, or None (no such species, no sprite here and downloads off or failing)."""
    from .app import sprites

    key = sprites.sprite_key(species, form)
    if key is None:
        return None
    try:
        from .app.settings import Settings

        online = bool(Settings.load().sprites)
    except Exception:
        online = True
    gba = isinstance(key, int) and key <= GBA_LAST
    first, later = (_cache("gba"), _cache("default")) if gba else (_cache("default"), None)
    first.online = online
    data = first.get(key) or (later.get(key) if later is not None else None)
    return to_bits(data, size) if data else None


# -- what a trade shows ------------------------------------------------------------------------------------------------------

def mon(species: int, nickname: str = "", form: int = 0) -> tuple[int, int, str]:
    """(species, form, the name the screen shows): the nickname, or the species' English name when the nickname is
    not in the screen's letters (a Japanese one, say)."""
    from . import species as names

    nick = ascii_text(nickname)
    if nick and "?" not in nick:
        return species, form, nick
    try:
        return species, form, ascii_text(names.name(species))
    except Exception:
        return species, form, f"#{species}"


def of_pkx(record: bytes) -> tuple[int, int, str]:
    """A Gen 6/7 record (encrypted or not): its species, form and name."""
    from . import pkx

    plain = record if pkx.checksum_valid(record) else pkx.decrypt(record)
    s = pkx.summary(plain)
    return mon(s.species, s.nickname, plain[0x1D] >> 3)


def of_pk45(record: bytes, gen: int) -> tuple[int, int, str]:
    """A Gen 4/5 record (encrypted or not): its species, form and name."""
    from . import pk45

    plain = pk45.plain(record, gen)
    s = pk45.summary(plain, gen)
    return mon(s.species, s.nickname, plain[0x40] >> 3)


def of_gb(record) -> tuple[int, int, str]:
    """A Game Boy record (``gbpk.Record``)."""
    return mon(record.dex, record.nickname_text())


def _pokemon(slot: str, show: str, hold_s: int, game: str, who: tuple[int, int, str] | None) -> None:
    species, form, name = who or (0, 0, "")
    bits = sprite_bits(species, form) if species else None
    _send(sprite_payload(slot, bits))            # no sprite: the slot draws a Poke Ball
    _send(show_payload(show, hold_s, TITLES.get(game, game[:10]), name))


def _safe(describe):
    try:
        return describe()
    except Exception as exc:
        log.debug("board screen: %s", exc)
        return None


def offer(game: str, describe) -> bool:
    """The Pokemon PokeUDS offers, shown until the trade is sealed. ``describe()`` -> (species, form, name), run on the
    screen's thread (``of_pkx`` and friends)."""
    return _submit(lambda: _pokemon("ours", "trade", 0, game, _safe(describe)))


def traded(game: str, describe, wait_s: float | None = None) -> bool:
    """The trade is sealed, the console's animation is starting: ours leaves, the exchange runs, then the Pokemon that
    arrives (``describe()`` as for ``offer``). ``wait_s``: seconds until the console shows it (ARRIVAL_S by default)."""
    called = time.monotonic()
    arrival = ARRIVAL_S.get(game, 18.0) if wait_s is None else wait_s

    def job():
        who = _safe(describe)
        late = time.monotonic() - called          # a sprite read or downloaded just now
        _pokemon("theirs", "traded", max(0, round(arrival - REVEAL_LEAD - late)), game, who)
    return _submit(job)


def arrived() -> bool:
    """The console's animation is over: the received Pokemon comes in now if it has not yet."""
    return _submit(lambda: _send(show_payload("arrived")))


def gift(title: str, line: str, *, species: int = 0, form: int = 0) -> bool:
    """A Mystery Gift on offer: its card, with the Pokemon it carries when it carries one."""
    def job():
        bits = sprite_bits(species, form, 40) if species else None
        _send(sprite_payload("gift", bits))     # no sprite: a gift box
        _send(show_payload("gift", 0, ascii_text(title), ascii_text(line)))
    return _submit(job)


def delivered(line: str = "") -> bool:
    return _submit(lambda: _send(show_payload("gifted", GIFTED_HOLD_S, "", ascii_text(line))))
