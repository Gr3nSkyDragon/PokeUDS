"""Build the website's documentation pages (site/docs/) and its sitemap from the Markdown in docs/.

    python scripts/build_docs.py

Run it after editing one of the pages in PAGES, and commit what it writes: the site is served as it is, with no build
step. tests/test_site_docs.py fails while a page is behind its Markdown. The header and footer are site/404.html's.
A link to another page in PAGES stays on the site; one to any other file of the repository opens on GitHub.
"""

import posixpath
import re
from dataclasses import dataclass
from html import escape
from pathlib import Path

from markdown_it import MarkdownIt
from markdown_it.token import Token

ROOT = Path(__file__).resolve().parents[1]
DOCS, SITE = ROOT / "docs", ROOT / "site"
HOME = "https://pokeuds.com"
REPO = "https://github.com/Gr3nSkyDragon/PokeUDS"


@dataclass(frozen=True)
class Page:
    source: str
    path: str                      # the address; Cloudflare Pages serves /docs/hardware from docs/hardware.html
    label: str                     # in the list of pages
    title: str
    description: str

    @property
    def file(self) -> str:
        return self.path.lstrip("/") + ("index.html" if self.path.endswith("/") else ".html")


PAGES = (
    Page("guide.md", "/docs/", "Setup guide", "Setup guide: install PokeUDS and make a first trade",
         "Install PokeUDS on Windows, Mac, Linux, Android or iPhone, set up an ESP32 board, add your keys, and trade "
         "Pokémon with a real 3DS or DS."),
    Page("hardware.md", "/docs/hardware", "Hardware", "Hardware: ESP32 boards, firmware and keys · PokeUDS",
         "Which ESP32 boards work with PokeUDS, what each one has been tested with, how to install the firmware, and "
         "the experimental USB Wi-Fi adapter."),
    Page("mystery_gift.md", "/docs/mystery-gift", "Mystery Gifts", "Mystery Gifts over local wireless · PokeUDS",
         "How PokeUDS sends Mystery Gifts to Gen 4, 5, 6 and 7 Pokémon games over local wireless, what has been "
         "tested, and how the gift formats work."),
    Page("troubleshooting.md", "/docs/troubleshooting", "Troubleshooting", "Troubleshooting and known issues · PokeUDS",
         "Fixes for PokeUDS problems: a board that is not found, missing keys, DS communication errors and app "
         "warnings, plus the known issues and how to report a new one."),
)
PATHS = {page.source: page.path for page in PAGES}


def anchor(heading: str) -> str:
    """GitHub's anchor for a heading's plain text, as gui/views/docs.py makes it."""
    return re.sub(r"[^\w\- ]", "", heading.strip().lower()).replace(" ", "-")


def address(url: str) -> str:
    """Where a link in docs/ leads on the website."""
    if re.match(r"[a-z][a-z0-9+.-]*:|#", url, re.I):
        return url
    target, hash_, fragment = url.partition("#")
    return PATHS.get(target, f"{REPO}/blob/main/{posixpath.normpath('docs/' + target)}") + hash_ + fragment


def text(inline: Token) -> str:
    return "".join(t.content if t.type in ("text", "code_inline") else " " if t.type == "softbreak" else ""
                   for t in inline.children)


