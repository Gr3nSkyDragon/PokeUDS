"""Starts the PokeUDS app: ``python -m gui``.

``POKEUDS_GUI_WEB=<port>`` serves it to a browser instead of opening a window (for screenshots);
``POKEUDS_GUI_HOST`` chooses the address it listens on (default: this machine only). The interface has no login, so it
is served under a secret path, new at each start unless ``POKEUDS_GUI_TOKEN`` gives one, and nowhere else.

The window is a process of its own, Flet's client, and takes a moment to start. The app (gui/shell.py) loads during
that moment and not before it, so this module imports nothing but Flet: whatever it imported would hold the window back.
"""

from __future__ import annotations

import asyncio
import contextlib
import importlib
import os
import re
import secrets
import sys
from urllib.parse import urlunsplit

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

import flet as ft  # noqa: E402

TICK = 0.01             # seconds
# What _load loads, a module at a time: the app's own, then the Flet modules its pages use, which Flet itself loads only
# at a control's first use. One missing here is loaded once a page needs it, and the player waits for it then
# (tests/test_window.py keeps the list whole).
MODULES = (
    "gui.theme", "pokeuds.app.bank", "gui.app", "gui.updates", "gui.views.board", "gui.views.bank", "gui.views.docs",
    "gui.views.gifts", "gui.views.gts", "gui.views.plugins", "gui.shell", "pokeuds.online.trade", "serial.tools.list_ports",
    "flet.controls.theme",
    *(f"flet.controls.core.{name}" for name in ("column", "gesture_detector", "icon", "image", "list_view", "row", "shimmer")),
    *(f"flet.controls.material.{name}" for name in (
        "alert_dialog", "checkbox", "divider", "dropdown", "filled_button", "icon_button", "menu_item_button",
        "outlined_button", "progress_bar", "progress_ring", "segmented_button", "submenu_button", "switch", "text_button")),
    "flet.controls.services.clipboard", "flet.controls.services.file_picker")


async def _load() -> None:
    """Load the app once Flet has nothing left to do but wait for the window's process, or for a phone's web view: a
    short sleep then ends on time. Flet has its turn between the modules."""
    loop = asyncio.get_running_loop()
    late = 1.0
    while late > 2 * TICK:
        due = loop.time() + TICK
        await asyncio.sleep(TICK)
        late = loop.time() - due
    for name in MODULES:
        with contextlib.suppress(ImportError):      # a page that cannot do without it says so itself
            importlib.import_module(name)
        await asyncio.sleep(0)


def main(page: ft.Page) -> None:
    """A window, or a browser, has connected."""
    from gui import shell

    shell.open_app(page)


async def _open(**how) -> None:
    loading = asyncio.create_task(_load())      # held while the app runs: a task nobody holds can be collected
    await ft.run_async(main, **how)
    loading.cancel()


def _report(message: str) -> None:
    """A fatal startup error with no window yet: a Windows message box, else stderr."""
    if sys.platform == "win32":
        try:
            import ctypes

            ctypes.windll.user32.MessageBoxW(None, message, "PokeUDS", 0x10)
            return
        except Exception:
            pass
    print(message, file=sys.stderr)


def web_server(port: int) -> dict:
    """How Flet serves the app to a browser. Without a host Flet listens on every network the machine is on, and another
    app or a web page can reach even 127.0.0.1: only who was given the secret path gets the page or its socket."""
    token = os.environ.get("POKEUDS_GUI_TOKEN") or secrets.token_urlsafe(24)
    if not re.fullmatch(r"[A-Za-z0-9_-]{16,}", token):
        raise ValueError("POKEUDS_GUI_TOKEN needs at least 16 letters, digits, - or _")
    # gui/web lays over Flet's web files (the Android and iOS apps run this way): icons/loading-animation.png puts
    # the PokeUDS mark on the loading screen in place of Flet's logo (scripts/make_icon.py), and assets/fonts holds
    # the Japanese, Korean and Chinese fonts Flet's client asks for, which it cannot take from the phone
    # (scripts/web_fonts.py).
    return dict(view=ft.AppView.WEB_BROWSER, no_cdn=True, port=port, name=token,
                host=os.environ.get("POKEUDS_GUI_HOST") or "127.0.0.1",
                assets_dir=os.path.join(os.path.dirname(os.path.abspath(__file__)), "web"))


def run() -> None:
    from pokeuds.app import home
    from pokeuds.app.settings import AppFolderNotWritable, data_dir

    try:
        data_dir()          # makes Data beside the exe (and adopts older data), or reports a read-only folder
    except AppFolderNotWritable as exc:
        _report(str(exc))
        return
    if home.in_home():
        home.remember(home.install_folder())    # where a launcher moved out of the folder finds it (docs/gui.md)
    if port := os.environ.get("POKEUDS_GUI_WEB"):
        # POKEUDS_GUI_HOST=0.0.0.0 also serves other machines (a preview pane, a phone on the LAN).
        how = web_server(int(port))
        if not os.environ.get("POKEUDS_GUI_TOKEN"):     # whoever gave one knows the address
            print(urlunsplit(("http", f"{how['host']}:{port}", f"{how['name']}/", "", "")), flush=True)
    else:
        # Flet 1.1's window renders with Impeller, slower than Skia on weak GPUs; pokeldn turns it off the same way.
        # FLET_NO_IMPELLER=false in the environment turns it back on.
        os.environ.setdefault("FLET_NO_IMPELLER", "true")
        how = dict(view=ft.AppView.FLET_APP_HIDDEN)     # gui/window.py shows it once it is in place
    asyncio.run(_open(**how))


if __name__ == "__main__":
    run()
