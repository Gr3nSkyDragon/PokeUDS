"""Builds the iOS app without an Xcode project: BeeWare's Python for iOS, the app's code (examples/android/stage.py's
files), the pure-Python packages, pycryptodome's C code, PKHeX as a library, then the bundle, an unsigned .ipa for
AltStore or SideStore to sign, or an install on the booted simulator. macOS with Xcode only. Run from the repository
root with Python 3.13:

    python examples/ios/build.py [--device] [--install] [--no-pkhex]

Adapted from pokeldn's examples/ios/build.py (Decryptu/pokeldn, AGPL-3.0).
"""

from __future__ import annotations

import argparse
import ast
import os
import plistlib
import re
import shutil
import subprocess
import sys
import tarfile
import urllib.request
import zipfile
from pathlib import Path

HERE = Path(__file__).resolve().parent
ROOT = HERE.parents[1]
BUILD = HERE / "build"
SUPPORT = HERE / "support"
PYTHON_RELEASE = "3.13-b16"   # beeware/Python-Apple-support
PYTHON_ASSET = "Python-3.13-iOS-support.b16.tar.gz"
BUNDLE_ID = "org.pokeuds.app"
NAME = "PokeUDS"
MIN_IOS = "15.0"
# The pure-Python packages the interface and a trade use, pinned as examples/android/build.gradle pins them; esptool and
# what it pulls in are left out (a board is flashed from a computer), and FastAPI (pydantic-core has no iOS build) is
# examples/android/src/python/fastapi.
PACKAGES = ("pyserial==3.5", "certifi==2026.10.23", "flet==1.1.2", "flet-web==1.1.2", "repath==0.9.0", "six==1.17.0",
            "oauthlib==4.0.0", "httpx==0.28.1", "httpcore==1.0.9", "anyio==4.15.1", "sniffio==1.3.1", "idna==3.20",
            "typing_extensions==4.16.0", "starlette==1.7.0", "uvicorn==0.54.0", "h11==0.16.0", "click==8.5.0",
            "websockets==17.4")
CRYPTO = "pycryptodome==3.21.0"
# Built from sdists into pure-Python wheels, as examples/android/build.py builds them: msgpack, which Flet's protocol
# imports (without it the interface never starts and the app shows an empty page), without its C extension.
LOCAL = (("msgpack==1.2.4", {"MSGPACK_PUREPYTHON": "1"}),)


def run(*cmd, **kw):
    subprocess.run([str(c) for c in cmd], check=True, **kw)


def support() -> Path:
    """BeeWare's Python.xcframework, downloaded once into support/."""
    framework = SUPPORT / "Python.xcframework"
    if not framework.is_dir():
        SUPPORT.mkdir(exist_ok=True)
        archive = SUPPORT / PYTHON_ASSET
        url = f"https://github.com/beeware/Python-Apple-support/releases/download/{PYTHON_RELEASE}/{PYTHON_ASSET}"
        print("Downloading", url)
        urllib.request.urlretrieve(url, archive)
        with tarfile.open(archive) as tar:
            tar.extractall(SUPPORT, filter="data")
    return framework


class Target:
    def __init__(self, device: bool):
        self.device = device
        self.sdk = "iphoneos" if device else "iphonesimulator"
        self.slice = "ios-arm64" if device else "ios-arm64_x86_64-simulator"
        self.triple = f"arm64-apple-ios{MIN_IOS}" + ("" if device else "-simulator")
        self.platform = "iPhoneOS" if device else "iPhoneSimulator"
        self.soabi = "iphoneos" if device else "iphonesimulator"

    def clang(self, *args):
        run("xcrun", "-sdk", self.sdk, "clang", "-target", self.triple, *args)


def stage_code(app: Path) -> None:
    """The same files as the Android app (examples/android/stage.py), the FastAPI stand-in and ios_gui.py."""
    sys.path.insert(0, str(ROOT / "examples" / "android"))
    import stage

    print(f"Staged {stage.stage(app)} files of the app's code and data")
    shutil.copytree(ROOT / "examples/android/src/python/fastapi", app / "fastapi",
                    ignore=shutil.ignore_patterns("__pycache__"))
    shutil.copy2(HERE / "src/python/ios_gui.py", app / "ios_gui.py")


