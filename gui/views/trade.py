"""The Trade page: choose the game, the connection and the Pokemon (from the bank, a file, or built on the
spot), start, and follow the session."""

from __future__ import annotations

from pathlib import Path

import flet as ft

import time

from pokeuds import plugins
from pokeuds.games import vc as vc_titles
from pokeuds.app import board, catalog, i18n
from pokeuds.app.builder import Trainer
from pokeuds.app.progress import STEPS
from pokeuds.radio.esp32 import board_ports as esp32_ports

from .. import theme as t
from .builder import BuilderPanel
from .common import View, awaiting, log_box, open_folder
from .sprite import sprite

CONNECTIONS = (("esp32", "ESP32 board"), ("ldnd", "USB Wi-Fi adapter"))
LDND_PIPE = r"\\.\pipe\ldnd"
# Check stops by then: an ESP32 that opens but never answers takes esp32.OPEN_TIMEOUT (25 s), START a few more.
PROBE_TIMEOUT = 45.0


class TradeView(View):
    key, label, icon = "trade", "Trade", ft.Icons.SWAP_HORIZ

    def __init__(self, app) -> None:
        super().__init__(app)
        key = app.settings.last_game if app.settings.last_game in catalog.BY_KEY else "rby"
        self.entry = catalog.BY_KEY[key]
        self.role = "join" if self.entry.can_join else "host"
        self.host_title = ""
        self.ds_join_dismissed = False       # the DS games' "Joins is disabled" notice, closed for this run
        self.queue: list[catalog.Offer] = []        # the trade queue: offered in order, one per trade
        self.show_log = False
        self.building = False                # the "Build one" panel is open
        self.pasting = False                 # the "Import paste" panel is open
        self.note, self.note_color = "", t.GOOD
        self.builder = BuilderPanel(app, key, self._built, self._pasted)
        self.tool = ""                       # a plugin tool on show instead of the game's trade
        self.tool_values: dict[str, dict] = {}
        self._load_offer()

    # -- state ----------------------------------------------------------------------------------

    @property
    def offer(self) -> catalog.Offer | None:
        """The first Pokemon in the queue."""
        return self.queue[0] if self.queue else None

    def _load_offer(self) -> None:
        from pokeuds.app.bank import current_path

        # A queue saved before the bank was sorted into generation folders finds its Pokemon in them.
        paths = [current_path(p) for p in self.app.settings.offer_queue(self.entry.key)]
        self.queue = [catalog.describe_offer(self.entry, p) for p in paths if Path(p).exists()]

    def _keep_queue(self) -> None:
        self.app.settings.set_offer_queue(self.entry.key, [o.path for o in self.queue])

    def add_offer(self, path: str) -> str:
        """Put a file at the end of the queue; the reason it was not, or ""."""
        if any(Path(o.path) == Path(path) for o in self.queue):
            return f"{Path(path).name} is in the queue already"
        if len(self.queue) >= self.entry.max_queue:
            return f"{self.entry.name} trades at most {self.entry.max_queue} Pokemon in one session"
        self.queue.append(catalog.describe_offer(self.entry, path))
        self._keep_queue()
        return ""

    def _add_and_say(self, paths: list[str], done: str = "") -> None:
        added, refused = 0, []
        for path in paths:
            why = self.add_offer(path)
            if why:
                refused.append(why)
            else:
                added += 1
        if refused:
            self.note, self.note_color = "; ".join(refused[:2]) + ".", t.WARN
        elif done:
            self.note, self.note_color = done, t.GOOD
        else:
            self.note = ""                       # the queue itself shows what was added

    def _move(self, index: int, by: int) -> None:
        other = index + by
        if 0 <= other < len(self.queue):
            self.queue[index], self.queue[other] = self.queue[other], self.queue[index]
            self.note = ""
            self._keep_queue()
            self.save()

    def _remove(self, index: int) -> None:
        del self.queue[index]
        self.note = ""
        self._keep_queue()
        self.save()

    def _clear(self, e=None) -> None:
        self.queue = []
        self.note = ""
        self._keep_queue()
        self.save()

    # -- choosing from the bank, without leaving the page -----------------------------------------

    def pick_from_bank(self, e=None) -> None:
        """A list of the bank's Pokemon this game takes: a click queues one, and the list stays open for more."""
        from pokeuds.app import bank as banking

        page, game = self.app.page, self.entry.key
        entries = banking.Bank(self.app.settings.bank or None).entries()
        takes = [x for x in entries if game in banking.games_for(x)]
        migrates = [x for x in entries if game in banking.migrates_to(x)]
        state = {"query": ""}
        listing = ft.Column(spacing=2, scroll=ft.ScrollMode.AUTO, height=420)

        def queued(x) -> bool:
            return any(Path(o.path) == x.path for o in self.queue)

        def row(x, migrate: bool) -> ft.Control:
            done = queued(x)
            tag = (t.pill("in the queue", t.GOOD) if done else
                   t.pill(f"migrates to .pk{banking.migration_target(x)}", t.WARN) if migrate else ft.Container())
            return ft.Container(ft.Row([
                sprite(self.app, x.dex, form=x.form, shiny=x.shiny, size=40, on_ready=lambda: fill()),
                t.pill(x.extension.upper(), t.ACCENT),
                ft.Column([ft.Text(x.describe(), size=14, color=t.TEXT),
                           t.label(" · ".join(v for v in (banking.SOURCES.get(x.source, x.source), x.note) if v), size=12)],
                          spacing=1, expand=True),
                *([ft.Icon(ft.Icons.AUTO_AWESOME, color=t.WARN, size=16)] if x.shiny else []),
                tag,
            ], spacing=10), padding=ft.Padding(8, 6, 8, 6), border_radius=8, ink=not done,
                on_click=None if done else (lambda _, y=x, m=migrate: choose(y, m)))

        def fill() -> None:
            q = state["query"].lower()
            hit = lambda x: not q or q in x.describe().lower()
            shown = takes
            if game in ("rby", "gsc") and self.queue:   # a VC queue is all .pk1 or all .pk2 (different rooms)
                suffix = Path(self.queue[0].path).suffix.lower()
                shown = [x for x in takes if x.path.suffix.lower() == suffix]
            rows = [row(x, False) for x in shown if hit(x)]
            if migrates and any(hit(x) for x in migrates):
                rows.append(t.label("Migrated to Gen 7 first (Poke Transporter, Pokemon Bank):", size=12))
                rows += [row(x, True) for x in migrates if hit(x)]
            listing.controls = rows or [t.label("Nothing in the bank that this game takes." if not q else
                                                "Nothing matches.", size=13)]
            try:
                listing.update()
            except RuntimeError:
                pass                             # not on the page (yet, or any more)

        def choose(x, migrate: bool) -> None:
            if migrate:                          # asks first, migrates, and queues the copy (the Bank page's flow)
                page.pop_dialog()
                self.app.views["bank"]._offer_migrated(x, game)
                return
            self._add_and_say([str(x.path)])
            self.save()
            fill()

        def search(ev) -> None:
            state["query"] = (ev.control.value or "").strip()
            fill()

        def browse(_) -> None:
            page.pop_dialog()
            self.from_bank()

        fill()
        page.show_dialog(ft.AlertDialog(
            title=ft.Text(f"Add to the {self.entry.name} queue"),
            content=ft.Column([ft.TextField(hint_text="Search the bank", dense=True, prefix_icon=ft.Icons.SEARCH,
                                            on_change=search, autofocus=True), listing],
                              tight=True, spacing=8, width=560),
            actions=[ft.TextButton("Open the Bank page", icon=ft.Icons.INVENTORY_2_OUTLINED, on_click=browse),
                     ft.FilledButton("Done", on_click=lambda _: page.pop_dialog())]))

    def pick_game(self, key: str) -> None:
        if self.app.busy():
            return
        self.entry = catalog.BY_KEY[key]
        self.tool = ""
        self.app.settings.last_game = key
        self.role = "join" if self.entry.can_join else "host"     # a DS game: PokeUDS can only host
        self.host_title = ""
        self.note = ""
        self.builder.set_game(key)
        self._suggest_language()
        self._load_offer()
        self.save()

    async def choose_offer(self, e=None) -> None:
        files = await self.app.picker.pick_files(dialog_title="Add Pokemon to the trade queue", allow_multiple=True,
                                                 file_type=ft.FilePickerFileType.CUSTOM,
                                                 allowed_extensions=list(self.entry.extensions))
        paths = [f.path for f in files or [] if f.path]
        if paths:
            self._add_and_say(paths)
            self.save()

    def toggle_builder(self, e=None) -> None:
        self.building = not self.building
        self.pasting = False
        self.refresh()

    def toggle_paste(self, e=None) -> None:
        self.pasting = not self.pasting
        self.building = False
        self.refresh()

    def _pasted(self) -> None:
        """Import paste filled the builder: show it, to check and build."""
        self.pasting, self.building = False, True
        self.refresh()

    def _built(self, entry, text: str) -> None:
        """The builder kept a Pokemon in the bank: it joins the queue."""
        self.building = False
        self._add_and_say([str(entry.path)], text)
        self.save()

    def from_bank(self, e=None) -> None:
        self.app.bank_for = self.entry.key
        self.app.navigate("bank")

    @property
    def online(self) -> bool:
        """This trade is with a player far away: the Online switch is on and the game trades online."""
        return self.app.settings.online and catalog.online_ready(self.entry)

    @property
    def is_ds(self) -> bool:
        return self.entry.key in catalog.DS_KEYS

    @property
    def touch(self) -> bool:
        """A Touch Trade: the console's own offer is offered back (the same games trade this way as online)."""
        return self.app.settings.touch_trade and not self.online and catalog.online_ready(self.entry)

    def problems(self) -> list[str]:
        return catalog.missing_for_start(self.entry, self.app.settings, self.queue, online=self.online,
                                         touch=self.touch)

    def command(self) -> list[str]:
        return catalog.command(self.entry, self.app.settings, offer=[o.path for o in self.queue] or [""],
                               role=self.role, host_title=self.host_title, verbose=True, online=self.online,
                               touch=self.touch)

    def _online_changed(self, e) -> None:
        self.app.settings.online = bool(e.control.value)
        if self.app.settings.online:
            self.app.settings.touch_trade = False       # one or the other: a Touch Trade is with the 3DS alone
        self.save()

    def _touch_changed(self, e) -> None:
        self.app.settings.touch_trade = bool(e.control.value)
        if self.app.settings.touch_trade:
            self.app.settings.online = False
        self.save()

    def touch_switch(self) -> ft.Control:
        """The Touch Trade switch, beside Online: offer back what the console offers, for trade evolutions."""
        tip = ("PokeUDS offers back whatever the DS offers, so a trade evolution happens on the DS" if self.is_ds else
               "PokeUDS offers back whatever the 3DS offers, so a trade evolution happens on the 3DS")
        return ft.Switch(label="Touch Trade (experimental)", value=self.touch, on_change=self._touch_changed,
                         disabled=self.app.busy(), tooltip=tip)

    def _code_changed(self, e) -> None:
        code = (e.control.value or "").strip()
        if code != self.app.settings.online_code:
            self.app.settings.online_code = code
            self.save()

    def online_switch(self) -> ft.Control:
        """The Online switch, beside PokeUDS's Joins/Hosts choice: trade with a player far away, each console beside
        its own PokeUDS."""
        return ft.Switch(label="Online (experimental)", value=self.online, on_change=self._online_changed,
                         disabled=self.app.busy(),
                         tooltip="Trade with a player far away, through public relays (docs/online.md)")

    def online_control(self) -> ft.Control:
        """With Online on: the room code, and what an online trade does."""
        s, busy = self.app.settings, self.app.busy()
        return ft.Column([
            ft.Row([ft.TextField(label="Room code", value=s.online_code, width=200, dense=True, disabled=busy,
                                 max_length=32, on_blur=self._code_changed, on_submit=self._code_changed),
                    t.label("Your partner types the same code. Leave it empty to meet anyone trading online "
                            "without one.", size=12, expand=True)],
                   spacing=12, vertical_alignment=ft.CrossAxisAlignment.CENTER),
            t.label("In the trade room your DS sees your partner's party as PokeUDS's, and theirs yours: PokeUDS "
                    "picks what your partner picks, and says yes only once both DSes have. Your partner's Pokemon "
                    "are checked with PKHeX before your DS sees them. Not yet tried with two real DSes.")
            if self.is_ds else
            t.label("Your 3DS is offered your partner's Pokemon, and theirs yours: each 3DS trades only once both "
                    "have said yes, and what arrives is checked before your 3DS sees it. Not yet tried with two "
                    "real 3DSs."),
        ], spacing=6, tight=True)

    def start(self, e=None) -> None:
        if self.app.busy() or self.problems():
            return
        self.app.start("trade", self.command())

    # -- layout ---------------------------------------------------------------------------------

    def pick_tool(self, key: str) -> None:
        if self.app.busy() or key not in plugins.registry().tools:
            return
        self.tool = key
        _, game, _ = plugins.registry().tools[key]
        if game in catalog.BY_KEY:
            self.entry = catalog.BY_KEY[game]
        self.refresh()

    def build(self) -> ft.Control:
        if self.tool and self.tool not in plugins.registry().tools:
            self.tool = ""                   # its plugin was turned off or removed
        column = [self.tool_setup() if self.tool else self.setup(), self.session()]
        return ft.Row([self.games(), ft.Column(column, spacing=t.GAP, expand=True, scroll=ft.ScrollMode.AUTO)],
                      spacing=t.GAP, expand=True, vertical_alignment=ft.CrossAxisAlignment.START)

    def games(self) -> ft.Control:
        rows: list[ft.Control] = []
        group = None
        for entry in catalog.ENTRIES:
            if entry.group != group:
                group = entry.group
                rows.append(ft.Container(t.label(i18n.tr(group).upper(), size=11, weight=ft.FontWeight.W_600),
                                         padding=ft.Padding(8, 14 if rows else 2, 8, 4)))
            chosen = entry is self.entry
            rows.append(ft.Container(
                ft.Row([ft.Text(entry.name, size=14, color=t.TEXT, weight=ft.FontWeight.W_600 if chosen else None,
                                expand=True),
                        t.pill("planned" if entry.key in catalog.DS_KEYS else "alpha", t.MUTED)
                        if not entry.complete else ft.Container()], spacing=6),
                bgcolor=t.ACCENT_SOFT if chosen else None, border_radius=10, padding=ft.Padding(12, 10, 12, 10),
                on_click=lambda e, k=entry.key: self.pick_game(k), ink=True,
                disabled=self.app.busy() and not chosen))
            rows += self._tool_rows(entry.key)
        reg = plugins.registry()
        for plugin, game in reg.games.values():           # a plugin's own games, after the built-in ones
            rows.append(ft.Container(t.label(f"{game.group.upper()} · {game.name.upper()}", size=11, weight=ft.FontWeight.W_600),
                                     padding=ft.Padding(8, 14, 8, 4)))
            rows += self._tool_rows(game.key) or [ft.Container(t.label("(no tools)", size=12), padding=ft.Padding(12, 4, 12, 4))]
        return ft.Container(ft.Column(rows, spacing=2, scroll=ft.ScrollMode.AUTO), width=270, bgcolor=t.PANEL,
                            border_radius=t.RADIUS, padding=8, border=ft.Border.all(1, t.LINE))

    def _tool_rows(self, game: str) -> list[ft.Control]:
        """A game's plugin tools, under it in the list (pokeldn marks them "Plugin: ...")."""
        rows = []
        for plugin, tool in plugins.registry().tools_for(game):
            chosen = tool.key == self.tool
            rows.append(ft.Container(
                ft.Row([ft.Icon(ft.Icons.EXTENSION, size=14, color=t.ACCENT if chosen else t.MUTED),
                        ft.Text(tool.name, size=13, color=t.TEXT, weight=ft.FontWeight.W_600 if chosen else None, expand=True),
                        t.pill("plugin", t.MUTED)], spacing=6),
                bgcolor=t.ACCENT_SOFT if chosen else None, border_radius=10, padding=ft.Padding(26, 6, 12, 6),
                on_click=lambda e, k=tool.key: self.pick_tool(k), ink=True, disabled=self.app.busy() and not chosen,
                tooltip=f"Plugin: {plugin.name}"))
        return rows

    def tool_tokens(self) -> dict:
        s = self.app.settings
        tr = Trainer.from_dict(s.trainer, s.trainer_name or "POKEUDS")
        _, game, _ = plugins.registry().tools[self.tool]
        return {"ot": s.trainer_name, "tid": tr.tid, "sid": tr.sid, "radio": s.radio_spec(), "keys": s.keys,
                "output": s.output, "game": game, "stamp": time.strftime("%Y%m%d-%H%M%S")}

    def tool_setup(self) -> ft.Control:
        plugin, game, tool = plugins.registry().tools[self.tool]
        busy = self.app.busy()
        values = self.tool_values.setdefault(tool.key, {})
        controls: list[ft.Control] = [
            ft.Row([t.title(tool.name), t.pill(f"Plugin: {plugin.name}", t.INFO)], spacing=12,
                   vertical_alignment=ft.CrossAxisAlignment.CENTER),
            t.label(tool.summary, color=t.TEXT),
        ]
        controls += [t.label(f"{i}. {step}") for i, step in enumerate(tool.steps, 1)]
        fields = []
        for f in tool.fields:
            value = values.get(f.flag, f.default)
            if f.kind == "switch":
                fields.append(ft.Switch(label=f.label, value=bool(value), tooltip=f.help or None, disabled=busy,
                                        on_change=lambda e, k=f.flag: values.__setitem__(k, bool(e.control.value))))
            elif f.kind == "choice":
                fields.append(ft.Dropdown(label=f.label, value=str(value), width=220, dense=True, disabled=busy,
                                          options=[ft.DropdownOption(key=str(k), text=str(v)) for k, v in f.choices],
                                          on_select=lambda e, k=f.flag: values.__setitem__(k, e.control.value)))
            elif f.kind == "file":
                fields.append(ft.Row([ft.TextField(label=f.label, value=str(value or ""), width=320, dense=True, read_only=True),
                                      t.secondary("Choose...", awaiting(self._tool_file, f), ft.Icons.FOLDER_OPEN,
                                                  disabled=busy)], spacing=8))
            else:
                fields.append(ft.TextField(label=f.label, value=str(value), width=220 if f.kind == "text" else 140,
                                           dense=True, disabled=busy, tooltip=f.help or None,
                                           keyboard_type=ft.KeyboardType.NUMBER if f.kind == "number" else None,
                                           on_blur=lambda e, k=f.flag: values.__setitem__(k, (e.control.value or "").strip())))
        if fields:
            controls.append(ft.Row(fields, wrap=True, spacing=12, vertical_alignment=ft.CrossAxisAlignment.CENTER))
        if any("{radio}" in str(x) for x in tool.fixed):
            controls.append(self.connection())
        button = (t.secondary("Stop", lambda e: self.app.stop(), ft.Icons.STOP_ROUNDED) if busy and self.app.run_kind == "trade"
                  else t.primary("Start", self._start_tool, ft.Icons.PLAY_ARROW_ROUNDED, disabled=busy))
        controls.append(ft.Row([button, t.label(f"Runs {tool.script} from {plugin.name} {plugin.version}", size=12)], spacing=16))
        return t.card(*controls, spacing=12)

    async def _tool_file(self, f) -> None:
        files = await self.app.picker.pick_files(dialog_title=f.label, file_type=ft.FilePickerFileType.CUSTOM if f.exts else
                                                 ft.FilePickerFileType.ANY, allowed_extensions=list(f.exts) or None)
        if files and files[0].path:
            self.tool_values.setdefault(self.tool, {})[f.flag] = files[0].path
            self.refresh()

    def _start_tool(self, e=None) -> None:
        if self.app.busy():
            return
        values = self.tool_values.get(self.tool, {})
        self.show_log = True
        self.app.start("trade", plugins.tool_command(self.tool, values, self.tool_tokens()))

    def setup(self) -> ft.Control:
        entry, busy = self.entry, self.app.busy()
        # Under a "PokeUDS" heading, Joins is the 3DS starting the trade and Hosts is PokeUDS starting it: the player's
        # view, not the radio's. The role keys are the command line's ("join": the 3DS asks; "host": PokeUDS asks). In
        # the PSS (Gen 6) and for the VC that is also who hosts the trade network; in the Festival Plaza (Gen 7) the
        # invited player hosts it, so Joins runs PokeUDS hosting there and Hosts runs it joining (docs/gui.md, docs/gen7.md).
        # Literal texts, so scripts/extract_strings.py lists them for language packs.
        # A DS game grays Joins out (catalog.DS_NO_JOIN says why, below the buttons).
        segments = [ft.Segment("join", label=ft.Text("Joins"), disabled=not entry.can_join,
                               tooltip=None if entry.can_join else entry.join_steps),
                    ft.Segment("host", label=ft.Text("Hosts"))]
        role = ft.SegmentedButton(
            segments=segments,
            selected=[self.role], on_change=self._role_changed, disabled=busy)
        how = entry.join_steps if self.role == "join" and entry.can_join else entry.host_steps
        controls: list[ft.Control] = [
            ft.Row([t.title(entry.name), t.label(f"with {entry.console}")], spacing=12,
                   vertical_alignment=ft.CrossAxisAlignment.END),
            # The heading sits above the whole row, so the buttons and the switches stay centred on one line.
            ft.Column([t.label("PokeUDS"), ft.Row(
                [role, *([self.online_switch(), self.touch_switch()] if catalog.online_ready(entry) else [])],
                spacing=16, wrap=True, vertical_alignment=ft.CrossAxisAlignment.CENTER)], spacing=4, tight=True),
            t.label(how),
        ]
        if self.role == "host" and entry.host_titles:
            controls.append(ft.Row([
                ft.Dropdown(label="PokeUDS stands in for", value=self.host_title or entry.host_titles[0], width=260,
                            options=[ft.DropdownOption(key=k, text=catalog.host_title_label(k))
                                     for k in entry.host_titles],
                            on_select=self._host_title_changed, disabled=busy)], spacing=12))
        if not entry.can_join:
            # Also the grayed-out Joins's tooltip; dismissed here, it stays away until PokeUDS is started again.
            if not self.ds_join_dismissed:
                controls.append(ft.Container(ft.Row([
                    ft.Icon(ft.Icons.INFO_OUTLINE, color=t.INFO, size=18),
                    ft.Text(entry.join_steps, color=t.TEXT, size=13, expand=True),   # catalog.DS_NO_JOIN, DS5_NO_JOIN
                    ft.IconButton(ft.Icons.CLOSE, icon_size=16, tooltip="Dismiss", on_click=self._dismiss_ds_join)],
                    spacing=10), bgcolor=t.RAISED, border_radius=10, padding=ft.Padding(12, 4, 4, 4)))
            if entry.complete and entry.key != "bw_b2w2":     # Gen 5's notes are in its steps
                if not self.online and not self.touch:       # the queue's trade (online and Touch say their own)
                    controls.append(t.label(
                        "PokeUDS's trainer is a Psychic with your trainer's name. It accepts a trade and declines "
                        "anything else, and it trades the queue in order. After the trade, the DS may ask whether to "
                        "register PokeUDS in its Pal Pad: either answer is fine."))
            else:
                controls.append(t.notice(
                    f"{entry.name} is not in PokeUDS yet. Gen 4 trades work (DPPt / HGSS); Gen 5's Union Room "
                    "trade has not been mapped or tried.", t.INFO))
        elif not entry.complete:
            controls.append(t.notice(f"{entry.name} is session-only for now: PokeUDS joins or hosts and records what the "
                                     "3DS sends, but cannot offer its Pokemon until the trade messages are mapped from "
                                     "captures.", t.INFO))
        if self.online:
            controls.append(self.online_control())
        elif self.touch and self.is_ds:
            controls.append(t.label(
                "Touch Trade: in the trade room PokeUDS shows your DS its own party and offers whatever your DS "
                "offers, so your DS receives its own Pokemon and a trade evolution (Kadabra, Machoke, Graveler, "
                "Haunter, or one holding its item) happens there. PokeUDS keeps nothing. Not yet tried with a real DS."))
        elif self.touch:
            controls.append(t.label(
                "Touch Trade: offer the Pokemon to evolve on your 3DS, and PokeUDS offers the same Pokemon back in "
                "the same trade, so your 3DS receives its own Pokemon and a trade evolution happens there. PokeUDS "
                "keeps nothing. Karrablast and Shelmet evolve only when traded for each other, so not this way."))
        if not self.online and not self.touch:      # otherwise the partner's or the 3DS's own Pokemon is offered
            controls += self.offer_controls()
        for problem in self.problems():
            controls.append(t.notice(problem, t.WARN, ft.Icons.WARNING_AMBER_ROUNDED))
        button = (t.secondary("Stop", lambda e: self.app.stop(), ft.Icons.STOP_ROUNDED) if busy and self.app.run_kind == "trade"
                  else t.primary("Start", self.start, ft.Icons.PLAY_ARROW_ROUNDED, disabled=bool(self.problems()) or busy))
        controls.append(self.connection())
        controls.append(ft.Row([button], spacing=16))
        return t.card(*controls, spacing=14)

    def offer_controls(self) -> list[ft.Control]:
        """The trade queue and the ways to fill it."""
        entry, busy = self.entry, self.app.busy()
        controls: list[ft.Control] = [self.queue_control(), ft.Row([
            (t.primary if self.building else t.secondary)("Build one", self.toggle_builder, ft.Icons.AUTO_FIX_HIGH,
                                                         disabled=busy),
            (t.primary if self.pasting else t.secondary)("Import paste", self.toggle_paste, ft.Icons.CONTENT_PASTE,
                                                        disabled=busy),
            t.secondary("Add a file", self.choose_offer, ft.Icons.FOLDER_OPEN, disabled=busy),
            *([ft.TextButton("Clear the queue", icon=ft.Icons.CLEAR_ALL, on_click=self._clear, disabled=busy)]
              if len(self.queue) > 1 else []),
        ], spacing=10, wrap=True)]
        if self.pasting:
            controls.append(self.builder.paste_control())
        if self.building:
            controls.append(self.builder.control())
        if self.note:
            controls.append(t.notice(self.note, self.note_color, ft.Icons.CHECK_CIRCLE_OUTLINE))
        if self.offer and not self.offer.problem:
            controls.append(t.label(catalog.trade_mode(entry, self.offer), color=t.TEXT))
        return controls

    def connection(self) -> ft.Control:
        """How PokeUDS reaches the air, as pokeldn's Connection choice: the board, or a USB Wi-Fi adapter."""
        s, busy = self.app.settings, self.app.busy()
        if s.radio == "demo":
            return ft.Row([t.label("Connection", color=t.TEXT),
                           t.pill(f"Demo radio: simulated {s.port or 'red'}", t.INFO),
                           t.label("(Debug; turn it off there)", size=12)], spacing=12)
        choices = list(CONNECTIONS) + [(scheme, label or scheme) for scheme, (_, _, label) in plugins.registry().radios.items()]
        row: list[ft.Control] = [
            t.label("Connection", color=t.TEXT),
            ft.SegmentedButton(segments=[ft.Segment(k, label=ft.Text(v)) for k, v in choices],
                               selected=[s.radio if s.radio in [k for k, _ in choices] else "esp32"],
                               on_change=self._connection, disabled=busy),
        ]
        if s.radio in plugins.registry().radios:
            row.append(ft.TextField(label="Radio argument", value=s.port, width=200, dense=True, disabled=busy,
                                    on_blur=lambda e: (setattr(s, "port", (e.control.value or "").strip()), self.save()),
                                    tooltip="what the plugin's radio takes after the colon"))
        elif s.radio == "ldnd":
            row.append(ft.TextField(label="ldnd pipe", value=s.port or LDND_PIPE, width=200, dense=True,
                                    on_blur=self._pipe, disabled=busy,
                                    tooltip="ldnd.exe 0.0.5 (not ldnrs), Windows only; start it before the trade"))
        else:
            attached = [] if busy else esp32_ports()          # not listed on every log line of a running trade
            if not busy and (moved := board.fallback(s, attached)):
                # The board moved to another port: the next run uses it and saves it (App.follow_board).
                row.append(t.label(f"port {s.port}: no board on it now, so PokeUDS uses the one on {moved}", size=12))
            elif not busy and board.stale(s, attached):
                row.append(t.label(f"port {s.port}: no board on it now", size=12, color=t.WARN))
                if attached:
                    row.append(t.secondary(f"Use {attached[0]}", lambda e, d=attached[0]: self._use_port(d),
                                           ft.Icons.CHECK_CIRCLE_OUTLINE))
            else:
                row.append(t.label(f"port {s.port}" if s.port else "found by its USB id", size=12))
            row.append(ft.TextButton("Board page", on_click=lambda e: self.app.navigate("board")))
        checking = busy and self.app.run_kind == "probe"
        row += [t.secondary("Check", self._probe, ft.Icons.WIFI_TETHERING, disabled=busy),
                ft.ProgressRing(width=16, height=16, visible=checking)]
        column: list[ft.Control] = [ft.Row(row, spacing=12, wrap=True, vertical_alignment=ft.CrossAxisAlignment.CENTER)]
        if self.app.run_kind == "probe" and not checking:
            ok = next((line[4:] for line in self.app.log if line.startswith("OK: ")), "")
            last = next((line for line in reversed(self.app.log) if line.strip() and not line.startswith("(exited")), "")
            column.append(t.label(f"Answered: {ok}" if ok else f"No answer: {last}", color=t.GOOD if ok else t.BAD, size=12))
        return ft.Column(column, spacing=4, tight=True)

    def session(self) -> ft.Control:
        p = self.app.progress
        color = t.STATE_COLORS.get(p.state, t.MUTED)
        state_word = {"idle": "Idle", "running": "Running", "done": "Done", "stopped": "Stopped", "error": "Error"}[p.state]
        steps = ft.Row([
            ft.Row([ft.Icon(ft.Icons.CHECK_CIRCLE if p.steps[s] else ft.Icons.RADIO_BUTTON_UNCHECKED,
                            color=t.GOOD if p.steps[s] else t.MUTED, size=18),
                    t.label(p.step_label(s), color=t.TEXT if p.steps[s] else t.MUTED)], spacing=6)
            for s in STEPS], spacing=18, wrap=True)
        controls: list[ft.Control] = [
            ft.Row([t.heading("Session"), t.pill(state_word, color)], spacing=10),
            ft.Text(p.headline, size=18, color=t.TEXT, weight=ft.FontWeight.W_600),
        ]
        if p.detail:
            controls.append(t.label(p.detail))
        controls.append(steps)
        if p.online:
            controls.append(self.partner_row(p))
        if p.received:
            controls.append(t.heading("Received"))
            for item in p.received:
                controls.append(ft.Row([ft.Icon(ft.Icons.DOWNLOAD_DONE, color=t.GOOD, size=18),
                                        ft.Column([ft.Text(item.get("summary", ""), color=t.TEXT, size=14),
                                                   t.label(Path(item.get("path", "")).name, size=12)], spacing=1, expand=True),
                                        ], spacing=10))
            controls.append(t.secondary("Open output folder", lambda e: open_folder(self.app.settings.output),
                                        ft.Icons.FOLDER_OUTLINED))
        if p.notes:
            controls.append(t.heading("What happened"))
            controls += [t.label("· " + n) for n in p.notes[-8:]]
        controls.append(ft.TextButton("Hide the log" if self.show_log else "Show the log", on_click=self._toggle_log))
        if self.show_log:
            controls.append(log_box(self.app.log, app=self.app))
        return t.card(*controls, spacing=12)

    @staticmethod
    def partner_row(p) -> ft.Control:
        """The online partner: where the search is, who it is, what their 3DS offers."""
        words = {"connecting": ("Reaching the relays", t.MUTED), "searching": ("Waiting for a partner", t.INFO),
                 "paired": ("Paired", t.GOOD), "lost": ("Partner gone", t.BAD), "closed": ("Closed", t.MUTED)}
        word, color = words.get(p.online, (p.online, t.MUTED))
        lines: list[ft.Control] = [ft.Row([t.heading("Online"), t.pill(word, color),
                                           *([t.label(p.partner, color=t.TEXT)] if p.partner else [])],
                                          spacing=10, wrap=True)]
        if p.partner_offer:
            lines.append(t.label(f"Their DS offers {p.partner_offer}" if p.console == "DS" else
                                 f"Their 3DS offers {p.partner_offer}", color=t.TEXT))
        return ft.Column(lines, spacing=4, tight=True)

    # -- events ---------------------------------------------------------------------------------

    def _connection(self, e) -> None:
        self.app.settings.radio = next(iter(e.control.selected), "esp32")
        self.app.settings.port = ""
        self.save()

    def _pipe(self, e) -> None:
        value = (e.control.value or "").strip()
        self.app.settings.port = "" if value in ("", LDND_PIPE) else value
        self.save()

    def _use_port(self, port: str) -> None:
        self.app.settings.radio, self.app.settings.port = "esp32", port
        self.save()

    def _probe(self, e) -> None:
        self.app.start("probe", ["probe", "--radio", self.app.settings.radio_spec()], timeout=PROBE_TIMEOUT,
                       timeout_note=f"The radio gave no answer in {PROBE_TIMEOUT:g} s; Check stopped. Unplug the board, "
                                    "plug it back in and check it on the Board page.")

    def _dismiss_ds_join(self, e=None) -> None:
        self.ds_join_dismissed = True
        self.refresh()

    def _role_changed(self, e) -> None:
        self.role = next(iter(e.control.selected), "join")
        self._suggest_language()
        self.refresh()

    def _host_title_changed(self, e) -> None:
        self.host_title = e.control.value
        self._suggest_language()
        self.refresh()

    def _suggest_language(self) -> None:
        """When PokeUDS stands in for a VC title, the builder defaults to that title's language (German Crystal:
        German). When the 3DS hosts, its language is known only once PokeUDS has joined, so English stays."""
        title = None
        if self.role == "host" and self.entry.host_titles:
            title = vc_titles.TITLES.get(self.host_title or self.entry.host_titles[0])
        self.builder.suggest_language(title.language if title else "en")

    def queue_control(self) -> ft.Control:
        """The trade queue: what PokeUDS offers, one Pokemon per trade, in this order."""
        entry, busy = self.entry, self.app.busy()
        many = len(self.queue) > 1
        # Translated on its own: it is a field of the sentences below, and text built in code is not in the template.
        limit = i18n.tr(f"up to {entry.max_queue}, a Game Boy party") if entry.key in ("rby", "gsc") else \
            i18n.tr(f"up to {entry.max_queue}")
        kinds = ", ".join(f".{x}" for x in entry.extensions)
        head = (f"Trade queue: {len(self.queue)} Pokemon, offered in this order, one per trade; after the last, "
                f"PokeUDS offers what it received ({limit})." if many and entry.key in catalog.DS_KEYS else
                f"Trade queue: {len(self.queue)} Pokemon, offered in this order, one per trade; PokeUDS leaves "
                f"after the last ({limit})." if many else
                f"The Pokemon to offer. Add more to trade them one after another, {limit}." if self.queue else
                f"Choose the Pokemon to offer: {kinds}. Add more to trade them one after another, {limit}.")
        rows: list[ft.Control] = [t.label(head, color=t.TEXT)]
        last = len(self.queue) - 1
        for i, o in enumerate(self.queue):
            rows.append(ft.Row([
                ft.Container(ft.Text(str(i + 1), size=13, color=t.MUTED), width=18),
                sprite(self.app, o.dex, form=o.form, shiny=o.shiny, size=48, on_ready=self.refresh),
                ft.Column([ft.Text(o.summary or Path(o.path).name, size=14, color=t.TEXT),
                           t.label(Path(o.path).name, size=12),
                           *([t.label(o.problem, size=12, color=t.WARN)] if o.problem else [])], spacing=2, expand=True),
                *([ft.IconButton(ft.Icons.ARROW_UPWARD, icon_size=16, tooltip="Earlier", disabled=busy or i == 0,
                                 on_click=lambda e, x=i: self._move(x, -1)),
                   ft.IconButton(ft.Icons.ARROW_DOWNWARD, icon_size=16, tooltip="Later", disabled=busy or i == last,
                                 on_click=lambda e, x=i: self._move(x, 1))] if many else []),
                ft.IconButton(ft.Icons.CLOSE, icon_size=16, tooltip="Take out of the queue", disabled=busy,
                              on_click=lambda e, x=i: self._remove(x)),
            ], spacing=8))
        if len(self.queue) < entry.max_queue:
            rows.append(ft.Container(
                ft.Row([ft.Container(width=18),
                        ft.Container(ft.Icon(ft.Icons.ADD, color=t.ACCENT, size=26), width=48, height=48,
                                     border=ft.Border.all(1, t.LINE), border_radius=10, alignment=ft.Alignment.CENTER),
                        ft.Text("Add a Pokemon from the bank", size=14, color=t.ACCENT)], spacing=8),
                padding=ft.Padding(0, 2, 8, 2), border_radius=10, ink=True, disabled=busy,
                on_click=self.pick_from_bank, tooltip="Choose from the bank"))
        return ft.Column(rows, spacing=4, tight=True)

    def _toggle_log(self, e) -> None:
        self.show_log = not self.show_log
        self.refresh()
