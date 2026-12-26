"""The GTS page: list a banked Pokemon against what you want, browse other players' listings and offer on one, and
see where your own listings and offers stand (pokeuds/app/gts.py, docs/online.md).

Nothing goes online until you list, offer, look or check. Listings and offers are settled when an app opens: this
page runs a round when it opens (and the app runs one at start when something is live), and "Check now" runs one.
"""

from __future__ import annotations

import functools

import flet as ft

from pokeuds import species
from pokeuds.app import bank, gts
from pokeuds.online import gts as wire
from pokeuds.online import relays

from .. import theme as t
from .common import View, by_finger
from .pickbox import pick_box
from .rows import LongRows, Rows
from .sprite import sprite

ALL = "all"
FORMATS = ((ALL, "All formats"), *((f, f".{f} · {wire.FORMAT_NAMES[f]}") for f in wire.FORMATS))
LEVELS = [(n, str(n)) for n in range(1, 101)]
LAST_SPECIES = {"pk1": 151, "pk2": 251, "pk6": 721, "pk7": 807, ALL: 807}      # Gen 7 has every format's species
OFFERS = 50             # Pokemon of the bank a listing's box offers
NEWEST = 300            # Pokemon of the bank a phone's list of them holds: its window keeps every one in memory
LISTING_HEIGHT = 80     # pixels: no listing takes less


def no_relay(pool) -> str:
    """Why nothing reached the relays, in a sentence the player can act on: each relay's own error."""
    problems = pool.problems()[:3]
    return ("No relay answered" + (": " + "; ".join(problems) if problems else "")
            + ". If this computer is online, a firewall or antivirus may be blocking PokeUDS, or its clock may be "
              "wrong (secure connections need it). Check the relays shows each one.")


@functools.cache
def species_options(fmt: str) -> list[tuple[int, str]]:
    """(dex, name) for the species a format holds."""
    return [(i, species.NAMES[i]) for i in range(1, LAST_SPECIES[fmt] + 1)]


def any_pokemon() -> dict:
    """A want not chosen yet."""
    return {"species": 0, "min_level": 1, "max_level": 100, "shiny": False}


