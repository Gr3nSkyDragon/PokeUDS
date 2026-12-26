"""The app in its window: that every page draws there, and that a click, a run's line or a worker's answer sends the
window only what it changes (docs/gui.md, Performance)."""

import ast
import json
import subprocess
import sys
import threading
from pathlib import Path
from types import SimpleNamespace

import pytest

pytest.importorskip("flet")

import flet as ft  # noqa: E402

from gui.views import gts, pickbox  # noqa: E402
from gui.views import sprite as sprite_view  # noqa: E402
from gui.views.common import on_show  # noqa: E402
from gui.views.rows import LongRows, Rows  # noqa: E402
from pokeuds import pkhex  # noqa: E402
from pokeuds.app import bank, sprites  # noqa: E402
from pokeuds.app import update as updating  # noqa: E402
from pokeuds.app.settings import Settings  # noqa: E402
from tests.flet_window import Window, in_window  # noqa: E402
from tests.test_bank import pk6  # noqa: E402

ROOT = Path(__file__).resolve().parents[1]
BANKED = 60


class Helper:
    """PKHeX, as far as the pages ask it something here."""

    def lists(self, game: str) -> dict:
        return {**pkhex.NO_LISTS, "species": [[25, "Pikachu"]], "balls": [[4, "Poke Ball"]], "natures": [[0, "Hardy"]],
                "languages": [[2, "English"]]}

    def gifts(self, game: str, all: bool = False) -> list[dict]:
        return []


@pytest.fixture
def home(tmp_path, monkeypatch):
    """An app with Pokemon in its bank, PKHeX beside it, and no network."""
    monkeypatch.setenv("POKEUDS_DATA", str(tmp_path / "data"))
    for relays in ("POKEUDS_RELAYS", "POKEUDS_GTS_RELAYS"):
        monkeypatch.setenv(relays, "ws://127.0.0.1:9")
    monkeypatch.setattr(pkhex, "helper_path", lambda: tmp_path)
    monkeypatch.setattr(pkhex, "shared", Helper)
    Settings(sprites=False, updates=False, output=str(tmp_path / "received")).save()
    banked: dict = {}
    for n in range(BANKED):
        bank.Bank().deposit(pk6(species=1 + n, nickname=f"Mon {n}", ec=1 + n), "pk6", source="imported", digests=banked)


def test_every_page_opens_and_draws_again(home):
    async def use(window: Window) -> None:
        for key, view in window.shell.views.items():
            assert await window.open(key) > 0
            await window.do(view.refresh)
            assert [k for k, v in window.shell.views.items() if on_show(v.root)] == [key]

    in_window(use)
    in_window(use, width=420, height=860)           # a phone's


def test_a_page_the_player_left_is_not_drawn(home, monkeypatch):
    async def use(window: Window) -> None:
        await window.open("bank")
        await window.open("docs")
        left = window.shell.views["bank"]
        monkeypatch.setattr(left, "build", lambda: pytest.fail("it was drawn"))
        assert await window.do(left.refresh) == 0

    in_window(use)


def test_a_panel_inside_a_page_draws_what_pkhex_answers(home):
    """The builder and the gift editor ask PKHeX on a thread and draw themselves when it answers, inside their pages."""
    async def use(window: Window) -> None:
        trade, gifts = window.shell.views["trade"], window.shell.views["gifts"]
        await window.click(window.button("Build one"))
        await window.until(lambda: "OT name" in window.texts(trade.builder.root))
        gifts.mode = "custom"
        await window.open("gifts")
        await window.until(lambda: "Species" in window.texts(gifts.editor.root))
        for page, panel in (("gifts", gifts.editor), ("trade", trade.builder)):
            await window.open(page)
            panel.message = "Something new"
            assert await window.do(panel.refresh) > 0 and "Something new" in window.texts()

    in_window(use)


def test_a_click_in_the_bank_sends_its_row_and_the_details(home):
    async def use(window: Window) -> None:
        opened = await window.open("bank")
        rows = window.shell.views["bank"].rows.column
        await window.click(rows.controls[3].content)
        before = list(rows.controls)
        sent = await window.click(rows.controls[5].content)
        assert [n for n, row in enumerate(rows.controls) if row is not before[n]] == [3, 5]
        assert "Mon 54" in window.texts(window.shell.views["bank"].side) and sent < opened / 5

    in_window(use)


def test_a_long_list_adds_its_rows_as_it_is_scrolled(home):
    async def use(window: Window) -> None:
        await window.open("bank")
        rows = window.shell.views["bank"].rows
        first = list(rows.column.controls)
        assert 0 < len(first) < BANKED
        far, near = (SimpleNamespace(extent_after=left, viewport_dimension=700) for left in (5000, 100))
        assert await window.do(lambda: rows._scrolled(far)) == 0 and rows.column.controls == first
        assert await window.do(lambda: rows._scrolled(near)) > 0
        assert len(rows.column.controls) == BANKED and all(a is b for a, b in zip(first, rows.column.controls))

    in_window(use)


def test_a_list_flung_to_its_end_gets_more_rows_than_one_scrolled_gently():
    added = []
    for left in (1300, 0):
        rows = LongRows(SimpleNamespace(page=None), ft.Text)
        rows.show([(n, (str(n),)) for n in range(500)])
        first = len(rows.column.controls)
        rows.column.update = lambda: None
        rows._scrolled(SimpleNamespace(extent_after=left, viewport_dimension=700))
        added.append(len(rows.column.controls) - first)
    assert 0 < added[0] < added[1] < 100


