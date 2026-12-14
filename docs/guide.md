# Start here

PokeUDS trades with the Pokemon games on a real Nintendo 3DS or DS over local wireless. Your computer, with an ESP32
board plugged in, stands in for a second console: the 3DS or DS sees another player and trades with it. Nothing is
installed on the console. PokeUDS can also send Mystery Gifts the way an event distribution did, and keeps every Pokemon
it receives in a bank.

PokeUDS is an **alpha**: keep backups of anything you trade away.

## What you need

- **A radio.** An ESP32-S3 board is the one tested most; the C3, C6 and S2 work too, and the classic ESP32 is an
  alpha. PokeUDS includes the board's firmware, so there is nothing else to download. Trading through a USB Wi-Fi
  adapter instead is experimental and Windows only: see [Hardware](hardware.md#usb-wi-fi-adapter-windows).
- **`aes_keys.txt`**, the same file Azahar uses, for the 3DS games. It needs the keyslot 0x2D key (`slot0x2DKeyN`,
  or `slot0x2DKeyX`, `slot0x2DKeyY` and `generatorConstant`). Dump it from your own 3DS
  ([how to dump your AES keys](https://codeberg.org/oob/citra/wiki/AES-Keys.md)), or use **Import Azahar Keys** in
  Settings to take it from an installed Azahar. Without it PokeUDS can only scan. The DS games do not need it.
- **For Gen 7 Mystery Gifts only:** your own dump of the Gen 7 Local Distributor (00040000001A8900), as a CXI, a CCI
  (`.cci`/`.3ds`) or its `code.bin`, from which Settings takes the signing key once ([Mystery Gift](mystery_gift.md)).

## Installing

Download the app from the [releases](https://github.com/Gr3nSkyDragon/PokeUDS/releases). It carries everything,
PKHeX included: nothing else to install or download.

### Windows

Download `PokeUDS-windows.zip`, unzip it anywhere you can write (Documents, the Desktop, a USB drive) and run
`PokeUDS/PokeUDS.exe`. Keep `PokeUDS.exe` in that folder, beside `_internal`; to start it from the Desktop, use the
app's **Create desktop shortcut** (or make a shortcut yourself). A `PokeUDS.exe` moved out of the folder anyway
still finds it: it opens the folder the app last ran from, or looks for it and asks.

Everything the app keeps stays in its own folder: your Pokemon in `PokeUDS/Bank`, received files in
`PokeUDS/received`, and its settings, sprites and plugins in `PokeUDS/Data` (hidden). Nothing is written to your
user profile, and the app will not write outside its folder: if it cannot write there, it says so and asks you to
move the folder. An earlier version's files in `%APPDATA%\PokeUDS` are copied over on the first start and left
where they were. The `plugins` folder beside `PokeUDS.exe` holds what the USB Wi-Fi adapter needs, if you use one.

The zip holds none of these folders, so to update, use the green **Update** entry at the foot of the app's rail, or
unzip the new version over the old `PokeUDS` folder: the app is replaced and your `Bank`, `Data`, `received` and
`plugins` are left as they are. If you delete the old folder instead, move them into the new one first. Two copies
of the folder are two separate players (each with its own bank, settings and GTS listings).

The app is not code-signed yet, so Windows may warn on the first start ([Code signing](code_signing.md)).

### Mac

Download `PokeUDS-macos-arm64.zip` for Apple Silicon (M1 or newer) or `PokeUDS-macos-x64.zip` for an Intel Mac
(Apple menu, About This Mac, says which), unzip it and move `PokeUDS.app` to Applications. The app is not notarized
by Apple, so the first time it is refused: open it once, then System Settings, Privacy & Security, **Open Anyway**.
Your Pokemon are kept in `~/Library/Application Support/PokeUDS/bank`, outside the app, so replacing `PokeUDS.app`
with a newer one leaves them alone (Settings can point the bank somewhere else).

### Android (experimental)

Download `PokeUDS-android-arm64.apk` on the phone, open it and allow installing from that app when Android asks. The
board plugs into the phone's USB-C port (a USB-C to USB-C cable, or an OTG adapter; some phones need OTG turned on in
Settings first). The app asks for USB access when the board is plugged in; tap **Allow**. It is the same app with the
pages one at a time: a tab bar at the bottom (Trade, Gifts, GTS, Bank, and More for the rest). The GBA page and the
USB Wi-Fi adapter are not in it. It does not update itself: when a new version is out, More shows **Update**, which
opens the release page; install the new APK over the old one, which keeps your bank and settings. No trade has been
tried on a real phone yet ([Phones](gui.md#phones), [the Android app](../examples/android/README.md)).

### iPhone and iPad (experimental, not yet tried)

`PokeUDS-ios.ipa` is unsigned: install it with AltStore or SideStore, which sign it with your own Apple ID. To be
told of updates, add the source `https://gr3nskydragon.github.io/PokeUDS/altstore.json` in AltStore or SideStore
(Sources, +) and install from there. An iPhone cannot use a USB serial device, so the app reaches the board over
**Bluetooth LE**; the board needs USB only for power (a charger or power bank). That needs an ESP32-S3, C3, C6 or
classic ESP32 (the S2 has no Bluetooth) running the Bluetooth firmware, 2.1-ble: install it once from the desktop
app's Board page, **Install 2.1-ble (Bluetooth, for iPhone)**. It carries the 3DS and DS sides of 2.1-uds; no trade
has been tried over Bluetooth yet ([the iOS app](../examples/ios/README.md)).

### Linux and from source

There is no packaged Linux app; run it from source (any OS, Python 3.11 or newer):

```bash
python -m venv .venv
```

```bash
.venv\Scripts\activate
```

```bash
pip install -r requirements-gui.txt
```

```bash
python -m gui
```

On macOS or Linux, activate with `. .venv/bin/activate`. To use PokeUDS from a terminal instead, see the
[command-line instructions](cli.md).

## First start

1. **Board** (in the rail, near the bottom): plug the ESP32 into the computer by its native USB port, then
   **Install** the firmware PokeUDS offers for it. Do this once, and again when PokeUDS says there is a newer one.
2. **Settings**: choose your `aes_keys.txt`, and set the trainer name the console sees.
3. That's it. The **Trade** page's session panel, on the right, says when something is still missing.

## Your first trade

1. **Trade**: pick the game on the left.
2. Choose what PokeUDS offers: the **+** row picks from the bank, **Build one** makes a legal Pokemon with PKHeX,
   **Import paste** reads a Showdown set, and **Add a file** takes a `.pk1` to `.pk7` file. Add several to trade them
   one after another.
3. Choose **Joins** (the console starts the trade) or **Hosts** (PokeUDS starts it). The DS games have Hosts only.
   The page says what to do on the console for the game you picked:
   - **VC games**: choose Host (or Join) in the VC link menu, then sit at the Trade Center table.
   - **Diamond to SoulSilver**: go into the Union Room, talk to PokeUDS's trainer and choose Trade.
   - **Black to White 2**: go into the Union Room and wait: PokeUDS calls your DS and asks for a trade.
   - **X/Y, ORAS**: open the PSS with local wireless on, then ask PokeUDS for a trade (or accept its request).
   - **Sun/Moon, USUM**: open the Festival Plaza, then invite PokeUDS to a Link Trade (or accept its invite).
4. Press **Start** in the session panel and follow the steps on the console. The panel follows the trade, and
   **Output** under it shows everything PokeUDS does.

What the console sends lands in the **Bank** and in the `received` folder. The [VC](vc.md), [DS](ds.md), [Gen 6](gen6.md) and
[Gen 7](gen7.md) pages say more about each game.

## The other pages

- **Gifts**: official Mystery Gift cards, a card file, or one you make in the editor, sent over local wireless to
  the 3DS games and to the DS games ([Mystery Gift](mystery_gift.md), [Wonder Cards](wonder_cards.md)).
- **GBA**: experimental groundwork for booting a GBA cartridge on a DS. It does not work yet
  ([The GBA page](wmb.md)).
- **GTS**: list a banked Pokemon, or answer someone else's listing, over the internet ([Online](online.md)).
- **Bank**: every Pokemon you have received, imported or built: legality checks, migration to later games, and
  files to export.
- **Plugins**: add plugins and language packs, and set up the USB Wi-Fi adapter ([Plugins](plugins.md)).
- **Board**: install the firmware and check the board ([Hardware](hardware.md)).
- **Docs**: these pages.
- **Settings**: keys, your trainer, the language, the folders PokeUDS uses.

[The app](gui.md) describes every page in detail.

## When something goes wrong

- Read the **session panel** first: **Before you start** lists what is missing, and **Radio** says whether the board
  or adapter answers (**Check** asks it again).
- **Output** shows what PokeUDS did. **Copy the log** puts the whole log on the clipboard; every run's log is also
  kept in the logs folder (`Data/logs` beside the Windows app).
- A board that stops answering: unplug it, plug it back in, and check it on the **Board** page.
- Report a problem, with the log, on [GitHub](https://github.com/Gr3nSkyDragon/PokeUDS/issues).

## Updates

When a newer PokeUDS is out, a green **Update** entry appears at the foot of the rail. Your bank, settings,
received Pokemon and plugins folder stay as they are.
