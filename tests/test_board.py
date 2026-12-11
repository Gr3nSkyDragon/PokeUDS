"""Boards and firmware: the images PokeUDS carries (one per chip), image checks, what to install on which board, and
how a classic ESP32's USB-UART bridge is found and opened."""

import hashlib
import struct

import pytest

esptool = pytest.importorskip("esptool")

from pokeuds.app import board  # noqa: E402
from pokeuds.radio import esp32  # noqa: E402


def s3_image() -> bytes:
    """A tiny but well-formed ESP32-S3 image, as esptool writes one."""
    import os
    import tempfile

    from esptool.bin_image import ESP32S3FirmwareImage, ImageSegment

    img = ESP32S3FirmwareImage()
    img.entrypoint = 0x403C8000
    seg = ImageSegment(0x403C8000, b"\x00" * 64)
    seg.name = ".iram"
    img.segments = [seg]
    img.append_digest = True
    with tempfile.TemporaryDirectory() as folder:
        path = os.path.join(folder, "image.bin")
        img.save(path)
        with open(path, "rb") as f:
            return f.read()


@pytest.mark.parametrize("chip", board.CHIPS)
def test_each_chip_has_its_uds_image(chip):
    from esptool.targets import CHIP_DEFS

    path = board.firmware(chip)
    assert path.name == f"esp32-uds-bridge-2.1-uds-{board.IMAGES[chip][0]}.bin" and board.FIRMWARE == "2.1-uds"
    assert hashlib.sha256(path.read_bytes()).hexdigest() == board.IMAGES[chip][1]
    rom = next(c for c in CHIP_DEFS.values() if c.CHIP_NAME == chip)
    board.check_image(path, rom)                 # a real merged image for that chip (the classic's bootloader at 0x1000)
    other = next(c for c in CHIP_DEFS.values() if c.CHIP_NAME in board.CHIPS and c.CHIP_NAME != chip)
    with pytest.raises(esptool.FatalError):
        board.check_image(path, other)           # never another chip's
    assert board.IMAGES[chip][2] == (chip == "ESP32")         # alpha: only the classic ESP32 (the others traded)


@pytest.mark.parametrize("chip", board.BLE_IMAGES)
def test_each_bluetooth_chip_has_its_ble_image(chip):
    from esptool.targets import CHIP_DEFS

    path = board.firmware(chip, "ble")
    assert path.name == f"esp32-uds-bridge-2.1-ble-{board.BLE_IMAGES[chip][0]}.bin"
    assert hashlib.sha256(path.read_bytes()).hexdigest() == board.BLE_IMAGES[chip][1]
    board.check_image(path, next(c for c in CHIP_DEFS.values() if c.CHIP_NAME == chip))
    assert board.BLE_IMAGES[chip][2]                         # alpha everywhere: not yet run on a board


def test_the_s2_has_no_bluetooth_line():
    with pytest.raises(OSError, match="no Bluetooth"):
        board.firmware("ESP32-S2", "ble")


def test_flash_writes_the_line_asked_for(monkeypatch):
    from contextlib import nullcontext

    from esptool.targets import ESP32C3ROM

    writes = []
    monkeypatch.setattr(board, "port_usb_id", lambda port: (0x303A, 0x1001))
    monkeypatch.setattr(esptool, "detect_chip", lambda port, **o: nullcontext(ESP32C3ROM))
    monkeypatch.setattr(esptool, "main", lambda args, **kw: writes.append(args))
    said = []
    board.flash("COM5", line="ble", say=said.append)
    assert writes[0][-1] == str(board.firmware("ESP32-C3", "ble").resolve()) and "alpha" in said[0]


def test_a_changed_firmware_file_is_refused(tmp_path, monkeypatch):
    fake = tmp_path / board.image_name("ESP32-C3")
    fake.write_bytes(s3_image())
    monkeypatch.setattr(board, "firmware_path", lambda chip="ESP32-S3", line="uds": fake)
    with pytest.raises(OSError, match="SHA-256"):
        board.firmware("ESP32-C3")
    monkeypatch.setattr(board, "firmware_path", lambda chip="ESP32-S3", line="uds": tmp_path / "gone.bin")
    with pytest.raises(FileNotFoundError):
        board.firmware("ESP32-C3")
    with pytest.raises(OSError, match="no build for the ESP32-H2"):
        board.firmware("ESP32-H2")
    assert all(isinstance(v, str) for v in board.bundled().values())


