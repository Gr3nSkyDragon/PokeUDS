"""scripts/site_release.py: the website's static version, date and download links."""

import datetime
import re
import sys
from pathlib import Path

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "scripts"))

import site_release  # noqa: E402


@pytest.fixture
def page(tmp_path, monkeypatch):
    copy = tmp_path / "index.html"
    copy.write_text(site_release.PAGE.read_text(encoding="utf-8"), encoding="utf-8")
    monkeypatch.setattr(site_release, "PAGE", copy)
    return copy


def test_every_version_date_and_link_is_updated(page, monkeypatch):
    asked = []
    monkeypatch.setattr(site_release, "missing", lambda urls: asked.extend(urls) or [])
    assert site_release.main(["v9.8.7", "2031-02-03"]) == 0
    html = page.read_text(encoding="utf-8")
    assert set(re.findall(r"releases/download/v([^/]+)/", html)) == {"9.8.7"}
    assert "data-version>Version 9.8.7<" in html
    assert "data-version-short>9.8.7<" in html
    assert "data-date>February 3, 2031<" in html
    assert {url.rsplit("/", 1)[1] for url in asked} == {
        "PokeUDS-windows.zip", "PokeUDS-macos-arm64.zip", "PokeUDS-macos-x64.zip", "PokeUDS-android-arm64.apk",
        "PokeUDS-ios.ipa"}


def test_a_release_with_a_missing_file_writes_nothing(page, monkeypatch):
    before = page.read_text(encoding="utf-8")
    monkeypatch.setattr(site_release, "missing", lambda urls: urls[:1])
    assert site_release.main(["9.8.7", "2031-02-03"]) == 1
    assert page.read_text(encoding="utf-8") == before


def test_a_page_without_one_of_them_is_an_error():
    with pytest.raises(ValueError):
        site_release.update("<p>no version here</p>", "1.0.0", datetime.date(2031, 2, 3))
