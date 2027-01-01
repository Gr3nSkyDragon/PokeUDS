# iPhone and iPad app

The iOS app runs the desktop app's own interface on an iPhone or iPad, the same way the
[Android app](../android/README.md) does. Every page and trade is the code in `gui/` and `pokeuds/`; only the shell
in this folder is iOS's. It is adapted from [pokeldn](https://github.com/Decryptu/pokeldn)'s iOS app (AGPL-3.0),
which works the same way.

Status: experimental. The Python side's tests pass off iOS (`tests/test_ios.py`, `tests/test_ble.py`). On an
iPhone, only Gen 5 Mystery Gifts have been tested, and one can still stop partway; it has not traded yet.

## The board, over Bluetooth

An iPhone app cannot open a USB serial device, so the app reaches the ESP32 over **Bluetooth LE**. The board needs
USB only for power: a charger, a power bank or a computer.

Classic Bluetooth needs Apple's MFi programme, so the board must use Bluetooth LE. These chips have it:

| chip | Bluetooth | works with the iPhone app |
|---|---|---|
| ESP32-S3 | LE only | yes |
| ESP32-C3 | LE only | yes |
| ESP32-C6 | LE only | yes |
| ESP32 (classic) | Classic and LE | yes, over LE |
| ESP32-S2 | none | no: use it with a computer or an Android phone |

The board runs the Bluetooth firmware, **2.1-ble**. Install it once from the desktop app: on the Board page, choose
**Install 2.1-ble (Bluetooth, for iPhone)** (or `pokeuds board flash --line ble`). It is alpha on every chip: it has
not yet run on a board.

2.1-ble is 2.1-uds (the 3DS side and the DS side) plus a Bluetooth link to the app. It still answers over USB, so
the desktop app can use the same board. Whether the DS trades keep their timing with the app one Bluetooth connection
interval away (15 ms asked for) has not been tried, nor have the 3DS trades over Bluetooth.

### The link

The firmware is a NimBLE peripheral named `UDS Bridge XXXX`, the last four hex digits of its Bluetooth address. It
offers one GATT service:

| | UUID | |
|---|---|---|
| service | `6e6f6301-7364-4955-b9a5-55445342524b` | advertised |
| RX | `6e6f6302-7364-4955-b9a5-55445342524b` | the app writes here, without response |
| TX | `6e6f6303-7364-4955-b9a5-55445342524b` | the board notifies here |

Over it run the same COBS and CRC frames as over USB (`pokeuds/radio/esp32_wire.py`). While a central is subscribed
to TX, the board answers over Bluetooth and does not read USB. On connecting, it asks for the 2M PHY, 251-byte data
length, MTU 247 and a 15 ms connection interval. HELLO_ACK's second features byte (its 11th byte) has bit `0x01` (`FEATURE2_BLE`) set for the line.

