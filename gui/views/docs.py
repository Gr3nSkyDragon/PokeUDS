"""The Docs page, laid out as pokeldn's: the pages on the left (Start here, then the groups docs/nav.toml puts them in)
with a search over every section, and the page on the right. A page is drawn one Markdown block per heading, each
keyed by the heading's GitHub anchor, so a link (``cli.md#trading``) or a search result scrolls to it.

Links between the docs open here; a web address opens in the browser; any other file of the repository (a script, the
README) opens on GitHub. A picture on a line of its own (``![...](assets/...)``) is drawn from the docs folder. The
docs ship inside the app (scripts/build_exe.py, DATA), so the page works offline. The pages are English; the page's
own controls are translated as every page's are.
"""

from __future__ import annotations

import asyncio
import re
import tomllib
from dataclasses import dataclass
from pathlib import Path

import flet as ft

from pokeuds.app import i18n

from .. import theme as t
from ..translate import translate
from .common import View

ROOT = Path(__file__).resolve().parents[2]
DOCS = ROOT / "docs"
NAV = DOCS / "nav.toml"
REPO = "https://github.com/Gr3nSkyDragon/PokeUDS"
# The groups docs/nav.toml puts the pages in, in this order: (key, label) so the labels are translated.
GROUPS = (("use", "Using PokeUDS"), ("games", "The games"), ("dev", "For developers"))
SEARCH_FROM = 2                    # letters typed before the list turns into search results

HEADING = re.compile(r"^ {0,3}(#{1,6})[ \t]+(.+?)[ \t#]*$")
FENCE = re.compile(r"^ {0,3}(```|~~~)")
PICTURE = re.compile(r"^\s*!\[([^\]]*)\]\(([^)\s]+)(?:\s+\"[^\"]*\")?\)\s*$")
LINK = re.compile(r"!?\[([^\]]*)\]\([^)]*\)")


@dataclass
class Page:
    file: str
    title: str
    group: str = ""


@dataclass
class Section:
    file: str
    page: str                      # the page's title in the list
    heading: str
    anchor: str
    text: str                      # plain text, for the search


def table_of_contents() -> tuple[Page, list[Page]]:
    """(Start here, the other pages in order) from docs/nav.toml; a page whose file is missing is left out."""
    try:
        data = tomllib.loads(NAV.read_text(encoding="utf-8"))
    except (OSError, tomllib.TOMLDecodeError):
        data = {}
    start = Page(data.get("start", "guide.md"), "Start here")
    pages = [Page(entry["file"], entry.get("title") or first_heading(entry["file"]), entry.get("group", "use"))
             for entry in data.get("page", []) if (DOCS / entry.get("file", "")).is_file()]
    return start, pages


def read(file: str) -> str:
    try:
        return (DOCS / file).read_text(encoding="utf-8")
    except OSError:
        return f"# {file}\n\nThis page is not in this copy of PokeUDS."


def first_heading(file: str) -> str:
    for _, heading, _ in sections(read(file)):
        if heading:
            return heading
    return file


def anchor(heading: str) -> str:
    """GitHub's anchor for a heading: lower case, punctuation dropped (not - or _), spaces as hyphens."""
    text = LINK.sub(r"\1", heading).strip().lower()
    return re.sub(r"[^\w\- ]", "", text).replace(" ", "-")


def sections(markdown: str) -> list[tuple[str, str, str]]:
    """(anchor, heading, its Markdown) per heading outside fenced code, the text before the first heading under
    ("", ""). A repeated heading takes GitHub's -1, -2 suffixes."""
    found: list[tuple[str, str, str]] = []
    seen: dict[str, int] = {}
    key, heading, lines = "", "", []
    fence = ""
    for line in markdown.splitlines():
        mark = FENCE.match(line)
        if mark and (not fence or mark[1] == fence):
            fence = "" if fence else mark[1]
        elif not fence and (match := HEADING.match(line)):
            found.append((key, heading, "\n".join(lines)))
            heading, base = match[2], anchor(match[2])
            key = f"{base}-{seen[base]}" if base in seen else base
            seen[base] = seen.get(base, 0) + 1
            lines = []
        lines.append(line)
    found.append((key, heading, "\n".join(lines)))
    return [s for s in found if s[2].strip() or s[1]]


