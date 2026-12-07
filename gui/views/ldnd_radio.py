"""The Plugins page's Radio section: a USB Wi-Fi adapter through ldnd.exe, set up and started by PokeUDS.

As pokeldn's radio section, but with unlimitedcoder2's ldnd.exe 0.0.5 rather than ldnrs: the player downloads ldnd.exe,
Zadig and linux-firmware, gives the adapter Zadig's WinUSB driver, and puts ldnd.exe and the unpacked firmware in the
``plugins`` folder beside PokeUDS (kept by updates), where PokeUDS finds them; any path can be chosen instead. A run
on the adapter starts ldnd.exe when its pipe is not open (gui/app.py, App.start_ldnd; pokeuds/radio/ldnd_daemon.py).
"""

from __future__ import annotations

import threading
from pathlib import Path

import flet as ft

from pokeuds.radio import ldnd_daemon as ld

from .. import theme as t
from ..translate import translate
from .common import open_folder

LDND_URL = "https://github.com/unlimitedcoder2/ldnd/releases"
ZADIG_URL = "https://zadig.akeo.ie/"
FIRMWARE_URL = "https://gitlab.com/kernel-firmware/linux-firmware/-/tags"
GUIDE_URL = "https://gist.github.com/unlimitedcoder2/af2f09694563c6a6cd3d3e9ec45750bd"
OUTPUT_LINES = 14              # ldnd's last lines the section shows (all of them are in Data/logs/ldnd.log)
OUTPUT_EVERY = 0.3             # s: ldnd's output redraws the section at most this often