def test_what_to_install():
    assert "newer" in board.advice(board.Identity("COM4", (2, 0), "2.0", "", "ldn"))     # 2.0-uds
    assert "newer" in board.advice(board.Identity("COM4", (1, 8), "1.8", "", "gblink"))
    assert board.advice(board.Identity("COM4", (2, 1), "2.1", "", "uds")) == ""         # the bundled line
    assert board.advice(board.Identity("COM4", (2, 1), "2.1", "", "ldn")).startswith("Optional")
    assert "newer" in board.advice(board.Identity("COM4", (1, 7), "1.7", "", ""))
    for version, build in (((1, 9), "vcadapter"), ((2, 0), "aio")):    # the standalone board's line
        text = board.advice(board.Identity("COM4", version, f"{version[0]}.{version[1]}", "", build))
        assert "standalone" in text and "2.1-uds" in text


def test_a_board_without_the_ds_trades_is_offered_the_new_image():
    """2.1-uds images before 0.2.6's say 2.1 too; their HELLO features tell them apart."""
    def advice(features):
        return board.advice(board.Identity("COM4", (2, 1), "2.1", "", "uds", features))

    from pokeuds.games.ds import union

    assert board.FEATURE_NIFI_TSF == union.FEATURE_NIFI_TSF
    assert "Gen 5" in advice(0x04) and "Gen 5" in advice(0x1C)
    assert advice(0x1C | board.FEATURE_NIFI_TSF) == "" and advice(-1) == ""


def test_the_sprites_screen_needs_the_display_command():
    def advice(features, screen):
        return board.advice(board.Identity("COM4", (2, 1), "2.1", "", "uds", features), screen)

    from pokeuds.radio import esp32_wire

    assert board.FEATURE_DISPLAY == esp32_wire.FEATURE_DISPLAY
    tsf = 0x1C | board.FEATURE_NIFI_TSF
    assert advice(tsf, "classic") == "" and advice(-1, "sprites") == ""
    assert "Sprites" in advice(tsf, "sprites")
    assert advice(tsf | board.FEATURE_DISPLAY, "sprites") == ""
    assert "Gen 5" in advice(0x1C, "sprites")              # the DS trades come first


def test_the_3ds_only_line_is_offered_as_optional():
    """A board on 2.1-ldn works but is told 2.1-uds need not restart; 2.0-uds is older, so it is told so."""
    assert board.FIRMWARE == "2.1-uds" and board.FIRMWARE_VERSION == (2, 1)
    assert board.advice(board.Identity("COM4", (2, 1), "2.1", "", "uds")) == ""
    assert board.advice(board.Identity("COM4", (2, 1), "2.1", "", "ldn")).startswith("Optional")
    assert "newer" in board.advice(board.Identity("COM4", (2, 0), "2.0", "", "ldn"))


def test_builds_are_described():
    assert board.describe(board.Identity("COM4", (2, 1), "2.1", "", "uds")) == "uds line, 3DS side only"
    assert board.describe(board.Identity("COM4", (2, 1), "2.1", "", "ldn")) == "ldn line, 3DS and Switch sides"
    assert "2.1 calls it ldn" in board.describe(board.Identity("COM4", (2, 0), "2.0", "", "ldn"))
    assert board.has_switch((2, 0), "uds") and not board.has_switch((2, 1), "uds")


def test_image_check(tmp_path):
    good = tmp_path / "good.bin"
    good.write_bytes(s3_image())
    board.check_image(good)
    bad = bytearray(s3_image())
    bad[12] = 0                                 # the classic ESP32's chip id
    (tmp_path / "esp32.bin").write_bytes(bytes(bad))
    with pytest.raises(esptool.FatalError, match="not a merged ESP32-S3 image"):
        board.check_image(tmp_path / "esp32.bin")
    bad = bytearray(s3_image())
    bad[40] ^= 1
    (tmp_path / "corrupt.bin").write_bytes(bytes(bad))
    with pytest.raises(esptool.FatalError, match="checksum"):
        board.check_image(tmp_path / "corrupt.bin")


