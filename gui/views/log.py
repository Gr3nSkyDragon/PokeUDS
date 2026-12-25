"""The run's output on a page: the end of its log, and the buttons that copy all of it and open the folder it is saved in.

While a run talks, only the log box on the page changes (App.follow). It holds the lines in blocks and keeps the blocks
it has, so a line costs the window one block: a page drawn again for every line, as before, was busy with each for 17 ms
and more, and a verbose run writes hundreds.
"""

from __future__ import annotations

import flet as ft

from pokeuds.app.i18n import tr

from .. import theme as t
from ..app import App, logs_folder
from .common import open_folder, update

SHOWN = 300             # the log's last lines on a page (Copy takes the whole log)
BLOCK = 25              # lines in one text; App's LINES_CUT is whole blocks, so a cut leaves the others as they are


class LogBox(ft.Container):
    """The end of the log. A page keeps its box and fills it each time it is drawn; while the box is on the page in the
    window, the run's new lines come to it by themselves."""

    def __init__(self, app: App, size: int = 12, **kw) -> None:
        super().__init__(ft.ListView(spacing=1, auto_scroll=True, expand=True), bgcolor=t.BG, border_radius=8, padding=10,
                         border=ft.Border.all(1, t.LINE), **kw)
        self.app, self.text_size = app, size
        self.translated = True              # line by line, in fill (gui/translate.py)

    def did_mount(self) -> None:
        self.app.log_box = self

    def will_unmount(self) -> None:
        if self.app.log_box is self:
            self.app.log_box = None

    def fill(self) -> LogBox:
        log = self.app.log
        start = max(0, len(log) - SHOWN) // BLOCK * BLOCK       # whole blocks of the log, so that those here stay the same
        here = {text.value: text for text in self.content.controls}
        blocks = ["\n".join(map(tr, log[i:i + BLOCK])) for i in range(start, len(log), BLOCK)]
        self.content.controls = [
            here.pop(block, None) or ft.Text(block, size=self.text_size, font_family="monospace", color=t.MUTED, selectable=True)
            for block in blocks] or [ft.Text(tr("The session's output appears here."), size=12, color=t.MUTED)]
        return self

    def follow(self) -> None:
        self.fill()
        self.update()


def log_panel(box: LogBox) -> ft.Control:
    """A page's log: the file it is saved in, Copy log and Open logs folder, and the box under them."""
    app = box.app
    saved = app.saved_log
    where = ft.Text(f"Saved as {saved.name}" if saved is not None else "This log could not be saved to a file",
                    size=11, color=t.MUTED, selectable=True, expand=True) if app.log else ft.Container(expand=True)

    async def clicked(_) -> None:
        await copy_log(app)
        button.content = tr("Copied")
        update(button)

    button = ft.TextButton("Copy log", icon=ft.Icons.CONTENT_COPY, disabled=not app.log, on_click=clicked)
    tools = ft.Row([where, button, ft.TextButton("Open logs folder", icon=ft.Icons.FOLDER_OPEN_OUTLINED, on_click=open_logs)],
                   spacing=4, vertical_alignment=ft.CrossAxisAlignment.CENTER)
    return ft.Column([tools, box.fill()], spacing=4)


def full_log(app: App) -> str:
    """The whole log of the current or last run: its file (every line), else the lines the app keeps."""
    if app.saved_log is not None:
        try:
            text = app.saved_log.read_text(encoding="utf-8")
            if text.strip():
                return text
        except OSError:
            pass
    return "\n".join(app.log) + ("\n" if app.log else "")


async def copy_log(app: App) -> None:
    if app.clipboard is not None:
        await app.clipboard.set(full_log(app))


def open_logs(_=None) -> None:
    if (folder := logs_folder()) is not None:
        open_folder(str(folder))
