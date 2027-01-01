"""The interface served to a browser (gui/main.py web_server), as the Android and iOS apps run it: it has no login, so
only this machine reaches it, and only by its secret path."""

import asyncio
import os
import re
import socket
import subprocess
import sys
import time
import urllib.error
import urllib.request
from pathlib import Path

import pytest

pytest.importorskip("flet_web")

from gui import main  # noqa: E402

ROOT = Path(__file__).resolve().parents[1]
TOKEN = "a-secret-path-for-the-tests"


def test_it_listens_on_this_machine_only_under_a_new_secret_path(monkeypatch):
    for name in ("POKEUDS_GUI_HOST", "POKEUDS_GUI_TOKEN"):
        monkeypatch.delenv(name, raising=False)
    first, second = main.web_server(1), main.web_server(1)
    assert first["host"] == "127.0.0.1"
    assert first["name"] != second["name"] and re.fullmatch(r"[A-Za-z0-9_-]{32}", first["name"])


def test_the_host_and_the_path_can_be_given(monkeypatch):
    monkeypatch.setenv("POKEUDS_GUI_HOST", "0.0.0.0")
    monkeypatch.setenv("POKEUDS_GUI_TOKEN", TOKEN)
    how = main.web_server(1)
    assert (how["host"], how["name"]) == ("0.0.0.0", TOKEN)
    for bad in ("short", "a/path/with/slashes/in/it"):
        monkeypatch.setenv("POKEUDS_GUI_TOKEN", bad)
        with pytest.raises(ValueError):
            main.web_server(1)


def _status(url: str) -> int:
    try:
        with urllib.request.urlopen(url, timeout=5) as reply:
            return reply.status
    except urllib.error.HTTPError as error:
        return error.code


async def _socket_opens(url: str) -> bool:
    websockets = pytest.importorskip("websockets")
    try:
        async with websockets.connect(url, proxy=None, open_timeout=5):
            return True
    except websockets.exceptions.InvalidStatus:
        return False


def test_only_the_secret_path_answers(tmp_path, monkeypatch):
    monkeypatch.setenv("NO_PROXY", "127.0.0.1")
    with socket.socket() as free:
        free.bind(("127.0.0.1", 0))
        port = free.getsockname()[1]
    env = {**os.environ, "POKEUDS_GUI_WEB": str(port), "POKEUDS_GUI_TOKEN": TOKEN, "POKEUDS_DATA": str(tmp_path / "data"),
           "FLET_FORCE_WEB_SERVER": "true"}        # opens no browser
    env.pop("POKEUDS_GUI_HOST", None)
    server = subprocess.Popen([sys.executable, "-m", "gui"], cwd=ROOT, env=env)
    try:
        at = f"127.0.0.1:{port}"
        for _ in range(150):
            try:
                if _status(f"http://{at}/{TOKEN}/") == 200:
                    break
            except OSError:
                time.sleep(0.2)
        else:
            pytest.fail("the interface did not start")
        assert [_status(f"http://{at}{path}") for path in ("/", "/ws", "/index.html", "/wrong-path/")] == [404] * 4
        assert asyncio.run(_socket_opens(f"ws://{at}/{TOKEN}/ws"))
        assert not asyncio.run(_socket_opens(f"ws://{at}/ws"))
    finally:
        server.kill()
        server.wait(20)
