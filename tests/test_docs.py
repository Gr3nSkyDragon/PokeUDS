"""The Docs page (gui/views/docs.py): its table of contents covers every page, the anchors are GitHub's, every link
between the docs lands, and the page opens, searches and follows links."""

import re
import tomllib

import pytest

from gui.views import docs


def test_every_page_is_in_the_table_of_contents_once():
    """A page added to docs/ must be added to docs/nav.toml too, or the app would never show it."""
    nav = tomllib.loads(docs.NAV.read_text(encoding="utf-8"))
    listed = [nav["start"]] + [p["file"] for p in nav["page"]]
    assert sorted(listed) == sorted(f.name for f in docs.DOCS.glob("*.md")) and len(listed) == len(set(listed))
    groups = {key for key, _ in docs.GROUPS}
    assert all(p["group"] in groups and p["title"] for p in nav["page"])
    start, pages = docs.table_of_contents()
    assert start.file == "guide.md" and len(pages) == len(nav["page"])


def test_anchors_are_githubs():
    source = ("intro\n# The app\ntext\n## USB Wi-Fi adapter (Windows)\n```bash\n# not a heading\n```\n"
              "## `aes_keys.txt` and [keys](x.md)\n## Notes\n## Notes\n")
    found = docs.sections(source)
    assert [k for k, _, _ in found] == ["", "the-app", "usb-wi-fi-adapter-windows", "aes_keystxt-and-keys", "notes",
                                        "notes-1"]
    assert "# not a heading" in found[2][2]                          # a fenced line is not a heading


def test_every_link_between_the_docs_lands():
    anchors = {f.name: {k for k, _, _ in docs.sections(f.read_text(encoding="utf-8"))} for f in docs.DOCS.glob("*.md")}
    broken = []
    for f in docs.DOCS.glob("*.md"):
        for m in re.finditer(r"(?<!!)\[[^\]]*\]\(([^)\s]+)\)", f.read_text(encoding="utf-8")):
            kind, where = docs.link_target(m[1], f.name)
            if kind == "doc":
                name, _, at = where.partition("#")
                if at and at not in anchors[name]:
                    broken.append((f.name, m[1]))
            elif kind == "here" and m[1][1:] not in anchors[f.name]:
                broken.append((f.name, m[1]))
            elif kind == "repo" and not (docs.ROOT / where.split("/blob/main/")[1].split("#")[0]).exists():
                broken.append((f.name, m[1]))
    assert broken == []


def test_links_open_where_they_belong():
    assert docs.link_target("https://example.com/x", "guide.md") == ("web", "https://example.com/x")
    assert docs.link_target("cli.md#trading", "guide.md") == ("doc", "cli.md#trading")
    assert docs.link_target("#updates", "guide.md") == ("here", "updates")
    assert docs.link_target("../README.md", "gui.md") == ("repo", f"{docs.REPO}/blob/main/README.md")
    assert docs.link_target("../pokeuds/app/sprites.py", "gui.md")[1].endswith("/blob/main/pokeuds/app/sprites.py")


def test_the_search_ranks_headings_first():
    start, pages = docs.table_of_contents()
    found = docs.search(docs.index(start, pages), "aes_keys")
    assert found and any(s.file == "guide.md" for s in found)
    assert docs.search(docs.index(start, pages), "zzzz-nothing") == []
    assert docs.snippet("one two three", ["two"]) == [("one ", False), ("two", True), (" three", False)]


def test_the_docs_page_opens_pages_and_follows_links(tmp_path):
    pytest.importorskip("flet")
    import flet as ft

    from gui.app import App
    from pokeuds.app.settings import Settings

    app = App(None, Settings(output=str(tmp_path / "received")))
    opened = []
    app.open_url = opened.append
    view = docs.DocsView(app)
    layout = view.control().content
    assert view.file == "guide.md" and view.body.controls
    assert any(isinstance(c, ft.Markdown) for c in view.body.controls)
    view._link(type("E", (), {"data": "hardware.md#usb-wi-fi-adapter-windows"})())
    assert view.file == "hardware.md" and view.control().content is layout
    assert any(getattr(c, "key", None) == ft.ScrollKey("usb-wi-fi-adapter-windows") for c in view.body.controls)
    view._link(type("E", (), {"data": "https://github.com/Gr3nSkyDragon/PokeUDS/issues"})())
    assert opened == ["https://github.com/Gr3nSkyDragon/PokeUDS/issues"]
    view.open("gui.md")                                              # its screenshot is drawn from docs/assets
    assert any(isinstance(c, ft.Container) and isinstance(c.content, ft.Image) for c in view.body.controls)
    view._search(type("E", (), {"control": type("C", (), {"value": "firmware"})()})())
    assert view.found and len(view.nav.controls) > 1


def test_docs_sit_between_board_and_settings_and_ship_in_the_app():
    pytest.importorskip("flet")
    from gui.shell import BOTTOM, Shell

    assert [cls.key for cls in BOTTOM] == ["plugins", "board", "docs", "settings"]
    shell = Shell.__new__(Shell)
    shell.updates = type("U", (), {"available": lambda self: False})()
    shell.app = type("A", (), {"settings": type("S", (), {"debug": True})()})()
    assert shell.foot_keys() == ["plugins", "board", "docs", "debug", "settings"]
    from scripts import build_exe

    assert ("docs", "docs") in build_exe.DATA