def plain(markdown: str) -> str:
    text = LINK.sub(r"\1", markdown)
    text = re.sub(r"(?m)^ {0,3}(#{1,6}|>|[-*+]|\d+\.)[ \t]+|^ {0,3}[-:| ]{3,}$|[`*|]|<[^>]+>", " ", text)
    return " ".join(text.split())


def index(start: Page, pages: list[Page]) -> list[Section]:
    """Every page's sections, in the list's order, as plain text."""
    found = []
    for page in (start, *pages):
        for key, heading, source in sections(read(page.file)):
            body = (source.split("\n", 1)[1] if "\n" in source else "") if key else source     # less its heading
            found.append(Section(page.file, page.title, plain(heading) or page.title, key, plain(body)))
    return found


def search(found: list[Section], query: str, limit: int = 60) -> list[Section]:
    """The sections holding every word; a word in a heading or a page title ranks first."""
    words = query.lower().split()
    scored = []
    for order, s in enumerate(found):
        heading, page, text = s.heading.lower(), s.page.lower(), s.text.lower()
        if words and all(w in heading or w in page or w in text for w in words):
            score = sum(6 * (w in heading) + 3 * (w in page) + min(text.count(w), 5) for w in words)
            scored.append((-score, order, s))
    return [s for *_, s in sorted(scored, key=lambda x: (x[0], x[1]))[:limit]]