class FakePort:
    def __init__(self, device, vid, pid, product=None):
        self.device, self.vid, self.pid, self.product = device, vid, pid, product


def test_a_classic_esp32s_bridge_is_found_after_native_usb(monkeypatch):
    from serial.tools import list_ports

    cp210x = FakePort("COM7", 0x10C4, 0xEA60)
    native = FakePort("COM4", 0x303A, 0x1001)
    other = FakePort("COM1", 0x8086, 0x1234)
    monkeypatch.setattr(list_ports, "comports", lambda: [other, cp210x, native])
    assert esp32.find_port() == "COM4" and not esp32.is_bridge("COM4")
    monkeypatch.setattr(list_ports, "comports", lambda: [other, cp210x])
    assert esp32.find_port() == "COM7" and esp32.is_bridge("COM7")
    assert [p.device for p in board.ports()] == ["COM7"] and "classic ESP32" in board.ports()[0].description


@pytest.mark.parametrize("usb_id,product", [
    (esp32.S2_CDC_USB, "VC-Adapter ESP32-S2 UDS"),
    (esp32.S2_CDC_USB, None),
    ((0x303A, 0x1001), None),
])
def test_discovery_skips_switch_mode_flipper(monkeypatch, usb_id, product):
    from serial.tools import list_ports

    switch = FakePort("COM1", *esp32.S2_CDC_USB, product="pokeldn ESP32-S2")
    uds = FakePort("COM2", *usb_id, product=product)
    monkeypatch.setattr(list_ports, "comports", lambda: [switch, uds])

    assert esp32.find_port() == "COM2"
    assert esp32.board_ports() == ["COM2"]
    assert [port.device for port in board.ports()] == ["COM2"]


def test_an_s2s_shared_usb_serial_names_no_board(monkeypatch):
    """TinyUSB gives every S2 the serial number 123456, so it cannot find a board again; an S3's MAC can. A port
    object with no product string (as some pyserial backends give) is still a radio candidate."""
    from serial.tools import list_ports

    s2 = FakePort("COM3", *esp32.S2_CDC_USB)
    s2.serial_number = "123456"
    s3 = FakePort("COM4", 0x303A, 0x1001)
    s3.serial_number = "DC:DA:0C:11:22:33"
    bare = type("Bare", (), {"device": "COM5", "vid": 0x303A, "pid": 0x1001})()
    monkeypatch.setattr(list_ports, "comports", lambda: [s2, s3, bare])
    assert esp32.usb_serial("COM3") == "" and esp32.usb_serial("COM4") == "DC:DA:0C:11:22:33"
    assert esp32.board_ports() == ["COM3", "COM4", "COM5"]


