# Android app

The Android app runs the desktop app's own interface on a phone, with the ESP32 board on the phone's USB port: an
ESP32-S3, C3, C6 or S2 by its native USB port, or a classic ESP32 on a CP210x USB chip (`10c4:ea60`). Every page and
trade is the code in `gui/` and `pokeuds/`; only the shell in this folder is Android's. It is adapted from
[pokeldn](https://github.com/Decryptu/pokeldn)'s Android app (AGPL-3.0), which works the same way.

Status: experimental. The APK builds and the Python side's tests pass off Android (`tests/test_android.py`); it is
still being tested on real phones.

## How it works

| piece | what it does |
|---|---|
| `PokeudsActivity` | starts the embedded Python (Chaquopy), which serves `gui/main.py` as Flet's web app on 127.0.0.1:8550 under a secret path new at each launch, and shows it in a full-screen WebView |
| `src/python/android_gui.py` | sets the environment (`POKEUDS_PLATFORM=android`, the data in the app's private files) and starts the interface |
| `pokeuds/app/android.py` | the board as a pyserial port, `android://board`: `serial.Serial`, `serial_for_url` and the port list reach `UsbStream.java`, so the radio, the Board page and esptool run unchanged; Android's file pickers in place of Flet's; links open in the browser |
| `pokeuds/app/runner.py` `InProcess` | runs a trade on the app's own interpreter, since Android starts no second Python; it holds stdout, argv and the environment while it runs, and Stop raises KeyboardInterrupt in its thread |
| `Bridge.java` | USB state, the USB access prompt, Settings, the file pickers, the share sheet and the foreground service, called from Python |
| `UsbStream.java` | the board's serial link over Android's USB host API: CDC-ACM (native USB), or the CP210x through its vendor requests |
| `RunService.java` | a connected-device foreground service while a run holds the board |
| `src/python/fastapi/` | the part of FastAPI that Flet's web server uses, on starlette: pydantic-core has no Android build |
| `build_native.py` | PKHeX (`services/pkhex`) compiled ahead of time for linux-bionic, shipped as `libpokeuds_pkhex.so` and run as the PKHeX helper |

Below 760 points wide the interface shows a bottom tab bar (Trade, Gifts, GTS, Bank, More) and one panel at a time:
the Trade page switches between Games, Options and Session, the Gifts page between the list and the gift, the Docs
page between the list and the page ([Phones](../../docs/gui.md#phones)).

Not in the Android app: the GBA page (Download Play), the USB Wi-Fi adapter (ldnd.exe is a Windows program) and
self-update (the Update entry, under More, opens the release page; a new APK installs over the old one). Plugins install, but one that starts a program cannot.

The PKHeX helper's card editor reached card fields through C# `dynamic`, which code compiled ahead of time cannot run
(every card request failed with "Value cannot be null"); `Fields` in `services/pkhex/CardEditor.cs` does the same by
reflection, for every platform.

.NET loads OpenSSL with `dlopen("libssl.so")`, which on a phone finds Android's own libssl (BoringSSL). That lacks what
.NET needs, so the helper stopped with SIGABRT ("Cannot get required symbol a2d_ASN1_OBJECT from libssl") and the Gifts
page and the Builder said "PKHeX stopped answering" (0.3.0 and 0.3.1). `android_gui.py` now links `libssl.so` in the
app's files to Chaquopy's full OpenSSL 3 (`libssl_python.so`, which has every function .NET 10 requires) and puts that
folder first on the helper's `LD_LIBRARY_PATH`.

### WebView

These come from pokeldn's measurements, kept as they are:

- Android WebView sets its text zoom to the system font size, and above 100% Flutter's web engine draws text so large
  that the screens look empty: `PokeudsActivity` sets text zoom to 100%.
- An update that changes Flet would meet the last version's cached `main.dart.mjs` and never draw:
  `PokeudsActivity` clears the WebView's HTTP cache at every start.
- The interface needs Android System WebView 119 or later with WebGL. Before loading it, `PokeudsActivity` checks
  both and, if either is missing, shows a native screen with a Play Store link to the WebView package and "Continue
  anyway"; the same screen offers the update if the interface has not drawn after a minute.

## Build

Needs JDK 17 or later, Android SDK 36 and an NDK, Gradle 8.13 to 9.5 (AGP 8.13 fails on 9.6 and later), the .NET 10
SDK and Python 3.13.

```sh
python examples/android/build.py
```

`build.py` builds the local wheels into `wheels/` (sdists the Android build cannot compile, msgpack without its C
extension, and no command-line launchers, which Chaquopy refuses when the build machine is Windows), PKHeX into
`jniLibs/` when it is missing (`--native` rebuilds it), the staged sources into `staged/` (`stage.py`), then the APK,
`build/outputs/apk/debug/pokeuds-debug.apk`. `--release` builds the release APK; `--emulator` adds the x86_64
emulator's code beside the phones' arm64; `--install DEVICE` installs it with adb.

Without `ANDROID_HOME` or `ANDROID_SDK_ROOT`, the SDK is looked for where Android Studio installs it. `GRADLE` names a
Gradle; otherwise the newest usable one in the Gradle wrapper downloads (`GRADLE_USER_HOME`) is taken.

PKHeX compiled ahead of time for Android builds on Linux or macOS only: .NET's native compiler does not cross-compile
from Windows. On Windows, `--no-pkhex` builds the APK without it (the Gifts page, legality checks and the Builder then
say PKHeX is missing); the release workflow builds the full APK on Linux.

### Releases

A `v*` tag's release workflow builds `PokeUDS-android-arm64.apk` with `--release`, numbered by the run so each installs
as an update, and signs it with the release key in the `ANDROID_RELEASE_KEYSTORE` and `ANDROID_RELEASE_PASSWORD`
secrets. `python scripts/android_release_key.py` makes that key once and writes both values to paste into GitHub. An
APK signed with another key does not install over it: a phone holding one uninstalls it first, which loses the app's
bank and settings. Without the secrets a tag's release stops at its first Android step: an APK signed with a throwaway debug key installs over nothing (0.3.0's was, so its players uninstall once to reach the first one signed with the release key).

The APK carries no keys or Pokemon. The player picks `aes_keys.txt` in Settings; Android's picker copies it into the
app's private files.

## Self-test

```sh
adb shell am start -n org.pokeuds.app/.PokeudsActivity --ez selftest true
adb logcat -s PokeUDS
```

About 15 s after start it logs one `selftest PASS` or `selftest FAIL` line per check: every module a trade imports,
AES, PKHeX building a card, a demo-radio run on the app's own interpreter, the USB state and port list, and the bundled
firmware images. `--es only pkhex` runs the checks whose name holds that text. No board is needed.

The foreground service starts only while the app holds USB access to the board: Android 14 refuses a connected-device
service without it and then stops the app.