def snippet(text: str, words: list[str], width: int = 150) -> list[tuple[str, bool]]:
    """Some text around the first word found, as (part, is a match) runs."""
    lower = text.lower()
    hits = [lower.find(w) for w in words if w in lower]
    start = max(0, min(hits) - width // 3) if hits else 0
    window = text[start:start + width]
    if start:
        window = "..." + window.split(" ", 1)[-1]
    if start + width < len(text):
        window = window.rsplit(" ", 1)[0] + "..."
    if not words:
        return [(window, False)] if window else []
    pattern = re.compile("|".join(re.escape(w) for w in sorted(words, key=len, reverse=True)), re.I)
    runs, cursor = [], 0
    for match in pattern.finditer(window):
        runs += [(window[cursor:match.start()], False), (match[0], True)]
        cursor = match.end()
    return [r for r in runs + [(window[cursor:], False)] if r[0]]


def link_target(url: str, current: str) -> tuple[str, str]:
    """What a link in ``current`` opens: ("web", url), ("doc", "file.md#anchor"), ("here", anchor) or ("repo", url)."""
    if re.match(r"^[a-z][a-z0-9+.-]*:", url, re.I):
        return "web", url
    target, _, fragment = url.partition("#")
    if not target:
        return "here", fragment
    path = (DOCS / Path(current).parent / target).resolve()
    if path.suffix == ".md" and path.parent == DOCS.resolve() and path.is_file():
        return "doc", path.name + (f"#{fragment}" if fragment else "")
    try:
        inside = path.relative_to(ROOT.resolve()).as_posix()
    except ValueError:
        inside = target.lstrip("./")
    return "repo", f"{REPO}/blob/main/{inside}" + (f"#{fragment}" if fragment else "")


class DocsView(View):
    key, label, icon = "docs", "Docs", ft.Icons.MENU_BOOK_OUTLINED

    def __init__(self, app) -> None:
        super().__init__(app)
        self.start, self.pages = table_of_contents()
        self.file = self.start.file
        self.query = ""
        self.found: list[Section] | None = None        # the search index, built on the first search
        self.search_field = ft.TextField(hint_text="Search the docs", prefix_icon=ft.Icons.SEARCH, dense=True,
                                         on_change=self._search, on_submit=self._submit)
        self.nav = ft.ListView(spacing=1, expand=True)
        self.body = ft.Column(spacing=10, horizontal_alignment=ft.CrossAxisAlignment.STRETCH)
        self.reader = ft.ListView([self.body], padding=ft.Padding(32, 24, 32, 32), expand=True)
        self.reading = False                 # a phone (t.compact) shows the list, or the page being read
        self.left = left = ft.Container(ft.Column([
            ft.Row([t.heading("Docs"), ft.Container(expand=True),
                    ft.IconButton(ft.Icons.OPEN_IN_NEW, icon_size=18, tooltip="Open the docs on GitHub",
                                  on_click=lambda e: self.app.open_url(f"{REPO}/tree/main/docs"))],
                   vertical_alignment=ft.CrossAxisAlignment.CENTER),
            self.search_field,
            self.nav,
        ], spacing=8, expand=True), width=280, bgcolor=t.PANEL, border_radius=t.RADIUS, padding=ft.Padding(12, 8, 8, 8),
            border=ft.Border.all(1, t.LINE))
        self.right = right = ft.Container(self.reader, expand=True, bgcolor=t.CARD, border_radius=t.RADIUS,
                             border=ft.Border.all(1, t.LINE))
        self.layout = ft.Row([left, right], spacing=t.GAP, expand=True,
                             vertical_alignment=ft.CrossAxisAlignment.STRETCH)
        self._draw_page()

    # -- layout ---------------------------------------------------------------------------------

    def build(self) -> ft.Control:
        self._draw_nav()
        if t.compact:
            self.reader.padding = ft.Padding(16, 12, 16, 24)
            self.layout.controls = []
            if self.reading:
                return ft.Column([ft.Row([ft.TextButton("All docs", icon=ft.Icons.ARROW_BACK, on_click=self._back),
                                          ft.Text(self.page_title(self.file), color=t.MUTED, expand=True,
                                                  max_lines=1, overflow=ft.TextOverflow.ELLIPSIS)]),
                                  self.right], spacing=4, expand=True)
            self.left.width, self.left.expand = None, True
            self.layout.controls = []            # each pane is in one parent at a time
            return self.left
        self.reader.padding = ft.Padding(32, 24, 32, 32)
        self.left.width, self.left.expand = 280, None
        self.layout.controls = [self.left, self.right]
        return self.layout

    def _back(self, e=None) -> None:
        self.reading = False
        self.refresh()

    def page_title(self, file: str) -> str:
        return next((p.title for p in (self.start, *self.pages) if p.file == file), file)

    def _draw_page(self) -> None:
        controls: list[ft.Control] = []
        for key, _, source in sections(read(self.file)):
            first = True
            for part in self._parts(source):
                if first and key:
                    part.key = ft.ScrollKey(key)
                first = False
                controls.append(part)
        self.body.controls = controls

    def _parts(self, source: str) -> list[ft.Control]:
        """A section's Markdown, with each picture on a line of its own drawn from the docs folder."""
        parts, lines = [], []
        for line in source.splitlines():
            picture = PICTURE.match(line)
            path = (DOCS / Path(self.file).parent / picture[2]).resolve() if picture else None
            if path is not None and path.is_file() and DOCS.resolve() in path.parents:
                if any(x.strip() for x in lines):
                    parts.append(self._markdown("\n".join(lines)))
                lines = []
                parts.append(ft.Container(ft.Image(src=path.read_bytes(), fit=ft.BoxFit.CONTAIN), border_radius=8,
                                          tooltip=picture[1] or None, alignment=ft.Alignment.CENTER_LEFT))
            else:
                lines.append(line)
        if any(x.strip() for x in lines):
            parts.append(self._markdown("\n".join(lines)))
        return parts or [self._markdown(source)]

    def _markdown(self, value: str) -> ft.Markdown:
        return ft.Markdown(
            value, selectable=True, extension_set=ft.MarkdownExtensionSet.GITHUB_WEB,
            code_theme=ft.MarkdownCodeTheme.ATOM_ONE_DARK, on_tap_link=self._link,
            md_style_sheet=ft.MarkdownStyleSheet(
                p_text_style=ft.TextStyle(size=14, color=t.TEXT, height=1.5),
                h1_text_style=ft.TextStyle(size=26, weight=ft.FontWeight.W_600, color=t.TEXT),
                h2_text_style=ft.TextStyle(size=20, weight=ft.FontWeight.W_600, color=t.TEXT),
                h3_text_style=ft.TextStyle(size=16, weight=ft.FontWeight.W_600, color=t.TEXT),
                h4_text_style=ft.TextStyle(size=14, weight=ft.FontWeight.W_600, color=t.TEXT),
                a_text_style=ft.TextStyle(color=t.INFO),
                code_text_style=ft.TextStyle(font_family="monospace", size=12, color=t.TEXT, bgcolor=t.RAISED),
                codeblock_decoration=ft.BoxDecoration(bgcolor=t.BG, border_radius=8),
                codeblock_padding=ft.Padding(12, 10, 12, 10),
                blockquote_decoration=ft.BoxDecoration(bgcolor=t.RAISED, border_radius=8),
                table_head_text_style=ft.TextStyle(size=13, weight=ft.FontWeight.W_600, color=t.TEXT),
                table_body_text_style=ft.TextStyle(size=13, color=t.TEXT),
                table_cells_padding=ft.Padding(8, 6, 8, 6),
                block_spacing=12,
            ))

    def _draw_nav(self) -> None:
        if len(self.query.strip()) >= SEARCH_FROM:
            self.nav.controls = self._results()
            return
        rows = [self._row(self.start.title, self.start.file, bold=True)]
        for group, label in GROUPS:
            pages = [p for p in self.pages if p.group == group]
            if pages:
                rows.append(ft.Container(t.label(i18n.tr(label).upper(), size=11, weight=ft.FontWeight.W_600),
                                         padding=ft.Padding(10, 14, 8, 4)))
                rows += [self._row(p.title, p.file) for p in pages]
        self.nav.controls = rows

    def _row(self, title: str, file: str, bold: bool = False) -> ft.Control:
        active = file == self.file
        return ft.Container(
            ft.Text(title, size=13, color=t.TEXT if active or bold else t.MUTED,
                    weight=ft.FontWeight.W_600 if active or bold else None),
            padding=ft.Padding(10, 7, 8, 7), border_radius=10, bgcolor=t.ACCENT_SOFT if active else None, ink=True,
            on_click=lambda e, f=file: self.open(f))

    def _results(self) -> list[ft.Control]:
        if self.found is None:
            self.found = index(self.start, self.pages)
        words = self.query.lower().split()
        hits = search(self.found, self.query)
        if not hits:
            return [ft.Container(t.label("No page matches."), padding=ft.Padding(10, 12, 8, 8))]
        return [ft.Container(ft.Column([
            ft.Text(s.heading, size=13, color=t.TEXT, weight=ft.FontWeight.W_600, max_lines=2),
            t.label(s.page, size=11),
            *([ft.Text(spans=[ft.TextSpan(part, ft.TextStyle(color=t.INFO if hit else t.MUTED,
                                                             weight=ft.FontWeight.W_600 if hit else None))
                              for part, hit in snippet(s.text, words)], size=12, max_lines=3)] if s.text else []),
        ], spacing=2, tight=True), padding=ft.Padding(10, 8, 8, 8), border_radius=10, ink=True,
            bgcolor=t.ACCENT_SOFT if s.file == self.file else None,
            on_click=lambda e, s=s: self.open(s.file, s.anchor)) for s in hits]

    # -- actions --------------------------------------------------------------------------------

    def open(self, file: str, at: str = "") -> None:
        """Show a page (``file`` in docs/), at the heading whose anchor is ``at``."""
        if file != self.file:
            self.file = file
            self._draw_page()
        if t.compact:                            # a phone: from the list to the page
            self.reading = True
            self.refresh()
        else:
            self._draw_nav()
            self._update(translate(self.layout))
        page = getattr(self.app, "page", None)
        if page is not None:
            page.run_task(self._scroll, at)

    async def _scroll(self, at: str) -> None:
        try:
            if not at:
                await self.reader.scroll_to(offset=0)
                return
            # A key is found only once the new page is laid out, and the first scroll can stop short while the blocks
            # below it are still being measured: a second one settles it.
            for wait in (0.15, 0.5):
                await asyncio.sleep(wait)
                await self.reader.scroll_to(scroll_key=at, duration=200)
        except (RuntimeError, AssertionError):
            pass                                   # the page was left meanwhile

    def _search(self, e) -> None:
        self.query = e.control.value or ""
        self._draw_nav()
        self._update(translate(self.nav))

    def _submit(self, e) -> None:
        hits = search(self.found or [], self.query) if len(self.query.strip()) >= SEARCH_FROM else []
        if hits:
            self.open(hits[0].file, hits[0].anchor)

    def _link(self, e) -> None:
        kind, where = link_target(str(e.data), self.file)
        if kind in {"web", "repo"}:            # a set: a 2-tuple of words reads as (key, label) to the strings tool
            self.app.open_url(where)
        elif kind == "here":
            page = getattr(self.app, "page", None)
            if page is not None:
                page.run_task(self._scroll, where)
        else:
            file, _, at = where.partition("#")
            self.open(file, at)

    @staticmethod
    def _update(control: ft.Control) -> None:
        try:
            control.update()
        except (RuntimeError, AssertionError):
            pass                                   # not on the page