def render(source: str) -> tuple[str, str, list[tuple[str, str]], set[str]]:
    """(the first heading, the rest as HTML, the second-level headings as (anchor, text), the pictures it shows)."""
    md = MarkdownIt("commonmark", {"html": False}).enable("table")
    tokens = md.parse(source)
    title, contents, pictures, seen = "", [], set(), {}
    labels, column, in_head = [], 0, False
    for i, token in enumerate(tokens):
        if token.type == "heading_open":
            words = text(tokens[i + 1])
            key = anchor(words)
            seen[key] = seen.get(key, -1) + 1
            key += f"-{seen[key]}" if seen[key] else ""
            token.attrSet("id", key)
            if token.tag == "h1" and not title:
                title = words
            elif token.tag == "h2":
                contents.append((key, words))
        elif token.type == "table_open":
            # The roles keep it a table to a screen reader where style.css lays it out as cards.
            token.attrs, labels = {"class": "plain", "role": "table"}, []
        elif token.type in ("thead_open", "tbody_open"):
            token.attrSet("role", "rowgroup")
            in_head = token.type == "thead_open"
        elif token.type == "tr_open":
            token.attrSet("role", "row")
            column = 0
        elif token.type == "th_open":
            labels.append(text(tokens[i + 1]))
            token.attrs = {"scope": "col", "role": "columnheader"}
        elif token.type == "td_open":
            if column:
                token.attrs = {"role": "cell", "data-label": labels[column]}
            else:                                      # a row's first cell names it
                token.tag = tokens[i + 2].tag = "th"
                token.attrs = {"scope": "row", "role": "rowheader"}
            column += 1
        for child in token.children or ():
            if child.type == "link_open":
                child.attrSet("href", address(child.attrGet("href")))
            elif child.type == "image" and "://" not in child.attrGet("src"):
                pictures.add(child.attrGet("src"))
                child.attrSet("src", "/docs/" + child.attrGet("src"))
    start = 3 if tokens and tokens[0].tag == "h1" else 0
    html = md.renderer.render(tokens[start:], md.options, {})
    html = html.replace("<table", '<div class="table-scroll"><table').replace("</table>", "</table></div>")
    html = re.sub(r"(<td[^>]*>)(.*?)(</td>)", r"\1<span>\2</span>\3", html, flags=re.S)
    return title, html.replace("<pre>", '<pre tabindex="0">'), contents, pictures


def build(page: Page, shell: str) -> tuple[str, set[str]]:
    title, body, contents, pictures = render((DOCS / page.source).read_text(encoding="utf-8"))
    head, rest = shell.split("</head>")
    head = re.sub(r"<title>.*?</title>\n<meta name=\"robots\"[^>]*>", lambda _: f"""<title>{escape(page.title)}</title>
<meta name="description" content="{escape(page.description)}">
<link rel="canonical" href="{HOME}{page.path}">
<meta property="og:type" content="article">
<meta property="og:site_name" content="PokeUDS">
<meta property="og:title" content="{escape(page.title)}">
<meta property="og:description" content="{escape(page.description)}">
<meta property="og:url" content="{HOME}{page.path}">
<meta property="og:image" content="{HOME}/assets/og.png">
<meta name="twitter:card" content="summary_large_image">""", head)
    head = head.replace("<!DOCTYPE html>", f"<!DOCTYPE html>\n<!-- Generated from docs/{page.source} by "
                        "scripts/build_docs.py: edit that file, not this one. -->")
    pages = "\n".join(f'      <a href="{p.path}"{" aria-current=" + chr(34) + "page" + chr(34) if p == page else ""}>'
                      f"{escape(p.label)}</a>" for p in PAGES)
    toc = "\n".join(f'      <li><a href="#{key}">{escape(words)}</a></li>' for key, words in contents)
    main = f"""<main id="main" tabindex="-1" class="wrap docs">
  <nav class="docs-nav" aria-label="Documentation">
{pages}
      <a href="{REPO}/tree/main/docs">More on GitHub</a>
  </nav>
  <article class="doc">
    <h1>{escape(title)}</h1>
    <details class="toc">
      <summary>On this page</summary>
      <ul>
{toc}
      </ul>
    </details>
{body}
    <p class="aside">Something wrong on this page? <a href="{REPO}/blob/main/docs/{page.source}">See its source on GitHub</a>.</p>
  </article>
</main>"""
    rest = re.sub(r"<main.*</main>", lambda _: main, rest, flags=re.S)
    return head + "</head>" + rest, pictures


def outputs() -> dict[str, bytes]:
    """Every generated file, by its path in site/."""
    shell = (SITE / "404.html").read_text(encoding="utf-8")
    files = {}
    for page in PAGES:
        html, pictures = build(page, shell)
        files[page.file] = html.encode()
        for picture in pictures:
            files[f"docs/{picture}"] = (DOCS / picture).read_bytes()
    urls = "".join(f"  <url><loc>{HOME}{path}</loc></url>\n" for path in ("/", *PATHS.values()))
    files["sitemap.xml"] = ('<?xml version="1.0" encoding="UTF-8"?>\n<urlset xmlns="http://www.sitemaps.org/schemas/'
                            f'sitemap/0.9">\n{urls}</urlset>\n').encode()
    return files


def main() -> None:
    for name, data in outputs().items():
        target = SITE / name
        target.parent.mkdir(parents=True, exist_ok=True)
        target.write_bytes(data)
        print(f"site/{name}")


if __name__ == "__main__":
    main()