def pure_packages(target: Target, packages: Path) -> None:
    wheels = BUILD / "wheels"
    wheels.mkdir(parents=True, exist_ok=True)
    for spec, extra in LOCAL:
        name, version = spec.split("==")
        if not list(wheels.glob(f"{name}-{version}-*.whl")):
            run(sys.executable, "-m", "pip", "wheel", "--quiet", "--no-deps", "--no-binary", ":all:", "-w", wheels, spec,
                env={**os.environ, **extra})
        run(sys.executable, "-m", "pip", "install", "--quiet", "--no-deps", "--no-compile", "--target", packages,
            next(wheels.glob(f"{name}-{version}-*.whl")))
    run(sys.executable, "-m", "pip", "install", "--quiet", "--no-deps", "--no-compile", "--only-binary", ":all:",
        "--platform", f"ios_13_0_arm64_{target.soabi}", "--platform", "any", "--python-version", "3.13",
        "--implementation", "cp", "--target", packages, *PACKAGES)


def crypto_extensions(setup_py: Path):
    """(module, sources, include dirs, macros) for each Extension(...) pycryptodome's setup.py lists with literal
    arguments; the file itself runs setup() and probes the host's compiler."""
    for node in ast.walk(ast.parse(setup_py.read_text())):
        if isinstance(node, ast.Call) and getattr(node.func, "id", "") == "Extension":
            try:
                name = ast.literal_eval(node.args[0])
                kw = {k.arg: ast.literal_eval(k.value) for k in node.keywords
                      if k.arg in ("sources", "include_dirs", "define_macros")}
            except ValueError:
                continue
            yield name, kw.get("sources", []), kw.get("include_dirs", []), kw.get("define_macros", [])


def crypto(target: Target, framework: Path, packages: Path, work: Path) -> None:
    """pycryptodome's ctypes libraries, compiled for the target: PyPI has no iOS wheel."""
    sources = work / "sources"
    sources.mkdir(parents=True, exist_ok=True)
    if not list(sources.glob("pycryptodome-*")):
        run(sys.executable, "-m", "pip", "download", "--quiet", "--no-deps", "--no-binary", ":all:", "-d", sources, CRYPTO)
        with tarfile.open(next(sources.glob("pycryptodome-*.tar.gz"))) as tar:
            tar.extractall(sources, filter="data")
    include = framework / target.slice / "include" / "python3.13"
    cflags = ["-O2", "-fPIC", "-dynamiclib", "-undefined", "dynamic_lookup"]
    src = next(p for p in sources.glob("pycryptodome-*") if p.is_dir())
    shutil.copytree(src / "lib" / "Crypto", packages / "Crypto", dirs_exist_ok=True,
                    ignore=shutil.ignore_patterns("*.c", "*.h", "SelfTest"))
    for name, files, includes, macros in crypto_extensions(src / "setup.py"):
        if any(x in name for x in ("aesni", "clmul")):    # x86 only
            continue
        out = packages / (name.replace(".", "/") + f".cpython-313-{target.soabi}.so")
        out.parent.mkdir(parents=True, exist_ok=True)
        flags = [f"-D{k}" + ("" if v is None else f"={v}") for k, v in macros]
        flags += [f"-I{src / d}" for d in includes]
        target.clang(*cflags, *flags, "-DHAVE_STDINT_H", "-DPYCRYPTO_LITTLE_ENDIAN", "-DSYS_BITS=64",
                     "-DHAVE_UINT128", "-DHAVE_POSIX_MEMALIGN", "-I", include, "-o", out, *[src / f for f in files])


