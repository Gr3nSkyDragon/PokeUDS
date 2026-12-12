"""Colours, spacing and the few building blocks every view uses."""

from __future__ import annotations

from pathlib import Path

import flet as ft

ASSETS = Path(__file__).resolve().parent / "assets"     # bundled beside the gui package (scripts/build_exe.py)
ICON = ASSETS / "icon.ico"          # the exe's, the taskbar's and the window's icon
LOGO = ASSETS / "icon.png"          # the rail's mark

BG = "#101318"
PANEL = "#181C23"
CARD = "#1F242D"
RAISED = "#272D38"
LINE = "#2E3542"
TEXT = "#E8EAF0"
MUTED = "#9AA3B2"
ACCENT = "#E8534A"          # placeholder until the logo sets the colours
ACCENT_SOFT = "#3A2427"
GOOD = "#4CC38A"
WARN = "#E5B454"
BAD = "#E8534A"
INFO = "#5AA9E6"
GAP = 16
RADIUS = 12
# A window narrower than this (a phone) shows a bottom tab bar and one panel at a time, as pokeldn's does (docs/gui.md,
# Phones). ``compact`` is the shell's current choice, which the pages read when they lay themselves out.
COMPACT_WIDTH = 760
compact = False

STATE_COLORS = {"idle": MUTED, "running": INFO, "done": GOOD, "stopped": WARN, "error": BAD}


def app_theme(scrollbars: bool = True) -> ft.Theme:
    """The app's theme; without scrollbars, for a control that may scroll but should not show it (it still scrolls)."""
    hidden = None if scrollbars else ft.ScrollbarTheme(thickness=0, thumb_visibility=False, track_visibility=False)
    # TONAL: surfaces tinted by the seed, as before Flet 1.1 (whose default became neutral white and #121212), so
    # dialogs, menus and fields keep the look they had.
    return ft.Theme(color_scheme_seed=ACCENT, use_material3=True, scrollbar_theme=hidden, surfaces=ft.ThemeSurfaces.TONAL)


def title(text: str) -> ft.Text:
    return ft.Text(text, size=22, weight=ft.FontWeight.W_600, color=TEXT)


def heading(text: str) -> ft.Text:
    return ft.Text(text, size=15, weight=ft.FontWeight.W_600, color=TEXT)


def label(text: str, color: str = MUTED, size: int = 13, **kw) -> ft.Text:
    return ft.Text(text, size=size, color=color, **kw)


def aside(text: str, color: str = MUTED, size: int = 13, **kw) -> ft.Control:
    """An explanation beside the controls (what a feature does, how it works), not a step the player has to follow:
    a label on a desktop, left out on a phone (``compact``), where it crowded every page. Steps and warnings stay
    t.label / t.notice."""
    if compact:
        return ft.Container(visible=False)
    return label(text, color, size, **kw)


def header(left: list[ft.Control], right: list[ft.Control], spacing: int = 8) -> ft.Control:
    """A page's top row: its title on the left, its buttons on the right; on a phone (``compact``) the buttons wrap
    onto the lines under the title instead of running off the screen."""
    if compact:
        return ft.Column([ft.Row(left, spacing=spacing, wrap=True),
                          ft.Row(right, spacing=spacing, run_spacing=8, wrap=True)], spacing=8, tight=True)
    return ft.Row([*left, ft.Container(expand=True), *right], spacing=spacing)


PHONE_FIELD = 300        # the widest field or dialog a phone (360 points and up, less the page's padding) shows whole


def fit(width: int) -> int:
    """A field's or a dialog's width: as asked on a desktop, at most PHONE_FIELD on a phone. Never none: a text field
    in a row needs a width."""
    return min(width, PHONE_FIELD) if compact else width


def slide(controls: list[ft.Control], spacing: int = 8) -> ft.Control:
    """A row of wide controls (filters, segmented buttons) that a phone scrolls sideways rather than cuts off."""
    return ft.Row(controls, spacing=spacing, scroll=ft.ScrollMode.AUTO if compact else None)


def card(*controls: ft.Control, padding: int = GAP, expand: bool | int = False, spacing: int = 10) -> ft.Container:
    return ft.Container(ft.Column(list(controls), spacing=spacing, tight=True), bgcolor=CARD, padding=padding,
                        border_radius=RADIUS, border=ft.Border.all(1, LINE), expand=expand)


def pill(text: str, color: str) -> ft.Container:
    return ft.Container(ft.Text(text, size=12, weight=ft.FontWeight.W_600, color=color),
                        bgcolor=RAISED, border_radius=20, padding=ft.Padding(10, 4, 10, 4))


def primary(text: str, on_click, icon=None, disabled: bool = False) -> ft.FilledButton:
    return ft.FilledButton(text, icon=icon, on_click=on_click, disabled=disabled,
                           style=ft.ButtonStyle(bgcolor=ACCENT, color="#FFFFFF",
                                                shape=ft.RoundedRectangleBorder(radius=10)))


def secondary(text: str, on_click, icon=None, disabled: bool = False) -> ft.OutlinedButton:
    return ft.OutlinedButton(text, icon=icon, on_click=on_click, disabled=disabled,
                             style=ft.ButtonStyle(color=TEXT, shape=ft.RoundedRectangleBorder(radius=10),
                                                  side=ft.BorderSide(1, LINE)))


def notice(text: str, color: str = WARN, icon=ft.Icons.INFO_OUTLINE) -> ft.Container:
    return ft.Container(ft.Row([ft.Icon(icon, color=color, size=18),
                                ft.Text(text, color=TEXT, size=13, expand=True)], spacing=10),
                        bgcolor=RAISED, border_radius=10, padding=ft.Padding(12, 10, 12, 10))


def mark() -> ft.Container:
    """The rail's mark: the PokeUDS logo, or the old "UDS" tile if the logo file is missing."""
    if LOGO.is_file():
        return ft.Container(ft.Image(LOGO.read_bytes(), width=40, height=40, fit=ft.BoxFit.COVER),
                            width=40, height=40, border_radius=12, clip_behavior=ft.ClipBehavior.ANTI_ALIAS)
    return ft.Container(ft.Text("UDS", size=12, weight=ft.FontWeight.W_700, color="#FFFFFF"),
                        width=40, height=40, bgcolor=ACCENT, border_radius=12, alignment=ft.Alignment.CENTER)
