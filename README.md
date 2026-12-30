<img src="gui/assets/icon.png" alt="PokeUDS" width="96" align="right">

<p>
  <a href="https://github.com/Gr3nSkyDragon/PokeUDS/releases"><img alt="Releases" src="https://img.shields.io/github/v/release/Gr3nSkyDragon/PokeUDS?include_prereleases&style=flat-square&color=fd474d"></a>
  <img alt="Python 3.11+" src="https://img.shields.io/badge/python-3.11%2B-3fa9f5?style=flat-square&logo=python&logoColor=white">
</p>

# PokeUDS

PokeUDS trades with retail Pokemon games on a Nintendo 3DS over local wireless (UDS), and with the DS games over DS
local wireless, through an ESP32 board connected to a computer by USB: the console sees a second player and trades with
it. Nothing is installed on the console. It also sends Mystery Gifts over local wireless, the way an event
distribution did. It does for the 3DS and DS what [pokeldn](https://github.com/Decryptu/pokeldn) does for the Switch.

The desktop app runs on Windows and macOS, and from source on Linux. The same app runs on Android, with the board on
the phone's USB port, and on iPhone and iPad, with the board reached over Bluetooth (both experimental). AI tools
helped reverse engineer the protocols and write parts of the code.

**Status: alpha.** Keep backups of anything you trade away.

## Supported games

| | [RBY (VC)](docs/vc.md) | [GSC (VC)](docs/vc.md) | [Gen 4 DS](docs/ds.md) | [Gen 5 DS](docs/ds.md) | [XY](docs/gen6.md) | [ORAS](docs/gen6.md) | [SM](docs/gen7.md) | [USUM](docs/gen7.md) |
|---|:---:|:---:|:---:|:---:|:---:|:---:|:---:|:---:|
| Trade, PokeUDS hosts | ✓ | ✓ | ✓ | ✓ | ✓ | ○ | ✓ | ○ |
| Trade, PokeUDS joins | ✓ | ✓ | ✗ | ✗ | ✓ | ○ | ✓ | ○ |
| Online trade | ✓ | ✓ | ○ | ○ | ✓ | ○ | ○ | ○ |
| Touch Trade (trade evolutions) | ○ | ○ | ○ | ○ | ○ | ○ | ○ | ○ |
| Mystery Gift over local wireless | ∅ | ∅ | ✓ | ✓ | ✓ | ○ | ✓ | ○ |

✓ tried on a retail console · ○ not yet tried on a console · ✗ not possible yet · ∅ not in the game

RBY: Red/Blue/Yellow · GSC: Gold/Silver/Crystal · Gen 4 DS: Diamond/Pearl/Platinum, HeartGold/SoulSilver ·
Gen 5 DS: Black/White, Black 2/White 2 · XY: X/Y · ORAS: Omega Ruby/Alpha Sapphire · SM: Sun/Moon ·
USUM: Ultra Sun/Ultra Moon

Gen 5 trades have been tried with a retail Black only, and Gen 5 gifts with Black and Black 2. Online trades have
run with one real 3DS and a simulated partner; two real consoles have not traded yet. The VC games cover every
language release, though only the English ones have been tried on a 3DS. Local trades stay within a generation (Gen 1
and Gen 2 meet in the Time Capsule); the Bank migrates a Pokemon forward the way the games did, from Gen 3 up to
Gen 7. The GTS lists and trades banked Pokemon over public Nostr relays ([Online and the GTS](docs/online.md)).

## Get started

You need a [supported ESP32 board](https://pokeuds.com/docs/hardware) (S3, C3, C6 or S2; the classic ESP32 is an alpha), a USB data
cable, a 3DS or DS with a supported game and, for the 3DS games, an `aes_keys.txt` holding the keyslot 0x2D key: the
same file Azahar uses. Dump it from your own 3DS
([how to dump your AES keys](https://codeberg.org/oob/citra/wiki/AES-Keys.md)), or let **Import Azahar Keys** in
Settings take it from an installed Azahar. The DS games need no keys.

1. Download the app from [Releases](https://github.com/Gr3nSkyDragon/PokeUDS/releases): `PokeUDS-windows.zip`, or
   `PokeUDS-macos-arm64.zip` / `PokeUDS-macos-x64.zip`. PKHeX and the board's firmware are included.
2. Choose `aes_keys.txt` in Settings and set your trainer name.
3. Connect the board and install the firmware from the Board page.
4. Choose a game on the Trade page, then follow the console instructions in the app.

On a phone (experimental):

- **Android**: install `PokeUDS-android-arm64.apk` from Releases and plug the board into the phone's USB-C port
  ([Android](https://pokeuds.com/docs/#android-experimental)).
- **iPhone and iPad**: install `PokeUDS-ios.ipa` with AltStore or SideStore (the
  [AltStore source](https://gr3nskydragon.github.io/PokeUDS/altstore.json)). Flash the board once with the
  **2.1-ble** Bluetooth firmware from the desktop app's Board page; it then needs USB only for power
  ([iOS](https://pokeuds.com/docs/#iphone-and-ipad-experimental)).

Platform notes: [Windows folders and updates](https://pokeuds.com/docs/#windows), [macOS first launch](https://pokeuds.com/docs/#mac),
[Linux and running from source](https://pokeuds.com/docs/#linux-and-from-source).

## Documentation

The app's **Docs** page shows all of these, with a search. New to PokeUDS? Read [Start here](https://pokeuds.com/docs/).

| Topic | Guide |
|---|---|
| What you need, installing, a first trade | [Start here](https://pokeuds.com/docs/) |
| Every page of the app, the Bank and migration, updates | [The app](docs/gui.md) |
| Boards, firmware and USB Wi-Fi adapters | [Hardware](https://pokeuds.com/docs/hardware) |
| Common problems, known issues, reporting one | [Troubleshooting](https://pokeuds.com/docs/troubleshooting) |
| Building Pokemon, legality, Showdown sets | [PKHeX](docs/pkhex.md) |
| Mystery Gift cards, distributions and the Gen 7 signing key | [Mystery Gift](https://pokeuds.com/docs/mystery-gift), [Wonder Cards](docs/wonder_cards.md) |
| The GTS and online trades | [Online and the GTS](docs/online.md) |
| Plugins, language packs, the USB Wi-Fi adapter's setup | [Plugins](docs/plugins.md) |
| The GBA page (experimental groundwork, does not work yet) | [The GBA page](docs/wmb.md) |
| Using PokeUDS from a terminal | [Command-line instructions](docs/cli.md) |
| Building the Android and iOS apps | [Android](examples/android/README.md), [iOS](examples/ios/README.md) |
| Each game's console steps and protocol | [Virtual Console](docs/vc.md), [DS games](docs/ds.md), [Gen 6](docs/gen6.md), [Gen 7](docs/gen7.md) |
| Code layout and tests | [Architecture](docs/architecture.md) |
| Local wireless and captures | [UDS](docs/uds.md), [captures](docs/captures.md) |
| Building a release | [Releases](docs/release.md) |

## Credits

PokeUDS follows [pokeldn](https://github.com/Decryptu/pokeldn) by [Decryptu](https://github.com/Decryptu): the app's
shape and design, its PKHeX integration and updater, the Sprites board screen's animations, the Android and iOS app
shells and code taken from it under the AGPL-3.0. pokeldn is a fork of
[MercuryEnigma/frlg-ldn-trade](https://github.com/MercuryEnigma/frlg-ldn-trade), itself a fork of
[tornadus/frlg-ldn-trade](https://github.com/tornadus/frlg-ldn-trade), whose proof of concept kickstarted the research
behind this project.

Contributors:

- [Gr3nSkyDragon](https://github.com/Gr3nSkyDragon): PokeUDS, and its testing on retail hardware
- **Claude Opus 5.5** (Anthropic): most of the code, as `Co-authored-by` on its commits
- **DeepSeek Harness** (DeepSeek): Gen 7 Mystery Gift: the distributor's beacon, OPSSR signing and key extraction ([CONTRIBUTORS.md](CONTRIBUTORS.md))
- [Shinygati](https://github.com/Shinygati): Gen 4/5 Mystery Gift over DS local wireless, ported from [PokeLDN-Bluetooth](https://github.com/Shinygati/PokeLDN-Bluetooth) (AGPL-3.0)

Built on:

- [azahar_uds](https://github.com/Gr3nSkyDragon/azahar_uds), from [Azahar](https://github.com/azahar-emu/azahar)'s (and Citra's) NWM emulation (GPLv2 or later): the UDS layer
- [VC-Adapter](https://github.com/Gr3nSkyDragon/VC-Adapter): the [esp32-uds-bridge](https://github.com/Gr3nSkyDragon/VC-Adapter/tree/main/firmware/esp32-uds-bridge) board firmware
- [GB-Link/GB-Link-Switch-LDN](https://github.com/GB-Link/GB-Link-Switch-LDN) (AGPL-3.0) and [easyworld/frlg-ldn-trade-esp32](https://github.com/easyworld/frlg-ldn-trade-esp32): the firmware's Switch LDN side
- [unlimitedcoder2](https://github.com/unlimitedcoder2): ldnd, the Windows USB Wi-Fi adapter daemon
- [kinnay/NintendoClients](https://github.com/kinnay/NintendoClients) (MIT): the NEX PRUDP V1 layout and the Pia wiki pages behind the Gen 6/7 transport
- [PKHeX](https://github.com/kwsch/PKHeX) by [kwsch](https://github.com/kwsch) (GPL-3.0): records, legality, Mystery Gift cards, migration, Showdown sets
- [pret](https://github.com/pret): the [pokered](https://github.com/pret/pokered) and [pokecrystal](https://github.com/pret/pokecrystal) decompilations behind the Game Boy link and the Time Capsule
- [mgba_LDN](https://github.com/Gr3nSkyDragon/mgba_LDN): the Virtual Console link measurements
- [Lorenzooone/PokemonGB_Online_Trades](https://github.com/Lorenzooone/PokemonGB_Online_Trades) (MIT): the Japanese and Korean Game Boy text tables and layouts
- [barronwaffles/dwc_network_server_emulator](https://github.com/barronwaffles/dwc_network_server_emulator) (AGPL-3.0): the official Gen 4/5 Wi-Fi gift files
- [GBARunner3](https://github.com/Gericom/GBARunner3), © 2023-2025, and [dspatch](https://github.com/Gericom/dspatch), © 2017, by [Gericom](https://github.com/Gericom), used by permission; Shinygati's DSPlayGBA sender firmware (MIT), after FIX94's Wii DS ROM Sender (MIT), with their notices in `pokeuds/app/data/dlplay/`: the GBA page
- [Nostr](https://github.com/nostr-protocol/nips): the protocol the GTS runs on
- [PokeAPI/sprites](https://github.com/PokeAPI/sprites): the sprites the app downloads
- [Project Pokemon](https://github.com/projectpokemon): the [EventsGallery](https://github.com/projectpokemon/EventsGallery) gift languages, and theSLAYER's [Wonder Card map](https://projectpokemon.org/home/docs/gen-6/6th-and-7th-generation-wonder-card-map-r4/)
- [3dbrew](https://www.3dbrew.org): the UDS, Download Play and CRO notes
- Libraries: [Flet](https://github.com/flet-dev/flet), [esptool](https://github.com/espressif/esptool), [PyCryptodome](https://github.com/Legrandin/pycryptodome), [pySerial](https://github.com/pyserial/pyserial)

## Code signing policy

Working towards free code signing for the Windows app through [SignPath Foundation](https://signpath.org); until it
is signed, Windows may warn on the first start. What would be signed, the team roles and the privacy policy are on the
[Code signing policy](docs/code_signing.md) page.

## License

The code is licensed under AGPLv3 ([LICENSE](LICENSE)). The license covers this repository's code and nothing else.
Code taken from pokeldn (AGPL-3.0) or from MIT projects keeps its original notice; PKHeX (GPL-3.0) and the
GPLv2-or-later Azahar work are compatible with it.

PokeUDS is an unofficial fan project. It is not affiliated with, endorsed by or sponsored by Nintendo, The Pokemon
Company, Game Freak or Creatures. Pokemon, Nintendo 3DS, Nintendo DS and the related names and characters are
trademarks of their owners. Under section 7(e) of the AGPL, no right to use those trademarks or any other Pokemon
intellectual property is granted.

The authors do not endorse using PokeUDS for commercial, promotional or branded events, including Mystery Gift
distributions. Anyone who does so is responsible for obtaining the rights it requires.
