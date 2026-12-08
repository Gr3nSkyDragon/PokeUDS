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
- **`aes_keys.txt`**, the same file Azahar uses, for the 3DS games. The DS games do not need it.
- **For Gen 7 Mystery Gifts only:** your own dump of the Gen 7 Local Distributor, from which Settings takes the
  signing key once ([Mystery Gift](mystery_gift.md)).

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
   The page says what to do on the console for the game you picked.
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
