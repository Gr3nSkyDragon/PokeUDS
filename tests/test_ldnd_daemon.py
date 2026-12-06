"""Starting ldnd.exe for the USB Wi-Fi adapter: finding it and the firmware, its command line, the process, the app's
start before a run, and the Plugins page's Radio section."""

import sys
import threading
import time
from types import SimpleNamespace

import pytest

from pokeuds.app import update
from pokeuds.app.settings import Settings
from pokeuds.radio import ldnd, ldnd_daemon as ld


def _folder(tmp_path, nested=False):
    folder = tmp_path / "plugins"
    (folder / "ldnd.exe").parent.mkdir(parents=True)
    (folder / "ldnd.exe").write_bytes(b"MZ")
    old = folder / "linux-firmware-20250101"
    old.mkdir()
    (old / "WHENCE").write_text("x")
    new = folder / "linux-firmware-20260810"
    root = new / "linux-firmware-20260810" if nested else new
    root.mkdir(parents=True)
    (root / "WHENCE").write_text("x")
    return folder, root


@pytest.mark.parametrize("nested", [False, True])
def test_the_plugins_folder_is_searched(tmp_path, nested):
    folder, root = _folder(tmp_path, nested)
    assert ld.find_exe(folder) == folder / "ldnd.exe"
    assert ld.find_firmware(folder) == root                  # the newest, looked into once when unzipped twice
    assert ld.packed_firmware(folder) is None
    (folder / "linux-firmware-20261201.zip").write_bytes(b"PK")
    assert ld.packed_firmware(folder).name == "linux-firmware-20261201.zip"
    empty = tmp_path / "empty"
    empty.mkdir()
    assert ld.find_exe(empty) is None and ld.find_firmware(empty) is None
    (empty / "ldnd (1).exe").write_bytes(b"MZ")
    assert ld.find_exe(empty).name == "ldnd (1).exe"


def test_usb_ids():
    assert ld.normal_usb_id(" 0bda:b812 ") == "0BDA:B812"
    for bad in ("", "0BDA", "0BDA:B81", "USB\\VID_0BDA&PID_B812", "0BDA-B812"):
        assert ld.normal_usb_id(bad) == ""


def test_setup_follows_the_folder_and_the_settings_win(tmp_path, monkeypatch):
    folder, root = _folder(tmp_path)
    monkeypatch.setattr(ld, "folder", lambda: folder)
    s = Settings(ldnd_usb="0bda:b812")
    setup = ld.Setup.of(s)
    assert setup.exe == folder / "ldnd.exe" and setup.exe_from_folder
    assert setup.firmware == root and setup.firmware_from_folder
    assert setup.usb == "0BDA:B812"
    if sys.platform == "win32":
        assert setup.problems() == []
    # As the gist runs it: the firmware by its name, from the folder that holds it; the default pipe needs no --socket.
    assert setup.command() == [str(folder / "ldnd.exe"), "--usb", "0BDA:B812", "--firmware", root.name]
    assert setup.cwd() == str(folder)
    setup.pipe = r"\\.\pipe\other"
    assert setup.command()[-2:] == ["--socket", r"\\.\pipe\other"]

    chosen = tmp_path / "elsewhere" / "fw"
    chosen.mkdir(parents=True)
    s.ldnd_firmware, s.ldnd_exe, s.ldnd_usb = str(chosen), str(tmp_path / "missing.exe"), "nope"
    setup = ld.Setup.of(s)
    assert setup.firmware == chosen and not setup.firmware_from_folder and not setup.exe_from_folder
    problems = " | ".join(setup.problems())
    assert "missing.exe" in problems and "WHENCE" in problems and "no USB id" in problems
    s.radio, s.port = "ldnd", r"\\.\pipe\mine"
    assert ld.Setup.of(s).pipe == r"\\.\pipe\mine"


def test_an_update_keeps_the_plugins_folder(tmp_path):
    import zipfile

    archive = tmp_path / "bad.zip"
    with zipfile.ZipFile(archive, "w") as z:
        z.writestr("PokeUDS/PokeUDS.exe", b"")
        z.writestr("PokeUDS/plugins/ldnd.exe", b"")
    with pytest.raises(OSError, match="plugins"):
        update.unpack(archive, tmp_path / "out")
    assert "plugins" in update.KEEP


def test_the_pipe_is_waited_for(tmp_path):
    late = tmp_path / "pipe"
    with pytest.raises(FileNotFoundError, match="ldnd.exe is not running"):
        ldnd._open_pipe(str(late), 0.0)
    threading.Timer(0.3, lambda: late.write_bytes(b"")).start()
    started = time.monotonic()
    ldnd._open_pipe(str(late), 5.0).close()
    assert 0.2 < time.monotonic() - started < 4.0


