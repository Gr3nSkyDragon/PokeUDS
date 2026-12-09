"""Builds PKHeX (services/pkhex) for Android into jniLibs/<abi>/libpokeuds_pkhex.so, compiled ahead of time for
linux-bionic, where Android installs it as a file the app runs as its PKHeX helper. Needs the .NET 10 SDK and the
Android NDK. ``python build_native.py [ABI...]`` (default arm64-v8a). Adapted from pokeldn's build_native.py."""
import os
import shutil
import subprocess
import sys
from pathlib import Path

from build import android_home

HERE = Path(__file__).resolve().parent
ROOT = HERE.parents[1]
RIDS = {"arm64-v8a": "linux-bionic-arm64", "x86_64": "linux-bionic-x64"}

sdk = Path(android_home())
ndk = Path(os.environ.get("ANDROID_NDK_HOME") or max((sdk / "ndk").iterdir()))
toolchain = next((ndk / "toolchains/llvm/prebuilt").iterdir())
exe = ".exe" if sys.platform == "win32" else ""
for abi in sys.argv[1:] or ["arm64-v8a"]:
    rid = RIDS[abi]
    libs = HERE / "jniLibs" / abi
    libs.mkdir(parents=True, exist_ok=True)
    out = HERE / "build" / "pkhex" / abi
    clang = toolchain / "bin" / ("clang" + exe)   # ILCompiler names the linux-bionic target itself
    subprocess.run(["dotnet", "publish", str(ROOT / "services/pkhex/pokeuds-pkhex.csproj"), "-c", "Release",
                    "-r", rid, "-o", str(out), "--artifacts-path", str(HERE / "build" / "pkhex-artifacts"),
                    "-p:PublishAot=true", "-p:PublishSingleFile=false", "-p:EnableCompressionInSingleFile=false",
                    "-p:IncludeNativeLibrariesForSelfExtract=false", "-p:PublishTrimmed=true",
                    "-p:DisableUnsupportedError=true", "-p:PublishAotUsingRuntimePack=true",
                    f"-p:CppCompilerAndLinker={clang}", f"-p:SysRoot={toolchain / 'sysroot'}",
                    f"-p:ObjCopyName={toolchain / 'bin' / ('llvm-objcopy' + exe)}", "-p:LinkerFlavor=lld"], check=True)
    shutil.copy2(out / "pokeuds-pkhex", libs / "libpokeuds_pkhex.so")
    print("PKHeX for", abi, "->", libs / "libpokeuds_pkhex.so")
