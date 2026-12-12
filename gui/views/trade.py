"""The Trade page, laid out as pokeldn's: the games on the left, the chosen game's options in the middle (they
scroll), and the session on the right, always in view: what is happening, the radio, Start or Stop, and the output.
The Plugins page chooses the radio (the ESP32 board, the USB Wi-Fi adapter, or a plugin's)."""

from __future__ import annotations

from pathlib import Path

import flet as ft

import time

from pokeuds import plugins
from pokeuds.games import vc as vc_titles
from pokeuds.app import board, catalog, i18n
from pokeuds.app.builder import Trainer
from pokeuds.app.progress import STEPS
from pokeuds.radio import ldnd_daemon
from pokeuds.radio.esp32 import board_ports as esp32_ports

from .. import theme as t
from .builder import BuilderPanel
from .common import View, awaiting, full_log, open_folder
from .sprite import sprite

# Check stops by then: an ESP32 that opens but never answers takes esp32.OPEN_TIMEOUT (25 s), START a few more.
PROBE_TIMEOUT = 45.0
GAMES_WIDTH, SESSION_WIDTH = 250, 360       # the side columns, with room for the options between them
NARROW = 1000                                 # below this page width (the window near its 900 minimum) they narrow
NARROW_GAMES, NARROW_SESSION = 190, 290
LOG_LINES = 300                       # the output's last lines on show; Copy takes the whole log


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
        self.building = False               # the "Build one" panel is open
        self.pasting = False                 # the "Import paste" panel is open
        self.note, self.note_color = "", t.GOOD
        self.builder = BuilderPanel(app, key, self._built, self._pasted)
        self.tool = ""                       # a plugin tool on show instead of the game's trade
        self.tool_values: dict[str, dict] = {}
        self._load_offer()
        # The three columns stay the same controls from one redraw to the next, only their contents change, so a
        # log line arriving does not scroll the options back to the top.
        self.games_list = ft.Column(spacing=2, scroll=ft.ScrollMode.AUTO)
        self.middle = ft.Column(spacing=t.GAP, expand=True, scroll=ft.ScrollMode.AUTO)
        self.panel_head = ft.Container()
        self.panel_body = ft.Column(spacing=18, scroll=ft.ScrollMode.AUTO)
        self.panel_action = ft.Container()
        self.panel_log = ft.Container(expand=2)
        self.panel = panel = ft.Container(ft.Column([
            ft.Container(self.panel_head, padding=ft.Padding(16, 14, 16, 8)),
            ft.Container(self.panel_body, padding=ft.Padding(16, 4, 16, 0), expand=3),   # it scrolls; Start stays
            ft.Container(self.panel_action, padding=ft.Padding(16, 12, 16, 6)),
            ft.Container(self.panel_log, padding=ft.Padding(12, 0, 12, 12), expand=2),
        ], spacing=0, expand=True), width=SESSION_WIDTH, bgcolor=t.PANEL, border_radius=t.RADIUS,
            border=ft.Border.all(1, t.LINE))
        self.games_box = ft.Container(self.games_list, width=GAMES_WIDTH, bgcolor=t.PANEL, border_radius=t.RADIUS,
                                      padding=8, border=ft.Border.all(1, t.LINE))
        self.layout = ft.Row([self.games_box, self.middle, panel], spacing=t.GAP, expand=True,
                             vertical_alignment=ft.CrossAxisAlignment.STRETCH,
                             size_change_interval=100, on_size_change=self._fit)
        self.pane = "options"                # on a phone (t.compact) one column shows: games, options or session
        self.panes = ft.SegmentedButton(segments=[
            ft.Segment(value="games", label=ft.Text("Games"), icon=ft.Icons.VIDEOGAME_ASSET_OUTLINED),
            ft.Segment(value="options", label=ft.Text("Options"), icon=ft.Icons.TUNE),
            ft.Segment(value="session", label=ft.Text("Session"), icon=ft.Icons.PLAY_CIRCLE_OUTLINE),
        ], selected=[self.pane], show_selected_icon=False, on_change=self._pane_chosen)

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
                   t.pill(f"migrates to .pk{banking.migration_for(x, game)}", t.WARN) if migrate else ft.Container())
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
                rows.append(t.label("Migrated to a later generation first:", size=12))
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
                              tight=True, spacing=8, width=t.fit(560)),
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
        if t.compact:                        # a phone: on to the chosen game's options
            self.pane = "options"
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
            t.label("In the trade room your DS is offered your partner's three Pokemon by PokeUDS, and theirs "
                    "yours: PokeUDS picks what your partner picks, and says yes only once both DSes have. Your "
                    "partner's Pokemon are checked with PKHeX before your DS sees them; one that fails is replaced "
                    "by a stand-in, and picking that means no. Not yet tried with two real DSes.")
            if self.entry.key == "bw_b2w2" else
            t.label("In the trade room your DS sees your partner's party as PokeUDS's, and theirs yours: PokeUDS "
                    "picks what your partner picks, and says yes only once both DSes have. Your partner's Pokemon "
                    "are checked with PKHeX before your DS sees them. Not yet tried with two real DSes.")
            if self.is_ds else
            t.label("Your 3DS is offered your partner's Pokemon, and theirs yours: each 3DS trades only once both "
                    "have said yes, and what arrives is checked before your 3DS sees it. Not yet tried with two "
                    "real 3DSs."),
        ], spacing=6, tight=True)

    def start(self, e=None) -> None:
        if self.tool:
            self._start_tool()
            return
        if self.app.busy() or self.problems():
            return
        if t.compact:                        # a phone: the session shows the run
            self.pane = "session"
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
        self.games_list.controls = self.games()
        self.middle.controls = [self.tool_setup() if self.tool else self.setup()]
        self.session()
        if t.compact:
            return self._compact()
        if self.layout.controls != [self.games_box, self.middle, self.panel]:      # back from a phone's width
            self.games_box.width, self.panel.width = GAMES_WIDTH, SESSION_WIDTH
            self.games_box.expand = self.panel.expand = None
            self.layout.controls = [self.games_box, self.middle, self.panel]
        return self.layout

    def _compact(self) -> ft.Control:
        """A phone's Trade page: the switcher, then the one column chosen at full width."""
        shown = {"games": self.games_box, "options": self.middle, "session": self.panel}[self.pane]
        for box in (self.games_box, self.panel):
            box.width, box.expand = None, True
        self.layout.controls = []                # each column is in one parent at a time
        self.panes.selected = [self.pane]
        return ft.Column([ft.Row([self.panes], scroll=ft.ScrollMode.AUTO), shown], spacing=10, expand=True)

    def _pane_chosen(self, e) -> None:
        self.pane = next(iter(e.control.selected or ["options"]))
        self.refresh()

    def _fit(self, e) -> None:
        """A narrow window narrows the games and the session, so the options between them keep their room."""
        if t.compact:
            return
        games, session = (NARROW_GAMES, NARROW_SESSION) if e.width < NARROW else (GAMES_WIDTH, SESSION_WIDTH)
        if (games, session) != (self.games_box.width, self.panel.width):
            self.games_box.width, self.panel.width = games, session
            try:
                self.layout.update()
            except RuntimeError:
                pass                             # not on the page any more

    def games(self) -> list[ft.Control]:
        """The games list's rows, grouped, each game's plugin tools under it."""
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
        return rows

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
                fields.append(ft.Row([ft.TextField(label=f.label, value=str(value or ""), width=t.fit(320), dense=True, read_only=True),
                                      t.secondary("Choose", awaiting(self._tool_file, f), ft.Icons.FOLDER_OPEN,
                                                  disabled=busy)], spacing=8))
            else:
                fields.append(ft.TextField(label=f.label, value=str(value), width=220 if f.kind == "text" else 140,
                                           dense=True, disabled=busy, tooltip=f.help or None,
                                           keyboard_type=ft.KeyboardType.NUMBER if f.kind == "number" else None,
                                           on_blur=lambda e, k=f.flag: values.__setitem__(k, (e.control.value or "").strip())))
        if fields:
            controls.append(ft.Row(fields, wrap=True, spacing=12, vertical_alignment=ft.CrossAxisAlignment.CENTER))
        controls.append(t.label(f"Runs {tool.script} from {plugin.name} {plugin.version}", size=12))
        return t.card(*controls, spacing=12)

    def uses_radio(self) -> bool:
        """The run on show goes through the radio: every trade does; a plugin tool when its command has {radio}."""
        if not self.tool:
            return True
        _, _, tool = plugins.registry().tools[self.tool]
        return any("{radio}" in str(x) for x in tool.fixed)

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
            ft.Row([t.title(entry.name), t.label(f"with {entry.console}")], spacing=12, wrap=True,   # no expand child
                   vertical_alignment=ft.CrossAxisAlignment.END),
            # The heading sits above the whole row, so the buttons and the switches stay centred on one line.
            ft.Column([t.label("PokeUDS"), ft.Row(
                [role, *([self.online_switch(), self.touch_switch()] if catalog.online_ready(entry) else [])],
                spacing=16, wrap=True, vertical_alignment=ft.CrossAxisAlignment.CENTER)], spacing=4, tight=True),
            t.label(how),
        ]
        if self.role == "host" and entry.host_titles:
            controls.append(ft.Row([
                ft.Dropdown(label="PokeUDS stands in for", value=self.host_title or entry.host_titles[0], width=t.fit(260),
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
            if not entry.complete:
                controls.append(t.notice(f"{entry.name} cannot be traded in yet.", t.INFO))
        elif not entry.complete:
            controls.append(t.notice(f"{entry.name} is session-only for now: PokeUDS joins or hosts and records what the "
                                     "3DS sends, but cannot offer its Pokemon until the trade messages are mapped from "
                                     "captures.", t.INFO))
        if self.online:
            controls.append(self.online_control())
        elif self.touch and self.entry.key == "bw_b2w2":
            controls.append(t.label(
                "Touch Trade: offer three Pokemon on your DS, and PokeUDS offers the same three back and picks the "
                "one your DS picks, so your DS receives its own Pokemon and a trade evolution (Boldore, Gurdurr, or "
                "one holding its item) happens there. Karrablast and Shelmet evolve only when traded for each other, "
                "so not this way. PokeUDS keeps nothing. Not yet tried with a real DS."))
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
        return t.card(*controls, spacing=14)      # what Start still needs is in the session panel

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
        """The radio trades go through, as the Plugins page chose it (the ESP32 board unless the USB Wi-Fi adapter or
        a plugin's radio is chosen there; the Debug page's demo radio over all), and Check."""
        s, busy = self.app.settings, self.app.busy()
        reg = plugins.registry()
        lines: list[ft.Control] = []
        page, page_label = "board", "Board page"
        if s.radio == "demo":
            lines.append(ft.Row([ft.Icon(ft.Icons.SCIENCE_OUTLINED, color=t.INFO, size=18),
                                 ft.Text(f"Demo radio: simulated {s.port or 'red'}", color=t.TEXT, size=14)], spacing=8))
            lines.append(t.label("Turn it off on the Debug page.", size=12))
            page, page_label = "debug", "Debug page"
        elif s.radio == "ldnd":
            word, color, how = self._ldnd_state()
            lines.append(ft.Row([ft.Icon(ft.Icons.WIFI, color=t.ACCENT, size=18),
                                 ft.Text("USB Wi-Fi adapter", color=t.TEXT, size=14, expand=True), t.pill(word, color)],
                                spacing=8))
            if how:
                lines.append(t.label(how, size=12, color=t.WARN if color == t.WARN else t.MUTED))
            page, page_label = "plugins", "Plugins page"
        elif s.radio in reg.radios:
            plugin, _, name = reg.radios[s.radio]
            lines.append(ft.Row([ft.Icon(ft.Icons.EXTENSION, color=t.ACCENT, size=18),
                                 ft.Text(name or s.radio, color=t.TEXT, size=14, expand=True),
                                 t.pill(f"Plugin: {plugin.name}", t.INFO)], spacing=8))
            if s.port:
                lines.append(t.label(f"Radio argument: {s.port}", size=12))
            page, page_label = "plugins", "Plugins page"
        elif s.radio not in ("esp32", ""):
            lines.append(ft.Row([ft.Icon(ft.Icons.EXTENSION_OFF, color=t.WARN, size=18),
                                 ft.Text(f"The radio {s.radio} is not loaded", color=t.TEXT, size=14)], spacing=8))
            lines.append(t.label("Turn its plugin on, or choose the ESP32 board, on the Plugins page.", size=12,
                                 color=t.WARN))
            page, page_label = "plugins", "Plugins page"
        else:
            lines.append(ft.Row([ft.Icon(ft.Icons.MEMORY, color=t.ACCENT, size=18),
                                 ft.Text("ESP32 board", color=t.TEXT, size=14)], spacing=8))
            attached = [] if busy else esp32_ports()          # not listed on every log line of a running trade
            if not busy and (moved := board.fallback(s, attached)):
                # The board moved to another port: the next run uses it and saves it (App.follow_board).
                lines.append(t.label(f"port {s.port}: no board on it now, so PokeUDS uses the one on {moved}", size=12))
            elif not busy and board.stale(s, attached):
                lines.append(t.label(f"port {s.port}: no board on it now", size=12, color=t.WARN))
                if attached:
                    lines.append(ft.Row([t.secondary(f"Use {attached[0]}", lambda e, d=attached[0]: self._use_port(d),
                                                     ft.Icons.CHECK_CIRCLE_OUTLINE)]))
            else:
                lines.append(t.label(f"port {s.port}" if s.port else "found by its USB id", size=12))
        checking = busy and self.app.run_kind == "probe"
        lines.append(ft.Row([t.secondary("Check", self._probe, ft.Icons.WIFI_TETHERING, disabled=busy),
                             ft.ProgressRing(width=16, height=16, visible=checking), ft.Container(expand=True),
                             ft.TextButton(page_label, on_click=lambda e, k=page: self.app.navigate(k))],
                            spacing=8, vertical_alignment=ft.CrossAxisAlignment.CENTER))
        probed = bool(self.app.log) and self.app.log[0].endswith(f"--radio {s.radio_spec()}")   # this radio's Check
        if self.app.run_kind == "probe" and not checking and probed:
            ok = next((line[4:] for line in self.app.log if line.startswith("OK: ")), "")
            last = next((line for line in reversed(self.app.log) if line.strip() and not line.startswith("(exited")), "")
            lines.append(t.label(f"Answered: {ok}" if ok else f"No answer: {last}", color=t.GOOD if ok else t.BAD, size=12))
        return ft.Column(lines, spacing=6, tight=True)

    def _ldnd_state(self) -> tuple[str, str, str]:
        """The USB Wi-Fi adapter's word, colour and what to do, as pokeldn's checklist line says it."""
        s = self.app.settings
        setup = ldnd_daemon.Setup.of(s)
        if self.app.ldnd.state() == "ready" or ldnd_daemon.pipe_exists(setup.pipe):
            return "Running", t.GOOD, ""
        if self.app.ldnd.state() == "starting":
            return "Opening", t.INFO, "ldnd.exe is opening the adapter."
        if setup.problems():
            return "Not set up", t.WARN, "Finish its setup on the Plugins page."
        if s.ldnd_start:
            return "Ready", t.GOOD, "Start opens ldnd.exe first."
        return "Not running", t.WARN, "Start ldnd.exe on the Plugins page."

    def blockers(self) -> list[str]:
        """What stops Start now: a trade's problems, and a USB Wi-Fi adapter Start cannot open."""
        problems = [] if self.tool else list(self.problems())
        if self.uses_radio() and self.app.settings.radio == "ldnd":
            word = self._ldnd_state()[0]
            if word == "Not set up":
                problems.append("The USB Wi-Fi adapter is not set up: finish its setup on the Plugins page")
            elif word == "Not running":
                problems.append("The USB Wi-Fi adapter's ldnd.exe is not running: start it on the Plugins "
                                "page, or let PokeUDS start it for you there")
        return problems

    def session(self) -> None:
        """The session panel, on the right: its state, the steps, the radio, what Start needs, Start or Stop, and the
        output. Fills the panel's parts in place."""
        p, busy = self.app.progress, self.app.busy()
        running_here = busy and self.app.run_kind == "trade"
        color = t.STATE_COLORS.get(p.state, t.MUTED)
        state_word = {"idle": "Idle", "running": "Running", "done": "Done", "stopped": "Stopped", "error": "Error"}[p.state]
        self.panel_head.content = ft.Row([t.heading("Session"), ft.Container(expand=True), t.pill(state_word, color)],
                                         spacing=10, vertical_alignment=ft.CrossAxisAlignment.CENTER)
        body: list[ft.Control] = []
        status: list[ft.Control] = [ft.Text(p.headline, size=17, color=t.TEXT, weight=ft.FontWeight.W_600)]
        if p.detail:
            status.append(t.label(p.detail))
        if not self.tool:
            status += [ft.Row([ft.Icon(ft.Icons.CHECK_CIRCLE if p.steps[s] else ft.Icons.RADIO_BUTTON_UNCHECKED,
                                       color=t.GOOD if p.steps[s] else t.MUTED, size=16),
                               t.label(p.step_label(s), color=t.TEXT if p.steps[s] else t.MUTED)], spacing=8)
                       for s in STEPS]
        body.append(ft.Column(status, spacing=6, tight=True))
        if p.online:
            body.append(self.partner_row(p))
        if self.uses_radio():
            body.append(self._section("Radio", self.connection()))
        blockers = [] if running_here else self.blockers()
        if blockers:
            body.append(self._section("Before you start", ft.Column([
                ft.Row([ft.Icon(ft.Icons.WARNING_AMBER_ROUNDED, color=t.WARN, size=16),
                        t.label(problem, color=t.TEXT, size=12, expand=True)],
                       spacing=8, vertical_alignment=ft.CrossAxisAlignment.START)
                for problem in blockers], spacing=8, tight=True)))
        if p.received:
            rows: list[ft.Control] = [
                ft.Row([ft.Icon(ft.Icons.DOWNLOAD_DONE, color=t.GOOD, size=18),
                        ft.Column([ft.Text(item.get("summary", ""), color=t.TEXT, size=13),
                                   t.label(Path(item.get("path", "")).name, size=11)], spacing=1, expand=True)],
                       spacing=10)
                for item in p.received]
            rows.append(ft.Row([t.secondary("Open output folder", lambda e: open_folder(self.app.settings.output),
                                            ft.Icons.FOLDER_OUTLINED)]))
            body.append(self._section("Received", ft.Column(rows, spacing=8, tight=True)))
        if p.notes:
            body.append(self._section("What happened", ft.Column([t.label("· " + n, size=12) for n in p.notes[-8:]],
                                                                 spacing=4, tight=True)))
        self.panel_body.controls = body

        if running_here:
            button = ft.FilledButton("Stop", icon=ft.Icons.STOP_ROUNDED, on_click=lambda e: self.app.stop(), expand=True,
                                     style=ft.ButtonStyle(bgcolor=t.RAISED, color=t.BAD,
                                                          shape=ft.RoundedRectangleBorder(radius=10)))
        else:
            button = t.primary("Start", self.start, ft.Icons.PLAY_ARROW_ROUNDED, disabled=busy or bool(blockers))
            button.expand = True
            if button.disabled:                  # the accent colour would hide that it waits on Before you start
                button.style = ft.ButtonStyle(bgcolor=t.RAISED, color=t.MUTED, shape=ft.RoundedRectangleBorder(radius=10))
        button.height = 42
        copy = ft.IconButton(ft.Icons.CONTENT_COPY, icon_size=16, tooltip="Copy the log", on_click=self._copy_log,
                             disabled=not self.app.log)
        saved = getattr(self.app, "saved_log", None)
        self.panel_action.content = ft.Column([
            ft.Row([button]),
            ft.Row([ft.Text("Output", size=12, color=t.MUTED, weight=ft.FontWeight.W_600, expand=True,
                            tooltip=f"Saved as {saved.name}" if saved is not None else None),
                    copy, ft.IconButton(ft.Icons.FOLDER_OPEN_OUTLINED, icon_size=16, tooltip="Open the logs folder",
                                        on_click=self._open_logs)], spacing=0,
                   vertical_alignment=ft.CrossAxisAlignment.CENTER),
        ], spacing=8, tight=True)
        shown = self.app.log[-LOG_LINES:]
        lines = [ft.Text(line, size=11, font_family="monospace", color=t.MUTED, selectable=True) for line in shown] or \
            [ft.Text("The session's output appears here.", size=12, color=t.MUTED)]
        self.panel_log.content = ft.Container(ft.ListView(lines, spacing=1, auto_scroll=True, expand=True),
                                              bgcolor=t.BG, border_radius=8, padding=10, border=ft.Border.all(1, t.LINE),
                                              expand=True)

    @staticmethod
    def _section(title: str, content: ft.Control) -> ft.Control:
        return ft.Column([ft.Text(i18n.tr(title).upper(), size=11, color=t.MUTED, weight=ft.FontWeight.W_600), content],
                         spacing=8, tight=True)

    async def _copy_log(self, e=None) -> None:
        if self.app.clipboard is not None:
            await self.app.clipboard.set(full_log(self.app))

    def _open_logs(self, e=None) -> None:
        from ..app import logs_folder

        folder = logs_folder()
        if folder is not None:
            open_folder(str(folder))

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
                        ft.Text("Add a Pokemon from the bank", size=14, color=t.ACCENT, expand=True)], spacing=8),
                padding=ft.Padding(0, 2, 8, 2), border_radius=10, ink=True, disabled=busy,
                on_click=self.pick_from_bank, tooltip="Choose from the bank"))
        return ft.Column(rows, spacing=4, tight=True)