def test_a_page_drawn_again_does_not_look_into_its_rows(home):
    looked = []

    @ft.control
    class Words(ft.Text):
        def before_update(self) -> None:
            looked.append(self.value)

    async def use(window: Window) -> None:
        rows = Rows(Words)

        def show(*words: str) -> None:
            rows.show([(n, (word,)) for n, word in enumerate(words)])

        show("a", "b", "c")
        await window.do(lambda: window.page.add(rows.column))
        show("a", "b", "d")
        for update in (window.page.update, rows.column.update):
            await window.do(update)
        assert looked == ["a", "b", "c", "d"]           # each once, as it was made
        words = rows.column.controls[0].content
        words.value = "a sprite that came"
        assert await window.do(words.update) > 0

    in_window(use)


@pytest.mark.parametrize("platform, listed", [("linux", 1), ("android", 11), ("ios", 11)])
def test_a_finger_finds_the_bank_in_the_gts_box_at_once(home, monkeypatch, platform, listed):
    """A mouse comes over the box before its click and brings the whole list; a finger's tap would only bring it, and
    not open it. There the list is there from the start: the newest, and the one chosen."""
    monkeypatch.setattr(pickbox, "LAZY_FROM", 10)
    monkeypatch.setattr(gts, "NEWEST", 10)

    async def use(window: Window) -> None:
        page, oldest = window.shell.views["gts"], bank.Bank().entries()[-1]
        page.choose(oldest.id)
        await window.open("gts")
        box = next(c for c in window.controls(page.root) if getattr(c, "label", None) == "From the bank")
        assert box.value == oldest.id == box.options[-1].key and len(box.options) == listed

    in_window(use, platform=platform)


def test_a_runs_lines_are_drawn_in_the_log_alone(home, monkeypatch):
    async def use(window: Window) -> None:
        app, file = window.shell.app, SimpleNamespace(write=lambda text: None)
        await window.open("trade")
        monkeypatch.setattr(window.shell.views["trade"], "build", lambda: pytest.fail("the page was drawn"))
        before = window.wire.sent
        for n in range(200):
            app._add_line(file, f"line {n}")
        await window.until(lambda: "line 199" in window.texts())
        assert 0 < window.wire.sent - before < 10_000
        await window.open("docs")                   # no log here
        before = window.wire.sent
        app._add_line(file, "one more")
        await window.until(lambda: not app._due)
        assert window.wire.sent == before

    in_window(use)


def test_a_burst_is_drawn_once(home):
    async def use(window: Window) -> None:
        app, drawn = window.shell.app, []

        def draw() -> None:
            drawn.append(1)
        for bursts in (1, 2):
            for _ in range(50):
                app.soon(draw)
            assert len(drawn) == bursts - 1         # not yet
            await window.until(lambda: not app._due)
            assert len(drawn) == bursts

    in_window(use)


def test_a_sprite_that_failed_comes_with_the_next_one(home, monkeypatch):
    """The network is back: what is on show is fetched again by itself, and nothing else."""
    pictures, asked = {}, []

    def get(key, shiny=False):
        asked.append(key)
        return pictures.get(key)

    monkeypatch.setattr(sprites, "CACHE", SimpleNamespace(online=True, cached=lambda key, shiny=False: None, get=get,
                                                          missing=lambda key, shiny=False: False))
    monkeypatch.setattr(sprite_view, "RETRY_AFTER", ())

    async def use(window: Window) -> None:
        app = window.shell.app
        sprites.CACHE.online = True                             # Settings here turned them off
        here, gone = sprite_view.sprite(app, 1), sprite_view.sprite(app, 2)
        await window.do(lambda: window.page.add(here))
        await window.until(lambda: here.on_click and gone.on_click)
        pictures.update(dict.fromkeys((1, 2, 3), b"a picture"))
        asked.clear()
        await window.do(lambda: window.page.add(sprite_view.sprite(app, 3)))
        await window.until(lambda: isinstance(here.content, ft.Image))
        assert here.on_click is None and asked == [3, 1]

    in_window(use)


def test_a_check_for_updates_that_fails_says_why(home, monkeypatch):
    def check():
        raise OSError("no network")

    monkeypatch.setattr(updating, "check", check)

    async def use(window: Window) -> None:
        window.shell.updates.check()
        for thread in threading.enumerate():        # the window is busy until the check has ended
            if thread.name == "update-check":
                thread.join()
        await window.until(lambda: "GitHub did not answer: no network" in window.texts())

    in_window(use)


def test_the_start_loads_flet_alone_and_then_all_the_pages_use():
    """gui/main.py opens the window before it loads the app, and then loads it whole: a Flet module missing from its list
    would be loaded while the player waits for the page that uses it."""
    loaded = subprocess.run([sys.executable, "-c", """if True:
        import importlib, json, sys
        import gui.main
        start = [name for name in sys.modules if name.startswith(("gui.", "pokeuds"))]
        for name in (*gui.main.MODULES, "flet.messaging.session"):      # the last: Flet's own, before a window connects
            importlib.import_module(name)
        print(json.dumps([start, list(sys.modules)]))"""], cwd=ROOT, capture_output=True, text=True, check=True).stdout
    start, everything = json.loads(loaded)
    assert start == ["gui.main"]
    used = {node.attr for path in (ROOT / "gui").rglob("*.py") for node in ast.walk(ast.parse(path.read_text(encoding="utf-8")))
            if isinstance(node, ast.Attribute) and isinstance(node.value, ast.Name) and node.value.id == "ft"}
    homes = {getattr(getattr(ft, name), "__module__", None) or "" for name in used - {"run_async"}}
    assert {module for module in homes if module.startswith("flet.")} <= set(everything)
