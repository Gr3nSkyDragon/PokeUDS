"""The phone apps pin their packages by hand (examples/ios/build.py, examples/android/build.gradle): every package Flet
needs at run time must be in both, or the interface never starts (0.3.0's iOS app showed an empty page without msgpack)."""

import ast
import importlib.metadata
import re
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[1]
STAND_INS = {"fastapi"}            # examples/android/src/python/fastapi: pydantic-core has no phone build


def _name(spec: str) -> str:
    return re.split(r"[=<>!~;\[ ]", spec.strip(), maxsplit=1)[0].lower().replace("_", "-")


def _needed(package: str, seen: set[str]) -> set[str]:
    """``package`` and what it needs at run time on a phone (no extras, no Windows-only or Emscripten-only ones)."""
    package = _name(package)
    if package in seen or package in STAND_INS:
        return seen
    seen.add(package)
    for req in importlib.metadata.requires(package) or []:
        if "extra ==" in req or 'sys_platform == "win32"' in req or 'platform_system == "Emscripten"' in req \
                or "python_version <" in req:
            continue
        _needed(req, seen)
    return seen


def _ios() -> set[str]:
    tree = ast.parse((ROOT / "examples/ios/build.py").read_text(encoding="utf-8"))
    values = {t.id: node.value for node in tree.body if isinstance(node, ast.Assign) for t in node.targets
              if isinstance(t, ast.Name)}
    specs = list(ast.literal_eval(values["PACKAGES"])) + [ast.literal_eval(values["CRYPTO"])]
    specs += [spec for spec, _ in ast.literal_eval(values["LOCAL"])]
    return {_name(s) for s in specs}


def _android() -> set[str]:
    text = (ROOT / "examples/android/build.gradle").read_text(encoding="utf-8")
    found = set()
    for spec in re.findall(r"install '([^']+)'", text):
        found.add(_name(spec.rsplit("/", 1)[-1].split("-")[0] if spec.endswith(".whl") else spec))
    return found


@pytest.mark.parametrize("app", ["ios", "android"])
def test_every_package_flet_needs_is_in_the_phone_app(app):
    pytest.importorskip("flet_web")
    needed = _needed("flet-web", set()) - {"uvloop", "httptools", "watchfiles", "python-dotenv", "pyyaml",
                                           "colorama"}       # uvicorn[standard]'s speedups: uvicorn runs without
    have = _ios() if app == "ios" else _android()
    assert needed - have == set(), f"{app} lacks {sorted(needed - have)}"
