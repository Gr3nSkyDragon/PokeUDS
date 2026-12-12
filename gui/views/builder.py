"""The builder, on the Trade page ("Build one"): a legal Pokemon made by PKHeX for someone with no file to send.

It builds for the game the Trade page has chosen. Pick the species and the level, add any wishes, and
Build: PKHeX walks the species' encounters and returns the first record its legality check accepts with
every wish (docs/pkhex.md). The result goes into the bank and becomes the trade's offer.

Import paste (its own button beside Build one, ``paste_control``) reads a Showdown or Smogon set, or a whole
team, with PKHeX's own parser; Use this one fills the fields from the set picked and opens the builder. What the
game lacks is listed. Build and offer it queues the result for the trade; Build and save in Bank only keeps it.
"""

from __future__ import annotations

import threading
from typing import Callable

import flet as ft

from pokeuds.app import bank, builder
from pokeuds.app.builder import ABILITIES, GAMES, GENDERS, HIDDEN_POWER, STATS, Pasted, Trainer, Wish

from .. import theme as t
from ..translate import translate
from .common import View
from .pickbox import pick, pick_box, quiet, set_value  # noqa: F401  (pick: the builder's typed-text rule)
from .sprite import prefetch, sprite

ANY = "-"
NONE = "0"                              # a move slot or held item left empty
FIELD = 220                             # the width of the builder's main boxes: species, nickname and the pick boxes
MIDDLE = ft.CrossAxisAlignment.CENTER   # a row's boxes and switches share their middle: no helper or counter lines
BOX_PADDING = ft.Padding(12, 12, 12, 12)  # a dense text box as tall as a dense pick box


def phone_wrap() -> dict:
    """A row of boxes that stays one line on a desktop wraps on a phone (t.compact): each box that does not fit goes
    under the others, left-aligned, instead of off the right of the screen."""
    return {"wrap": True, "run_spacing": 12} if t.compact else {}


def _helper_ready() -> bool:
    from . import pkhex_setup

    return pkhex_setup.ready()


