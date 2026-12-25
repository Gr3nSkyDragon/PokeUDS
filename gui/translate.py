"""Translate a page's controls as they are built: every text a control shows goes through the chosen language
pack (pokeuds.app.i18n). English needs nothing, so with no pack this returns at once.

The text lives in ``value`` (Text), ``content`` (a button's label), ``text`` (a dropdown option), ``label``,
``hint_text``, ``helper``, ``error`` and ``tooltip``; children in any field holding controls. A TextField's or
Dropdown's ``value`` is the player's input and is never touched.

A control handed to ``translate`` on its own (a pick box, a list's row) is done: the page it is part of, translated
later or again, leaves it as it is.
"""

from __future__ import annotations

import dataclasses

import flet as ft

from pokeuds.app import i18n

TEXT_FIELDS = ("content", "text", "label", "hint_text", "helper", "error", "tooltip", "semantics_label")


def translate(control):
    catalog = i18n.current()
    if catalog:
        _walk(control, catalog, set())
        control.translated = True
    return control


def _walk(obj, catalog: i18n.Catalog, seen: set[int]) -> None:
    if id(obj) in seen or not dataclasses.is_dataclass(obj):
        return
    seen.add(id(obj))
    # What was set on it and nothing else: Flet keeps a control's fields that differ from their defaults in _values.
    for name, value in (vars(obj) | getattr(obj, "_values", {})).items():
        if name.startswith("_") or name in ("parent", "page", "data"):
            continue
        if isinstance(value, str):
            if name in TEXT_FIELDS or (name == "value" and isinstance(obj, ft.Text)):
                translated = catalog.tr(value)
                if translated != value:
                    setattr(obj, name, translated)
            continue
        for item in value if isinstance(value, (list, tuple)) else (value,):
            if not getattr(item, "translated", False):
                _walk(item, catalog, seen)
