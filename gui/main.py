"""The PokeUDS app: ``python -m gui``.

``POKEUDS_GUI_WEB=<port>`` serves it to a browser instead of opening a window (for screenshots);
``POKEUDS_GUI_HOST`` chooses the address it listens on (default: this machine only).
"""

from __future__ import annotations

import os
import sys

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

import flet as ft  # noqa: E402

from gui import promo  # noqa: E402
from gui import shortcut  # noqa: E402
from gui import theme as t  # noqa: E402
from gui import window  # noqa: E402
from gui.translate import translate  # noqa: E402
from pokeuds.app import bank, i18n  # noqa: E402
from gui.app import App  # noqa: E402
from gui.updates import Updates  # noqa: E402
from gui.views.board import BoardView  # noqa: E402
from gui.views.bank import BankView  # noqa: E402
from gui.views.debug import DebugView  # noqa: E402
from gui.views.docs import DocsView  # noqa: E402
from gui.views.download_play import DownloadPlayView  # noqa: E402
from gui.views.gifts import GiftsView  # noqa: E402
from gui.views.gts import GtsView  # noqa: E402
from gui.views.plugins import PluginsView  # noqa: E402
from gui.views.settings import SettingsView  # noqa: E402
from gui.views.trade import TradeView  # noqa: E402

from pokeuds.app import android, ios  # noqa: E402

PHONE = android.active() or ios.active()   # the phone apps (examples/android, examples/ios): no Download Play, no self-update
PAGES = (TradeView, GiftsView, *(() if PHONE else (DownloadPlayView,)), GtsView, BankView)   # the rail's top
BOTTOM = (PluginsView, BoardView, DocsView, SettingsView)   # the rail's foot, Settings last; Debug before it when on
# The desktop rails' sizes (_fit_rails): an entry with its label, the logo above the top one with its padding, some room
# to spare in each rail, and the padding under the foot. Measured at about 62 a destination in Flet 1.1.
RAIL_ENTRY = 66
RAIL_LEAD = 76
RAIL_SLACK = 8
RAIL_PADDING = 12
TABS = ("trade", "gifts", "gts", "bank")                    # a phone's tab bar; the rest are under More


class MoreView:
    """The phone's More tab: the pages the tab bar has no room for, one tile each."""

    key, label, icon = "more", "More", ft.Icons.MENU

    def __init__(self, shell: Shell) -> None:
        self.shell = shell
        self.root = ft.Container(expand=True)

    def control(self) -> ft.Container:
        self.root.content = translate(self.build())
        return self.root

    def build(self) -> ft.Control:
        views = self.shell.views
        keys = [k for k in [*self.shell.keys(), *self.shell.foot_keys()] if k not in TABS]

        def tile(key: str) -> ft.Control:
            if key == "update":
                icon, text, color = ft.Icon(ft.Icons.DOWNLOAD, color=t.GOOD), i18n.tr("Update"), t.GOOD
            else:
                icon, text, color = ft.Icon(views[key].icon, color=t.MUTED), i18n.tr(views[key].label), t.TEXT
            return ft.Container(ft.Row([icon, ft.Text(text, size=16, color=color, expand=True),
                                        ft.Icon(ft.Icons.CHEVRON_RIGHT, color=t.MUTED)], spacing=14),
                                bgcolor=t.PANEL, border_radius=t.RADIUS, padding=ft.Padding(16, 14, 16, 14),
                                on_click=lambda e, k=key: self.shell.choose(k))
        return ft.Column([t.title("More"), *[tile(k) for k in keys]], spacing=10, scroll=ft.ScrollMode.AUTO)

    def refresh(self) -> None:
        self.root.content = translate(self.build())
        try:
            self.root.update()
        except RuntimeError:
            pass