def test_s2_runtime_and_download_ports_have_different_jobs(tmp_path, monkeypatch):
    from contextlib import nullcontext
    from esptool.targets import ESP32S2ROM
    from serial.tools import list_ports

    monkeypatch.setattr(list_ports, "comports", lambda: [
        FakePort("COM2", *esp32.S2_ROM_USB), FakePort("COM3", *esp32.S2_CDC_USB),
    ])
    assert esp32.find_port() == "COM3"
    assert esp32.board_ports() == ["COM3"]
    rom, cdc = board.ports()
    assert rom.rom and rom.chip == "ESP32-S2"
    assert cdc.native and not cdc.rom and cdc.chip == "ESP32-S2"
    assert "2.1-uds" in board.advice(board.Identity("COM3", (1, 8), "1.8", "", ""))
    assert not board.advice(board.Identity("COM3", (2, 1), "2.1", "", "uds"))
    with pytest.raises(RuntimeError, match="download mode"):
        board.identify("COM2")

    connects, writes = [], []
    def connect(port, **options):
        connects.append((port, options))
        return nullcontext(ESP32S2ROM)
    monkeypatch.setattr(esptool, "detect_chip", connect)
    monkeypatch.setattr(esptool, "main", lambda args, **kw: writes.append((args, kw)))
    with pytest.raises(esptool.FatalError, match="Put the ESP32-S2 in download mode"):
        board.flash("COM3")
    assert not connects and not writes

    with pytest.raises(esptool.FatalError, match="not a merged ESP32-S2 image"):
        board.flash("COM2", board.firmware("ESP32-S3"))
    assert not writes
    board.flash("COM2")                          # the bundled 2.1-uds S2 image, from download mode
    assert writes[0][0][-3:] == ["write-flash", "0x0", str(board.firmware("ESP32-S2").resolve())]

    from esptool.bin_image import ESP32S2FirmwareImage, ImageSegment
    image = ESP32S2FirmwareImage()
    bootloader = tmp_path / "bootloader.bin"
    image.entrypoint = 0x40024000
    segment = ImageSegment(image.entrypoint, bytes(64))
    segment.name = ".iram"
    image.segments = [segment]
    image.append_digest = True
    image.save(str(bootloader))

    # Match the release layout with a bootloader, a factory app entry, and an app image.
    app_offset = 0x10000
    partition = struct.pack("<HBBII16sI", 0x50AA, 0, 0, app_offset, 0x300000, b"factory", 0)
    partition += b"\xeb\xeb" + b"\xff" * 14 + hashlib.md5(partition).digest()
    merged_bytes = bytearray(b"\xff" * app_offset)
    bootloader_bytes = bootloader.read_bytes()
    merged_bytes[0x1000:0x1000 + len(bootloader_bytes)] = bootloader_bytes
    merged_bytes[0x8000:0x8000 + len(partition)] = partition
    merged_bytes.extend(bootloader_bytes)  # A second well-formed S2 image stands in for the app.
    merged = tmp_path / board.image_name("ESP32-S2")
    merged.write_bytes(merged_bytes)
    board.flash("COM2", merged)
    assert connects == [("COM2", {"connect_mode": "no-reset"})] * 3
    assert writes[1][0][-3:] == ["write-flash", "0x0", str(merged.resolve())]


def test_a_bridge_opens_at_921600_without_resetting_the_board(monkeypatch):
    """A bridge's DTR and RTS drive EN and GPIO0: both are low before the port opens; native USB opens as before."""
    import serial

    made = []

    class Port:
        def __init__(self, port=None, baudrate=9600, **kw):
            self.port, self.baudrate, self.kw = port, baudrate, kw
            self.dtr = self.rts = True
            self.opened_with = None
            made.append(self)

        def open(self):
            self.opened_with = (self.port, self.dtr, self.rts)

    monkeypatch.setattr(serial, "Serial", Port)
    bridge = esp32.open_serial("COM7", esp32.BRIDGE_BAUD, True)
    assert bridge.baudrate == 921600 and bridge.opened_with == ("COM7", False, False)
    native = esp32.open_serial("COM4", esp32.NATIVE_BAUD, False)
    assert native.port == "COM4" and native.opened_with is None             # opened by its constructor, as before


# -- a new board, an old port ----------------------------------------------------------------------
# A C3 plugged in while the settings still named the S3's COM9: the Board page found and checked the C3 on COM3, but
# the Trade page kept COM9, and its Check sat on that empty port for the whole 1.8 restart allowance.

@pytest.fixture
def c3_on_com3(monkeypatch):
    """One native-USB board attached, on COM3; opening any port fails, as an absent COM9 does."""
    import serial
    from serial.tools import list_ports

    monkeypatch.setattr(list_ports, "comports", lambda: [FakePort("COM3", 0x303A, 0x1001)])
    tries = []

    def absent(*a, **k):
        tries.append(a[0] if a else k.get("port"))
        raise serial.SerialException("could not open port 'COM9': FileNotFoundError")

    monkeypatch.setattr(serial, "Serial", absent)
    monkeypatch.setattr(esp32, "UNOPENED_TIMEOUT", 0.3)
    monkeypatch.setattr(esp32, "REOPEN_DELAY", 0.05)
    return tries


