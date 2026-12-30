"""Write a published release's version, date and download links into the website (site/index.html).

    python scripts/site_release.py 0.3.8 2026-12-26

site/main.js shows visitors the newest release by itself; what this writes is what crawlers see, and visitors whose
request to GitHub fails. Run it after publishing the release (docs/release.md): a draft's files cannot be downloaded,
so every linked file is asked for first, and nothing is written when one is missing. The date is the day the release
was published, in UTC.
"""

import argparse
import datetime
import re
import sys
import urllib.error
import urllib.request
from pathlib import Path

PAGE = Path(__file__).resolve().parents[1] / "site" / "index.html"
DOWNLOAD = r"https://github\.com/Gr3nSkyDragon/PokeUDS/releases/download/"


def update(html: str, version: str, date: datetime.date) -> str:
    """The page with every version, date and download link set; ValueError if one of them is not in it."""
    day = f"{date:%B} {date.day}, {date.year}"
    for pattern, value in (
        (rf"({DOWNLOAD}v)[^/\"]+", version),
        (r"(data-version>Version )[^<]+", version),
        (r"(data-version-short>)[^<]+", version),
        (r"(data-date>)[^<]+", day),
    ):
        html, count = re.subn(pattern, lambda m, value=value: m[1] + value, html)
        if not count:
            raise ValueError(f"nothing in the page matches {pattern}")
    return html


def links(html: str) -> list[str]:
    return sorted(set(re.findall(DOWNLOAD + r"[^\"]+", html)))


def missing(urls: list[str]) -> list[str]:
    """The links that do not answer, each with why."""
    failed = []
    for url in urls:
        # A GET, closed before its body is read: GitHub's file storage refuses HEAD.
        request = urllib.request.Request(url, headers={"User-Agent": "pokeuds-site-release"})
        try:
            urllib.request.urlopen(request, timeout=30).close()
        except urllib.error.URLError as error:
            failed.append(f"{url}: {error}")
    return failed


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="Point the website's static HTML at a published release.")
    parser.add_argument("version", type=lambda text: text.removeprefix("v"), help="the release, such as 0.3.8")
    parser.add_argument("date", type=datetime.date.fromisoformat, help="the day it was published (UTC), YYYY-MM-DD")
    args = parser.parse_args(argv)
    if not re.fullmatch(r"\d+(\.\d+)+", args.version):
        parser.error(f"not a version: {args.version}")
    html = update(PAGE.read_text(encoding="utf-8"), args.version, args.date)
    failed = missing(links(html))
    if failed:
        print("Nothing written. Is the release published? These files are missing:", *failed, sep="\n  ",
              file=sys.stderr)
        return 1
    PAGE.write_text(html, encoding="utf-8", newline="\n")
    print(f"{PAGE.name}: version {args.version}, {args.date}, {len(links(html))} files checked")
    return 0


if __name__ == "__main__":
    sys.exit(main())
