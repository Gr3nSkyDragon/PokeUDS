"""The sprite cache: which file a species and form map to, the PNG check, fetching once and keeping it."""

import struct
import zlib

from pokeuds.app import sprites


def png(width=2, height=2, extra=b"") -> bytes:
    def chunk(kind, body):
        return struct.pack(">I", len(body)) + kind + body + struct.pack(">I", zlib.crc32(kind + body))

    rows = b"".join(b"\0" + b"\xff\x00\x00\xff" * width for _ in range(height))
    return (sprites.PNG + chunk(b"IHDR", struct.pack(">IIBBBBB", width, height, 8, 6, 0, 0, 0)) + extra
            + chunk(b"IDAT", zlib.compress(rows)) + chunk(b"IEND", b""))


def text_chunk() -> bytes:
    body = b"Comment\0hello"
    return struct.pack(">I", len(body)) + b"tEXt" + body + struct.pack(">I", zlib.crc32(b"tEXt" + body))


def test_sprite_keys():
    assert sprites.sprite_key(25) == 25 and sprites.sprite_key(0) is None
    assert sprites.sprite_key(19, 1) == 10091                  # Alolan Rattata
    assert sprites.sprite_key(201, 25) == "201-z" and sprites.sprite_key(201, 26) == "201-exclamation"
    assert sprites.sprite_key(658, 2) == 658                   # a form with no picture of its own: the species


def test_only_plain_small_pngs_are_kept():
    plain = png()
    assert sprites.clean(plain) == plain
    assert sprites.clean(png(extra=text_chunk())) == plain   # the drawing chunks alone
    assert sprites.clean(b"GIF89a" + plain) is None
    assert sprites.clean(plain[:-5]) is None                 # cut short
    broken = bytearray(plain)
    broken[30] ^= 1
    assert sprites.clean(bytes(broken)) is None              # a CRC that fails
    assert sprites.clean(png(width=300)) is None             # larger than any sprite


def test_fetched_once_then_kept(tmp_path):
    source = tmp_path / "pokeapi"
    (source / "shiny").mkdir(parents=True)
    (source / "25.png").write_bytes(png(extra=text_chunk()))
    cache = sprites.SpriteCache(tmp_path / "cache", base=source.as_uri())
    assert cache.cached(25) is None
    assert cache.get(25) == png()
    (source / "25.png").unlink()                             # from here on it comes from the cache
    assert sprites.SpriteCache(tmp_path / "cache", base=source.as_uri()).cached(25) == png()
    assert cache.get(26) is None                             # not there: no sprite, no error
    offline = sprites.SpriteCache(tmp_path / "other", base=source.as_uri())
    offline.online = False
    (source / "25.png").write_bytes(png())
    assert offline.get(25) is None                           # downloads off: only the cache is read
    assert cache.clear() == 1 and cache.cached(25) is None


def test_a_sprite_fills_its_placeholder_in_place(monkeypatch):
    """A missing sprite is fetched and drawn into the placeholder it returned, with no page rebuilt; two boxes for
    the same sprite share one download; progress counts it and resets."""
    import time

    import flet as ft

    from gui.views import sprite as view
    from pokeuds.app import sprites

    calls = []
    monkeypatch.setattr(sprites.CACHE, "online", True)
    monkeypatch.setattr(sprites.CACHE, "cached", lambda key, shiny=False: None)

    def get(key, shiny=False):
        calls.append(key)
        time.sleep(0.2)
        return b"\x89PNG fake"

    monkeypatch.setattr(sprites.CACHE, "get", get)
    app = type("A", (), {"ui": staticmethod(lambda fn: fn())})()
    one, two = view.sprite(app, 25, size=44), view.sprite(app, 25, size=96)
    assert isinstance(one.content, ft.Icon) and view.progress() == (0, 1)
    for _ in range(100):
        if isinstance(two.content, ft.Image):
            break
        time.sleep(0.02)
    assert isinstance(one.content, ft.Image) and isinstance(two.content, ft.Image) and two.content.width == 96
    assert len(calls) == 1 and view.progress() == (0, 0)