class Shell:
    def __init__(self, page: ft.Page, app: App) -> None:
        self.page, self.app = page, app
        self.views = {cls.key: cls(app) for cls in (*PAGES, *BOTTOM, DebugView)}
        self.views["more"] = MoreView(self)
        self.current = "trade"
        self.content = ft.Container(expand=True, padding=ft.Padding(0, t.GAP, t.GAP, t.GAP))
        self.updates = Updates(app)
        self.updates.on_available = self._update_rail      # a newer release: the green Update entry appears
        app.updates = self.updates
        # Two rails, the pages at the top and the rest at the foot, each given its height (_fit_rails): a rail
        # does not scroll, so one squeezed by a short window cut its entries off (the top's went first).
        self.rail = ft.NavigationRail(on_change=self._rail, bgcolor=t.PANEL, min_width=84,
                                      label_type=ft.NavigationRailLabelType.ALL,
                                      leading=ft.Container(t.mark(), padding=ft.Padding(0, 18, 0, 18)))
        # Its entries pushed to its bottom: Settings sits at the foot of the window, spare room above Update / Plugins.
        self.foot = ft.NavigationRail(on_change=self._foot, bgcolor=t.PANEL, min_width=84, group_alignment=1.0,
                                      label_type=ft.NavigationRailLabelType.ALL)
        self.rails = ft.Column([self.rail, self.foot], spacing=0, scroll=ft.ScrollMode.AUTO)
        # A phone's tab bar (t.compact): the TABS, then More.
        self.bar = ft.NavigationBar(on_change=self._bar, bgcolor=t.PANEL,
                                    destinations=[ft.NavigationBarDestination(icon=self.views[k].icon,
                                                                              label=i18n.tr(self.views[k].label))
                                                  for k in (*TABS, "more")])
        app.navigate = self.navigate
        app.rebuild_shell = self.rebuild
        app.views = self.views
        app.listeners.append(self._changed)

    def keys(self) -> list[str]:
        return [cls.key for cls in PAGES]

    def foot_keys(self) -> list[str]:
        """Update (green, only while a newer release is out), Plugins, Board, Docs, then Debug when Settings turns it
        on, then Settings at the very bottom."""
        return ((["update"] if self.updates.available() else []) + ["plugins", "board", "docs"]
                + (["debug"] if self.app.settings.debug else []) + ["settings"])

    def _destination(self, key: str) -> ft.NavigationRailDestination:
        if key == "update":                 # not a page: it offers the update, as pokeldn's does
            return ft.NavigationRailDestination(icon=ft.Icon(ft.Icons.DOWNLOAD, color=t.GOOD),
                                                label=ft.Text(i18n.tr("Update"), color=t.GOOD))
        return ft.NavigationRailDestination(icon=self.views[key].icon, label=i18n.tr(self.views[key].label))

    def _fit_rails(self, height: float | None = None) -> None:
        """Each rail as tall as its entries need; in a window taller than both, the top rail takes the spare room, so
        the foot's entries sit at the bottom. In a shorter one the two together scroll (self.rails) rather than cut
        entries off."""
        height = height or self.page.height or 0
        top = RAIL_LEAD + RAIL_ENTRY * len(self.keys()) + RAIL_SLACK
        foot = RAIL_ENTRY * len(self.foot_keys()) + RAIL_SLACK
        room = height - RAIL_PADDING
        self.rail.height = max(top, room - foot)
        self.foot.height = foot

    def _update_rail(self) -> None:
        self.foot.destinations = [self._destination(k) for k in self.foot_keys()]
        self._fit_rails()
        self._select()
        try:
            self.page.update()
        except (RuntimeError, AssertionError):
            pass

    def _select(self) -> None:
        """Mark the current page on whichever rail holds it; the other shows nothing chosen."""
        top, foot = self.keys(), self.foot_keys()
        self.rail.selected_index = top.index(self.current) if self.current in top else None
        self.foot.selected_index = foot.index(self.current) if self.current in foot else None
        self.bar.selected_index = TABS.index(self.current) if self.current in TABS else len(TABS)

    def build(self) -> ft.Control:
        self.rail.destinations = [self._destination(k) for k in self.keys()]
        self.foot.destinations = [self._destination(k) for k in self.foot_keys()]
        self._fit_rails()
        if self.current not in self.keys() + self.foot_keys() + (["more"] if t.compact else []):
            self.current = "trade"
        self._select()
        self.content.content = self.views[self.current].control()
        if t.compact:                       # a phone: the page above the tab bar, edge to edge
            self.content.padding = ft.Padding(10, 10, 10, 0)
            return ft.Column([ft.Container(self.updates.banner, padding=ft.Padding(10, 0, 10, 0)), self.content,
                              self.bar], spacing=0, expand=True)
        self.content.padding = ft.Padding(0, t.GAP, t.GAP, t.GAP)
        rails = ft.Container(self.rails, bgcolor=t.PANEL, padding=ft.Padding(0, 0, 0, RAIL_PADDING))
        # The PokeLDN banner (gui/promo.py) and the desktop-shortcut offer (gui/shortcut.py), each until closed, then
        # the update bar (gui/updates.py), hidden until there is something to say, sit above every page.
        body = ft.Column([promo.banner(self.app), shortcut.banner(self.app),
                          ft.Container(self.updates.banner, padding=ft.Padding(0, t.GAP, t.GAP, 0)), self.content],
                         spacing=0, expand=True)
        return ft.Row([rails, body], spacing=t.GAP, expand=True,
                      vertical_alignment=ft.CrossAxisAlignment.STRETCH)

    def rebuild(self) -> None:
        self.page.controls = [self.build()]
        self.page.update()

    def navigate(self, key: str) -> None:
        self.current = key
        self._select()
        self.content.content = self.views[key].control()
        self.page.update()

    def _rail(self, e) -> None:
        self.navigate(self.keys()[e.control.selected_index])

    def _bar(self, e) -> None:
        self.navigate((*TABS, "more")[e.control.selected_index])

    def choose(self, key: str) -> None:
        """A page chosen from More: Update offers the update, as on the rail; any other page opens."""
        if key == "update":
            self.updates.offer()
            return
        self.navigate(key)

    def resized(self, width: float | None, height: float | None = None) -> None:
        """The window crossed the phone width: the tab bar takes over from the rail, or the rail from the bar. On a
        desktop, the rails fit the new height (_fit_rails)."""
        narrow = bool(width) and width < t.COMPACT_WIDTH
        if narrow == t.compact:
            if not narrow and height:
                self._fit_rails(height)
                try:
                    self.page.update()
                except (RuntimeError, AssertionError):
                    pass
            return
        t.compact = narrow
        if self.current == "more" and not narrow:
            self.current = "trade"
        self.rebuild()

    def _foot(self, e) -> None:
        key = self.foot_keys()[e.control.selected_index]
        if key == "update":
            self._select()                  # the page shown stays chosen
            self.page.update()
            self.updates.offer()
            return
        self.navigate(key)

    def _changed(self) -> None:
        self.views[self.current].refresh()