def pkhex(target: Target, bundle: Path) -> None:
    """services/pkhex compiled ahead of time as a library (Library.cs): iOS starts no second process, so
    pokeuds.pkhex runs its request loop on a thread (_Library)."""
    rid = "ios-arm64" if target.device else "iossimulator-arm64"
    out = BUILD / "pkhex" / rid
    library = out / "pokeuds-pkhex.dylib"
    project = ROOT / "services" / "pkhex" / "pokeuds-pkhex.csproj"
    sources = [*(ROOT / "services" / "pkhex").glob("*.cs"), project]
    if not library.is_file() or library.stat().st_mtime < max(p.stat().st_mtime for p in sources):
        run("dotnet", "publish", project, "-c", "Release", "-r", rid, "-o", out,
            "--artifacts-path", BUILD / "pkhex" / "artifacts",      # services/pkhex/bin stays the desktop's
            "-p:PublishAot=true", "-p:NativeLib=Shared", "-p:OutputType=Library", "-p:PublishSingleFile=false",
            "-p:EnableCompressionInSingleFile=false", "-p:PublishTrimmed=true", "-p:PublishAotUsingRuntimePack=true")
    folder = bundle / "Frameworks" / "pokeuds_pkhex.framework"
    folder.mkdir(parents=True, exist_ok=True)
    shutil.copy2(library, folder / "pokeuds_pkhex")
    run("install_name_tool", "-id", "@rpath/pokeuds_pkhex.framework/pokeuds_pkhex", folder / "pokeuds_pkhex")
    info = plistlib.loads((SUPPORT / "Python.xcframework" / "build" / "iOS-dylib-Info-template.plist").read_bytes())
    info.update(CFBundleExecutable="pokeuds_pkhex", CFBundleIdentifier=f"{BUNDLE_ID}.pkhex")
    (folder / "Info.plist").write_bytes(plistlib.dumps(info))


def frameworks(app_root: Path, base: Path) -> None:
    """Every .so under ``base`` becomes Frameworks/<module>.framework with a .fwork file in its place, as
    Python.xcframework/build/utils.sh does: iOS loads code only from frameworks."""
    template = SUPPORT / "Python.xcframework" / "build" / "iOS-dylib-Info-template.plist"
    for so in sorted(base.rglob("*.so")):
        module = ".".join(so.relative_to(base).with_suffix("").parts).split(".cpython")[0].split(".abi3")[0]
        folder = app_root / "Frameworks" / f"{module}.framework"
        folder.mkdir(parents=True, exist_ok=True)
        info = plistlib.loads(template.read_bytes())
        info.update(CFBundleExecutable=module, CFBundleIdentifier=f"{BUNDLE_ID}.{module}".replace("_", "-"))
        (folder / "Info.plist").write_bytes(plistlib.dumps(info))
        shutil.move(so, folder / module)
        so.with_suffix(".fwork").write_text(str(folder.relative_to(app_root) / module))
        (folder / f"{module}.origin").write_text(str(so.with_suffix(".fwork").relative_to(app_root)))


def icon(bundle: Path) -> dict:
    """gui/assets/icon.png scaled to the iPhone's and iPad's home-screen sizes (sips, which macOS has)."""
    sizes = {"AppIcon60x60@2x.png": 120, "AppIcon60x60@3x.png": 180, "AppIcon76x76@2x~ipad.png": 152}
    for name, px in sizes.items():
        run("sips", "-z", px, px, ROOT / "gui/assets/icon.png", "--out", bundle / name, stdout=subprocess.DEVNULL)
    return {"CFBundleIcons": {"CFBundlePrimaryIcon": {"CFBundleIconFiles": ["AppIcon60x60"]}},
            "CFBundleIcons~ipad": {"CFBundlePrimaryIcon": {"CFBundleIconFiles": ["AppIcon60x60", "AppIcon76x76"]}}}


