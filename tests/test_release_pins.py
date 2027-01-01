"""What a release is built from (docs/release.md): exact packages and exact GitHub Actions."""

import re
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]


def _lines(name: str) -> list[str]:
    return [line.split("#")[0].strip() for line in (ROOT / name).read_text(encoding="utf-8").splitlines()]


def test_the_release_list_has_what_the_app_asks_for():
    locked = dict(re.findall(r"^([a-z0-9-]+)==([^\s;\\]+)", "\n".join(_lines("requirements-release.txt")), re.M))
    for name in ("requirements.txt", "requirements-gui.txt", "requirements-build.txt"):
        for line in _lines(name):
            if not line or line.startswith("-r"):
                continue
            package, pin = re.fullmatch(r"([A-Za-z0-9-]+)(?:\[\w+\])?(?:==(\S+)|>=\S+)?", line).groups()
            assert package in locked, f"{package} ({name}) is not in requirements-release.txt: docs/release.md"
            assert pin in (None, locked[package]), f"requirements-release.txt has {package} {locked[package]}, {name} {pin}"


def test_the_workflows_name_actions_by_commit():
    for workflow in (ROOT / ".github" / "workflows").glob("*.yml"):
        for action in re.findall(r"uses: (\S+)", workflow.read_text(encoding="utf-8")):
            assert re.fullmatch(r"[\w./-]+@[0-9a-f]{40}", action), f"{workflow.name}: {action}"
