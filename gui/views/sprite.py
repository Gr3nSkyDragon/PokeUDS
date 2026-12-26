"""A Pokemon's sprite in a preview (pokeuds.app.sprites): shown at once when it is here, else fetched in the
background and drawn into its placeholder when it arrives; a highlight moves over the placeholder meanwhile, as in
pokeldn. With no sprite (offline, turned off, none for it) the
placeholder stays, a quiet one of the same size, so nothing moves.

A sprite that arrives fills its own placeholder in place: the page around it is not rebuilt, so a page of 150 gift
cards neither flickers nor jumps back to the top while their sprites come in. ``progress`` says how many of the
fetches under way are done, for a page that shows it (the Gifts page, the first time its sprites download).

A shiny sprite is always the shiny one: the normal sprite stands in only when PokeAPI has no shiny picture for it.
A fetch that fails is tried again (RETRY_AFTER) while its placeholder is still waiting. One that gave up is tried again
when it is clicked, and when another sprite comes after all: the network is back.
"""

from __future__ import annotations

import threading
import time

import flet as ft

from pokeuds.app import sprites

from .. import theme as t
from .common import on_show, update

_lock = threading.Lock()
_waiting: dict[tuple[int | str, bool], list[tuple[ft.Container, int]]] = {}   # placeholders per sprite fetched
_failed: dict[tuple[int | str, bool], list[tuple[ft.Container, int]]] = {}    # those whose fetch gave up (UI thread)
_counts = {"done": 0, "total": 0}          # fetches since the last time none was under way
GLINT = "#434D60"                         # the highlight: t.LINE hardly shows on t.RAISED
WAVE = 700                                 # milliseconds the highlight takes to cross a sprite on its way
RETRY_AFTER = (2.0, 6.0, 16.0)             # seconds before each new try of a fetch that got nothing


def _image(data: bytes, size: int) -> ft.Image:
    return ft.Image(src=data, width=size, height=size, fit=ft.BoxFit.CONTAIN, filter_quality=ft.FilterQuality.NONE,
                    gapless_playback=True)


def _ball(size: int) -> ft.Control:
    """In place of a sprite that is not there."""
    return ft.Icon(ft.Icons.CATCHING_POKEMON, color=t.LINE, size=size // 3)


def _wave(size: int) -> ft.Control:
    """In place of a sprite on its way."""
    return ft.Shimmer(ft.Container(width=size, height=size, bgcolor=t.RAISED, border_radius=min(12, size // 5)),
                      base_color=t.RAISED, highlight_color=GLINT, period=WAVE)


def sprite(app, species: int, *, form: int = 0, shiny: bool = False, size: int = 96) -> ft.Control:
    """The sprite of ``species`` (``form``, ``shiny``) in a ``size`` square. A missing one is fetched and drawn into
    its placeholder when it comes."""
    key = sprites.sprite_key(species, form)
    data = sprites.CACHE.cached(key, shiny)
    if data is None and shiny and key is not None and sprites.CACHE.missing(key, True):
        data = sprites.CACHE.cached(key)                 # PokeAPI has no shiny picture for it: the normal one
    if data is not None:
        return ft.Container(_image(data, size), width=size, height=size, tooltip="Sprite: PokeAPI")
    holder = ft.Container(_ball(size), width=size, height=size,
                          alignment=ft.Alignment.CENTER)
    if key is not None and sprites.CACHE.online:
        holder.content = _wave(size)
        _fetch(app, key, shiny, holder, size)
    return holder


def _fetch(app, key: int | str, shiny: bool, holder: ft.Container, size: int) -> None:
    with _lock:
        waiting = _waiting.get((key, shiny))
        if waiting is not None:              # already on its way: this placeholder is filled with the others
            waiting.append((holder, size))
            return
        _waiting[(key, shiny)] = [(holder, size)]
        _counts["total"] += 1

    def work() -> None:
        got = None
        try:
            for pause in (0.0, *RETRY_AFTER):
                if pause:
                    time.sleep(pause)
                    if not _still_waiting(key, shiny):
                        break
                got = sprites.CACHE.get(key, shiny)
                if got is None and shiny and sprites.CACHE.missing(key, True):
                    got = sprites.CACHE.get(key)         # no shiny picture: the normal one stands in
                if got is not None or not sprites.CACHE.online or sprites.CACHE.missing(key, shiny):
                    break
        finally:
            app.ui(lambda: _arrived(key, shiny, got, app))

    threading.Thread(target=work, daemon=True, name="sprite").start()


def _still_waiting(key: int | str, shiny: bool) -> bool:
    """Whether a placeholder for this sprite is on a page, or on none yet (one still being built)."""
    with _lock:
        holders = [h for h, _ in _waiting.get((key, shiny), [])]
    return any(h.parent is None or on_show(h) for h in holders)


def _arrived(key: int | str, shiny: bool, data: bytes | None, app) -> None:
    """On the UI thread: draw the sprite into every placeholder waiting for it."""
    with _lock:
        holders = _waiting.pop((key, shiny), [])
        _counts["done"] += 1
        if not _waiting:
            _counts["done"] = _counts["total"] = 0
    if data is not None:
        for holder, size in holders + _failed.pop((key, shiny), []):
            holder.on_click, holder.content, holder.tooltip = None, _image(data, size), "Sprite: PokeAPI"
            update(holder)
        _try_failed_again(app)
        return
    for holder, size in holders:
        holder.content = _ball(size)
        update(holder)
    if sprites.CACHE.online and not sprites.CACHE.missing(key, shiny):
        _failed.setdefault((key, shiny), []).extend(holders)
        for holder, _ in holders:
            holder.on_click = lambda e: _fetch_failed(app, key, shiny)
            holder.tooltip = "The sprite did not load: click to try again"
            update(holder)


def _fetch_failed(app, key: int | str, shiny: bool) -> None:
    for holder, size in _failed.pop((key, shiny), []):
        holder.on_click = holder.tooltip = None
        holder.content = _wave(size)
        update(holder)
        _fetch(app, key, shiny, holder, size)


def _try_failed_again(app) -> None:
    for key, shiny in list(_failed):
        _failed[key, shiny] = [(h, size) for h, size in _failed[key, shiny] if on_show(h)]
        _fetch_failed(app, key, shiny)


def stock(last: int, current: int, shiny: bool) -> None:
    """Download the sprites of a game's Pokemon, up to number ``last``, before they are picked."""
    if sprites.CACHE.online:
        sprites.CACHE.stock(sprites.of_game(last, current, shiny))


_prefetching: set[tuple[int | str, bool]] = set()


def prefetch(species: int, *, form: int = 0, shiny: bool = False) -> None:
    """Download a sprite in the background, before it is shown (the builder's other colour, so Shiny is instant)."""
    key = sprites.sprite_key(species, form)
    if key is None or not sprites.CACHE.online or sprites.CACHE.cached(key, shiny) is not None:
        return
    with _lock:
        if (key, shiny) in _prefetching or (key, shiny) in _waiting:
            return
        _prefetching.add((key, shiny))

    def work() -> None:
        try:
            sprites.CACHE.get(key, shiny)
        finally:
            with _lock:
                _prefetching.discard((key, shiny))

    threading.Thread(target=work, daemon=True, name="sprite-prefetch").start()


def progress() -> tuple[int, int]:
    """(done, total) of the sprite fetches under way; (0, 0) when none is."""
    with _lock:
        return _counts["done"], _counts["total"]
