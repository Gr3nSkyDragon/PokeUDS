"""Write the AltStore source (altstore.json) that lists the iOS app from every published GitHub release.

    python scripts/altstore_source.py -o pages/altstore.json --base-url https://owner.github.io/PokeUDS/

AltStore and SideStore read the source (examples/ios/README.md, AltStore source): a player adds its address once and
is told of each new release. The listing is made again from GitHub's releases every time, so it keeps no state: a
draft is never listed (its files cannot be downloaded), and a deleted release drops out. The newest release's .ipa is
opened to take the bundle ID, the version and the privacy texts from its Info.plist, which AltStore checks the
download against; the run fails if that version is not the tag's.

GH_TOKEN (or GITHUB_TOKEN) is used for GitHub's API when set. --releases and --ipa take a saved release list and a
local .ipa instead, for tests.
"""

import argparse
import io
import json
import os
import plistlib
import re
import sys
import urllib.request
import zipfile
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
IPA = "PokeUDS-ios.ipa"
NOTES_END = "## Which file do I download?"      # docs/releases/downloads.md, added after each release's own notes
APP = {
    "name": "PokeUDS",
    "subtitle": "Local wireless Pokemon trades through an ESP32 board",
    "localizedDescription": (
        "PokeUDS turns an ESP32 board into a second console for the Nintendo 3DS and DS: trade with the retail "
        "Pokemon games and send Mystery Gifts over local wireless. The iPhone app reaches the board over Bluetooth "
        "LE, so the board needs the Bluetooth firmware (2.1-ble), installed once from the desktop app; an ESP32-S2 "
        "has no Bluetooth. Experimental."),
    "tintColor": "#E8534A",                     # gui/theme.py ACCENT
    "category": "utilities",
}


def tag_version(tag: str) -> tuple[int, ...] | None:
    match = re.fullmatch(r"v?(\d+(?:\.\d+)*)", tag)
    return tuple(int(part) for part in match[1].split(".")) if match else None


def fetch(url: str, token: str = "") -> bytes:
    request = urllib.request.Request(url, headers={"User-Agent": "pokeuds-altstore-source"})
    if token and url.startswith("https://api.github.com/"):
        request.add_header("Authorization", f"Bearer {token}")
        request.add_header("Accept", "application/vnd.github+json")
    with urllib.request.urlopen(request, timeout=120) as response:
        return response.read()


def github_releases(repo: str, token: str) -> list[dict]:
    releases, page = [], 1
    while True:
        batch = json.loads(fetch(f"https://api.github.com/repos/{repo}/releases?per_page=100&page={page}", token))
        releases += batch
        if len(batch) < 100:
            return releases
        page += 1


def listed(releases: list[dict]) -> list[tuple[dict, dict]]:
    """(release, its .ipa asset) for each published release that has the iOS app, newest version first."""
    found = []
    for release in releases:
        asset = next((a for a in release.get("assets", []) if a.get("name") == IPA), None)
        if release.get("draft") or asset is None or tag_version(release.get("tag_name", "")) is None:
            continue
        found.append((release, asset))
    return sorted(found, key=lambda pair: tag_version(pair[0]["tag_name"]), reverse=True)


def info_plist(ipa: bytes) -> dict:
    with zipfile.ZipFile(io.BytesIO(ipa)) as z:
        names = [n for n in z.namelist() if re.fullmatch(r"Payload/[^/]+\.app/Info\.plist", n)]
        if len(names) != 1:
            raise SystemExit(f"{IPA}: expected one Payload/*.app/Info.plist, found {names}")
        return plistlib.loads(z.read(names[0]))


def notes(body: str | None) -> str:
    text = (body or "").split(NOTES_END)[0].strip()
    return text or "See the release notes on GitHub."


def source(repo: str, base_url: str, releases: list[dict], ipa: bytes | None) -> dict:
    owner = repo.split("/")[0]
    base_url = base_url.rstrip("/") + "/"
    app = {**APP, "bundleIdentifier": "org.pokeuds.app", "developerName": owner, "iconURL": base_url + "icon.png",
           "versions": [], "appPermissions": {"entitlements": [], "privacy": {}}}
    entries = listed(releases)
    if entries:
        newest, asset = entries[0]
        if ipa is None:
            ipa = fetch(asset["browser_download_url"])
        info = info_plist(ipa)
        version = ".".join(map(str, tag_version(newest["tag_name"])))
        if info.get("CFBundleShortVersionString") != version:
            raise SystemExit(f"{newest['tag_name']}'s {IPA} says version {info.get('CFBundleShortVersionString')!r}, "
                             f"not {version!r}: AltStore would offer it as an update forever")
        app["bundleIdentifier"] = info["CFBundleIdentifier"]
        app["appPermissions"]["privacy"] = {k: v for k, v in sorted(info.items()) if k.endswith("UsageDescription")}
        minimum = info.get("MinimumOSVersion")
        for release, asset in entries:
            version = ".".join(map(str, tag_version(release["tag_name"])))
            entry = {
                # examples/ios/build.py makes CFBundleVersion the same as CFBundleShortVersionString.
                "version": version, "buildVersion": version,
                "date": release.get("published_at") or release.get("created_at"),
                "localizedDescription": notes(release.get("body")),
                "downloadURL": asset["browser_download_url"], "size": asset["size"],
            }
            if minimum:
                entry["minOSVersion"] = minimum
            app["versions"].append(entry)
    return {
        "name": "PokeUDS",
        "subtitle": "The PokeUDS iPhone and iPad app",
        "description": "Every published PokeUDS release that has the iOS app, newest first.",
        "iconURL": base_url + "icon.png",
        "website": f"https://github.com/{repo}",
        "tintColor": APP["tintColor"],
        "featuredApps": [app["bundleIdentifier"]] if app["versions"] else [],
        "apps": [app] if app["versions"] else [],
        "news": [],
    }


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument("-o", "--out", default="altstore.json")
    parser.add_argument("--repo", default=os.environ.get("GITHUB_REPOSITORY", "Gr3nSkyDragon/PokeUDS"))
    parser.add_argument("--base-url", required=True, help="where the source and icon.png are served (GitHub Pages)")
    parser.add_argument("--releases", help="a saved GitHub release list (JSON) in place of GitHub's API")
    parser.add_argument("--ipa", help="the newest release's .ipa in place of downloading it")
    args = parser.parse_args()
    token = os.environ.get("GH_TOKEN") or os.environ.get("GITHUB_TOKEN") or ""
    releases = (json.loads(Path(args.releases).read_text(encoding="utf-8")) if args.releases
                else github_releases(args.repo, token))
    ipa = Path(args.ipa).read_bytes() if args.ipa else None
    body = source(args.repo, args.base_url, releases, ipa)
    out = Path(args.out)
    out.parent.mkdir(parents=True, exist_ok=True)
    out.write_text(json.dumps(body, indent=2, ensure_ascii=False) + "\n", encoding="utf-8")
    versions = [v["version"] for app in body["apps"] for v in app["versions"]]
    print(f"{out}: {', '.join(versions) if versions else 'no published release has the iOS app yet'}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
