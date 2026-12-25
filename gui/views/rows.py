"""Long lists that stay quick (docs/gui.md, Performance): the bank, the event cards, the GTS's listings.

Flet sends a control it has not seen whole, with everything in it, and one it has only where it changed. A page that
made its rows anew on every click sent hundreds of them each time, half a second of work with the window waiting. Here
a row is made once and again only when what it shows changes, and a list starts with the rows a window has room for:
the rest come as it is scrolled down to them.
"""

from __future__ import annotations

from typing import Callable, Hashable, Iterable

import flet as ft

from .. import theme as t
from ..translate import translate
from .pickbox import quiet

FIRST = 40              # rows made when a list opens: more than a window shows, so that there is an end to scroll to
MORE = 20               # rows added when that end comes near
NEAR = 2                # how near: this many times the height the list shows at once
LOWEST = 40             # no row is less tall than this, which says how many a very tall window needs
SCROLL_EVERY = 100      # milliseconds between two reports of the scrolling


class Kept:
    """A control made again only when what it is made from changes."""

    def __init__(self, make: Callable[..., ft.Control]) -> None:
        self._make = make
        self._args: tuple | None = None
        self._control: ft.Control | None = None

    def __call__(self, *args) -> ft.Control:
        if args != self._args:
            self._args, self._control = args, translate(self._make(*args))
        return self._control


class Rows:
    """The rows of one list, in ``column``. ``make`` makes a row; it must depend on nothing but its arguments."""

    def __init__(self, app, make: Callable[..., ft.Control], spacing: int = 0) -> None:
        self.column = ft.Column(spacing=spacing, tight=True)
        self._make = make
        self._items: list[tuple[Hashable, tuple]] = []
        self._rows: dict[Hashable, Kept] = {}
        self._empty = ""
        height = app.page.height if app.page is not None else None
        self._count = max(FIRST, int((height or 0) / LOWEST))

    def scrolling(self, *controls: ft.Control, **kw) -> ft.Column:
        """A column that scrolls ``controls``, the list among them, and adds its next rows as its end comes near."""
        return ft.Column(list(controls), scroll=ft.ScrollMode.AUTO, on_scroll=self._scrolled,
                         scroll_interval=SCROLL_EVERY, **kw)

    def show(self, items: Iterable[tuple[Hashable, tuple]], empty: str = "") -> None:
        """A row for each item, in this order: its key, which no other has, and what ``make`` is given for it. With no
        items, ``empty`` says so."""
        self._items, self._empty = list(items), empty
        self._draw()

    def _draw(self) -> None:
        shown = self._items[:self._count]
        self._rows = {key: self._rows.get(key) or Kept(self._make) for key, _ in shown}
        self.column.controls = [self._rows[key](*args) for key, args in shown] or \
            [ft.Container(t.label(self._empty), padding=8)]

    def _scrolled(self, e: ft.OnScrollEvent) -> None:
        quiet()
        if self._count < len(self._items) and e.extent_after < NEAR * e.viewport_dimension:
            self._count += MORE
            self._draw()
            self.column.update()