def main(page: ft.Page) -> None:
    page.title = "PokeUDS"
    page.theme_mode = ft.ThemeMode.DARK
    page.theme = page.dark_theme = t.app_theme()
    page.bgcolor = t.BG
    page.padding = 0
    app = App(page)
    try:
        bank.Bank(app.settings.bank or None)    # makes the bank folder and tidies an older one (pokeuds/app/bank.py)
    except OSError:
        pass
    i18n.select(app.settings.language)          # a language pack, or English
    if i18n.current().font_family:
        page.theme.font_family = page.dark_theme.font_family = i18n.current().font_family
    shell = Shell(page, app)
    t.compact = bool(page.width) and page.width < t.COMPACT_WIDTH
    page.on_resize = lambda e: shell.resized(e.width, e.height)
    page.add(shell.build())
    if PHONE:
        _watch_usb(app)
    shell.views["gts"].settle()               # settles what is live on the GTS, in the background
    if not page.web:
        shell.updates.at_start()              # the last update's outcome; a newer release, in the background
    if not page.web:
        if t.ICON.is_file():
            page.window.icon = str(t.ICON)      # from source too; the packaged exe also carries it
        # The window starts hidden (run) and shows once, in place and drawn: no flashing (gui/window.py).
        window.restore(page, app.settings.window)
        window.remember(page, app.settings)

    def closing(e) -> None:
        app.closing()
    page.on_close = closing


def _watch_usb(app: App) -> None:
    """On Android a board plugged in, unplugged or allowed redraws the page (Bridge.changes counts those); on iOS a
    board coming into or out of Bluetooth range, or Bluetooth turned on or off, does (pokeuds/app/ios.py)."""
    import threading
    import time

    changes = ios.changes if ios.active() else android.changes

    def watch() -> None:
        seen = changes()
        while True:
            time.sleep(0.5)
            now = changes()
            if now != seen:
                seen = now
                if not app.busy():
                    app.ui(app.changed)
    threading.Thread(target=watch, daemon=True, name="usb-watch").start()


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
        # gui/web lays over Flet's web files (the Android and iOS apps run this way): icons/loading-animation.png puts
        # the PokeUDS mark on the loading screen in place of Flet's logo (scripts/make_icon.py), and assets/fonts holds
        # the Japanese, Korean and Chinese fonts Flet's client asks for, which it cannot take from the phone
        # (scripts/web_fonts.py).
        ft.run(main, view=ft.AppView.WEB_BROWSER, no_cdn=True, port=int(port), host=os.environ.get("POKEUDS_GUI_HOST") or None,
               assets_dir=os.path.join(os.path.dirname(os.path.abspath(__file__)), "web"))
    else:
        # Flet 1.1's window renders with Impeller, slower than Skia on weak GPUs; pokeldn turns it off the same way.
        # FLET_NO_IMPELLER=false in the environment turns it back on.
        os.environ.setdefault("FLET_NO_IMPELLER", "true")
        ft.run(main, view=ft.AppView.FLET_APP_HIDDEN)      # gui/window.py shows it once it is in place


if __name__ == "__main__":
    run()
