"""Builds the Android app: the local wheels, PKHeX for Android (build_native.py, once), the staged sources
(stage.py), then the APK. Run with the repository's Python 3.13 from the repository root:

    python examples/android/build.py [--release] [--emulator] [--install DEVICE]

Adapted from pokeldn's examples/android/build.py (Decryptu/pokeldn, AGPL-3.0).
"""
import argparse
import glob
import os
import shutil
import subprocess
import sys
from pathlib import Path

HERE = Path(__file__).resolve().parent
WHEELS = HERE / "wheels"
# Pure-Python wheels the Android build installs from files: sdists it cannot build, and msgpack without its C
# extension (build.gradle).
LOCAL = (("esptool==5.6.0", {}), ("esp-pylib==1.2.1", {}), ("intelhex==2.3.0", {}), ("reedsolo==1.7.0", {}),
         ("msgpack==1.2.4", {"MSGPACK_PUREPYTHON": "1"}))
PHONE, EMULATOR = "arm64-v8a", "x86_64"


def android_home() -> str:
    """ANDROID_HOME, else ANDROID_SDK_ROOT, else where Android Studio puts the SDK on this system."""
    found = os.environ.get("ANDROID_HOME") or os.environ.get("ANDROID_SDK_ROOT")
    if found:
        return found
    if sys.platform == "win32":
        return str(Path(os.environ.get("LOCALAPPDATA", Path.home() / "AppData/Local")) / "Android/Sdk")
    return str(Path.home() / ("Library/Android/sdk" if sys.platform == "darwin" else "Android/Sdk"))


def gradle() -> str:
    """AGP 8.13 needs Gradle 8.13 to 9.5: GRADLE, else the newest 9.5 or older wrapper download, else PATH."""
    if os.environ.get("GRADLE"):
        return os.environ["GRADLE"]
    script = "gradle.bat" if sys.platform == "win32" else "gradle"
    home = Path(os.environ.get("GRADLE_USER_HOME") or Path.home() / ".gradle")
    found = sorted(glob.glob(str(home / "wrapper/dists/gradle-*-bin/*/gradle-*/bin" / script)))

    def version(path):
        return tuple(int(n) for n in Path(path).parents[1].name.removeprefix("gradle-").split(".") if n.isdigit())
    usable = sorted((g for g in found if (8, 13) <= version(g) < (9, 6)), key=version)
    return usable[-1] if usable else shutil.which("gradle") or "gradle"


def without_scripts(wheel: Path) -> None:
    """Drop a wheel's command-line launchers (entry_points.txt), which the app never runs: on a Windows build machine
    pip writes .exe launchers for them that Chaquopy refuses ("invalid path in RECORD", esptool's ``esptool.py``)."""
    import zipfile

    with zipfile.ZipFile(wheel) as source:
        names = [n for n in source.namelist() if not n.endswith(".dist-info/entry_points.txt")]
        if len(names) == len(source.namelist()):
            return
        files = {n: source.read(n) for n in names}
    record = next(n for n in names if n.endswith(".dist-info/RECORD"))
    files[record] = b"".join(line for line in files[record].splitlines(keepends=True)
                             if b"/entry_points.txt," not in line)
    part = wheel.with_suffix(".part")
    with zipfile.ZipFile(part, "w", zipfile.ZIP_DEFLATED) as out:
        for name in names:
            out.writestr(name, files[name])
    part.replace(wheel)


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument("--release", action="store_true", help="assembleRelease instead of assembleDebug")
    parser.add_argument("--emulator", action="store_true", help="also build for the x86_64 emulator")
    parser.add_argument("--native", action="store_true", help="rebuild PKHeX even when present")
    parser.add_argument("--no-pkhex", action="store_true",
                        help="build without PKHeX when it is not built yet (it builds on Linux or macOS only)")
    parser.add_argument("--install", metavar="DEVICE", help="adb install the APK on this device")
    args = parser.parse_args()
    env = dict(os.environ)
    env["ANDROID_HOME"] = android_home()
    abis = [PHONE, EMULATOR] if args.emulator else [PHONE]
    env["POKEUDS_ANDROID_ABIS"] = ",".join(abis)
    WHEELS.mkdir(exist_ok=True)
    for spec, extra in LOCAL:
        name, version = spec.split("==")
        if not list(WHEELS.glob(f"{name.replace('-', '_')}-{version}-*.whl")):
            subprocess.run([sys.executable, "-m", "pip", "wheel", "--no-deps", "--no-binary", ":all:",
                            "-w", str(WHEELS), spec], check=True, env={**env, **extra})
    for wheel in WHEELS.glob("*.whl"):
        without_scripts(wheel)
    missing = [abi for abi in abis if not (HERE / "jniLibs" / abi / "libpokeuds_pkhex.so").is_file()]
    if missing and args.no_pkhex:
        print("No PKHeX for", ", ".join(missing), "- the app's Gifts, Bank checks and Builder will say PKHeX is missing.")
    elif args.native or missing:
        subprocess.run([sys.executable, str(HERE / "build_native.py"), *(abis if args.native else missing)],
                       check=True, env=env)
    subprocess.run([sys.executable, str(HERE / "stage.py")], check=True, env=env)
    env.setdefault("POKEUDS_ANDROID_BUILD_PYTHON", sys.executable)
    task = "assembleRelease" if args.release else "assembleDebug"
    subprocess.run([gradle(), "-p", str(HERE), "--no-daemon", "--console=plain", task], check=True, env=env)
    kind = "release" if args.release else "debug"
    apk = HERE / "build" / "outputs" / "apk" / kind / f"pokeuds-{kind}.apk"
    print("APK:", apk)
    if args.install:
        subprocess.run(["adb", "-s", args.install, "install", "-r", str(apk)], check=True)
    return 0


if __name__ == "__main__":
    sys.exit(main())