class BuilderPanel(View):
    """Not a page of its own: the Trade page embeds its ``control()`` and gets each built Pokemon."""

    key = "builder"

    def __init__(self, app, game: str, on_built: Callable[[bank.Entry, str], None],
                 on_pasted: Callable[[], None] | None = None) -> None:
        super().__init__(app)
        self.on_built = on_built
        self.on_pasted = on_pasted          # a pasted set filled the fields: the Trade page opens the builder
        self.paste_root = ft.Container()    # Import paste is drawn apart from the builder (paste_control)
        self.wish = Wish(game=game if game in GAMES else "xy", species=25, level=30)
        self.lists: dict[str, dict] = {}
        self.loading = ""
        self.building = False
        self.compiling = False
        self.result = None                  # pkhex.Built
        self.saved: bank.Entry | None = None
        self.closest = None                 # a closest legal build waiting for Keep this one (services/pkhex/Fix.cs)
        self.language_chosen = False        # the player picked a language (suggest_language no longer changes it)
        self.closest_offer = True           # what its build button asked: offer it, or only save it
        self.message, self.message_color = "", t.INFO
        # Import paste: its text, a read in progress, and the sets read from it.
        self.paste_text = ""
        self.reading = False
        self.pasted: list[Pasted] | None = None
        self.form_name = ""                 # the form a pasted set chose, shown beside the species
        self.stats_open = False             # the IVs and EVs section (opened by a paste that brings them)
        # Drawn in place when only they change (_show_species): a redraw of the whole builder re-sends every pick
        # box's thousands of entries, which made each pick lag (2026-11-23).
        self.preview = ft.Container()
        self.move_boxes: list[ft.Dropdown] = []

    @property
    def trainer(self) -> Trainer:
        return Trainer.from_dict(self.app.settings.trainer, self.app.settings.trainer_name or "POKEUDS")

    def _save_trainer(self, trainer: Trainer) -> None:
        self.app.settings.trainer = trainer.to_dict()
        self.app.save()

    # -- layout ---------------------------------------------------------------------------------

    def set_game(self, game: str) -> None:
        """Follow the Trade page's game (ids of moves and items are each game's own)."""
        if game in GAMES and game != self.wish.game:
            self._apply_game(game)
            self.language_chosen = False

    def suggest_language(self, language: str) -> None:
        """The console's language (the VC title PokeUDS stands in for), as the builder's default: followed until the
        player picks a language, so a Pokemon of another language can still be built for it."""
        if self.language_chosen or language not in builder.languages_for(builder.generation(self.wish.game)):
            return
        if language != self.wish.language:
            self.wish.language = language
            self.closest = None

    def build(self) -> ft.Control:
        name = GAMES[self.wish.game][0]
        head = [t.heading(f"Build a Pokemon for {name}"),
                t.aside("No file to send? PKHeX builds a legal one from an encounter in this game and checks it. "
                        "It goes into the bank; Build and offer it also queues it for this trade.")]
        if not _helper_ready():
            return self._no_helper(head)
        lists = self.lists.get(self.wish.game)
        if lists is None:
            self._load_lists(self.wish.game)
            return t.card(*head, ft.Row([ft.ProgressRing(width=18, height=18),
                                         t.label("Asking PKHeX for the game's species, moves and items...")], spacing=12))
        rows = head + ([t.notice(self.message, self.message_color)] if self.message else [])
        rows += self._pokemon(lists) + [ft.Divider(color=t.LINE)] + self._trainer() + [self._build_row()]
        return t.card(*rows, spacing=12)

    def refresh(self) -> None:
        super().refresh()
        self.paste_root.content = translate(self._paste_card())
        try:
            self.paste_root.page                 # raises when the paste is not on the page (Flet 1.0)
        except RuntimeError:
            return
        self.paste_root.update()

    # -- import paste ---------------------------------------------------------------------------

    def paste_control(self) -> ft.Container:
        """Import paste, for the Trade page to show under its own button."""
        self.paste_root.content = translate(self._paste_card())
        return self.paste_root

    def _paste_card(self) -> ft.Control:
        name = GAMES[self.wish.game][0]
        head: list[ft.Control] = [t.heading(f"Import a paste for {name}")]
        if not _helper_ready():
            return self._no_helper(head)
        busy = self.building or self.reading
        rows: list[ft.Control] = head + [
            t.aside("Paste a Showdown or Smogon set, or a whole team, in any language PKHeX reads. Each set it finds "
                    "is listed; Use this one opens the builder filled with it, to check and build."),
            *([t.notice(self.message, self.message_color)] if self.message and self.pasted is None else []),
            ft.TextField(value=self.paste_text, multiline=True, min_lines=6, max_lines=14, dense=True, disabled=busy,
                         hint_text="Pikachu @ Light Ball\nAbility: Static\nTimid Nature\n- Thunderbolt",
                         on_change=self._paste_changed),
            ft.Row([t.primary("Read it", self._read_paste, ft.Icons.SEARCH, disabled=busy or not self.paste_text.strip()),
                    ft.ProgressRing(width=18, height=18, visible=self.reading)], spacing=12),
        ]
        if self.pasted is not None:
            if not self.pasted:
                rows.append(t.notice("PKHeX found no set in the paste.", t.WARN))
            for i, pasted in enumerate(self.pasted):
                rows.append(self._pasted_card(i, pasted))
        return t.card(*rows, spacing=12)

    def _pasted_card(self, index: int, pasted: Pasted) -> ft.Control:
        lines: list[ft.Control] = [
            ft.Row([ft.Column([t.label(pasted.title(), color=t.TEXT), t.label(pasted.summary(), size=12)],
                              spacing=2, expand=True),
                    t.secondary("Use this one", lambda e, i=index: self._use_paste(i), ft.Icons.CHECK,
                                disabled=not pasted.usable or self.building)],
                   spacing=12)]
        for error in pasted.errors:
            lines.append(t.label(f"Left out: {error}", color=t.BAD, size=12))
        for note in pasted.notes:
            lines.append(t.label(note, size=12))
        return ft.Container(ft.Column(lines, spacing=4, tight=True), bgcolor=t.RAISED, border_radius=10,
                            padding=ft.Padding(12, 10, 12, 10))

    def _paste_changed(self, e) -> None:
        # quiet() in the builder's handlers: each one redraws or updates what it changes itself, so Flet's update of
        # the whole page after it (a diff of every pick box's entries, 50 to 190 ms) is skipped (gui/views/pickbox.py).
        quiet()
        had = bool(self.paste_text.strip())
        self.paste_text = e.control.value or ""
        if had != bool(self.paste_text.strip()):
            self.refresh()                   # Read it turns on or off

    def _read_paste(self, e) -> None:
        if self.reading or not self.paste_text.strip():
            return
        self.reading, self.pasted, self.message = True, None, ""
        self.refresh()
        game, text = self.wish.game, self.paste_text

        def work() -> None:
            try:
                self.pasted = builder.paste(game, text)
            except Exception as exc:              # PKHeX refused or failed
                self.pasted = None
                self.message, self.message_color = f"PKHeX could not read the paste: {exc}", t.BAD
            self.reading = False
            self.app.ui(self.refresh)

        threading.Thread(target=work, daemon=True, name="pkhex-paste").start()

    def _use_paste(self, index: int) -> None:
        if not self.pasted or not 0 <= index < len(self.pasted) or not self.pasted[index].usable:
            return
        pasted = self.pasted[index]
        self.closest = None                 # a new set: any closest build was for the old wishes
        self.wish = pasted.apply(self.wish)
        self.form_name = pasted.form_name
        self.stats_open = self.stats_open or self.wish.ivs is not None or self.wish.evs is not None
        self.pasted = None
        left = f" Left out: {'; '.join(pasted.errors)}" if pasted.errors else ""
        self.message = f"Filled in {pasted.title()} from the paste: check the fields, then build it.{left}"
        self.message_color = t.WARN if pasted.errors else t.GOOD
        if self.on_pasted:
            self.on_pasted()                 # the Trade page closes the paste and opens the builder
        else:
            self.refresh()

    def _no_helper(self, head: list[ft.Control]) -> ft.Control:
        from . import pkhex_setup

        return pkhex_setup.card(self.app, head)

    def _dd(self, label: str, value, options: list[tuple[str, str]], on_select, width: int = FIELD,
            disabled: bool = False) -> ft.Dropdown:
        """A pick box you can also type in (gui/views/pickbox.py)."""
        return pick_box(label, value, options, on_select, width=width, disabled=disabled, redraw=self.refresh)

    @staticmethod
    def _text(label: str, value: str, on_blur, width: int = FIELD, disabled: bool = False, max_length: int | None = None,
              number: bool = False) -> ft.TextField:
        """A text box the pick boxes' size; a length limit shows no counter line under it (rows stay level)."""
        return ft.TextField(label=label, value=value, width=width, dense=True, disabled=disabled, on_blur=on_blur,
                            max_length=max_length, counter=ft.Text("", size=0) if max_length else None,
                            content_padding=BOX_PADDING, keyboard_type=ft.KeyboardType.NUMBER if number else None)

    def _pokemon(self, lists: dict) -> list[ft.Control]:
        w, gen = self.wish, builder.generation(self.wish.game)
        busy = self.building
        form = [t.label(f"Form: {self.form_name}", size=12)] if w.form and self.form_name else []
        species = [(v, n) for v, n in lists["species"]]
        names = ft.Column([
            ft.Row([self._dd("Pokemon", str(w.species), species, self._species, disabled=busy),
                    self._text("Level", str(w.level), self._level, 100, busy, number=True),
                    ft.Switch(label="Shiny", value=w.shiny, on_change=self._shiny, disabled=busy or gen == 1)],
                   spacing=12, vertical_alignment=MIDDLE, **phone_wrap()),
            *form,
            ft.Row([self._text("Nickname", w.nickname, self._nickname, disabled=busy, max_length=builder.NAME_LIMITS[gen][0]),
                    self._dd("Language", w.language, [(k, builder.LANGUAGES[k][0]) for k in builder.languages_for(gen)],
                             self._language, disabled=busy)],
                   spacing=12, vertical_alignment=MIDDLE, **phone_wrap()),
        ], spacing=12)
        self.preview = ft.Container(self._sprite())
        # Wraps, so in the Trade page's middle column the preview goes under the fields instead of off the edge (no
        # expand child: a wrapping row with one draws a gray error box).
        rows: list[ft.Control] = [ft.Row([names, self.preview], spacing=24, wrap=True, run_spacing=12,
                                         vertical_alignment=ft.CrossAxisAlignment.START)]
        wishes: list[ft.Control] = [self._dd("Gender", w.gender or ANY, [(k or ANY, v) for k, v in GENDERS.items()],
                                             self._gender, disabled=busy)]
        if gen >= 3:
            wishes.append(self._dd("Nature", ANY if w.nature is None else str(w.nature),
                                   [(ANY, "Any")] + [(str(v), n) for v, n in sorted(lists["natures"], key=lambda x: x[1])],
                                   self._nature, disabled=busy))
            # Hidden abilities came with Gen 5.
            wishes.append(self._dd("Ability", w.ability or ANY, [(k or ANY, v) for k, v in ABILITIES.items()
                                                                 if gen >= 5 or k != "hidden"],
                                   self._ability, disabled=busy))
        rows.append(ft.Row(wishes, wrap=True, spacing=12, vertical_alignment=MIDDLE))
        carried: list[ft.Control] = []
        if gen >= 3:
            carried.append(self._dd("Ball", str(w.ball) if w.ball else ANY,
                                    [(ANY, "Any")] + [(str(v), n) for v, n in lists["balls"]], self._ball, disabled=busy))
        if gen >= 2:
            carried.append(self._dd("Held item", str(w.held_item or 0), [(NONE, "None")] + list(lists["items"]),
                                    self._item, disabled=busy))
        if carried:
            rows.append(ft.Row(carried, wrap=True, spacing=12, vertical_alignment=MIDDLE))
        current = (w.moves + [0, 0, 0, 0])[:4]
        moves = [(NONE, "None")] + list(lists["moves"])
        boxes = [self._dd(f"Move {i + 1}", str(m), moves, lambda e, i=i: self._move(i, e), disabled=busy)
                 for i, m in enumerate(current)]
        self.move_boxes = boxes
        rows.append(t.aside("Moves: leave them empty for the moves it would know at that level."))
        if t.compact:                        # a phone: the four boxes one under the other
            rows += [ft.Column(boxes, spacing=12, tight=True)]
        else:
            rows += [ft.Row(boxes[:2], spacing=12, vertical_alignment=MIDDLE),       # Move 1, Move 2
                     ft.Row(boxes[2:], spacing=12, vertical_alignment=MIDDLE)]       # Move 3, Move 4
        rows += self._stats(gen, busy)
        return rows

    # -- IVs and EVs ----------------------------------------------------------------------------

    def _stats(self, gen: int, busy: bool) -> list[ft.Control]:
        w = self.wish
        set_any = w.ivs is not None or w.evs is not None
        gb = gen <= 2
        label = (("Hide the DVs and stat experience" if gb else "Hide the IVs and EVs") if self.stats_open
                 else ("Set DVs and stat experience" if gb else "Set IVs and EVs"))
        toggle = t.secondary(label, self._toggle_stats, ft.Icons.TUNE, disabled=busy)
        if not self.stats_open:
            set_note = t.label("DVs and stat experience are set." if gb else "IVs and EVs are set.", size=12)
            return [ft.Row([toggle] + ([set_note] if set_any else []), spacing=12, **phone_wrap())]
        ivs, evs = w.ivs or [-1] * 6, w.evs or [0] * 6
        # Gen 1/2 have one Special (kept in SpA and SpD alike) and work out the HP DV from the other four.
        shown = (1, 2, 3, 5) if gen <= 2 else range(6)
        names = {3: "Spc"} if gen <= 2 else {}

        best_iv, best_ev = builder.stat_limits(gen)

        def box(label: str, value, on_blur, limit: int, width: int = 76) -> ft.TextField:
            # Digits only, no more than the limit has (the value itself is held to the limit on blur, _set_iv/_set_ev).
            return ft.TextField(label=label, value="" if value is None else str(value), width=width, dense=True,
                                disabled=busy, hint_text="any" if value is None else None, on_blur=on_blur,
                                keyboard_type=ft.KeyboardType.NUMBER, input_filter=ft.NumbersOnlyInputFilter(),
                                max_length=len(str(limit)), counter=ft.Text("", size=0),
                                tooltip=f"0 to {limit}")

        # What the boxes change is drawn in place (_show_stats): redrawing the builder on every box's blur took the
        # focus away from the box just tabbed or clicked into.
        self.stats_shown = {"hp_dv": ft.Container(), "ev_total": ft.Container(), "hidden_power": ft.Container()}
        iv_row: list[ft.Control] = []
        if gen <= 2:
            iv_row.append(self.stats_shown["hp_dv"])
        iv_row += [box(names.get(i, STATS[i]), None if ivs[i] < 0 else ivs[i], lambda e, i=i: self._set_iv(i, e),
                       best_iv) for i in shown]
        ev_shown = (0, 1, 2, 3, 5) if gen <= 2 else range(6)
        ev_row: list[ft.Control] = [box(names.get(i, STATS[i]), evs[i], lambda e, i=i: self._set_ev(i, e), best_ev,
                                        92 if gen <= 2 else 76) for i in ev_shown]
        if gen >= 3:
            ev_row.append(self.stats_shown["ev_total"])         # red over 510 (a paste can bring that)
        self.clear_stats_button = t.secondary("Clear them", self._clear_stats, disabled=busy or not set_any)
        rows: list[ft.Control] = [
            ft.Row([toggle, t.secondary("Best DVs" if gb else "Best IVs", self._best_ivs, disabled=busy),
                    self.clear_stats_button], spacing=12, wrap=True),
            t.label("DVs (0 to 15; empty: the encounter rolls it)" if gen <= 2
                    else "IVs (0 to 31; empty: the encounter rolls it)", size=12),
            ft.Row(iv_row, spacing=8, wrap=True, vertical_alignment=ft.CrossAxisAlignment.CENTER),
            t.label("Stat experience (0 to 65535; a battle gives some to all five)" if gen <= 2
                    else "EVs (0 to 252, 510 in all)", size=12),
            ft.Row(ev_row, spacing=8, wrap=True, vertical_alignment=ft.CrossAxisAlignment.CENTER),
        ]
        if gen >= 2:
            rows.append(ft.Row([self._dd("Hidden Power type", ANY, [(ANY, "Keep the IVs" if gen >= 3 else "Keep the DVs")]
                                         + [(str(i), n) for i, n in enumerate(HIDDEN_POWER)], self._hidden_power,
                                         disabled=busy),
                                self.stats_shown["hidden_power"]], spacing=12,
                               vertical_alignment=ft.CrossAxisAlignment.CENTER, **phone_wrap()))
        self._fill_stats(gen)
        return rows

    def _fill_stats(self, gen: int, in_place: bool = False) -> None:
        """The HP DV (Gen 1/2), the EV total and Hidden Power, from the wishes. ``in_place``: translated here, as the
        builder's redraw (which translates everything it draws) does not run."""
        tr = translate if in_place else (lambda control: control)
        w = self.wish
        ivs, evs = w.ivs or [-1] * 6, w.evs or [0] * 6
        shown = self.stats_shown
        shown["hp_dv"].content = tr(t.label(f"HP {builder.gb_hp_dv(ivs)}", size=12))
        shown["ev_total"].content = tr(t.label(f"{sum(evs)} / {builder.EV_TOTAL}", size=12,
                                               color=t.BAD if sum(evs) > builder.EV_TOTAL else t.MUTED))
        kind = builder.hidden_power(w.ivs, gen) if gen >= 2 else None
        now = (f"Hidden Power: {HIDDEN_POWER[kind]}" if kind is not None
               else "Hidden Power: set the Attack and Defense DVs to see its type" if gen == 2
               else "Hidden Power: set every IV to see its type")
        shown["hidden_power"].content = tr(t.label(now, size=12))

    def _show_stats(self) -> None:
        """A box's value changed: what shows it, without redrawing the builder (and the boxes with it)."""
        self._fill_stats(builder.generation(self.wish.game), in_place=True)
        self.clear_stats_button.disabled = self.building or (self.wish.ivs is None and self.wish.evs is None)
        for control in (*self.stats_shown.values(), self.clear_stats_button):
            try:
                control.update()
            except RuntimeError:                 # not on the page (the section is closed, or another game's)
                pass

    def _toggle_stats(self, e) -> None:
        self.stats_open = not self.stats_open
        self.refresh()

    @staticmethod
    def _number(e) -> int | None:
        text = (e.control.value or "").strip()
        return int(text) if text.isdigit() else None

    @staticmethod
    def _show_held(e, value: int | None) -> None:
        """The box shows the value kept, when it was held to a limit."""
        shown = "" if value is None else str(value)
        if (e.control.value or "").strip() != shown:
            e.control.value = shown
            try:
                e.control.update()
            except RuntimeError:
                pass

    def _set_iv(self, index: int, e) -> None:
        gen = builder.generation(self.wish.game)
        ivs = list(self.wish.ivs or [-1] * 6)
        value = self._number(e)
        if value is not None:
            value = min(value, builder.stat_limits(gen)[0])
            self._show_held(e, value)
        ivs[index] = -1 if value is None else value
        if gen <= 2 and index == 3:
            ivs[4] = ivs[3]                          # Special is one DV
        new = ivs if any(v >= 0 for v in ivs) else None
        if new == self.wish.ivs:
            return                                   # left as it was (tabbing through)
        self.wish.ivs = new
        self._changed(self._show_stats)

    def _set_ev(self, index: int, e) -> None:
        gen = builder.generation(self.wish.game)
        evs = list(self.wish.evs or [0] * 6)
        value = self._number(e)
        if value is not None:
            # At most the stat's limit and, from Gen 3 on, what the other five leave of the 510 in all.
            value = min(value, builder.stat_limits(gen)[1])
            if gen >= 3:
                value = min(value, max(0, builder.EV_TOTAL - (sum(evs) - evs[index])))
            self._show_held(e, value)
        evs[index] = value or 0
        if gen <= 2 and index == 3:
            evs[4] = evs[3]
        new = evs if any(evs) else None
        if new == self.wish.evs:
            return
        self.wish.evs = new
        self._changed(self._show_stats)

    def _best_ivs(self, e) -> None:
        best, _ = builder.stat_limits(builder.generation(self.wish.game))
        self.wish.ivs = [best] * 6
        self._changed()

    def _clear_stats(self, e) -> None:
        self.wish.ivs = self.wish.evs = None
        self._changed()

    def _hidden_power(self, e) -> None:
        if e.control.value in (None, ANY):
            return
        self.wish.ivs = builder.with_hidden_power(self.wish.ivs, int(e.control.value),
                                                  builder.generation(self.wish.game))
        self._changed()

    def _build_row(self) -> ft.Control:
        busy = self.building
        if self.closest is not None:
            keep = "Keep this one and offer it" if self.closest_offer else "Keep this one in the Bank"
            return ft.Row([t.primary(keep, lambda e: self._keep_closest(), ft.Icons.CHECK, disabled=busy or self.app.busy()),
                           t.secondary("Back to editing", lambda e: self._drop_closest(), ft.Icons.EDIT, disabled=busy),
                           t.label(self.wish.label())], spacing=12, wrap=True)
        return ft.Row([t.primary("Build and offer it", self._build, ft.Icons.AUTO_FIX_HIGH, disabled=busy or self.app.busy()),
                       t.secondary("Build and save in Bank", lambda e: self._build(e, offer=False),
                                   ft.Icons.INVENTORY_2_OUTLINED, disabled=busy),
                       ft.ProgressRing(width=18, height=18, visible=busy), t.label(self.wish.label())],
                      spacing=12, wrap=True)

    def _trainer(self) -> list[ft.Control]:
        tr, gen = self.trainer, builder.generation(self.wish.game)
        busy = self.building
        fields: list[ft.Control] = [self._text("OT name", tr.ot, self._ot, 180, busy, builder.NAME_LIMITS[gen][1])]
        if gen >= 7:
            fields += [ft.TextField(label="TID (6 digits)", value=tr.shown_id(7), width=140, dense=True, disabled=busy,
                                    on_blur=lambda e: self._g7_id(e, None)),
                       ft.TextField(label="SID (4 digits)", value=str(tr.g7_sid()), width=130, dense=True, disabled=busy,
                                    on_blur=lambda e: self._g7_id(None, e))]
        else:
            fields.append(ft.TextField(label="TID", value=f"{tr.tid:05d}", width=110, dense=True, disabled=busy,
                                       on_blur=lambda e: self._id(e, "tid")))
            if gen >= 3:
                fields.append(ft.TextField(label="SID", value=f"{tr.sid:05d}", width=110, dense=True, disabled=busy,
                                           on_blur=lambda e: self._id(e, "sid")))
        if gen >= 2:
            fields.append(ft.Switch(label="Female OT", value=tr.female, on_change=self._ot_gender, disabled=busy))
        return [t.aside("Original trainer: shown on its summary. Use your own to make it yours; kept for the next build.",
                        color=t.TEXT),
                ft.Row(fields, spacing=12, vertical_alignment=MIDDLE, **phone_wrap())]   # name, IDs, Female OT: one row

    # -- the helper -----------------------------------------------------------------------------

    def _load_lists(self, game: str) -> None:
        if self.loading == game:
            return
        self.loading = game

        def work() -> None:
            from pokeuds import pkhex

            try:
                self.lists[game] = pkhex.shared().lists(game)
            except Exception as exc:               # the helper failed to start or answer
                self.lists[game] = {"species": [], "moves": [], "items": [], "balls": [], "natures": []}
                self.message, self.message_color = f"PKHeX did not answer: {exc}", t.BAD
            self.loading = ""
            self.app.ui(self.refresh)

        threading.Thread(target=work, daemon=True, name="pkhex-lists").start()

    def _build(self, e, offer: bool = True) -> None:
        """Build and keep it in the bank; ``offer`` also hands it to the Trade page's queue."""
        wish, trainer = self.wish, self.trainer
        if problems := wish.problems():
            self.message, self.message_color = "; ".join(problems).capitalize() + ".", t.BAD
            self.refresh()
            return
        self.building, self.message = True, ""
        self.refresh()

        def work() -> None:
            try:
                self.result = builder.build(wish, trainer, fix=True)
                if self.result.changes:
                    # Nothing legal is exactly what was asked for: show the closest and let the player choose.
                    self.closest, self.closest_offer = self.result, offer
                    self.message = ("PKHeX cannot build exactly that, so here is the closest legal one. "
                                    + " ".join(self.result.changes) + self._fixes_text(self.result))
                    self.message_color = t.WARN
                    self.building = False
                    self.app.ui(self.refresh)
                    return
                self._keep(self.result, offer)
                return
            except ValueError as exc:              # PKHeX found nothing legal with these wishes
                self.result, self.saved = None, None
                self.message, self.message_color = f"PKHeX could not build it: {exc}", t.BAD
            except Exception as exc:
                self.result, self.saved = None, None
                self.message, self.message_color = f"PKHeX failed: {exc}", t.BAD
            self.building = False
            self.app.ui(self.refresh)

        threading.Thread(target=work, daemon=True, name="pkhex-build").start()

    @staticmethod
    def _fixes_text(built) -> str:
        return (" PKHeX also: " + " ".join(built.fixes)) if built.fixes else ""

    def _keep(self, built, offer: bool) -> None:
        """Keep a build in the bank; ``offer`` also hands it to the Trade page. Runs on the build's thread."""
        self.saved = builder.keep(built, bank.Bank(self.app.settings.bank or None), self.wish)
        self.message = ""
        verdict = "legal" if built.legal else "NOT legal"
        self.building = False
        fixes = self._fixes_text(built)
        if offer:
            saved, text = self.saved, f"Built {self.saved.describe()} ({verdict}), kept it in the bank and made it the offer.{fixes}"
            self.app.ui(lambda: self.on_built(saved, text))
            return
        # Saved only: the builder stays open for the next one; the Bank page has it to offer later.
        self.message = f"Built {self.saved.describe()} ({verdict}) and saved it in the bank.{fixes}"
        self.message_color = t.GOOD if built.legal else t.WARN
        self.app.ui(self.refresh)

    def _keep_closest(self) -> None:
        """Keep the closest build: the fields take what it has (level, moves, ball...), and it goes as the build did."""
        built, offer = self.closest, self.closest_offer
        if built is None:
            return
        builder.take_changes(self.wish, built)
        self.closest = None
        try:
            self._keep(built, offer)
        except (OSError, ValueError) as exc:
            self.message, self.message_color = f"Could not keep it: {exc}", t.BAD
            self.refresh()

    def _drop_closest(self) -> None:
        self.closest, self.result, self.message = None, None, ""
        self.refresh()

    # -- inputs ---------------------------------------------------------------------------------

    def _changed(self, in_place: Callable[[], None] | None = None) -> None:
        """A wish changed. ``in_place`` draws what it changed without redrawing the builder (its pick boxes hold
        thousands of entries); the builder is redrawn when a message or a closest build goes away with it."""
        redraw = in_place is None or bool(self.message) or self.closest is not None
        self.message = ""
        self.closest = None                 # a field changed: the closest build was for the old wishes
        if redraw:
            self.refresh()
        else:
            in_place()

    def _sprite(self) -> ft.Control:
        w = self.wish
        shiny = w.shiny and builder.generation(w.game) >= 2
        shown = sprite(self.app, w.species, shiny=shiny, size=112)
        if builder.generation(w.game) >= 2:
            prefetch(w.species, shiny=not shiny)        # the other colour, so the Shiny switch shows it at once
        return shown

    def _show_species(self) -> None:
        """The species changed: its sprite, and the move boxes emptied (the moves were the old species')."""
        self.preview.content = translate(self._sprite())
        for box in self.move_boxes:
            set_value(box, NONE)
        for control in (self.preview, *self.move_boxes):
            try:
                control.update()
            except RuntimeError:                 # not on the page (the builder is closed)
                pass

    def _apply_game(self, game: str) -> None:
        self.wish.game = game
        gen = builder.generation(self.wish.game)
        if self.wish.language not in builder.languages_for(gen):
            self.wish.language = "en"            # Korean before Gen 2, Chinese before Gen 7
        if self.wish.species > GAMES[self.wish.game][2]:
            self.wish.species = 25
        if gen < 3:
            self.wish.nature, self.wish.ability, self.wish.ball = None, "", None
        if gen < 2:
            self.wish.held_item, self.wish.shiny = None, False
        self.wish.moves = []                 # move and item ids are the game's own lists
        self.wish.held_item = None
        self.wish.form, self.form_name = 0, ""
        self.wish.ivs = self.wish.evs = None  # DVs and stat experience against IVs and EVs: not the same ranges
        self.pasted = None                   # read for the other game: read it again
        self.message = ""

    def _pick_species(self, value: int) -> None:
        if value:
            self.wish.species = value
            self.wish.moves = []
            self.wish.form, self.form_name = 0, ""
            self._changed()

    def _pick_item(self, value: int) -> None:
        self.wish.held_item = value or None

    def _pick_move(self, slot: int, value: int) -> None:
        moves = (self.wish.moves + [0, 0, 0, 0])[:4]
        moves[slot] = value
        self.wish.moves = [m for m in moves if m]

    def _species(self, e) -> None:
        quiet()
        if e.control.value and e.control.value.isdigit():
            shown_form = bool(self.wish.form and self.form_name)     # its line goes away: redraw
            self.wish.species = int(e.control.value)
            self.wish.moves = []
            self.wish.form, self.form_name = 0, ""
            self._changed(None if shown_form else self._show_species)

    def _level(self, e) -> None:
        quiet()
        try:
            self.wish.level = max(1, min(100, int(e.control.value)))
        except (TypeError, ValueError):
            pass
        self._changed(lambda: None)         # nothing else shows the level

    def _language(self, e) -> None:
        quiet()
        self.wish.language = e.control.value or "en"
        self.language_chosen = True         # the player's own choice: the console's language no longer overrides it
        self._changed(lambda: None)         # nothing else shows the language

    def _nickname(self, e) -> None:
        quiet()
        self.wish.nickname = (e.control.value or "").strip()

    def _shiny(self, e) -> None:
        quiet()
        self.wish.shiny = bool(e.control.value)
        self.preview.content = translate(self._sprite())     # the preview turns shiny
        try:
            self.preview.update()
        except RuntimeError:
            pass

    def _gender(self, e) -> None:
        quiet()
        self.wish.gender = "" if e.control.value == ANY else e.control.value

    def _nature(self, e) -> None:
        quiet()
        self.wish.nature = None if e.control.value == ANY else int(e.control.value)

    def _ability(self, e) -> None:
        quiet()
        self.wish.ability = "" if e.control.value == ANY else e.control.value

    def _item(self, e) -> None:
        quiet()
        value = e.control.value
        self.wish.held_item = (int(value) or None) if value and value.isdigit() else None

    def _ball(self, e) -> None:
        quiet()
        self.wish.ball = None if e.control.value == ANY else int(e.control.value)

    def _move(self, slot: int, e) -> None:
        quiet()
        moves = (self.wish.moves + [0, 0, 0, 0])[:4]
        value = e.control.value
        moves[slot] = int(value) if value and value.isdigit() else 0
        self.wish.moves = [m for m in moves if m]

    def _ot(self, e) -> None:
        quiet()
        tr = self.trainer
        tr.ot = (e.control.value or "").strip() or tr.ot
        self._save_trainer(tr)

    def _ot_gender(self, e) -> None:
        quiet()
        tr = self.trainer
        tr.female = bool(e.control.value)
        self._save_trainer(tr)

    def _id(self, e, which: str) -> None:
        quiet()
        tr = self.trainer
        try:
            value = int(e.control.value)
            if not 0 <= value <= 65535:
                raise ValueError
        except (TypeError, ValueError):
            self.message, self.message_color = "A TID or SID is 0 to 65535.", t.BAD
            self.refresh()
            return
        setattr(tr, which, value)
        self._save_trainer(tr)

    def _g7_id(self, id_event, sid_event) -> None:
        quiet()
        tr = self.trainer
        try:
            shown = int(id_event.control.value) if id_event else int(tr.shown_id(7))
            sid4 = int(sid_event.control.value) if sid_event else tr.g7_sid()
            tr.set_g7(shown, sid4)
        except (TypeError, ValueError) as exc:
            self.message, self.message_color = str(exc) if str(exc) else "That is not a number.", t.BAD
            self.refresh()
            return
        self._save_trainer(tr)
