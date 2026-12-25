"""Pieces several views share."""

from __future__ import annotations

import os
import subprocess
import sys
import threading
from typing import Callable

import flet as ft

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


class View:
    """A page: ``build`` returns its controls; ``refresh`` draws them again in place. Drawing again is quick when what
    did not change stays the same controls (gui/views/rows.py says why): a page with a long list keeps its scrolling
    parts and its rows, and makes only the rest anew."""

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

    def on_show(self) -> bool:
        """Whether this is the page in the window. Flet leaves a control it replaced its parent, so the parent is asked."""
        parent = self.root.parent
        return parent is not None and parent.content is self.root

    def refresh(self) -> None:
        """Draw the page again. One the player has left is not drawn: it is built anew when it opens."""
        if self.app.page is None:               # the tests' app has no window
            self.root.content = translate(self.build())
        elif self.on_show():
            self.root.content = translate(self.build())
            self.root.update()

    def save(self) -> None:
        self.app.save()
        self.refresh()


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