def test_a_port_with_no_board_fails_soon_and_names_the_board_that_is_there(c3_on_com3):
    import time

    began = time.monotonic()
    with pytest.raises(RuntimeError) as error:
        esp32.Esp32Radio("COM9").open()
    assert time.monotonic() - began < esp32.OPEN_TIMEOUT / 5         # not the 25 s a restarting 1.8 board gets
    assert "No board on COM9" in str(error.value) and "COM3" in str(error.value)
    assert c3_on_com3 and set(c3_on_com3) == {"COM9"}                  # never quietly trades on another board


def test_an_attached_port_that_will_not_open_is_called_busy(c3_on_com3):
    with pytest.raises(RuntimeError, match="another program"):
        esp32.Esp32Radio("COM3").open()


def test_probe_answers_with_the_reason_instead_of_a_traceback(c3_on_com3, capsys):
    from pokeuds import cli

    assert cli.main(["probe", "--radio", "esp32:COM9"]) == 1
    out = capsys.readouterr().out.strip().splitlines()
    assert out[-1].startswith("No board on COM9") and "COM3" in out[-1]


def test_a_board_on_another_port_is_used_when_it_is_the_only_one():
    """pokeldn's rule: the saved board if it is plugged in, else the only board present; never a guess among several."""
    from pokeuds.app.settings import Settings

    s = Settings(radio="esp32", port="COM5")
    assert board.fallback(s, ["COM5", "COM9"]) == "" and board.fallback(s, ["COM5"]) == ""   # it is there
    assert board.fallback(s, []) == ""                                       # nothing to use
    assert board.fallback(s, ["COM3", "COM9"]) == ""                         # several: which is unknown
    assert board.fallback(s, ["COM9"]) == "COM9" and s.port == "COM5"        # fallback only says
    assert board.follow(s, ["COM9"]) == "COM9" and s.port == "COM9"
    assert board.follow(s, ["COM9"]) == ""                                   # already: nothing to save
    for radio, port in (("ldnd", r"\.\pipe\ldnd"), ("demo", "red"), ("esp32", "")):
        other = Settings(radio=radio, port=port)                             # another connection, or "found by USB id"
        assert board.follow(other, ["COM9"]) == "" and other.port == port


def test_the_app_moves_a_run_to_the_board_that_moved(tmp_path, monkeypatch):
    pytest.importorskip("flet")
    from gui.app import App
    from pokeuds.app.settings import Settings
    from pokeuds.radio import esp32

    monkeypatch.setenv("POKEUDS_DATA", str(tmp_path))
    app = App(None, Settings(radio="esp32", port="COM5", output=str(tmp_path / "received")))
    monkeypatch.setattr(esp32, "board_ports", lambda: ["COM9"])
    args, note = app.follow_board(["gift", "distribute", "pt", "x.myg", "--radio", "esp32:COM5", "--seconds", "9"])
    assert args == ["gift", "distribute", "pt", "x.myg", "--radio", "esp32:COM9", "--seconds", "9"]
    assert "COM5" in note and "COM9" in note and app.settings.port == "COM9"
    assert Settings.load().port == "COM9"                                    # saved for next time
    explicit = ["probe", "--radio", "esp32:COM7"]                            # not the saved board: left alone
    assert app.follow_board(explicit) == (explicit, "")
    monkeypatch.setattr(esp32, "board_ports", lambda: ["COM3", "COM4"])
    app.settings.port = "COM5"
    stay = ["probe", "--radio", "esp32:COM5"]
    assert app.follow_board(stay) == (stay, "") and app.settings.port == "COM5"


def test_checking_or_installing_a_board_points_trades_at_it():
    from pokeuds.app.settings import Settings

    s = Settings(radio="esp32", port="COM9")
    assert board.stale(s, ["COM3"]) and not board.stale(s, ["COM3", "COM9"])
    assert board.adopt(s, "COM3") and s.port == "COM3" and not board.stale(s, ["COM3"])
    assert not board.adopt(s, "COM3")                                   # already: nothing to save
    found = Settings(radio="esp32", port="")                            # "found by its USB id" names it too
    assert board.adopt(found, "COM3") and found.port == "COM3" and not board.stale(Settings(radio="esp32"), [])
    for radio, port in (("ldnd", r"\.\pipe\ldnd"), ("demo", "red")):   # another connection the user chose stays
        other = Settings(radio=radio, port=port)
        assert not board.adopt(other, "COM3") and other.port == port and not board.stale(other, [])