The desktop app can use the link too, through [bleak](https://pypi.org/project/bleak/) (`pip install bleak`):
`--radio esp32:ble` takes the first board found, and `esp32:ble:NAME` or `esp32:ble:ADDRESS` names one.

## How it works

| piece | what it does |
|---|---|
| `src/main.m` | the app: it starts BeeWare's embedded Python on its own thread, which serves `gui/main.py` as Flet's web app on 127.0.0.1:8560 under a secret path new at each launch, and shows it in a full-screen WKWebView |
| `main.m` RadioBridge | CoreBluetooth: it scans for the service, connects, subscribes to TX, and carries the stream on a local socket, 127.0.0.1:47821. It writes its state to `Documents/.radio` (off, denied, scanning, connecting, ready) and the board's name to `.radio-name` |
| `main.m` FileBridge | a second local socket, 127.0.0.1:47822: `pick 0/1` (the document picker), `save PATH` (the export sheet), `open URL` (Safari) and `awake 0/1` (the screen stays on during a run) |
| `src/python/ios_gui.py` | sets the environment (`POKEUDS_PLATFORM=ios`, the data in Documents), loads pycryptodome's code from Frameworks, and starts the interface |
| `pokeuds/app/ios.py` | the board as pyserial's `socket://127.0.0.1:47821`, listed as the one serial port while it is ready, so the Board page, the check and the runs work unchanged; iOS's picker and export sheet in place of Flet's; Safari for links; old container paths in the settings moved to the new one |
| `pokeuds/app/runner.py` `InProcess` | runs a trade on the app's own interpreter, as on Android: iOS starts no second process |
| `services/pkhex/Library.cs` | PKHeX compiled ahead of time as a library (`pokeuds_pkhex.framework`); `pokeuds/pkhex.py` runs its request loop on a thread over two pipes |

Not in the iOS app: installing firmware (a phone cannot flash a board), the GBA page (Download Play), the USB Wi-Fi
adapter, and self-update. Below 760 points wide the interface shows the phone layout, as on Android
([Phones](../../docs/gui.md#phones)).

iOS gives the app a new container path on every install and update. Saved paths that point into the old container
are moved to the new one when the settings load.

## Build

Needs macOS with Xcode, Python 3.13 and the .NET 10 SDK.

```sh
python examples/ios/build.py            # the simulator build
python examples/ios/build.py --install  # and install it on the booted simulator
python examples/ios/build.py --device   # an unsigned build/PokeUDS-ios.ipa for iPhone and iPad
```

`build.py` downloads BeeWare's Python-Apple-support into `support/`, stages the app's sources
(`examples/android/stage.py`), adds the pure-Python packages, compiles pycryptodome's C code and PKHeX for iOS, and
makes the bundle in `build/`. `--no-pkhex` leaves PKHeX out (the Gifts page, legality checks and the Builder then say
it is missing). The simulator has no Bluetooth, so a board can only be reached from a phone.

### Releases

A `v*` tag's release workflow builds `PokeUDS-ios.ipa` on a macOS runner. It is unsigned: AltStore or SideStore
signs it on the phone with the player's own Apple ID.

### AltStore source

Players who add the source `https://gr3nskydragon.github.io/PokeUDS/altstore.json` to AltStore or SideStore
(Sources, +) install the app from there and are told when a new release has it. `.github/workflows/altstore.yml`
makes the source again whenever a release is published, unpublished, edited or deleted, with
`scripts/altstore_source.py`, and GitHub Pages serves it with the app's icon. Nothing is done by hand per release.

- It lists every **published** release that has `PokeUDS-ios.ipa`, newest version first; AltStore offers an update
  when the first one differs from the installed app. A draft is never listed: its files cannot be downloaded.
- `version` and `buildVersion` are the tag's version; `build.py` sets the bundle's `CFBundleShortVersionString` and
  `CFBundleVersion` to the same, and the script stops if the newest .ipa says another version.
- AltStore refuses an app whose permissions differ from the source's, so the bundle ID and every `...UsageDescription`
  text are read from the newest .ipa's `Info.plist`. The list of entitlements is empty: the .ipa is signed ad hoc
  with none, and AltStore's own signing ones are not listed.
- A release event runs on its tag, and GitHub Pages deploys only from `main` by default, so the workflow's first job
  starts it again on `main` to build and deploy. Run it by hand from the Actions tab to rebuild the source.
- Set up once: the repository's Settings, Pages, Source **GitHub Actions**. If the website is ever served from Pages
  too, this workflow must deploy it with the source: each Pages deploy replaces everything there.
- AltStore Classic and SideStore only. AltStore PAL (the EU) installs only apps notarized by Apple.

```bash
python scripts/altstore_source.py -o altstore.json --base-url https://gr3nskydragon.github.io/PokeUDS/
```

makes the same file locally from GitHub's releases.

## Self-test

Start the app with `--selftest` (for example `xcrun simctl launch booted org.pokeuds.app --selftest`). It writes one
`selftest PASS` or `selftest FAIL` line per check to `Documents/pokeuds.log`: AES, PKHeX, a demo-radio run on the
app's own interpreter, and, with a board in range, 50 HELLO round trips over Bluetooth with their average time.
