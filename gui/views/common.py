"""Pieces several views share."""

from __future__ import annotations

import dataclasses
import os
import subprocess
import sys
import threading
from typing import Callable

import flet as ft

from pokeuds.app import i18n

from .. import theme as t
from ..translate import translate


def drop_placeholder(chosen: str, written) -> None:
    """Flet 1.1's save dialog creates the chosen file, empty, before it returns the path. When the app then writes
    somewhere else (the name with its extension added), remove that empty file so no stray one is left beside it."""
    from pathlib import Path

    chosen_path = Path(chosen)
    try:
        if chosen_path.resolve() != Path(written).resolve() and chosen_path.is_file() and chosen_path.stat().st_size == 0:
            chosen_path.unlink()
    except OSError:
        pass


def awaiting(coroutine_function, *args):
    """An event handler that awaits ``coroutine_function(*args)``. Flet awaits a handler only when it is itself async:
    ``lambda e: self._save(x)`` would make the coroutine and drop it, and the button would do nothing."""
    async def handler(e=None) -> None:
        await coroutine_function(*args)
    return handler


def confirm(page: ft.Page, title: str, content: ft.Control, go: str, action: Callable[[], None], *,
            cancel: str = "Cancel", danger: bool = False) -> None:
    """Ask first: a dialog whose ``go`` button closes it and runs ``action`` (red when ``danger``: it deletes)."""
    def chosen(_) -> None:
        page.pop_dialog()
        action()

    page.show_dialog(ft.AlertDialog(title=ft.Text(title), content=content, actions=[
        ft.TextButton(cancel, on_click=lambda _: page.pop_dialog()),
        ft.FilledButton(go, on_click=chosen, style=ft.ButtonStyle(bgcolor=t.BAD, color="#FFFFFF") if danger else None)]))


def by_finger(app) -> bool:
    """Whether the window is a phone's or a tablet's, a browser's there included: a finger comes over nothing before it
    taps it."""
    return app.page is not None and app.page.platform in (ft.PagePlatform.ANDROID, ft.PagePlatform.IOS)


def on_show(control: ft.Control) -> bool:
    """Whether the window shows the control: every parent up to the page still holds its child. Flet keeps the parent
    link of a control replaced in a one-control property (a container's content, as a redraw replaces a page), and an
    update() of it patches a control the window has dropped (pokeldn's PixelActivity._attached)."""
    child, parent = control, control.parent
    while parent is not None:
        if not any(value is child or isinstance(value, list) and any(x is child for x in value)
                   for value in (getattr(parent, f.name, None) for f in dataclasses.fields(parent))):
            return False
        child, parent = parent, parent.parent
    return isinstance(child, ft.Page)


def update(*controls: ft.Control) -> None:
    """Send the window what changed in these controls, the ones it still shows: a page may have been left, or drawn anew,
    before an event of its old controls or a worker's answer came."""
    for control in controls:
        if on_show(control):
            control.update()


def redraw(app, place: ft.Container, build: Callable[[], ft.Control]) -> None:
    """Draw what ``place`` holds again. One the window does not show is left as it is: it is built anew when it opens."""
    if app.page is None:                        # the tests' app has no window
        place.content = translate(build())
    elif on_show(place):
        place.content = translate(build())
        place.update()


class View:
    """A page, or a panel inside one: ``build`` returns its controls; ``refresh`` draws them again in place. That is
    quick when what did not change stays the same controls (gui/views/rows.py says why): a page with a long list keeps
    its scrolling parts and its rows, and makes only the rest anew."""

    key = ""
    label = ""
    icon = ft.Icons.CIRCLE

    def __init__(self, app) -> None:
        self.app = app
        self.root = ft.Container(expand=True)
        self._shape: tuple | None = None

    def control(self) -> ft.Container:
        """The page as it opens: from its top."""
        self._shape = None
        self.root.content = translate(self.build())
        return self.root

    def build(self) -> ft.Control:
        raise NotImplementedError

    def reshaped(self, *shape) -> bool:
        """Whether the page shows something else than at the last ``build`` (it just opened, another list is on it, the
        window became as narrow as a phone's), and its lasting parts are to be made anew, at their top."""
        changed = shape != self._shape
        self._shape = shape
        return changed

    def background(self, name: str, work: Callable[[], None]) -> None:
        """Run ``work`` on a thread of its own, then draw the page again."""
        def run() -> None:
            work()
            self.app.ui(self.refresh)

        threading.Thread(target=run, daemon=True, name=name).start()

    def refresh(self) -> None:
        redraw(self.app, self.root, self.build)

    def save(self) -> None:
        self.app.save()
        self.refresh()


def list_group(text: str, first: bool) -> ft.Control:
    """A group's small heading in a page's list on the left (the Trade page's games, the Trainer page's features)."""
    return ft.Container(t.label(i18n.tr(text).upper(), size=11, weight=ft.FontWeight.W_600),
                        padding=ft.Padding(8, 2 if first else 14, 8, 4))


def list_row(text: str, chosen: bool, on_click, *after: ft.Control, disabled: bool = False) -> ft.Control:
    """An entry under a ``list_group``, lit when it is the one chosen; ``after`` stands at its right."""
    return ft.Container(
        ft.Row([ft.Text(text, size=14, color=t.TEXT, weight=ft.FontWeight.W_600 if chosen else None, expand=True), *after],
               spacing=6),
        bgcolor=t.ACCENT_SOFT if chosen else None, border_radius=10, padding=ft.Padding(12, 10, 12, 10),
        on_click=on_click, ink=True, disabled=disabled)


def open_folder(path: str) -> None:
    from pokeuds.app import android, ios

    os.makedirs(path, exist_ok=True)
    if android.active():                         # a phone has no file manager to open: share the folder as a zip
        android.share_folder(path)
    elif ios.active():                           # iOS's export sheet takes the zip to Files or iCloud Drive
        ios.share_folder(path)
    elif sys.platform == "win32":
        os.startfile(path)  # noqa: S606 - the user's own output folder
    elif sys.platform == "darwin":
        subprocess.Popen(["open", path])
    else:
        subprocess.Popen(["xdg-open", path])