def _fake(tmp_path, body: str):
    script = tmp_path / "fake_ldnd.py"
    script.write_text(body)
    return SimpleNamespace(problems=lambda: [], command=lambda: [sys.executable, "-u", str(script)],
                           cwd=lambda: str(tmp_path), pipe=r"\\.\pipe\pokeuds-test-none")


def test_the_daemon_keeps_its_output_and_exit(tmp_path):
    seen: list[str] = []
    daemon = ld.Daemon(log_path=tmp_path / "logs" / "ldnd.log", on_line=seen.append)
    assert daemon.state() == "off"
    daemon.start(_fake(tmp_path, "import sys\nprint('Backend initialised')\nprint('Usb open err', file=sys.stderr)\n"
                                 "sys.exit(1)\n"))
    assert not daemon.wait_ready(5.0)
    for _ in range(100):
        if daemon.exit_code is not None:
            break
        time.sleep(0.05)
    assert daemon.state() == "exited" and daemon.exit_code == 1
    assert "Usb open err" in daemon.lines and seen[-1] == "(ldnd.exe exited with code 1)"
    assert "Backend initialised" in (tmp_path / "logs" / "ldnd.log").read_text(encoding="utf-8")

    daemon.start(_fake(tmp_path, "import time\nprint('up')\ntime.sleep(60)\n"))
    assert daemon.running() and daemon.state() == "starting"      # no pipe yet
    daemon.stop()
    assert not daemon.running() and daemon.state() == "off"


def test_a_problem_stops_the_daemon_starting():
    with pytest.raises(ValueError, match="no USB id"):
        ld.Daemon().start(ld.Setup(None, None, ""))


def test_the_app_starts_ldnd_for_a_run_on_the_adapter(tmp_path, monkeypatch):
    pytest.importorskip("flet")
    from gui.app import App

    monkeypatch.setenv("POKEUDS_DATA", str(tmp_path / "data"))
    app = App(None, Settings(radio="ldnd", ldnd_usb="0BDA:B812"))
    started = []
    monkeypatch.setattr(app.ldnd, "start", lambda setup: started.append(setup))
    monkeypatch.setattr(ld, "pipe_exists", lambda pipe=ldnd.DEFAULT_PIPE: False)

    env, line = app.start_ldnd(["probe", "--radio", "ldnd"])
    assert env == {ldnd.WAIT_ENV: str(ld.START_WAIT)} and "Started ldnd.exe" in line
    assert started[-1].pipe == ldnd.DEFAULT_PIPE and started[-1].usb == "0BDA:B812"
    app.start_ldnd(["trade", "--radio=ldnd:\\\\.\\pipe\\x"])
    assert started[-1].pipe == r"\\.\pipe\x"
    assert app.start_ldnd(["probe", "--radio", "esp32"]) == (None, "")
    assert app.start_ldnd(["analyze", "x.pcap"]) == (None, "")

    monkeypatch.setattr(ld, "pipe_exists", lambda pipe=ldnd.DEFAULT_PIPE: True)
    assert app.start_ldnd(["probe", "--radio", "ldnd"]) == (None, "")    # running already: used as it is
    monkeypatch.setattr(ld, "pipe_exists", lambda pipe=ldnd.DEFAULT_PIPE: False)
    app.settings.ldnd_start = False
    assert app.start_ldnd(["probe", "--radio", "ldnd"]) == (None, "")
    app.settings.ldnd_start = True

    def refuse(setup):
        raise ValueError("no ldnd.exe")
    monkeypatch.setattr(app.ldnd, "start", refuse)
    assert app.start_ldnd(["probe", "--radio", "ldnd"]) == (None, "Could not start ldnd.exe: no ldnd.exe")


def test_the_plugins_page_shows_the_radio_section(tmp_path, monkeypatch):
    pytest.importorskip("flet")
    from gui.app import App
    from gui.views.plugins import PluginsView

    monkeypatch.setenv("POKEUDS_DATA", str(tmp_path / "data"))
    folder, root = _folder(tmp_path)
    monkeypatch.setattr(ld, "folder", lambda: folder)
    devices = [ld.UsbDevice("0BDA:B812", "802.11ac NIC", "WinUSB", False),
               ld.UsbDevice("0E8D:7610", "MediaTek Wi-Fi", "mt7610u", True)]
    monkeypatch.setattr(ld, "usb_devices", lambda: devices)
    app = App(None, Settings())
    view = PluginsView(app)
    view.control()                                   # looks for adapters (inline: no page)
    assert view.radio.devices == devices
    view.radio._pick_usb(SimpleNamespace(control=SimpleNamespace(value="0E8D:7610")))
    assert app.settings.ldnd_usb == "0E8D:7610"
    view.radio._typed_usb(SimpleNamespace(control=SimpleNamespace(value="junk")))
    assert app.settings.ldnd_usb == "0E8D:7610" and "not a USB ID" in view.radio.message
    view.radio._typed_path("ldnd_firmware", SimpleNamespace(control=SimpleNamespace(value=str(root))))
    assert app.settings.ldnd_firmware == ""          # the folder's own stays followed
    view.radio._use(SimpleNamespace(control=SimpleNamespace(value=True)))
    assert app.settings.radio == "ldnd" and app.settings.port == ""
    view.radio._use(SimpleNamespace(control=SimpleNamespace(value=False)))       # and back to the board
    assert app.settings.radio == "esp32"
    view.radio._use(SimpleNamespace(control=SimpleNamespace(value=True)))
    view.radio.show_output = True
    import flet as ft

    def rows(control):
        if isinstance(control, ft.Row):
            yield control
        for name in ("content", "controls"):
            child = getattr(control, name, None)
            for c in (child if isinstance(child, list) else [child] if child is not None else []):
                if isinstance(c, ft.Control):
                    yield from rows(c)

    # Flutter cannot lay out a stretching control in a wrapping row: the whole section became a gray error box.
    for row in rows(view.radio.control()):
        assert not (row.wrap and any(getattr(c, "expand", False) for c in row.controls))


