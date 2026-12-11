"""scripts/altstore_source.py: the AltStore source made from GitHub's release list and the newest .ipa."""

import io
import json
import plistlib
import sys
import zipfile
from pathlib import Path

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "scripts"))

import altstore_source  # noqa: E402

PRIVACY = "PokeUDS reaches its ESP32 board over Bluetooth."


def ipa(version: str) -> bytes:
    info = {"CFBundleIdentifier": "org.pokeuds.app", "CFBundleShortVersionString": version,
            "CFBundleVersion": version, "MinimumOSVersion": "15.0", "NSBluetoothAlwaysUsageDescription": PRIVACY,
            "NSAppTransportSecurity": {"NSAllowsLocalNetworking": True}}
    data = io.BytesIO()
    with zipfile.ZipFile(data, "w") as z:
        z.writestr("Payload/PokeUDS.app/Info.plist", plistlib.dumps(info))
        z.writestr("Payload/PokeUDS.app/PokeUDS", b"")
    return data.getvalue()


def release(tag: str, draft: bool = False, ios: bool = True) -> dict:
    assets = [{"name": "PokeUDS-windows.zip", "size": 1, "browser_download_url": f"https://x/{tag}/win.zip"}]
    if ios:
        assets.append({"name": "PokeUDS-ios.ipa", "size": 1234,
                       "browser_download_url": f"https://github.com/o/r/releases/download/{tag}/PokeUDS-ios.ipa"})
    return {"tag_name": tag, "draft": draft, "published_at": None if draft else "2026-12-11T10:00:00Z",
            "created_at": "2026-12-11T09:00:00Z", "assets": assets,
            "body": f"Notes for {tag}.\n\n## Which file do I download?\n\n| table |"}


def test_published_releases_with_the_app_newest_first():
    releases = [release("v0.2.9", ios=False), release("v0.2.10"), release("v0.2.11", draft=True), release("v0.2.2")]
    body = altstore_source.source("o/r", "https://o.github.io/r", releases, ipa("0.2.10"))
    (app,) = body["apps"]
    assert [v["version"] for v in app["versions"]] == ["0.2.10", "0.2.2"]    # numeric order, no draft, no ipa-less
    newest = app["versions"][0]
    assert newest == {"version": "0.2.10", "buildVersion": "0.2.10", "date": "2026-12-11T10:00:00Z",
                      "localizedDescription": "Notes for v0.2.10.", "size": 1234, "minOSVersion": "15.0",
                      "downloadURL": "https://github.com/o/r/releases/download/v0.2.10/PokeUDS-ios.ipa"}
    assert app["bundleIdentifier"] == "org.pokeuds.app" and body["featuredApps"] == ["org.pokeuds.app"]
    assert app["appPermissions"] == {"entitlements": [], "privacy": {"NSBluetoothAlwaysUsageDescription": PRIVACY}}
    assert app["iconURL"] == "https://o.github.io/r/icon.png" and app["developerName"] == "o"
    json.dumps(body)


def test_the_newest_ipa_must_carry_the_tags_version():
    with pytest.raises(SystemExit, match="0.2.9"):
        altstore_source.source("o/r", "https://o.github.io/r/", [release("v0.2.10")], ipa("0.2.9"))


def test_no_release_with_the_app_yet_lists_nothing():
    body = altstore_source.source("o/r", "https://o.github.io/r/", [release("v0.2.9", ios=False)], None)
    assert body["apps"] == [] and body["featuredApps"] == []


def test_the_ios_build_keeps_both_versions_the_same():
    """The source gives buildVersion = version, which holds only while build.py sets both from __version__."""
    text = (Path(__file__).resolve().parents[1] / "examples" / "ios" / "build.py").read_text(encoding="utf-8")
    assert '"CFBundleVersion": version' in text and '"CFBundleShortVersionString": version' in text