def test_the_board_page_hands_its_board_to_the_trade_page(tmp_path, monkeypatch):
    pytest.importorskip("flet")
    from gui.app import App
    from gui.views.board import BoardView
    from gui.views.trade import TradeView
    from pokeuds.app.settings import Settings

    monkeypatch.setenv("POKEUDS_DATA", str(tmp_path / "data"))
    monkeypatch.setattr(esp32, "board_ports", lambda: ["COM3"])
    # A Game Boy game: the Gen 6/7 builder would fill the shared PKHeX lists other tests set themselves.
    app = App(None, Settings(radio="esp32", port="COM9", last_game="rby"))
    runs = []
    monkeypatch.setattr(app, "start", lambda kind, args, **kw: runs.append((args, kw)))
    view = BoardView(app)
    view._check("COM3")
    args, kw = runs[-1]
    assert args == ["board", "check", "--port", "COM3"]
    kw["on_event"]({"event": "board", "port": "COM3", "firmware": "2.0", "build": "uds", "mac": "88:56:A6:3A:88:F0",
                    "update": "", "advice": ""})
    kw["on_exit"](0)
    assert app.settings.port == "COM3" and Settings.load().port == "COM3"          # saved, so the next start has it
    TradeView(app)._probe(None)
    assert runs[-1][0] == ["probe", "--radio", "esp32:COM3"] and runs[-1][1]["timeout"]

    import gui.views.trade as trade_page

    monkeypatch.setattr(trade_page, "esp32_ports", lambda: ["COM3"])
    app.settings.port = "COM9"                                           # plugged in, Board page not visited
    trade = TradeView(app)
    shown = repr(trade.connection())                                     # the only board: the next run uses it
    assert "so PokeUDS uses the one on COM3" in shown and "Use COM3" not in shown
    monkeypatch.setattr(trade_page, "esp32_ports", lambda: ["COM3", "COM4"])
    shown = repr(trade.connection())                                     # several: the player chooses
    assert "no board on it now" in shown and "Use COM3" in shown and "uses the one" not in shown
    trade._use_port("COM3")
    assert app.settings.port == "COM3" and "no board on it now" not in repr(trade.connection())

    app.settings.port = "COM9"
    view._install(board.Port("COM3", "Native USB", True))
    runs[-1][1]["on_exit"](1)                                            # a failed install hands nothing over
    assert app.settings.port == "COM9"
    view._install(board.Port("COM3", "Native USB", True))
    runs[-1][1]["on_exit"](0)
    assert app.settings.port == "COM3"
    view._install(board.Port("COM2", "Download mode", True, rom=True, chip="ESP32-S2"))
    runs[-1][1]["on_exit"](0)
    assert app.settings.port == "COM3"  # only the running application port can be handed to trades


def test_a_check_that_never_answers_is_stopped_with_a_reason(tmp_path, monkeypatch):
    """Whatever the child does, Check ends: past its time it is stopped, and the reason is the log's last word."""
    pytest.importorskip("flet")
    import threading

    import gui.app as gui_app

    monkeypatch.setenv("POKEUDS_DATA", str(tmp_path / "data"))
    done = threading.Event()

    class Stuck:                                      # a child that never says anything until it is stopped
        def __init__(self, args, *, on_line, on_event, on_exit):
            self.on_exit, self.alive = on_exit, True

        def running(self):
            return self.alive

        def stop(self):
            self.alive = False
            self.on_exit(130)
            done.set()

    from pokeuds.app import runner

    monkeypatch.setattr(runner, "Run", Stuck)       # what runner.start makes off Android
    app = gui_app.App(None, gui_app.Settings(radio="esp32", port="COM9"))
    app.start("probe", ["probe", "--radio", "esp32:COM9"], timeout=0.1, timeout_note="no answer in time")
    assert done.wait(5) and not app.busy()
    assert app.log[-2:] == ["no answer in time", "(exited with code 130)"]