class LdndRadio:
    """The section's state between rebuilds: the adapters last found, and whether ldnd's output shows.

    It redraws only itself (``redraw``), never the whole page: a page rebuild scrolls back to the top, and ldnd's
    output (App.on_ldnd_output) arrives a line at a time."""

    def __init__(self, view) -> None:
        self.view = view
        self.devices: list[ld.UsbDevice] | None = None
        self.looking = False
        self.show_output = False
        self.message, self.message_color = "", t.INFO
        self.box = ft.Container()
        self._pending = False
        self._lock = threading.Lock()
        view.app.on_ldnd_output = self._output

    @property
    def app(self):
        return self.view.app

    # -- layout ---------------------------------------------------------------------------------

    def control(self) -> ft.Control:
        self.box.content = translate(self._build())
        return self.box

    def redraw(self) -> None:
        self.box.content = translate(self._build())
        try:
            self.box.page                   # raises when the section is not on the page (Flet 1.0)
        except RuntimeError:
            return
        self.box.update()

    def _output(self) -> None:
        """ldnd printed a line: redraw soon, once for a burst (its start prints dozens)."""
        with self._lock:
            if self._pending:
                return
            self._pending = True

        def later() -> None:
            with self._lock:
                self._pending = False
            self.app.ui(self.redraw)

        timer = threading.Timer(OUTPUT_EVERY, later)
        timer.daemon = True
        timer.start()

    def _build(self) -> ft.Control:
        s = self.app.settings
        setup = ld.Setup.of(s)
        if self.devices is None and not self.looking:
            self._look()
        state, color = self._state(setup)
        rows: list[ft.Control] = [
            ft.Row([ft.Icon(ft.Icons.WIFI, color=t.ACCENT), t.heading("Radio: USB Wi-Fi adapter"),
                    t.label("ldnd.exe", size=12), t.pill("Experimental", t.WARN), ft.Container(expand=True),
                    t.pill(state, color)],
                   spacing=8, vertical_alignment=ft.CrossAxisAlignment.CENTER),     # no wrap: it has a spacer
            ft.Switch(label="Use the USB Wi-Fi adapter for trades (off: the ESP32 board)", value=s.radio == "ldnd",
                      disabled=self.app.busy() or s.radio == "demo", on_change=self._use),
            t.label("Trade through a USB Wi-Fi adapter instead of an ESP32 board. It is experimental. PokeUDS "
                    "starts ldnd.exe for you when a trade needs it, so you only need to download three "
                    "things:", color=t.TEXT),
            ft.Row([t.secondary("ldnd.exe (0.0.5)", lambda e: self._open(LDND_URL), ft.Icons.DOWNLOAD),
                    t.secondary("Zadig", lambda e: self._open(ZADIG_URL), ft.Icons.DOWNLOAD),
                    t.secondary("linux-firmware", lambda e: self._open(FIRMWARE_URL), ft.Icons.DOWNLOAD),
                    ft.TextButton("The ldnd guide", icon=ft.Icons.OPEN_IN_NEW, on_click=lambda e: self._open(GUIDE_URL))],
                   spacing=8, wrap=True),
            t.label(f"1. Put ldnd.exe in the plugins folder ({ld.folder()}), and unzip linux-firmware there so it "
                    "holds a linux-firmware-... folder with the firmware files right inside it. Updates never touch "
                    "this folder. Elsewhere is fine too: choose the paths below.", size=12),
            t.label("2. Install the generic USB driver for the adapter with Zadig: Options > List All Devices, pick "
                    "the adapter (unplug it to see which entry goes away), note its USB ID, then Replace Driver with "
                    "WinUSB, and unplug and replug the adapter. Windows can no longer use it for Wi-Fi until you put "
                    "its driver back in Device Manager, so do this only if the PC has another way online.", size=12),
            t.label("3. Choose the adapter below.", size=12),
            ft.Row([t.secondary("Open the plugins folder", lambda e: open_folder(str(ld.folder())),
                                ft.Icons.FOLDER_OPEN)], spacing=8),
        ]
        packed = ld.packed_firmware() if setup.firmware is None else None
        if packed is not None:
            rows.append(t.notice(f"{packed.name} is still packed: unzip it in the plugins folder.", t.WARN))
        rows.append(self._path_row(setup.exe, setup.exe_from_folder, "ldnd_exe", self._pick_exe, label="ldnd.exe"))
        rows.append(self._path_row(setup.firmware, setup.firmware_from_folder,
                                   "ldnd_firmware", self._pick_firmware,
                                   label="linux-firmware folder"))
        rows.append(self._usb(setup))
        rows.append(ft.Switch(label="Start ldnd.exe for me when a trade needs it", value=s.ldnd_start,
                              on_change=self._autostart))
        problems = setup.problems()
        if problems:
            rows += [ft.Row([ft.Icon(ft.Icons.ERROR_OUTLINE, color=t.WARN, size=14), t.label(p, color=t.WARN, size=12)],
                           spacing=6) for p in problems]
        # Only the button that does something now: Start, or Stop for the ldnd.exe PokeUDS started.
        if self.app.ldnd.running():
            action: ft.Control = t.secondary("Stop ldnd.exe", self._stop, ft.Icons.STOP_ROUNDED)
        elif ld.pipe_exists(setup.pipe):
            action = t.label("Started outside PokeUDS: close its window to stop it.", size=12)
        elif problems:
            action = t.label("Fix the above to start it.", size=12)
        else:
            action = t.secondary("Start ldnd.exe now", self._start, ft.Icons.PLAY_ARROW)
        rows.append(ft.Row([action, ft.TextButton("Hide its output" if self.show_output else "Show its output",
                                                  on_click=self._toggle_output)],
                           spacing=8, wrap=True, vertical_alignment=ft.CrossAxisAlignment.CENTER))
        if self.message:
            rows.append(t.label(self.message, color=self.message_color, size=12))
        if self.show_output:
            # Plain text, not a scrolling list: a list rebuilt on each redraw scrolls through it all again.
            lines = list(self.app.ldnd.lines)[-OUTPUT_LINES:]
            rows.append(ft.Container(
                ft.Text("\n".join(lines) if lines else "(nothing yet)", size=12, font_family="monospace",
                        color=t.MUTED, selectable=True),
                bgcolor=t.BG, border_radius=8, padding=10, border=ft.Border.all(1, t.LINE)))
        return t.card(*rows, spacing=10)

    def _state(self, setup: ld.Setup) -> tuple[str, str]:
        state = self.app.ldnd.state()
        if state == "ready":
            return "Running", t.GOOD
        if state == "starting":
            return "Opening the adapter...", t.INFO
        if ld.pipe_exists(setup.pipe):
            return "Running (started outside PokeUDS)", t.GOOD
        if state == "exited":
            return f"Stopped (code {self.app.ldnd.exit_code})", t.BAD
        if setup.problems():
            return "Not set up", t.MUTED
        return "Ready to start", t.MUTED

    def _path_row(self, value: Path | None, found: bool, field: str, on_pick, label: str) -> ft.Control:
        hint = "found in the plugins folder" if found else ("chosen" if getattr(self.app.settings, field) else "")
        return ft.Row([
            ft.TextField(label=label, value=str(value) if value else "", expand=True, dense=True,
                         hint_text="in the plugins folder", on_blur=lambda e, f=field: self._typed_path(f, e)),
            t.label(hint, size=11),
            t.secondary("Choose...", on_pick, ft.Icons.FOLDER_OPEN),
            *([ft.TextButton("Use the plugins folder's", on_click=lambda e, f=field: self._set(f, ""))]
              if getattr(self.app.settings, field) else []),
        ], spacing=8, vertical_alignment=ft.CrossAxisAlignment.CENTER)

    def _usb(self, setup: ld.Setup) -> ft.Control:
        devices = self.devices or []
        options = [ft.DropdownOption(key=d.usb_id, text=f"{d.name} ({d.usb_id})"
                                     + ("" if d.zadig else " - not on WinUSB yet: run Zadig")) for d in devices]
        known = {d.usb_id for d in devices}
        picker = ft.Dropdown(label="Adapter plugged in", width=420, dense=True, options=options,
                             value=setup.usb if setup.usb in known else None, on_select=self._pick_usb,
                             disabled=not devices)
        rows: list[ft.Control] = [ft.Row([
            picker,
            ft.TextField(label="USB ID (VID:PID)", value=setup.usb or self.app.settings.ldnd_usb, width=170,
                         dense=True, hint_text="0BDA:B812", on_blur=self._typed_usb),
            t.secondary("Look again", self._look_again, ft.Icons.REFRESH, disabled=self.looking),
            ft.ProgressRing(width=16, height=16, visible=self.looking),
        ], spacing=8, wrap=True, vertical_alignment=ft.CrossAxisAlignment.CENTER)]
        if self.devices is not None and not devices:
            rows.append(t.label("No adapter on Zadig's WinUSB driver (or Windows' own Wi-Fi driver) is plugged in. "
                                "Plug it in and press Look again, or type its USB ID.", size=12))
        chosen = next((d for d in devices if d.usb_id == setup.usb), None)
        if chosen is not None and not chosen.zadig:
            rows.append(t.label(f"{chosen.name} still has its Windows driver ({chosen.driver or 'none'}). Install "
                                "WinUSB for it with Zadig first.", color=t.WARN, size=12))
        return ft.Column(rows, spacing=4, tight=True)

    # -- actions --------------------------------------------------------------------------------

    def _open(self, url: str) -> None:
        self.app.open_url(url)

    def _say(self, text: str, color: str = t.INFO) -> None:
        self.message, self.message_color = text, color

    def _set(self, field: str, value) -> None:
        setattr(self.app.settings, field, value)
        self.app.save()
        self.redraw()

    def _typed_path(self, field: str, e) -> None:
        value = (e.control.value or "").strip().strip('"')
        found = ld.find_exe() if field == "ldnd_exe" else ld.find_firmware()
        if value and found is not None and Path(value) == found:
            value = ""                           # the plugins folder's own: keep following it
        if value != getattr(self.app.settings, field):
            self._set(field, value)

    def _typed_usb(self, e) -> None:
        text = (e.control.value or "").strip()
        value = ld.normal_usb_id(text)
        if text and not value:
            self._say(f"{text} is not a USB ID: it is two 4-digit hex numbers, VID:PID, as Zadig shows it.", t.BAD)
            self.redraw()
            return
        self._say("")
        if value != self.app.settings.ldnd_usb:
            self._set("ldnd_usb", value)

    def _pick_usb(self, e) -> None:
        if e.control.value:
            self._say("")
            self._set("ldnd_usb", e.control.value)

    async def _pick_exe(self, e) -> None:
        files = await self.app.picker.pick_files(dialog_title="Choose ldnd.exe", file_type=ft.FilePickerFileType.CUSTOM,
                                                 allowed_extensions=["exe"])
        if files and files[0].path:
            self._set("ldnd_exe", files[0].path)

    async def _pick_firmware(self, e) -> None:
        path = await self.app.picker.get_directory_path(dialog_title="Choose the unpacked linux-firmware folder")
        if path:
            self._set("ldnd_firmware", str(ld.firmware_root(Path(path))))

    def _autostart(self, e) -> None:
        self._set("ldnd_start", bool(e.control.value))

    def _use(self, e) -> None:
        """The toggle: on, trades go through the adapter; off, back to the ESP32 board. The radio is chosen here only;
        the Trade page's session panel shows the one in use."""
        on = bool(e.control.value)
        was = self.app.settings.radio
        self.app.settings.radio, self.app.settings.port = ("ldnd" if on else "esp32"), ""
        self._say("Trades now use the USB Wi-Fi adapter." if on else "Trades now use the ESP32 board.", t.GOOD)
        self.app.save()
        if was not in ("", "esp32", "ldnd"):
            self.view.refresh()           # a plugin's radio was chosen: its switch on the plugin's card goes off too
        else:
            self.redraw()

    def _look(self) -> None:
        self.looking = True

        def work() -> None:
            try:
                found = ld.usb_devices()
            except Exception:
                found = []
            self.devices, self.looking = found, False
            self.app.ui(self.redraw)

        threading.Thread(target=work, daemon=True, name="usb-adapters").start()

    def _look_again(self, e) -> None:
        self._look()
        self.redraw()

    def _start(self, e) -> None:
        setup = ld.Setup.of(self.app.settings)
        try:
            self.app.ldnd.start(setup)
        except (OSError, ValueError) as exc:
            self._say(f"Could not start ldnd.exe: {exc}", t.BAD)
            self.redraw()
            return
        self._say("Started ldnd.exe; it opens the adapter in a few seconds.", t.INFO)
        self.show_output = True
        self.redraw()

        def wait() -> None:
            ready = self.app.ldnd.wait_ready()
            if ready:
                self._say("ldnd.exe is running: trades on the adapter use it.", t.GOOD)
            elif not self.app.ldnd.running():
                last = next((x for x in reversed(self.app.ldnd.lines) if not x.startswith("(")), "")
                self._say(f"ldnd.exe stopped before opening the adapter: {last}", t.BAD)
            self.app.ui(self.redraw)

        threading.Thread(target=wait, daemon=True, name="ldnd-wait").start()

    def _stop(self, e) -> None:
        self.app.ldnd.stop()
        self._say("Stopped ldnd.exe.", t.INFO)
        self.redraw()

    def _toggle_output(self, e) -> None:
        self.show_output = not self.show_output
        self.redraw()
