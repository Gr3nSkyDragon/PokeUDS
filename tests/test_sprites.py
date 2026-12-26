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
    assert isinstance(one.content, ft.Shimmer) and view.progress() == (0, 1)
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
    assert isinstance(box.content, ft.Shimmer)                       # not the normal one in its place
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
    assert _wait_for(lambda: other.on_click is not None) and isinstance(other.content, ft.Icon)     # no wave: none coming
    monkeypatch.setattr(cache, "get", lambda key, shiny=False: b"\x89PNG now")
    other.on_click(None)
    assert _wait_for(lambda: isinstance(other.content, ft.Image))


def test_one_bad_reply_does_not_take_every_sprite_offline(monkeypatch, tmp_path):
    import urllib.error

    monkeypatch.setattr(sprites, "RETRY_PAUSE", 0)
    cache = sprites.SpriteCache(tmp_path / "cache", base="https://example.invalid/sprites")
    replies: list = []

    def fetch(url, fresh=False):
        reply = replies.pop(0)
        if isinstance(reply, Exception):
            raise reply
        return reply

    monkeypatch.setattr(sprites.LINES, "fetch", fetch)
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


def test_connections_are_kept_and_a_closed_one_is_replaced(monkeypatch):
    import http.client
    import threading
    import urllib.error
    from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

    import pytest

    class Handler(BaseHTTPRequestHandler):
        protocol_version = "HTTP/1.1"

        def do_GET(self):
            body = b"" if self.path == "/none.png" else b"sprite"
            self.send_response(200 if body else 404)
            self.send_header("Content-Length", str(len(body)))
            self.end_headers()
            self.wfile.write(body)

        def log_message(self, *args):
            pass

    server = ThreadingHTTPServer(("127.0.0.1", 0), Handler)
    server.daemon_threads = True
    threading.Thread(target=server.serve_forever, daemon=True).start()
    monkeypatch.setattr(sprites.urllib.request, "getproxies", dict)
    lines, opened = sprites._Lines(), []

    def new(host):
        opened.append(http.client.HTTPConnection(host, timeout=5))
        return opened[-1]

    monkeypatch.setattr(lines, "_new", new)
    base = f"https://127.0.0.1:{server.server_port}"
    try:
        assert lines.fetch(f"{base}/1.png") == lines.fetch(f"{base}/2.png") == b"sprite" and len(opened) == 1
        with pytest.raises(urllib.error.HTTPError) as error:
            lines.fetch(f"{base}/none.png")
        assert error.value.code == 404 and lines.fetch(f"{base}/3.png") == b"sprite" and len(opened) == 1
        opened[0].sock.shutdown(2)                                   # dropped meanwhile
        assert lines.fetch(f"{base}/4.png") == b"sprite" and len(opened) == 2
        assert lines.fetch(f"{base}/5.png", fresh=True) == b"sprite" and len(opened) == 3
    finally:
        server.shutdown()
        server.server_close()


def test_a_slow_reply_is_overtaken(monkeypatch):
    import threading
    import time

    monkeypatch.setattr(sprites, "HURRY", 0.05)
    held = threading.Event()

    def fetch(url, fresh=False):
        if not fresh:
            held.wait(5)
        return b"second" if fresh else b"first"

    monkeypatch.setattr(sprites.LINES, "fetch", fetch)
    start = time.monotonic()
    assert sprites.SpriteCache._ask("https://example.invalid/1.png") == b"second" and time.monotonic() - start < 2
    held.set()


def test_a_games_sprites_are_fetched_ahead(monkeypatch, tmp_path):
    wanted = sprites.of_game(151, 25)
    assert wanted[0] == (25, False) and wanted.index((151, False)) < wanted.index((25, True)) and (152, False) not in wanted
    assert (10091, True) in wanted and not any(shiny for _, shiny in sprites.of_game(151, shiny=False))

    cache = sprites.SpriteCache(tmp_path, base="https://example.invalid")
    asked: list = []

    def fetch(url, fresh=False):
        asked.append(url.removeprefix("https://example.invalid/"))
        if url.endswith("/3.png"):
            raise sprites.urllib.error.HTTPError(url, 404, "none", {}, None)
        return png()

    monkeypatch.setattr(sprites.LINES, "fetch", fetch)
    cache._keep(1, False, png())
    cache._asked = 1                                                 # one on show is on its way: these wait for it
    cache.stock([(1, False), (2, False), (2, True), (3, False)])
    assert not _wait_for(lambda: asked, 0.2)
    cache._asked = 0
    assert _wait_for(lambda: cache._stockers == 0) and sorted(asked) == ["2.png", "3.png", "shiny/2.png"]
    assert cache.cached(2, True) == png() and cache.missing(3)

    def down(url, fresh=False):
        asked.append(url)
        raise OSError("down")

    monkeypatch.setattr(sprites.LINES, "fetch", down)
    asked.clear()
    cache.stock([(n, False) for n in range(10, 200)])                # no network: it stops, and those on show still try
    assert _wait_for(lambda: cache._stockers == 0) and len(asked) < sprites.STOCK_FAILURES + sprites.STOCKERS
    assert cache._offline_until == 0.0
