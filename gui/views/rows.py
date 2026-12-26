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

TALL = 1600             # pixels of rows made when a list opens: more than a window shows, so there is an end to scroll to
AHEAD = 2               # rows kept ready below those on show: this many times the height the list has
MORE = 800              # pixels of rows added beyond that, so that not every report of the scrolling adds some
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


@ft.control(isolated=True)
class Row(ft.Container):
    """Around each row: Flet does not look into it for changes when the page is drawn again, however many there are.
    What changes inside a row (a sprite that arrives) is drawn with its own ``update``."""


class Rows:
    """The rows of a list, in ``column``. ``make`` makes a row; it must depend on nothing but its arguments."""

    def __init__(self, make: Callable[..., ft.Control], spacing: int = 0) -> None:
        self.column = ft.Column(spacing=spacing, tight=True)
        self._make = lambda *args: Row(make(*args))
        self._items: list[tuple[Hashable, tuple]] = []
        self._rows: dict[Hashable, Kept] = {}
        self._empty = ""

    def show(self, items: Iterable[tuple[Hashable, tuple]], empty: str = "") -> None:
        """A row for each item, in this order: its key, which no other has, and what ``make`` is given for it. With no
        items, ``empty`` says so."""
        self._items, self._empty = list(items), empty
        self._draw(self._items)

    def _draw(self, shown: list[tuple[Hashable, tuple]]) -> None:
        self._rows = {key: self._rows.get(key) or Kept(self._make) for key, _ in shown}
        self.column.controls = [self._rows[key](*args) for key, args in shown]
        if not shown and self._empty:
            self.column.controls = [translate(ft.Container(t.label(self._empty), padding=8))]
        self.column.visible = bool(self.column.controls)        # with nothing in it, no gap where it would be


class LongRows(Rows):
    """A list that may be long: it starts with the rows a window has room for, each at least ``lowest`` pixels tall, and
    adds the next ones as it is scrolled."""

    def __init__(self, app, make: Callable[..., ft.Control], spacing: int = 0, lowest: int = 40) -> None:
        super().__init__(make, spacing)
        self._lowest = lowest
        self._count = int(max(TALL, app.page and app.page.height or 0) / lowest)

    def scrolling(self, *controls: ft.Control, **kw) -> ft.Column:
        """A column that scrolls ``controls``, the list among them, and adds its next rows as its end comes near."""
        return ft.Column(list(controls), scroll=ft.ScrollMode.AUTO, on_scroll=self._scrolled,
                         scroll_interval=SCROLL_EVERY, **kw)

    def _draw(self, shown: list[tuple[Hashable, tuple]]) -> None:
        super()._draw(shown[:self._count])

    def _scrolled(self, e: ft.OnScrollEvent) -> None:
        quiet()
        missing = AHEAD * e.viewport_dimension - e.extent_after
        if missing > 0 and self._count < len(self._items):
            self._count += int((missing + MORE) / self._lowest)
            self._draw(self._items)
            self.column.update()
