"""The GBA page: build the ESP32 Download Play sender and flash it, so a stock DS can boot a GBA cartridge.

PokeUDS includes the sender firmware (ShinyGati's DSPlayGBA, on ESP-IDF 6.1) and the hypervisor
(GBARunner3 for a Slot-2 cartridge, booted from RAM). The user gives only their GBA BIOS and their DS
Download Station dump: ``pokeuds dlplay build`` puts the BIOS into GBARunner3, does dspatch's work in
Python (``games/ds/dspatch.py``), and saves one firmware file; ``dlplay flash`` writes a saved one again.
``docs/wmb.md`` has the story.

The sender is its own firmware, flashed only when needed, in place of the trading one.
"""

from __future__ import annotations

import time

import flet as ft

from pokeuds.app.settings import data_dir

from .. import theme as t
from .common import View
from .log import LogBox, log_panel

CREDITS = (     # what the page's firmware is made of (README, Credits; pokeuds/app/data/dlplay/NOTICE.md)
    ("GBARunner3 © 2023-2025 Gericom", "https://github.com/Gericom/GBARunner3"),
    ("dspatch © 2017 Gericom", "https://github.com/Gericom/dspatch"),
)


def _file_row(label: str, value: str, on_pick, icon, hint: str = "") -> ft.Control:
    rows: list[ft.Control] = [
        ft.Row([ft.Icon(ft.Icons.CHECK_CIRCLE if value else ft.Icons.RADIO_BUTTON_UNCHECKED,
                        color=t.GOOD if value else t.MUTED, size=18),
                ft.Text(value or "No file chosen", color=t.TEXT, size=13, expand=True,
                        max_lines=2, overflow=ft.TextOverflow.ELLIPSIS),
                t.secondary("Choose", on_pick, icon)], spacing=8)]
    if hint:
        rows.append(t.label(hint, size=11))
    return ft.Column([t.label(label, size=12, color=t.MUTED), *rows], spacing=2)


class DownloadPlayView(View):
    key, label, icon = "download-play", "GBA", ft.Icons.WIFI_TETHERING

    def __init__(self, app) -> None:
        super().__init__(app)
        self.log = LogBox(app, height=260)

    def build(self) -> ft.Control:
        s = self.app.settings
        busy = self.app.busy()
        ran = self.app.run_kind == "dlplay"
        no_board = s.radio != "esp32"

        build = t.card(
            t.heading("Build the firmware"),
            t.label("The ESP32 hosts DS Download Play on its own: it sends HaxxStation to a stock DS, then "
                    "GBARunner3, which boots the GBA cartridge in Slot 2. PokeUDS includes both; it needs your GBA "
                    "BIOS and your DS Download Station dump to build the firmware.", size=12),
            _file_row("GBA BIOS", s.dlplay_bios, self._pick_bios, ft.Icons.MEMORY,
                      "Your 16 KiB dump (bios.bin), from a GBA or GBA SP"),
            _file_row("DS Download Station dump", s.dlplay_station, self._pick_station, ft.Icons.FOLDER_OPEN,
                      "Volume 1 (USA): SHA-1 F18B55F3…"),
            t.primary("Build and flash firmware", self._build, ft.Icons.BUILD_CIRCLE,
                      disabled=busy or no_board or not (s.dlplay_bios and s.dlplay_station)),
        )
        flash = t.card(
            t.heading("Flash a firmware you built"),
            t.label("Each build is saved, so the next time only needs flashing.", size=12),
            _file_row("Firmware", s.dlplay_firmware, self._pick_firmware, ft.Icons.SYSTEM_UPDATE_ALT,
                      "The last one built is chosen for you"),
            ft.Row([t.secondary("Flash firmware", self._flash, ft.Icons.USB,
                                disabled=busy or no_board or not s.dlplay_firmware),
                    *([t.secondary("Stop", lambda e: self.app.stop(), ft.Icons.STOP_ROUNDED)]
                      if busy and ran else [])], spacing=8),
        )
        notes = t.card(
            t.label("On the DS, with the cartridge in: DS Download Play, then HaxxStation, then the GBARunner3 "
                    "entry.", size=12),
            t.label("This replaces the board's trading firmware. Install that again on the Board page before a "
                    "trade or a Mystery Gift.", color=t.WARN, size=12),
            *([t.label("Turn the USB Wi-Fi adapter off on the Plugins page to use the ESP32 board.", color=t.WARN)] if no_board else []),
        )
        credits = t.card(
            t.heading("Credits"),
            t.label("GBARunner3 and dspatch are Gericom's work, used by permission. The sender firmware is "
                    "Shinygati's DSPlayGBA (MIT).", size=12),
            ft.Row([ft.TextButton(text, icon=ft.Icons.OPEN_IN_NEW, on_click=lambda e, u=url: self.app.open_url(u))
                    for text, url in CREDITS], spacing=8, wrap=True),
        )
        rows: list[ft.Control] = [
            ft.Row([t.title("GBA"), t.pill("Experimental", t.WARN)], spacing=12,
                   vertical_alignment=ft.CrossAxisAlignment.CENTER),
            t.notice("Experimental: this is early groundwork and does not work yet. It needs an ESP32 board; the USB "
                     "Wi-Fi adapter cannot do this.", t.WARN, ft.Icons.SCIENCE_OUTLINED),
            build, flash, notes, credits]
        if ran:
            rows.append(log_panel(self.log))
        return ft.Column(rows, spacing=t.GAP, scroll=ft.ScrollMode.AUTO)

    # -- pickers ---------------------------------------------------------------------------------

    def _keep(self, field: str, files) -> None:
        if files and files[0].path:
            setattr(self.app.settings, field, files[0].path)
            self.save()

    async def _pick_bios(self, e) -> None:
        self._keep("dlplay_bios", await self.app.picker.pick_files(
            dialog_title="Choose your GBA BIOS dump", file_type=ft.FilePickerFileType.CUSTOM,
            allowed_extensions=["bin", "rom", "gba"]))

    async def _pick_station(self, e) -> None:
        self._keep("dlplay_station", await self.app.picker.pick_files(
            dialog_title="Choose your DS Download Station dump", file_type=ft.FilePickerFileType.CUSTOM,
            allowed_extensions=["nds"]))

    async def _pick_firmware(self, e) -> None:
        self._keep("dlplay_firmware", await self.app.picker.pick_files(
            dialog_title="Choose a sender firmware you built", file_type=ft.FilePickerFileType.CUSTOM,
            allowed_extensions=["bin"], initial_directory=str(data_dir() / "download-play")))

    # -- running ---------------------------------------------------------------------------------

    def _port(self) -> list[str]:
        return ["--port", self.app.settings.port] if self.app.settings.port else []

    def _build(self, e) -> None:
        s = self.app.settings
        if self.app.busy():
            return
        out = data_dir() / "download-play" / time.strftime("dsgba-sender-%Y%m%d-%H%M%S.bin")
        self._run(["dlplay", "build", "--bios", s.dlplay_bios, "--station", s.dlplay_station, "-o", str(out),
                   "--flash", *self._port()], built=out)

    def _flash(self, e) -> None:
        if not self.app.busy():
            self._run(["dlplay", "flash", self.app.settings.dlplay_firmware, *self._port()])

    def _run(self, args: list[str], built=None) -> None:
        def done(code: int) -> None:
            if built is not None and built.is_file():          # saved, even when flashing then failed
                self.app.settings.dlplay_firmware = str(built)
                self.app.save()
            self.refresh()

        self.app.start("dlplay", args, on_exit=lambda code: self.app.ui(lambda: done(code)))
        self.refresh()
