"""Starting ldnd.exe for the USB Wi-Fi adapter radio (pokeuds.radio.ldnd), so the player does not have to.

ldnd 0.0.5 (unlimitedcoder2's gist) takes ``--usb VID:PID --firmware DIR [--socket PIPE]``: the adapter's USB id,
the folder of an unpacked linux-firmware release, and the pipe (``\\\\.\\pipe\\ldnd`` when left out). It opens the
adapter first and makes the pipe only after that, so the pipe being there means ldnd is ready; a bad id or firmware
ends it before any pipe appears.

The player can put ldnd.exe and the linux-firmware folder in the ``plugins`` folder beside PokeUDS.exe (beside the
checkout when run from source), which an update never touches (pokeuds.app.update.KEEP); PokeUDS finds them there.
Paths chosen on the Plugins page win over that folder. The adapter itself needs Zadig's WinUSB driver first, which
``usb_devices`` can tell from the registry.
"""

from __future__ import annotations

import os
import re
import subprocess
import sys
import threading
import time
from collections import deque
from dataclasses import dataclass
from pathlib import Path
from typing import Callable

from ..util import NO_WINDOW
from .ldnd import DEFAULT_PIPE

FOLDER = "plugins"                      # beside PokeUDS.exe: ldnd.exe and linux-firmware-*/ (kept by updates)
EXE = "ldnd.exe"
FIRMWARE_GLOB = "linux-firmware*"
FIRMWARE_MARK = "WHENCE"                # every linux-firmware release has it at its root
USB_ID = re.compile(r"^([0-9A-Fa-f]{4}):([0-9A-Fa-f]{4})$")
HARDWARE_ID = re.compile(r"vid_([0-9a-f]{4})&pid_([0-9a-f]{4})", re.I)     # a device key under Enum/USB
ZADIG_DRIVERS = ("winusb", "libusbk", "libusb0")        # what Zadig installs; ldnd needs one of them
NET_CLASS = "{4d36e972-e325-11ce-bfc1-08002be10318}"     # Windows' network adapter class
PIPE_PREFIX = "\\\\.\\pipe\\"
START_WAIT = 30.0                       # s a run waits for a just-started ldnd's pipe (the child's PipeStream)
ROOT = Path(__file__).resolve().parents[2]


def folder() -> Path:
    """The ``plugins`` folder beside PokeUDS.exe, or beside the checkout from source (it may not exist)."""
    from ..app.settings import app_folder

    app = app_folder()
    return (app if app is not None else ROOT) / FOLDER


def find_exe(where: Path | None = None) -> Path | None:
    """ldnd.exe in the plugins folder (or a renamed copy such as ``ldnd (1).exe``); None when there is none."""
    where = folder() if where is None else where
    exact = where / EXE
    if exact.is_file():
        return exact
    try:
        return next(iter(sorted(p for p in where.glob("ldnd*.exe") if p.is_file())), None)
    except OSError:
        return None


def firmware_root(path: Path) -> Path:
    """The folder ldnd wants: an unzip that made ``linux-firmware-X/linux-firmware-X/`` is looked into once."""
    if (path / FIRMWARE_MARK).is_file():
        return path
    try:
        inner = [p for p in path.iterdir() if p.is_dir()]
    except OSError:
        return path
    if len(inner) == 1 and (inner[0] / FIRMWARE_MARK).is_file():
        return inner[0]
    return path


def find_firmware(where: Path | None = None) -> Path | None:
    """The newest unpacked ``linux-firmware*`` folder in the plugins folder; None when there is none."""
    where = folder() if where is None else where
    try:
        found = sorted((p for p in where.glob(FIRMWARE_GLOB) if p.is_dir()), key=lambda p: p.name, reverse=True)
    except OSError:
        return None
    return firmware_root(found[0]) if found else None


def packed_firmware(where: Path | None = None) -> Path | None:
    """A ``linux-firmware*.zip`` (or .tar.gz) left packed in the plugins folder: it must be unpacked first."""
    where = folder() if where is None else where
    try:
        return next(iter(sorted((p for p in where.glob(FIRMWARE_GLOB) if p.is_file()), reverse=True)), None)
    except OSError:
        return None