def info_plist(target: Target) -> dict:
    version = re.search(r'__version__ = "([^"]+)"', (ROOT / "pokeuds" / "__init__.py").read_text())[1]
    return {
        "CFBundleIdentifier": BUNDLE_ID, "CFBundleName": NAME, "CFBundleDisplayName": NAME,
        "CFBundleExecutable": NAME, "CFBundlePackageType": "APPL", "CFBundleVersion": version,
        "CFBundleShortVersionString": version, "CFBundleSupportedPlatforms": [target.platform],
        "MinimumOSVersion": MIN_IOS, "UIDeviceFamily": [1, 2], "UILaunchScreen": {},
        "UIRequiredDeviceCapabilities": ["arm64"], "LSRequiresIPhoneOS": True,
        "NSBluetoothAlwaysUsageDescription": "PokeUDS reaches its ESP32 board over Bluetooth.",
        "NSAppTransportSecurity": {"NSAllowsLocalNetworking": True},
        "UIApplicationSceneManifest": {"UIApplicationSupportsMultipleScenes": False, "UISceneConfigurations": {
            "UIWindowSceneSessionRoleApplication": [{"UISceneConfigurationName": "Default",
                                                     "UISceneDelegateClassName": "SceneDelegate"}]}},
        "UIFileSharingEnabled": True, "LSSupportsOpeningDocumentsInPlace": True,
        "UISupportedInterfaceOrientations": ["UIInterfaceOrientationPortrait", "UIInterfaceOrientationLandscapeLeft",
                                             "UIInterfaceOrientationLandscapeRight"],
    }


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument("--device", action="store_true", help="build for iPhone and iPad and write an unsigned .ipa")
    parser.add_argument("--install", action="store_true", help="install and launch on the booted simulator")
    parser.add_argument("--no-pkhex", action="store_true", help="leave PKHeX out (Gifts and legality checks say so)")
    args = parser.parse_args()
    if sys.platform != "darwin":
        raise SystemExit("The iOS app builds on macOS with Xcode (the release workflow's ios job does it).")
    target = Target(args.device)
    framework = support()
    work = BUILD / target.sdk
    bundle = work / f"{NAME}.app"
    if bundle.exists():
        shutil.rmtree(bundle)
    bundle.mkdir(parents=True)

    target.clang("-fobjc-arc", "-O2", "-F", framework / target.slice, "-framework", "Python", "-framework", "UIKit",
                 "-framework", "CoreGraphics", "-framework", "WebKit", "-framework", "CoreBluetooth",
                 "-framework", "UniformTypeIdentifiers", "-Xlinker", "-rpath", "-Xlinker", "@executable_path/Frameworks",
                 "-o", bundle / NAME, HERE / "src" / "main.m")
    info = info_plist(target)
    info.update(icon(bundle))
    (bundle / "Info.plist").write_bytes(plistlib.dumps(info))
    shutil.copytree(framework / target.slice / "Python.framework", bundle / "Frameworks" / "Python.framework",
                    symlinks=True)
    lib = bundle / "python" / "lib"
    shutil.copytree(framework / "lib", lib, ignore=shutil.ignore_patterns("libpython*.dylib"))
    shutil.copytree(framework / target.slice / "lib-arm64", lib, dirs_exist_ok=True,
                    ignore=shutil.ignore_patterns("libpython*.dylib"))
    stage_code(bundle / "app")
    packages = bundle / "app_packages"
    pure_packages(target, packages)
    crypto(target, framework, packages, work)
    for base in (lib / "python3.13" / "lib-dynload", packages):
        frameworks(bundle, base)
    if not args.no_pkhex:
        pkhex(target, bundle)

    if not args.device:
        for fw in sorted((bundle / "Frameworks").iterdir()):
            run("codesign", "--force", "--sign", "-", "--timestamp=none", fw)
        run("codesign", "--force", "--sign", "-", "--timestamp=none", bundle)
    print("App:", bundle)
    if args.device:
        ipa = BUILD / "PokeUDS-ios.ipa"
        with zipfile.ZipFile(ipa, "w", zipfile.ZIP_DEFLATED) as z:
            for path in sorted(bundle.rglob("*")):
                if path.is_symlink() or path.is_file():
                    z.write(path, Path("Payload") / path.relative_to(work))
        print("IPA (unsigned):", ipa)
    if args.install:
        run("xcrun", "simctl", "install", "booted", bundle)
        run("xcrun", "simctl", "launch", "booted", BUNDLE_ID)
    return 0


if __name__ == "__main__":
    sys.exit(main())
