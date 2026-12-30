"""The website's documentation pages (scripts/build_docs.py): they match their Markdown, and their links land."""

import re

from gui.views import docs
from scripts import build_docs

IDS = re.compile(r'\bid="([^"]+)"')


def built():
    return {name: data.decode() for name, data in build_docs.outputs().items() if name.endswith(".html")}


def test_the_pages_are_up_to_date():
    stale = [name for name, data in build_docs.outputs().items()
             if not (build_docs.SITE / name).is_file()
             or (build_docs.SITE / name).read_bytes().replace(b"\r\n", b"\n") != data.replace(b"\r\n", b"\n")]
    assert stale == [], "run python scripts/build_docs.py and commit site/"


def test_every_page_has_its_own_title_description_and_address():
    for what in ("<title>[^<]+", 'name="description" content="[^"]+', 'rel="canonical" href="[^"]+'):
        assert len({re.search(what, html)[0] for html in built().values()}) == len(build_docs.PAGES)
    assert all("noindex" not in html and html.count("<h1") == 1 for html in built().values())


def test_links_between_the_pages_land():
    pages = {page.path: built()[page.file] for page in build_docs.PAGES}
    home = (build_docs.SITE / "index.html").read_text(encoding="utf-8")
    broken = []
    for path, html in {**pages, "/": home}.items():
        for url in re.findall(r'href="((?:/docs|#)[^"]*)"', html):
            where, _, at = url.partition("#")
            target = pages.get(where) if where else html
            if target is None or at and at not in IDS.findall(target):
                broken.append((path, url))
    assert broken == []


def test_the_anchors_are_the_apps():
    for page in build_docs.PAGES:
        found = {key for key, _, _ in docs.sections((docs.DOCS / page.source).read_text(encoding="utf-8")) if key}
        first = next(key for key, _, _ in docs.sections((docs.DOCS / page.source).read_text(encoding="utf-8")) if key)
        assert found - {first} <= set(IDS.findall(built()[page.file]))


def test_other_files_open_on_github():
    assert build_docs.address("hardware.md#keys") == "/docs/hardware#keys"
    assert build_docs.address("gui.md#phones") == f"{build_docs.REPO}/blob/main/docs/gui.md#phones"
    assert build_docs.address("../examples/ios/README.md") == f"{build_docs.REPO}/blob/main/examples/ios/README.md"
    assert build_docs.address("#keys") == "#keys"