def normal_usb_id(text: str) -> str:
    """``0bda:b812`` -> ``0BDA:B812``; "" for anything else."""
    m = USB_ID.match((text or "").strip())
    return f"{m.group(1).upper()}:{m.group(2).upper()}" if m else ""


@dataclass
class Setup:
    """What ldnd.exe will be started with: the settings' choices, else what the plugins folder holds."""
    exe: Path | None
    firmware: Path | None
    usb: str
    pipe: str = DEFAULT_PIPE
    exe_from_folder: bool = False
    firmware_from_folder: bool = False

    @classmethod
    def of(cls, settings, where: Path | None = None) -> Setup:
        where = folder() if where is None else where
        exe = Path(settings.ldnd_exe) if settings.ldnd_exe else find_exe(where)
        firmware = Path(settings.ldnd_firmware) if settings.ldnd_firmware else find_firmware(where)
        pipe = settings.port if settings.radio == "ldnd" and settings.port else DEFAULT_PIPE
        return cls(exe, firmware, normal_usb_id(settings.ldnd_usb), pipe,
                   exe_from_folder=not settings.ldnd_exe and exe is not None,
                   firmware_from_folder=not settings.ldnd_firmware and firmware is not None)

    def problems(self) -> list[str]:
        """What stops ldnd.exe being started, in words for the page; [] when it can be."""
        out: list[str] = []
        if sys.platform != "win32":
            out.append("ldnd.exe is a Windows program")
        if self.exe is None:
            out.append(f"no ldnd.exe: put it in {folder()} or choose it")
        elif not self.exe.is_file():
            out.append(f"ldnd.exe is not at {self.exe}")
        if self.firmware is None:
            out.append(f"no linux-firmware folder: unpack it into {folder()} or choose it")
        elif not self.firmware.is_dir():
            out.append(f"the linux-firmware folder is not at {self.firmware}")
        elif not (self.firmware / FIRMWARE_MARK).is_file():
            out.append(f"{self.firmware} does not look like linux-firmware (no {FIRMWARE_MARK} file in it); choose "
                       "the folder that holds the firmware files")
        if not self.usb:
            out.append("no USB id: choose the adapter, or type its id (VID:PID, as Zadig shows it)")
        return out

    def command(self) -> list[str]:
        """ldnd.exe's command line. The firmware goes by its name from its parent folder (the run's working folder),
        as the gist runs it: ldnd joins it to each firmware file's name with a narrow-character path."""
        args = [str(self.exe), "--usb", self.usb, "--firmware", self.firmware.name if self.firmware else ""]
        if self.pipe.lower() != DEFAULT_PIPE.lower():
            args += ["--socket", self.pipe]
        return args

    def cwd(self) -> str:
        return str(self.firmware.parent) if self.firmware else str(folder())


def pipe_exists(pipe: str = DEFAULT_PIPE) -> bool:
    """Whether a named pipe is open now, by listing ``\\\\.\\pipe\\`` (which, unlike opening it, takes no instance)."""
    if sys.platform != "win32" or not pipe.lower().startswith(PIPE_PREFIX):
        return False
    name = pipe[len(PIPE_PREFIX):].lower()
    try:
        return any(n.lower() == name for n in os.listdir(PIPE_PREFIX))
    except OSError:
        return False


# -- the adapter ---------------------------------------------------------------------------------------------------

@dataclass(frozen=True)
class UsbDevice:
    usb_id: str            # VID:PID, upper case
    name: str
    driver: str            # the Windows service bound to it: WinUSB after Zadig, the vendor's driver before
    network: bool          # Windows sees a network adapter (its own Wi-Fi driver, not Zadig's yet)

    @property
    def zadig(self) -> bool:
        return self.driver.lower() in ZADIG_DRIVERS


def _present(instance: str) -> bool:
    import ctypes

    devinst = ctypes.c_ulong(0)
    try:
        return ctypes.windll.cfgmgr32.CM_Locate_DevNodeW(ctypes.byref(devinst), ctypes.c_wchar_p(instance), 0) == 0
    except (AttributeError, OSError):
        return True


def _description(value: str) -> str:
    """``@oem12.inf,%desc%;Realtek 8812BU`` -> ``Realtek 8812BU``."""
    return value.rsplit(";", 1)[-1].strip() if value else ""


