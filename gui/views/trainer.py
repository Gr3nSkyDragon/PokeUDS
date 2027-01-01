"""The Trainer page, under Gifts in the rail: what belongs to the player rather than to a Pokemon or a card.

One card a section, newest generation first. Both are stubs: each says it is not available yet, and its method is
where its controls go.
"""

from __future__ import annotations

import flet as ft

from .. import theme as t
from .common import View


class TrainerView(View):
    key, label, icon = "trainer", "Trainer", ft.Icons.PERSON_OUTLINE

    def build(self) -> ft.Control:
        return ft.Column([t.title("Trainer"), self._friend_safari(), self._c_gear()], spacing=t.GAP,
                         scroll=ft.ScrollMode.AUTO, horizontal_alignment=ft.CrossAxisAlignment.STRETCH)

    def _friend_safari(self) -> ft.Control:
        """Gen 6 (X / Y). A stub."""
        return t.card(t.heading("Friend Safari Zone (Gen 6)"), t.label("Not available yet."))

    def _c_gear(self) -> ft.Control:
        """Gen 5 (Black / White, Black 2 / White 2). A stub."""
        return t.card(t.heading("C-Gear (Gen 5)"), t.label("Not available yet."))
