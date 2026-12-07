"""A Pokemon's sprite in a preview (pokeuds.app.sprites): shown at once when it is here, else fetched in the
background and drawn into its placeholder when it arrives. With no sprite (offline, turned off, none for it) the
placeholder stays, a quiet one of the same size, so nothing moves.

A sprite that arrives fills its own placeholder in place: the page around it is not rebuilt, so a page of 150 gift
cards neither flickers nor jumps back to the top while their sprites come in. ``progress`` says how many of the
fetches under way are done, for a page that shows it (the Gifts page, the first time its sprites download).

A shiny sprite is always the shiny one: the normal sprite stands in only when PokeAPI has no shiny picture for it.
A fetch that fails is tried again (RETRY_AFTER) while its placeholder is still waiting, so a slow network leaves no
box empty for good.
"""

from __future__ import annotations

import threading
import time
from typing import Callable

import flet as ft

from pokeuds.app import sprites

from .. import theme as t

_lock = threading.Lock()
_waiting: dict[tuple[int | str, bool], list[tuple[ft.Container, int]]] = {}   # placeholders per sprite fetched
_counts = {"done": 0, "total": 0}          # fetches since the last time none was under way
RETRY_AFTER = (2.0, 6.0, 16.0)             # seconds before each new try of a fetch that got nothing


def _image(data: bytes, size: int) -> ft.Image:
    return ft.Image(src=data, width=size, height=size, fit=ft.BoxFit.CONTAIN, filter_quality=ft.FilterQuality.NONE,
                    gapless_playback=True)


def sprite(app, species: int, *, form: int = 0, shiny: bool = False, size: int = 96,
           on_ready: Callable[[], None] | None = None) -> ft.Control:
    """The sprite of ``species`` (``form``, ``shiny``) in a ``size`` square. A missing one is fetched and drawn into
    its placeholder when it comes (``on_ready``, kept for older callers, is no longer needed)."""
    key = sprites.sprite_key(species, form)
    data = sprites.CACHE.cached(key, shiny)
    if data is None and shiny and key is not None and sprites.CACHE.missing(key, True):
        data = sprites.CACHE.cached(key)                 # PokeAPI has no shiny picture for it: the normal one
    if data is not None:
        return ft.Container(_image(data, size), width=size, height=size, tooltip="Sprite: PokeAPI")
    holder = ft.Container(ft.Icon(ft.Icons.CATCHING_POKEMON, color=t.LINE, size=size // 3), width=size, height=size,
                          alignment=ft.Alignment.CENTER)
    if key is not None and sprites.CACHE.online:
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
    """Some placeholder for this sprite may still be on a page (one that never was, or was taken off, is not)."""
    with _lock:
        holders = [h for h, _ in _waiting.get((key, shiny), [])]
    for holder in holders:
        try:
            if holder.page is not None:
                return True
        except (RuntimeError, AttributeError):
            continue
    return any(_never_shown(h) for h in holders)


def _never_shown(holder: ft.Container) -> bool:
    """A placeholder not yet put on any page (tests, a page still being built): keep trying for it."""
    try:
        return holder.parent is None
    except (RuntimeError, AttributeError):
        return True


def _arrived(key: int | str, shiny: bool, data: bytes | None, app=None) -> None:
    """On the UI thread: draw the sprite into every placeholder waiting for it that is still on a page. When none
    came after every try, a click on the placeholder tries again."""
    with _lock:
        holders = _waiting.pop((key, shiny), [])
        _counts["done"] += 1
        if not _waiting:
            _counts["done"] = _counts["total"] = 0
    if data is None:
        if app is None or not sprites.CACHE.online or sprites.CACHE.missing(key, shiny):
            return
        for holder, size in holders:
            holder.tooltip = "The sprite did not load: click to try again"
            holder.on_click = lambda e, h=holder, n=size: _retry(app, key, shiny, h, n)
            try:
                holder.update()
            except (RuntimeError, AssertionError):
                pass
        return
    for holder, size in holders:
        holder.on_click = None
        holder.content = _image(data, size)
        holder.tooltip = "Sprite: PokeAPI"
        try:
            holder.update()
        except (RuntimeError, AssertionError):   # its page was rebuilt or left meanwhile: the new one has it cached
            pass


def _retry(app, key: int | str, shiny: bool, holder: ft.Container, size: int) -> None:
    holder.on_click, holder.tooltip = None, None
    try:
        holder.update()
    except (RuntimeError, AssertionError):
        pass
    _fetch(app, key, shiny, holder, size)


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