def usb_devices() -> list[UsbDevice]:
    """The USB devices plugged in now that are either on a Zadig driver (WinUSB, libusbK, libusb0) or network
    adapters still on their Windows driver: the candidates for ldnd's ``--usb``. Zadig's first. [] off Windows."""
    if sys.platform != "win32":
        return []
    import winreg

    found: dict[str, UsbDevice] = {}
    try:
        usb = winreg.OpenKey(winreg.HKEY_LOCAL_MACHINE, r"SYSTEM\CurrentControlSet\Enum\USB")
    except OSError:
        return []
    with usb:
        for i in range(4096):
            try:
                hardware = winreg.EnumKey(usb, i)
            except OSError:
                break
            m = HARDWARE_ID.match(hardware)
            if not m:
                continue
            usb_id = f"{m.group(1).upper()}:{m.group(2).upper()}"
            try:
                hw = winreg.OpenKey(usb, hardware)
            except OSError:
                continue
            with hw:
                for j in range(256):
                    try:
                        instance = winreg.EnumKey(hw, j)
                    except OSError:
                        break
                    values: dict[str, str] = {}
                    try:
                        with winreg.OpenKey(hw, instance) as key:
                            for name in ("service", "devicedesc", "friendlyname", "classguid"):     # value names ignore case
                                try:
                                    values[name] = str(winreg.QueryValueEx(key, name)[0])
                                except OSError:
                                    pass
                    except OSError:
                        continue
                    driver = values.get("service", "")
                    network = values.get("classguid", "").lower() == NET_CLASS
                    if driver.lower() not in ZADIG_DRIVERS and not network:
                        continue
                    if not _present(f"USB\\{hardware}\\{instance}"):
                        continue
                    device = UsbDevice(usb_id, _description(values.get("friendlyname") or values.get("devicedesc", ""))
                                       or usb_id, driver, network)
                    if usb_id not in found or (device.zadig and not found[usb_id].zadig):
                        found[usb_id] = device
    return sorted(found.values(), key=lambda d: (not d.zadig, d.name.lower()))


# -- the process ---------------------------------------------------------------------------------------------------

_job = None          # Windows: the job that holds ldnd.exe, closed (and ldnd with it) when this process ends


def _contain(proc: subprocess.Popen) -> bool:
    """Windows: put ldnd.exe in a job that kills it when this app ends, however it ends (a closed window that skips
    the close hook, a crash, Task Manager), so no ldnd is left holding the adapter. -> whether it is in one."""
    global _job
    if sys.platform != "win32":
        return False
    import ctypes
    from ctypes import wintypes

    kernel32 = ctypes.WinDLL("kernel32", use_last_error=True)
    kernel32.CreateJobObjectW.restype = wintypes.HANDLE
    kernel32.CreateJobObjectW.argtypes = [ctypes.c_void_p, wintypes.LPCWSTR]
    kernel32.SetInformationJobObject.argtypes = [wintypes.HANDLE, ctypes.c_int, ctypes.c_void_p, wintypes.DWORD]
    kernel32.AssignProcessToJobObject.argtypes = [wintypes.HANDLE, wintypes.HANDLE]
    if _job is None:
        class Basic(ctypes.Structure):
            _fields_ = [("per_process_user_time_limit", ctypes.c_int64), ("per_job_user_time_limit", ctypes.c_int64),
                        ("limit_flags", wintypes.DWORD), ("minimum_working_set_size", ctypes.c_size_t),
                        ("maximum_working_set_size", ctypes.c_size_t), ("active_process_limit", wintypes.DWORD),
                        ("affinity", ctypes.c_size_t), ("priority_class", wintypes.DWORD),
                        ("scheduling_class", wintypes.DWORD)]

        class Extended(ctypes.Structure):
            _fields_ = [("basic_limit_information", Basic), ("io_info", ctypes.c_uint64 * 6),
                        ("process_memory_limit", ctypes.c_size_t), ("job_memory_limit", ctypes.c_size_t),
                        ("peak_process_memory_used", ctypes.c_size_t), ("peak_job_memory_used", ctypes.c_size_t)]

        job = kernel32.CreateJobObjectW(None, None)
        if not job:
            return False
        info = Extended()
        info.basic_limit_information.limit_flags = 0x2000          # JOB_OBJECT_LIMIT_KILL_ON_JOB_CLOSE
        if not kernel32.SetInformationJobObject(job, 9, ctypes.byref(info), ctypes.sizeof(info)):   # extended limits
            kernel32.CloseHandle(job)
            return False
        _job = job
    return bool(kernel32.AssignProcessToJobObject(_job, int(proc._handle)))

