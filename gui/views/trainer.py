"""The Trainer page, under Gifts in the rail: what belongs to the player rather than to a Pokemon or a card.

Laid out as the Trade page is: the features on the left, each under its generation, and the chosen one's panel beside
them. Both features are stubs: ``_friend_safari`` and ``_c_gear`` return what their panels show under the title.
"""

from __future__ import annotations

import dataclasses

import flet as ft

from pokeuds.app import catalog

from .. import theme as t
from .common import View, list_group, list_row, update
from .trade import GAMES_WIDTH, NARROW, NARROW_GAMES


@dataclasses.dataclass(frozen=True)
class Feature:
    key: str
    label: str
    group: str
    game: str           # the Trade page's entry (pokeuds.app.catalog) for the games it is for


FEATURES = (Feature("friend_safari", label="Friend Safari Zone", group="Generation 6", game="xy"),
            Feature("c_gear", label="C-Gear", group="Generation 5", game="bw_b2w2"))


class TrainerView(View):
    key, label, icon = "trainer", "Trainer", ft.Icons.PERSON_OUTLINE

    def __init__(self, app) -> None:
        super().__init__(app)
        self.feature = FEATURES[0]
        self.panels = {"friend_safari": self._friend_safari, "c_gear": self._c_gear}
        self.features_box = ft.Container(width=GAMES_WIDTH, bgcolor=t.PANEL, border_radius=t.RADIUS, padding=8,
                                         border=ft.Border.all(1, t.LINE))

    def build(self) -> ft.Control:
        self.features_box.content = ft.Column(self._features(), spacing=2, scroll=ft.ScrollMode.AUTO)
        panel = ft.Column([self._panel()], spacing=t.GAP, expand=True, scroll=ft.ScrollMode.AUTO,
                          horizontal_alignment=ft.CrossAxisAlignment.STRETCH)
        if t.compact:                        # a phone: the short list above the panel, both at full width
            self.features_box.width = None
            return ft.Column([self.features_box, panel], spacing=10, expand=True,
                             horizontal_alignment=ft.CrossAxisAlignment.STRETCH)
        self.features_box.width = self.features_box.width or GAMES_WIDTH
        return ft.Row([self.features_box, panel], spacing=t.GAP, expand=True,
                      vertical_alignment=ft.CrossAxisAlignment.STRETCH, size_change_interval=100, on_size_change=self._fit)

    def pick(self, key: str) -> None:
        self.feature = next(f for f in FEATURES if f.key == key)
        self.refresh()

    def _fit(self, e) -> None:
        """A narrow window narrows the list, as on the Trade page."""
        width = NARROW_GAMES if e.width < NARROW else GAMES_WIDTH
        if not t.compact and width != self.features_box.width:
            self.features_box.width = width
            update(self.features_box)

    def _features(self) -> list[ft.Control]:
        rows: list[ft.Control] = []
        group = None
        for feature in FEATURES:
            if feature.group != group:
                group = feature.group
                rows.append(list_group(group, first=not rows))
            rows.append(list_row(feature.label, feature is self.feature, lambda e, k=feature.key: self.pick(k)))
        return rows

    def _panel(self) -> ft.Control:
        console = catalog.BY_KEY[self.feature.game].console
        return t.card(ft.Row([t.title(self.feature.label), t.label(f"with {console}")], spacing=12, wrap=True,
                             vertical_alignment=ft.CrossAxisAlignment.END),
                      *self.panels[self.feature.key]())

    def _friend_safari(self) -> list[ft.Control]:
        """Gen 6 (X / Y). A stub."""
        return [t.label("(Features coming soon)")]

    def _c_gear(self) -> list[ft.Control]:
        """Gen 5 (Black / White, Black 2 / White 2). A stub."""
        return [t.label("(Features coming soon)")]