def _wait_for(check, seconds=3.0):
    import time

    end = time.monotonic() + seconds
    while time.monotonic() < end and not check():
        time.sleep(0.02)
    return check()


def test_shiny_is_fetched_even_when_the_normal_sprite_is_here(monkeypatch, tmp_path):
    """The builder's Shiny switch: the normal sprite being cached must not stand in for the shiny one."""
    import flet as ft

    from gui.views import sprite as view

    normal, shiny = b"\x89PNG normal", b"\x89PNG shiny"
    cache = sprites.SpriteCache(tmp_path)
    monkeypatch.setattr(sprites, "CACHE", cache)
    monkeypatch.setattr(cache, "cached", lambda key, shiny=False: None if shiny else normal)
    def get(key, shiny=False):
        import time

        time.sleep(0.2)                                               # a download takes a moment
        return b"\x89PNG shiny" if shiny else normal

    monkeypatch.setattr(cache, "get", get)
    app = type("A", (), {"ui": staticmethod(lambda fn: fn())})()
    box = view.sprite(app, 204, shiny=True)
    assert isinstance(box.content, ft.Icon)                          # not the normal one in its place
    assert _wait_for(lambda: isinstance(box.content, ft.Image)) and box.content.src == shiny
    (tmp_path / "shiny").mkdir()
    (tmp_path / "shiny" / "204.none").touch()                        # PokeAPI has no shiny picture: normal stands in
    assert view.sprite(app, 204, shiny=True).content.src == normal


def test_a_failed_fetch_is_tried_again(monkeypatch, tmp_path):
    import flet as ft

    from gui.views import sprite as view

    cache = sprites.SpriteCache(tmp_path)
    monkeypatch.setattr(sprites, "CACHE", cache)
    monkeypatch.setattr(view, "RETRY_AFTER", (0.05, 0.05))
    monkeypatch.setattr(cache, "cached", lambda key, shiny=False: None)
    replies = [None, b"\x89PNG late"]
    monkeypatch.setattr(cache, "get", lambda key, shiny=False: replies.pop(0) if replies else None)
    app = type("A", (), {"ui": staticmethod(lambda fn: fn())})()
    box = view.sprite(app, 204)
    assert _wait_for(lambda: isinstance(box.content, ft.Image)) and box.content.src == b"\x89PNG late"

    monkeypatch.setattr(cache, "get", lambda key, shiny=False: None)  # never comes: a click tries again
    other = view.sprite(app, 205)
    assert _wait_for(lambda: other.on_click is not None)
    monkeypatch.setattr(cache, "get", lambda key, shiny=False: b"\x89PNG now")
    other.on_click(None)
    assert _wait_for(lambda: isinstance(other.content, ft.Image))


def test_one_bad_reply_does_not_take_every_sprite_offline(monkeypatch, tmp_path):
    import io
    import urllib.error

    monkeypatch.setattr(sprites, "RETRY_PAUSE", 0)
    cache = sprites.SpriteCache(tmp_path / "cache", base="https://example.invalid/sprites")
    replies: list = []

    def urlopen(request, timeout=None):
        reply = replies.pop(0)
        if isinstance(reply, Exception):
            raise reply
        return io.BytesIO(reply)

    monkeypatch.setattr(sprites.urllib.request, "urlopen", urlopen)
    replies += [TimeoutError("slow"), png()]                         # a timeout, then it comes: tried again
    assert cache.get(204) == png() and cache._offline_until == 0.0
    forbidden = urllib.error.HTTPError("u", 403, "rate limit", {}, None)
    replies += [forbidden] * sprites.TRIES                           # a limit is not "no such sprite"
    assert cache.get(205) is None and not cache.missing(205) and cache._offline_until == 0.0
    replies += [urllib.error.HTTPError("u", 404, "none", {}, None)]
    assert cache.get(206) is None and cache.missing(206)
    for n in range(sprites.OFFLINE_AFTER):                           # only failures in a row go offline
        replies += [OSError("down")] * sprites.TRIES
        assert cache.get(300 + n) is None
    assert cache._offline_until > 0 and cache.get(400) is None and replies == []