class Daemon:
    """ldnd.exe as a child of the app, kept running across runs (it serves one connection after another) and ended
    when the app closes. Its output is kept (``lines``), passed to ``on_line`` and written to ``log_path``."""

    def __init__(self, log_path: Path | None = None, on_line: Callable[[str], None] | None = None,
                 keep: int = 400) -> None:
        self.log_path = log_path
        self.on_line = on_line
        self.lines: deque[str] = deque(maxlen=keep)
        self.proc: subprocess.Popen | None = None
        self.args: list[str] = []
        self.pipe = DEFAULT_PIPE
        self.exit_code: int | None = None
        self._lock = threading.Lock()

    def running(self) -> bool:
        return self.proc is not None and self.proc.poll() is None

    def state(self) -> str:
        """"off" (never started or stopped), "starting", "ready" (its pipe is open) or "exited" (it ended itself)."""
        if self.proc is None:
            return "off"
        if self.running():
            return "ready" if pipe_exists(self.pipe) else "starting"
        return "exited" if self.exit_code is not None else "off"

    def start(self, setup: Setup) -> None:
        """Start ldnd.exe for ``setup`` (stopping a copy of ours started with other arguments). Raises OSError or
        ValueError when it cannot be started."""
        problems = setup.problems()
        if problems:
            raise ValueError("; ".join(problems))
        args = setup.command()
        with self._lock:
            if self.running():
                if args == self.args:
                    return
                self._stop_locked()
            self.lines.clear()
            self.args, self.pipe, self.exit_code = args, setup.pipe, None
            log = None
            if self.log_path is not None:
                try:
                    self.log_path.parent.mkdir(parents=True, exist_ok=True)
                    log = self.log_path.open("w", encoding="utf-8")
                except OSError:
                    log = None
            self.proc = proc = subprocess.Popen(args, cwd=setup.cwd(), stdin=subprocess.DEVNULL,
                                                stdout=subprocess.PIPE, stderr=subprocess.STDOUT, text=True,
                                                encoding="utf-8", errors="replace", bufsize=1, **NO_WINDOW)
            _contain(proc)
        self._take(f"$ {subprocess.list2cmdline(args)}", log)
        threading.Thread(target=self._pump, args=(proc, log), daemon=True, name="ldnd").start()

    def _take(self, line: str, log) -> None:
        self.lines.append(line)
        if log is not None:
            try:
                log.write(line + "\n")
                log.flush()
            except (OSError, ValueError):
                pass
        if self.on_line:
            self.on_line(line)

    def _pump(self, proc: subprocess.Popen, log) -> None:
        try:
            for raw in proc.stdout:
                line = raw.rstrip("\r\n")
                if line.strip():
                    self._take(line, log)
        except (OSError, ValueError):
            pass
        code = proc.wait()
        if proc is self.proc:
            self.exit_code = code
            self._take(f"(ldnd.exe exited with code {code})", log)
        if log is not None:
            try:
                log.close()
            except OSError:
                pass

    def wait_ready(self, timeout: float = START_WAIT) -> bool:
        """Wait until its pipe is open (True), it ends, or ``timeout`` passes."""
        end = time.monotonic() + timeout
        while time.monotonic() < end:
            if not self.running():
                return False
            if pipe_exists(self.pipe):
                return True
            time.sleep(0.2)
        return False

    def stop(self) -> None:
        with self._lock:
            stopped = self._stop_locked()
        if stopped:
            self._take("(ldnd.exe stopped)", None)

    def _stop_locked(self) -> bool:
        """-> whether a running ldnd.exe was stopped."""
        proc = self.proc
        if proc is None or proc.poll() is not None:
            return False
        self.proc = None
        proc.terminate()
        try:
            proc.wait(3.0)
        except subprocess.TimeoutExpired:
            proc.kill()
        return True