class GtsView(View):
    key, label, icon = "gts", "GTS", ft.Icons.PUBLIC

    def __init__(self, app) -> None:
        super().__init__(app)
        self.pool_factory = relays.Pool         # the tests hand in a fake relay
        self.gts_root = None                    # the bank's .gts; the tests hand in their own
        self.message, self.message_color = "", t.INFO
        self.working = ""                       # what runs in the background: "round", "browse", "list", "offer"
        self.show_history = False               # Yours: finished listings and offers shown under History
        self.listing_entry = ""                 # the bank entry chosen to list
        self.wants: list[dict] = [any_pokemon()]
        self.browse_format = ALL                 # every format: a listing of any generation shows
        self.browse_species = 0
        self.found: list[wire.Listing] | None = None
        self.relay_check: list[tuple[str, bool, str]] | None = None   # Check the relays' last answer
        self.offer_choice: dict[str, str] = {}  # listing id -> the bank entry chosen to offer
        self.opened = False

    # -- the objects behind the page -------------------------------------------------------------

    @property
    def bank(self) -> bank.Bank:
        return bank.Bank(self.app.settings.bank or None)

    @property
    def gts(self) -> gts.Gts:
        found = self.bank
        # The other copy's bank and the received folder tell the player's own listings from someone else's.
        near = gts.nearby(found.folder, self.app.settings.output) if self.gts_root is None else ()
        return gts.Gts(found, self.gts_root, near=near)

    def trainer(self) -> str:
        s = self.app.settings
        return str((s.trainer or {}).get("ot") or s.trainer_name or "POKEUDS")[:16]

    def choose(self, entry_id: str) -> None:
        """From the Bank page: list this one."""
        self.listing_entry = entry_id
        entry = self.bank.find(entry_id)
        if entry is not None:
            self.browse_format = entry.extension
        self.message = ""

    def settle(self) -> None:
        """Once a run, when something of ours is live: a round in the background (the app calls it at start)."""
        if self.opened:
            return
        self.opened = True
        try:
            live = self.gts.live()
        except OSError:
            live = False
        if live:
            self._background("round", self._round_work, redraw=False)

    # -- layout ---------------------------------------------------------------------------------

    def build(self) -> ft.Control:
        self.settle()
        here, busy = self.gts, bool(self.working)
        entries = [e for e in here.bank.entries() if e.extension in wire.FORMATS and not e.has_mail]
        if self.reshaped(t.compact):
            self._lay_out()
        header = ft.Row([
            t.title("GTS"), ft.Container(expand=True),
            *([ft.ProgressRing(width=16, height=16), t.label(self._working_text(), size=12)] if busy else []),
            t.secondary("Check the relays", lambda e: self._background("relays", self._check_relays), ft.Icons.WIFI_FIND,
                        disabled=busy),
            t.secondary("Check now", lambda e: self._background("round", self._round_work), ft.Icons.SYNC, disabled=busy),
        ], spacing=8)
        self.head.controls = [header, *([] if t.compact else [t.notice(     # an aside: not on a phone
            "Trade with anyone, any time: list a Pokemon against what you want, or offer on someone else's listing. "
            "A trade settles when the lister's app next opens. The other app is trusted to send the Pokemon it "
            "listed; a changed app could keep yours. Only Pokemon PKHeX finds legal go on the GTS.", t.INFO)]),
            *([t.notice(self.message, self.message_color)] if self.message else []),
            *([self._relay_card()] if self.relay_check is not None else [])]
        self.yours.content.controls = self._yours(here.items(), busy)
        self.form.content.controls = self._form(entries, busy)
        self.search.controls = self._search(busy)
        self.listings.show(self._found(here, entries, busy))
        return self.page

    def _lay_out(self) -> None:
        """The page's lasting parts: its cards, and the rows of the ones that hold lists."""
        self.head = ft.Column(spacing=12, horizontal_alignment=ft.CrossAxisAlignment.STRETCH)
        self.yours, self.form = t.card(spacing=8), t.card()
        self.going, self.finished = Rows(self._item_row, spacing=8), Rows(self._item_row, spacing=8)
        self.search = ft.Column(spacing=8)
        self.listings = LongRows(self.app, self._listing_row, spacing=8, lowest=LISTING_HEIGHT)
        self.page = self.listings.scrolling(self.head, self.yours, self.form,
                                            t.card(self.search, self.listings.column, spacing=8), spacing=12,
                                            horizontal_alignment=ft.CrossAxisAlignment.STRETCH)

    def _working_text(self) -> str:
        return {"round": "Talking to the relays...", "browse": "Looking...", "list": "Checking and listing...",
                "offer": "Checking and offering...", "relays": "Checking each relay..."}.get(self.working, "Working...")

    def _check_relays(self) -> None:
        with self.pool_factory() as pool:
            self.relay_check = pool.check() if hasattr(pool, "check") else []

    def _relay_card(self) -> ft.Control:
        """Each relay, and whether it answered: what to look at when nothing does."""
        answered = sum(ok for _, ok, _ in self.relay_check)
        rows: list[ft.Control] = [ft.Row([t.heading(f"Relays: {answered} of {len(self.relay_check)} answered"),
                                          ft.Container(expand=True),
                                          ft.IconButton(ft.Icons.CLOSE, icon_size=18, tooltip="Close",
                                                        on_click=lambda e: self._close_relay_check())])]
        for url, ok, detail in self.relay_check:
            rows.append(ft.Row([ft.Icon(ft.Icons.CHECK_CIRCLE if ok else ft.Icons.ERROR_OUTLINE,
                                        color=t.GOOD if ok else t.BAD, size=16),
                                ft.Text(url, size=13, color=t.TEXT, width=t.fit(280), selectable=True),
                                t.label(detail, size=12, selectable=True, expand=True)], spacing=8))
        if not answered:
            rows.append(t.label("None answered. If this computer is online, a firewall or antivirus may be blocking "
                                "PokeUDS (allow PokeUDS.exe), or the computer's clock may be wrong: secure connections "
                                "need the right date and time.", size=12))
        return t.card(*rows, spacing=6)

    def _close_relay_check(self) -> None:
        self.relay_check = None
        self.refresh()

    def _yours(self, items: list[gts.Item], busy: bool) -> list[ft.Control]:
        """Yours: the listings and offers still going. Finished ones (traded, taken down, ended, returned, lost) are
        under History, shown on request."""
        def rows(of: list[gts.Item]) -> list[tuple]:
            return [(i.path, (i, busy)) for i in of[:50]]

        live = [i for i in items if i.live]
        done = [i for i in items if not i.live]
        self.going.show(rows(live))
        self.finished.show(rows(done) if self.show_history else [])
        controls = [t.heading("Yours"),
                    self.going.column if live else t.label("No listings or offers going.", size=12)]
        if done:
            controls += [ft.Row([t.label(f"History: {len(done)} finished", color=t.TEXT, size=13),
                                 ft.Container(expand=True),
                                 ft.TextButton("Hide" if self.show_history else "Show",
                                               on_click=lambda e: self._toggle_history())]),
                         self.finished.column]
        return controls

    def _toggle_history(self) -> None:
        self.show_history = not self.show_history
        self.refresh()

    def _item_row(self, item: gts.Item, busy: bool) -> ft.Control:
        """One listing or offer of ours: its Pokemon, what it is, where it stands, and Take down while it is open."""
        pokemon = item.state.get("pokemon") or {}
        color = {"open": t.INFO, "waiting": t.INFO, "traded": t.GOOD, "failed": t.BAD}.get(item.status, t.MUTED)
        actions = ([t.secondary("Take down", lambda e: self._withdraw(item), ft.Icons.REMOVE_CIRCLE_OUTLINE, disabled=busy)]
                   if item.kind == "listing" and item.status == "open" else [])
        return ft.Row([
            sprite(self.app, int(pokemon.get("species") or 0), shiny=bool(pokemon.get("shiny")), size=40)
            if pokemon else ft.Icon(ft.Icons.SWAP_HORIZ, color=t.MUTED),
            t.pill("Listing" if item.kind == "listing" else "Offer", color),
            ft.Column([ft.Text(item.title(), color=t.TEXT, size=14), t.label(item.detail(), size=12)],
                      spacing=1, expand=True),
            *actions], spacing=12)

    # listing

    def _form(self, entries: list[bank.Entry], busy: bool) -> list[ft.Control]:
        """List a Pokemon: which one, and what is wanted for it."""
        if not entries:
            return [t.heading("List a Pokemon"),
                    t.label("The bank has nothing to list (a Pokemon holding mail cannot go).", size=12)]
        chosen = next((e for e in entries if e.id == self.listing_entry), None)
        controls = [t.heading("List a Pokemon"), self._from_bank(entries, chosen and chosen.id, busy)]
        if chosen is None:
            return controls
        options = species_options(chosen.extension)
        controls.append(t.label("Wanted in return: one to three Pokemon. Any of them will do.", size=12))
        for i, want in enumerate(self.wants):
            row = [pick_box(f"Want {i + 1}", want["species"] or None, options,
                            lambda e, i=i: self._want(i, "species", int(e.control.value or 0)), width=220,
                            disabled=busy, redraw=self.refresh),
                   self._level(i, "min_level", "From Lv", busy), self._level(i, "max_level", "To Lv", busy)]
            if chosen.extension != "pk1":           # Gen 1 has no shininess
                row.append(ft.Checkbox(label="Shiny only", value=want["shiny"], disabled=busy,
                                       on_change=lambda e, i=i: self._want(i, "shiny", bool(e.control.value))))
            if len(self.wants) > 1:
                row.append(ft.IconButton(ft.Icons.CLOSE, icon_size=18, tooltip="Remove", disabled=busy,
                                         on_click=lambda e, i=i: self._drop_want(i)))
            controls.append(ft.Row(row, spacing=8, vertical_alignment=ft.CrossAxisAlignment.CENTER))
        buttons = [t.primary("List it", lambda e: self._list(chosen), ft.Icons.PUBLISH, disabled=busy)]
        if len(self.wants) < wire.MAX_WANTS:
            buttons.insert(0, t.secondary("Another want", lambda e: self._add_want(), ft.Icons.ADD, disabled=busy))
        return [*controls, ft.Row(buttons, spacing=8),
                t.label(f"{chosen.describe()} leaves the bank while listed. Taking the listing down, or 30 days "
                        "without a trade, brings it back.", size=12)]

    def _from_bank(self, entries: list[bank.Entry], chosen: str | None, busy: bool) -> ft.Control:
        """The bank's Pokemon to choose from, in a box to type in. A long one opens only at a finger's second tap
        (pick_box), so there it is a plain list, of the newest and the one chosen."""
        label, choices = "From the bank", [(e.id, f"{e.describe()} (.{e.extension})") for e in entries]
        if by_finger(self.app):
            return ft.Dropdown(label=label, value=chosen, width=t.fit(460), dense=True, disabled=busy,
                               options=[ft.DropdownOption(key=key, text=text) for n, (key, text) in enumerate(choices)
                                        if n < NEWEST or key == chosen], on_select=self._pick_entry)
        return pick_box(label, chosen, choices, self._pick_entry, width=t.fit(460), disabled=busy, redraw=self.refresh)

    def _level(self, i: int, key: str, label: str, busy: bool) -> ft.Dropdown:
        return pick_box(label, self.wants[i][key], LEVELS, lambda e: self._want(i, key, e.control.value), width=110,
                        disabled=busy, redraw=self.refresh)

    def _pick_entry(self, e) -> None:
        self.listing_entry = e.control.value or ""
        self.message = ""
        self.refresh()

    def _want(self, i: int, key: str, value) -> None:
        if key in ("min_level", "max_level"):
            try:
                value = max(1, min(100, int(str(value).strip())))
            except ValueError:
                value = 1 if key == "min_level" else 100
        self.wants[i][key] = value

    def _add_want(self) -> None:
        self.wants.append(any_pokemon())
        self.refresh()

    def _drop_want(self, i: int) -> None:
        del self.wants[i]
        self.refresh()

    def _wants(self, fmt: str) -> list[wire.Want]:
        out = []
        for w in self.wants:
            if not w["species"]:
                continue
            low, high = sorted((w["min_level"], w["max_level"]))
            out.append(wire.Want(int(w["species"]), species.name(int(w["species"])), low, high,
                                 bool(w["shiny"]) and fmt != "pk1"))
        return out

    def _list(self, entry: bank.Entry) -> None:
        wants = self._wants(entry.extension)
        if not wants:
            self._say("Choose at least one Pokemon you want in return.", t.WARN)
            self.refresh()
            return

        def work() -> None:
            item = self.gts.list_pokemon(entry, wants, self.trainer())
            self.listing_entry = ""
            self.wants = [any_pokemon()]
            reached = self._publish_round()
            self._say(f"Listed {item.title()}." + ("" if reached else " No relay answered: it goes up at the next "
                                                   "check."), t.GOOD if reached else t.WARN)

        self._background("list", work)

    # browsing

    def _search(self, busy: bool) -> list[ft.Control]:
        """Browse: which listings to look for, and why none show."""
        options = [(0, "Any Pokemon"), *species_options(self.browse_format)]
        controls = [t.heading("Browse"), ft.Row([
            ft.Dropdown(label="Format", value=self.browse_format, width=t.fit(400), dense=True, disabled=busy,
                        options=[ft.DropdownOption(key=k, text=v) for k, v in FORMATS], on_select=self._pick_format),
            pick_box("Offering", self.browse_species, options, self._pick_browse_species, width=220, disabled=busy,
                     redraw=self.refresh),
            t.secondary("Look", lambda e: self._background("browse", self._browse_work), ft.Icons.SEARCH, disabled=busy),
        ], spacing=8, run_spacing=8, wrap=t.compact, vertical_alignment=ft.CrossAxisAlignment.CENTER)]
        if not self.found:
            controls.append(t.label("Look to see the open listings." if self.found is None else
                                    "No open listings match.", size=12))
        return controls

    def _found(self, here: gts.Gts, entries: list[bank.Entry], busy: bool) -> list[tuple]:
        """The rows of the listings found: each with why it is the player's own, or what they can offer for it."""
        if not self.found:
            return []
        ours, rows = here.ours(), []
        for listing in self.found:
            own = ours.whose(listing, here.root)
            fits = [] if own else here.fits(listing, entries)[:OFFERS]
            pick = self.offer_choice.get(listing.id) or (fits[0].id if fits else "")
            rows.append(((listing.pubkey, listing.id), (listing, own, fits, pick, busy)))
        return rows

    def _listing_row(self, listing: wire.Listing, own: str, fits: list[bank.Entry], pick: str, busy: bool) -> ft.Control:
        """``own``: why the listing is the player's own (``Ours.whose``), or "". ``fits``: what they can offer for it,
        ``pick`` the one chosen."""
        p = listing.pokemon
        facts = " · ".join(str(x) for x in (p.get("nickname") and f"'{p['nickname']}'", p.get("nature"),
                                             p.get("ability"), p.get("held_item"), p.get("ot") and f"OT {p['ot']}")
                           if x)
        side: list[ft.Control]
        if own:
            side = [ft.Container(t.pill("Yours", t.MUTED), tooltip=own[0].upper() + own[1:])]
        elif not fits:
            side = [t.label("Nothing in your bank fits", size=12)]
        else:
            side = [ft.Dropdown(value=pick, width=t.fit(260), dense=True, disabled=busy,
                                options=[ft.DropdownOption(key=e.id, text=e.describe()) for e in fits],
                                on_select=lambda e: self.offer_choice.__setitem__(listing.id, e.control.value)),
                    t.primary("Offer", lambda e: self._offer(listing), ft.Icons.SWAP_HORIZ, disabled=busy)]
        return ft.Container(ft.Row([
            sprite(self.app, int(p.get("species") or 0), shiny=bool(p.get("shiny")), size=44),
            ft.Column([ft.Text(listing.title(), color=t.TEXT, size=14),
                       t.label(f"Wants {listing.asks()}", size=12),
                       *([t.label(facts, size=12)] if facts else []),
                       t.label(f"From {listing.trainer or 'someone'}", size=12)], spacing=1, expand=True),
            *side], spacing=12), padding=ft.Padding(4, 6, 4, 6))

    def _pick_format(self, e) -> None:
        self.browse_format = e.control.value or ALL
        self.browse_species, self.found = 0, None
        self.refresh()

    def _pick_browse_species(self, e) -> None:
        value = e.control.value
        self.browse_species = int(value) if value and str(value).isdigit() else 0

    def _browse_work(self) -> None:
        with self.pool_factory() as pool:
            fmt = None if self.browse_format == ALL else self.browse_format
            self.found = self.gts.browse(pool, fmt, has=self.browse_species or None)
            if not pool.reached():
                self._say(no_relay(pool), t.BAD)

    def _offer(self, listing: wire.Listing) -> None:
        fits = {e.id: e for e in self.gts.fits(listing)}
        entry = fits.get(self.offer_choice.get(listing.id, "")) or next(iter(fits.values()), None)
        if entry is None:
            return

        def work() -> None:
            item = self.gts.offer(entry, listing, self.trainer())
            reached = self._publish_round()
            self.found = [f for f in self.found or [] if f.id != listing.id]
            self._say(f"Offered {item.title()} for {listing.title()}. It is traded, or comes back, once "
                      f"{listing.trainer or 'the lister'}'s app opens." + ("" if reached else
                                                                           " No relay answered: it goes at the next check."),
                      t.GOOD if reached else t.WARN)

        self._background("offer", work)

    # settling

    def _withdraw(self, item: gts.Item) -> None:
        try:
            self.gts.withdraw(item)
        except ValueError as exc:
            self._say(str(exc), t.BAD)
            self.refresh()
            return
        self._say(f"Took {item.title()} down; it is back in the bank.", t.GOOD)
        self._background("round", self._round_work, keep_message=True)

    def _publish_round(self) -> bool:
        """Send what is ours now; -> whether any relay answered."""
        with self.pool_factory() as pool:
            said = self.gts.round(pool)
            if said:
                self._say(" ".join(said), t.GOOD)
            return bool(pool.reached())

    def _round_work(self) -> None:
        with self.pool_factory() as pool:
            said = self.gts.round(pool)
            if said:
                self._say(" ".join(said), t.GOOD)
            elif not getattr(pool, "tried", lambda: True)():
                # Nothing of ours is waiting, so no relay was asked anything: not a relay problem.
                self._say("Nothing to check: none of your listings or offers is waiting on the relays.", t.INFO)
            elif not pool.reached():
                self._say(no_relay(pool), t.BAD)

    def _background(self, kind: str, work, keep_message: bool = False, redraw: bool = True) -> None:
        if self.working:
            return
        self.working = kind
        if not keep_message:
            self.message = ""
        if redraw:
            self.refresh()

        def run() -> None:
            try:
                work()
            except Exception as exc:        # PKHeX's verdict, a full disk, a relay gone strange
                self._say(str(exc), t.BAD)
            self.working = ""

        self.background(f"gts-{kind}", run)

    def _say(self, text: str, color: str = t.INFO) -> None:
        self.message, self.message_color = text, color