def test_stop_says_so(tmp_path):
    seen: list[str] = []
    daemon = ld.Daemon(on_line=seen.append)
    daemon.start(_fake(tmp_path, "import time\nprint('up', flush=True)\ntime.sleep(60)\n"))
    daemon.stop()
    assert seen[-1] == "(ldnd.exe stopped)" and daemon.state() == "off"
    daemon.stop()                                    # nothing running: nothing said
    assert seen.count("(ldnd.exe stopped)") == 1


@pytest.mark.skipif(sys.platform != "win32", reason="a Windows job object")
def test_ldnd_ends_with_the_app_however_the_app_ends(tmp_path):
    """The app killed outright (no close hook) takes its ldnd.exe with it: no ldnd left holding the adapter."""
    import subprocess

    sleeper = tmp_path / "sleeper.py"
    sleeper.write_text("import time\ntime.sleep(60)\n")
    app = tmp_path / "app.py"
    app.write_text(
        "import sys, time\nfrom types import SimpleNamespace\nfrom pokeuds.radio import ldnd_daemon as ld\n"
        f"setup = SimpleNamespace(problems=lambda: [], command=lambda: [sys.executable, {str(sleeper)!r}],\n"
        f"                        cwd=lambda: {str(tmp_path)!r}, pipe='x')\n"
        "d = ld.Daemon()\nd.start(setup)\nprint(d.proc.pid, flush=True)\ntime.sleep(60)\n")
    import os

    parent = subprocess.Popen([sys.executable, str(app)], stdout=subprocess.PIPE, text=True, cwd=str(ld.ROOT),
                              env={**os.environ, "PYTHONPATH": str(ld.ROOT)})
    child = int(parent.stdout.readline())
    parent.kill()                                    # TerminateProcess: no Python cleanup runs
    parent.wait()
    for _ in range(50):
        if not _alive(child):
            break
        time.sleep(0.1)
    assert not _alive(child)


def _alive(pid: int) -> bool:
    import ctypes

    handle = ctypes.windll.kernel32.OpenProcess(0x1000 | 0x00100000, False, pid)   # query, synchronize
    if not handle:
        return False
    try:
        return ctypes.windll.kernel32.WaitForSingleObject(handle, 0) == 0x102       # WAIT_TIMEOUT: still running
    finally:
        ctypes.windll.kernel32.CloseHandle(handle)


def test_ldnd_output_redraws_only_the_radio_section(tmp_path, monkeypatch):
    """A whole-page rebuild per ldnd line (or per switch) jumped the page to the top and replayed the output."""
    pytest.importorskip("flet")
    from gui.app import App
    from gui.views.plugins import PluginsView
    from gui.views import ldnd_radio

    monkeypatch.setenv("POKEUDS_DATA", str(tmp_path / "data"))
    monkeypatch.setattr(ld, "usb_devices", lambda: [])
    monkeypatch.setattr(ldnd_radio, "OUTPUT_EVERY", 0.01)
    app = App(None, Settings())
    view = PluginsView(app)
    view.control()
    changed, redraws = [], []
    app.listeners.append(lambda: changed.append(1))
    monkeypatch.setattr(view, "refresh", lambda: pytest.fail("the whole page was rebuilt"))
    monkeypatch.setattr(view.radio, "redraw", lambda: redraws.append(1))
    for n in range(20):                              # a burst, as ldnd's start prints
        app._ldnd_line(f"line {n}")
    time.sleep(0.2)
    assert changed == [] and 1 <= len(redraws) <= 3
    view.radio._autostart(SimpleNamespace(control=SimpleNamespace(value=False)))
    view.radio._use(SimpleNamespace(control=SimpleNamespace(value=True)))
    assert app.settings.ldnd_start is False and app.settings.radio == "ldnd"
