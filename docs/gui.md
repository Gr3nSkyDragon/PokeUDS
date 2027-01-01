# The app

```bash
pip install -r requirements-gui.txt
```

```bash
python -m gui
```

A desktop app (Flet 1.1.2, the toolkit pokeldn uses) over the same code as the command line.

![The Trade page after a demo trade](assets/gui_trade.png)

## Pages

The window opens where it was last closed, at the same size (and maximized if it was); the first time, or
when that place is no longer on any screen, it opens centered (`gui/window.py`, Settings' `window`).


The rail lists Trade, Gifts, Trainer, GBA, GTS and Bank at the top, and Plugins, Board, Docs, Debug (when it is on) and
Settings at its foot, Settings last. Plugin tools appear on the Trade page under their game. The app says "ESP32" for the board: esp32-uds-bridge runs on the ESP32-S3, C3, C6 and S2, with an alpha build for the classic ESP32, and
other chips can join the firmware list later without renaming anything.

| page | what it does |
|---|---|
| Trade | pick the game, who hosts, the Pokemon to offer (or the Online switch, experimental, beside PokeUDS's Joins/Hosts choice, and a room code: the partner's Pokemon is offered instead, docs/online.md; or Touch Trade beside it, experimental, for trade evolutions: the 3DS's own Pokemon is offered back, docs/cli.md; the two switches turn each other off; the Gen 4 DS games have both too, docs/online.md, The DS games; the DS games gray out Joins, as PokeUDS can only host a DS, docs/ds.md), Start in the session panel on the right, which follows the run, an online partner included: radio, 3DS connected, link up, Pokemon received, what happened, the log (each run's log is also saved in `<data>/logs`, `Data/logs` beside the packaged app; the newest 30 are kept) |
| Bank | every Pokemon the app keeps, received ones included: details, PKHeX legality (a Pokemon from the received folder is checked on its own when it arrives; Check is for files added by hand), offer in a trade, List on the GTS, Time Capsule copy, import (files, or every Pokemon in a save file), Migrate, export, delete |
| GTS | list a banked Pokemon against one to three wants, browse other players' listings by format and species and offer on one, and see where your listings and offers stand (Yours shows what is still going; traded, taken-down and ended ones wait under History); Check now settles them (docs/online.md) |
| Gifts | Gen 6/7 Mystery Gift cards, and Gen 4/5's under Nintendo DS: PKHeX's official events (Pokemon, items and Gen 4's key items, filtered by what they give, language, shininess and legendary or mythical; the list scrolls and the gift panel stays in view), a `.wc6`/`.wc7` (or full) file (for the DS `.pcd`/`.wc4`/`.myg`, `.pgf`/`.wc5full`/`.bin`), or a custom card from the editor (every field, Customize any card, save as `.udsgift`, export `.wc6`/`.wc7`); the card's Pokemon into the bank and a trade; a card sent over local wireless as an event distribution did: Gen 6 and Gen 7 to the 3DS (Gen 7 signed with the key from Settings; Mystery Gift, Get via Local Wireless on the 3DS), Gen 4 and Gen 5 to the DS (docs/mystery_gift.md, docs/wonder_cards.md) |
| Trainer | laid out as Trade: the features on the left under their generation, the chosen one's panel beside them. Both are placeholders for now: the Friend Safari Zone (Gen 6) and the C-Gear (Gen 5) (`gui/views/trainer.py`) |
| GBA | experimental groundwork, not working yet: builds a DS Download Play sender firmware from your GBA BIOS and DS Download Station dumps and flashes it to an ESP32, replacing the trading firmware until the Board page installs it again (docs/wmb.md) |
| Debug | only with Settings, Debug tools on: the demo radio (simulated 3DSes and DSes), a network scan, capture analysis |
| Plugins | installed plugins: on and off, update, remove, add from a file or a followed source, the install screen (docs/plugins.md); the **Radio: USB Wi-Fi adapter** section (ldnd.exe, linux-firmware, the adapter, starting and stopping ldnd, docs/hardware.md) and the switch that picks the radio trades use: the ESP32 board, the adapter, or a plugin's radio |
| Board | ESP32 boards (the S3, C3, C6 and S2; alpha: the classic ESP32): their firmware and line, install the included esp32-uds-bridge 2.1-uds for the board's chip (and say when a board's 2.1-uds predates the DS trades), Use for trades (`board ...` children; docs/hardware.md) |
| Docs | these documents, as pokeldn's Docs page: Start here (`docs/guide.md`), then every page in `docs/` in the order and groups `docs/nav.toml` gives; a search over every section; links between the pages open here, web links in the browser, other repository files on GitHub. The docs ship inside the app, so it works offline (`gui/views/docs.py`) |
| Settings | `aes_keys.txt` (or **Import Azahar Keys**: the keyslot 0x2D key from the installed Azahar, found where its installer puts it, or from a file you pick: `azahar.exe`, `Azahar.app`, an Azahar APK, its `default_keys.h` or `keys.txt`; kept in the data folder as `azahar_aes_keys.txt`), the Gen 7 Mystery Gift Key (extracted from your Gen 7 Local Distributor dump into `rsa_d_key.txt`), the output folder, the trainer name the 3DS sees, the app language (English, a built-in machine translation tagged as one, or an installed language pack laid over it), Pokemon sprites, the Board screen (Classic or Sprites, docs/hardware.md), a desktop shortcut (the Windows app), Debug tools |

Above every page, a banner points players looking for the Switch games to
[pokeldn](https://github.com/Decryptu/pokeldn) ("Looking for Switch games? Check out PokeLDN on GitHub.", the
button opening it in the browser); its close button hides it for good (`gui/promo.py`, Settings' `pokeldn_banner`).
In the Windows app a second banner offers a desktop shortcut, also until used or closed ([The launcher](#the-launcher)).

On the Trade page:

- **The trade queue** is what PokeUDS offers, one Pokemon per trade, in order; it leaves after the last. The **+**
  row opens a list of the bank's Pokemon the game takes (a search, sprites; a newer game also lists the older ones it
  migrates first, marked "migrates to .pkN"): a click queues one and the list stays open for more. Its Open the Bank page shows the whole
  bank, where a double click queues a Pokemon and comes back. Build one and Add a file (several at once) queue
  too; each row moves up or down or comes out, and Clear the queue empties it. A Virtual Console session trades up to six (a Game Boy party), all `.pk1` or all `.pk2`; a
  3DS game as many as its boxes and party hold. Each game keeps its own queue (Settings' `offers` and `queued`).

- **The offer** comes from the bank, from a file, or from **Build one**: the builder opens under the
  buttons, for the chosen game; PKHeX builds a legal Pokemon from your wishes (species, level, nickname,
  shiny, gender, nature, ability, item, ball, moves, IVs and EVs) and the trainer. **Build and offer it** keeps it
  in the bank and queues it; **Build and save in Bank** only keeps it, for a trade later. **Import paste**, beside
  Build one, reads a Showdown set first and opens the builder filled from it (docs/pkhex.md).
- **The layout** is pokeldn's: the games on the left, the chosen game's options in the middle (they scroll on
  their own), and the **session panel** on the right, always in view: the run's state and steps, the radio in use and
  Check, what Start still needs (Before you start), Start or Stop, what was received, and the output (Copy the log,
  Open the logs folder). The three columns stay the same controls between redraws, so a redraw does not scroll the
  options back to the top, and a log line redraws the log alone.
- **The radio** is chosen on the Plugins page, not here: the ESP32 board by default, the USB Wi-Fi adapter
  through ldnd.exe 0.0.5 (its Radio section's switch; Windows; set up, and started for each run, there:
  docs/hardware.md), or a plugin's radio (a switch on its card). The session panel shows the one in use. A board
  plugged into another port is followed, as pokeldn does: when no board is on the saved port and exactly one ESP32 is
  plugged in, every run (a trade, Check, a gift) uses that one and saves its port, and the run's log says so. With
  several boards plugged in PokeUDS does not guess, since opening a port resets its board: the panel offers Use for
  the first one. A port given on the command line (`--radio esp32:PORT`) is always used as given. Check runs `probe`
  and shows what answered. With the Debug demo radio on, the panel says so instead.

The role choice sits under a "PokeUDS" heading and reads **Joins** (the default) or **Hosts**. The labels speak
to the player's experience, not to what happens on the radio: Joins is the 3DS starting the trade (asking in the
PSS, inviting in the Festival Plaza, Host in the VC link menu) and PokeUDS going along with it; Hosts is PokeUDS
starting it. The steps below the choice say what to do on the 3DS. Under the hood the side that hosts the trade
network differs by game: in the PSS (Gen 6) and for the VC it matches the label, but in the Festival Plaza (Gen 7)
the invited player hosts it (docs/gen7.md), so **Joins** has PokeUDS host the trade network and the 3DS join it,
and **Hosts** has PokeUDS join the 3DS's. The session panel and the log report the network role.

## Phones

The Android app ([examples/android](../examples/android/README.md)) is this app in a WebView. Below 760 points wide
(`gui/theme.py`'s `COMPACT_WIDTH`; a phone held upright, or a narrow window) the layout changes:

| | |
|---|---|
| navigation | a tab bar at the bottom: Trade, Gifts, GTS, Bank, and More, a list of the other pages, in place of the rail |
| Trade | one panel at a time, chosen at the top: Games, Options (who hosts, the Pokemon, the switches), Session; picking a game moves to Options and Start to Session |
| Gifts | the list or the gift: choosing a card, opening a file or saving the editor shows the gift; Choose goes back |
| Bank | the list or the Pokemon chosen |
| Docs | the list of pages, or one page with an **All docs** button back |
| fields | no wider than 300 points; filter rows scroll sideways; headers wrap |

The width is read when the page opens and again whenever it changes, so turning the phone round switches between
the two layouts. On Android the Board page also says what it sees on USB: no board, a board waiting for USB access
(**Allow USB access**), access refused, or the board ready; when no board is found it says where OTG is turned on.
Runs go on the app's own interpreter there (`runner.InProcess`): Android starts no second Python.

On a phone the interface is Flet's web client, offline, and it draws every letter itself: it cannot use the phone's
fonts. `gui/web` is laid over its files (`gui/main.py`): the loading screen shows the PokeUDS mark
(`icons/loading-animation.png`, from `scripts/make_icon.py`) in place of Flet's logo, and `assets/fonts` holds the
pieces of the Noto fonts it asks for when Roboto lacks a character, so Japanese, Korean and Chinese text (names and
the translations) and the games' symbols (♪, ☆) show with no network. They are mirrored from Google Fonts by
`python scripts/web_fonts.py` (about 15 MB, SIL Open Font License, each family's `OFL.txt` beside it), and must be
again after a Flet update, which renames them: `tests/test_web_fonts.py` fails until then. The desktop app draws with
the computer's own fonts and leaves `gui/web` out.

## How it runs a trade

As in pokeldn, the app never opens the radio itself. Start runs the command line as a child process
(`python -m pokeuds vc trade ...`, or `trade xy ...`) with `POKEUDS_STATUS=1`, and reads two kinds of
line from it: the plain log, and `[status] {...}` events (`pokeuds/status.py`) that drive the session
panel. Stop closes the child's stdin, which the child turns into a clean shutdown (it leaves the
session and closes the radio); a child that does not end is terminated after a few seconds. One run
at a time, since one radio serves one process.

| module | role |
|---|---|
| `pokeuds/app/settings.py` | settings in the data folder: the packaged Windows app's hidden `Data` beside the exe, else the platform's (`POKEUDS_DATA` overrides both) |
| `pokeuds/app/catalog.py` | the games the app lists, what each accepts, the command it runs, what blocks Start |
| `pokeuds/app/runner.py` | the child process |
| `pokeuds/app/progress.py` | events to headline, steps and notes |
| `pokeuds/app/board.py` | boards, the included firmware, flashing |
| `pokeuds/app/bank.py` | the bank folder |
| `pokeuds/app/builder.py` | the builder's wishes and trainer (Trade page, Build one) |
| `gui/main.py`, `gui/shell.py` | the start, and the window around the pages: the rail, the banners, the page shown |
| `gui/app.py` | what the pages share: the settings, the one run and its log |
| `gui/views/` | the Flet pages |

## The bank

The bank is a folder holding one file per Pokemon (`pokeuds/app/bank.py`), each in its generation's folder: `Gen 1`
(`.pk1`), `Gen 2` (`.pk2`, with a Pokemon's `.mail` beside it, where trades read it), `Gen 3` (`.pk3`), `Gen 4`
(`.pk4`), `Gen 5` (`.pk5`), `Gen 6` (`.pk6`), `Gen 7` (`.pk7`) and `Gen 8` (`.pk8`, the Sword/Shield copies the Escape
Rope makes). The names are the Bank page's filters',
one folder per format: the Game Boy filter's two formats stay apart, as a `.pk1` and a `.pk2` are different files for
different games, and a Time Capsule copy lands in the other one. A folder is made when its first Pokemon arrives.
What the app knows about each one is a `.json` of the same name in the hidden `.info` folder at the top, so the
folders show only Pokemon; a bank from before `.info` is tidied into it when opened. A bank from before the
generation folders (every record at the top) is sorted into them the same way, once, when the app opens it: each
record moves with its mail, its `.info` stays as it is (it is named by the record's id, which does not change), the
GTS's `.gts` is left alone, and a trade queue saved before finds its Pokemon in the new folder. Nothing is
overwritten: a different file of the same name already in a generation folder leaves both, and a file another
program has open stays at the top, still listed, until the next start moves it. This works for a bank folder chosen
in Settings as well.
The packaged Windows app keeps it in `Bank` beside PokeUDS.exe and `_internal` (its home: [The launcher](#the-launcher)), which the release zip never contains, so an update
unzipped over the app's folder leaves it alone; on its first start it copies the records of an older
`%APPDATA%\PokeUDS\bank` there (the old folder stays). Its data folder is `Data` beside the exe too (hidden:
settings, sprites, plugins and gift projects); received Pokemon go to `received` beside the exe, so the packaged
Windows app writes nothing to the user's profile, which some PCs refuse an unsigned program. A packaged app in a
folder it cannot write (Program Files) reports that and asks you to move it, rather than writing outside. The Mac
app, whose bundle an update replaces whole, keeps it in `~/Library/Application Support/PokeUDS/bank`. From source
it is `<data folder>/bank`. Settings' `bank` overrides both.

```
Gen 6/20261104-153012_025_Sparky_1a2b3c4d.pk6    the record: .pk1/.pk2 as PokeUDS writes them, .pk3 to .pk8 decrypted and stored, as PKHeX opens them
Gen 2/20261104-153012_155_Cynda_5e6f7a8b.mail    a Gen 2 Pokemon's mail, when it holds one, beside its .pk2
.info/20261104-153012_025_Sparky_1a2b3c4d.json   source (received, imported, built, converted, gift, migrated, gts, save), when, the file it came from, a note, PKHeX's verdict
.info/received.json                              the received files already deposited
.gts/                                            the GTS's listings and offers, each with the record that left the bank (docs/online.md)
```

- **Received Pokemon** still land in the output folder first (one file per trade, as before; by default `received`
  beside the exe). Each time
  the Bank page opens, files there that it has not seen are deposited; one deleted from the bank is not
  brought back (`.info/received.json` remembers what was seen).
- **One copy each:** a Pokemon already banked is not added again, whatever its file name, and also after a trade there and back: what a trade writes into a record (Gen 6/7: the handling trainer, geolocations, memories, friendship and affection, the checksum; Gen 2: friendship) does not count. Anything else does, so a Pokemon that levelled up, learned a move or evolved is a new entry. Copies banked before this check existed show a **Remove duplicates** button, which keeps the oldest copy of each and moves an offer on a removed copy to it.
- **Each row** shows the Pokemon's own name, as its game shows it, in its own language whatever language the app
  is in, then the species in English when that differs (a Japanese Sentret: オタチ (Sentret); a Pikachu named
  Sparky: Sparky (Pikachu)), and its game language's tag as the summary screens show it (JPN, ENG, FRE, ITA, GER,
  SPA, KOR, CHS, CHT). Gen 3 to 8 records hold their language; a Gen 1/2 one shows a tag when the bank knows its
  game's (a Japanese or Korean record, one received from a Virtual Console game, or one from a save file). Sun/Moon
  and Ultra Sun/Ultra Moon keep Chinese text in private codes, which the bank shows as the games do
  (`pokeuds/app/data/gen7_zh.json`, made from PKHeX.Core by `scripts/gen7_chinese.py`); the record keeps the codes.
- **Import Files** takes `.pk1` to `.pk8` and `.ek3` to `.ek8` (encrypted records are stored decrypted;
  a `.pk8` only of a species the 3DS games have),
  with a `.pk2`'s `.mail` beside it.
- **Import Save** takes a game's save file (`.sav`, `.dsv`, `sav.dat`, a 3DS game's `main`, any name) and puts
  every Pokemon in its party and boxes into the bank as it is: PKHeX reads the save (`services/pkhex/Saves.cs`), and
  the save is not changed. Generation 1 to 7 (and Sword/Shield Pokemon of species the 3DS games have) are kept;
  formats the bank does not hold (Let's Go, BDSP, Legends, Scarlet/Violet) are left out and counted, as are a damaged
  slot and a Pokemon already in the bank. Eggs come in too. Each one's details show the save, its game and the box
  and slot it was in (`.info`: `save`, `save_game`, `save_slot`); its source is **Save file**. It needs PKHeX, so the
  button is off where PKHeX is missing. On a phone it is the way into the bank for Pokemon from an emulator's save
  or a save dumped from a cartridge. `pokeuds bank import-save` does the same from the command line.
- **Add to a trade queue** lists the games that take the record (a `.pk1` or `.pk2` reaches both VC games,
  the Time Capsule converting it on the way; a `.pk4` the Gen 4 DS games; a `.pk5` the Gen 5 ones; a `.pk6` X/Y and
  ORAS; a `.pk7` Sun/Moon and Ultra Sun/Ultra Moon; an older record also a newer game, through its migration) and adds
  it to that game's trade queue. On the Trade page, **From the bank** opens the bank showing only
  what the chosen game takes.
- **Time Capsule copy** banks the `.pk2` a Gen 1 Pokemon becomes in Gen 2, or the `.pk1` a Gen 2 one
  becomes in Gen 1 (a Gen 1 species with Gen 1 moves only; its item and mail stay behind).
- **Check** asks PKHeX (docs/pkhex.md) and keeps the answer with the record.
- **Check all** (the header) checks every record in turn, with a Stop button; the illegal ones are then shown
  through the **Not legal** filter.
- **Migrate** (just before the Escape Rope, for the selected Pokemon) asks which generation to move it to, and lists
  only those it can reach, Sword and Shield's (the Escape Rope's copy, below) among them; a copy made before is
  shown instead of made again. It makes a copy for a newer game, the way the real games and apps do it, through
  PKHeX.Core's own versions of them (docs/pkhex.md). The original stays in the bank as it was. A copy can't go back.

  | From | To | The same as |
  |---|---|---|
  | `.pk1`, `.pk2` | `.pk7` | Poke Transporter (Virtual Console) |
  | `.pk3` | `.pk4` | Pal Park |
  | `.pk4` | `.pk5` | the Poke Transfer Lab |
  | `.pk5` | `.pk6` | Poke Transporter, then Pokemon Bank |
  | `.pk6` | `.pk7` | Pokemon Bank |

  A record can go several steps at once (a `.pk3` straight to `.pk6`): PokeUDS makes each copy on the way and keeps
  them all. Each step is done once: asking again shows the copy made the first time. A Gen 1/2 Pokemon asks which
  Virtual Console game it is transferred from, as Transporter reads one game's save. The offer buttons (**Offer in
  X / Y (migrates to .pk6)**) and choosing **From the bank** for a newer game do the same: picking an older Pokemon
  asks first, migrates it, and offers the copy. **On the way** in the copy's details lists what it lost (an HM move, a
  held item). Nothing official goes from the Game Boy to Gen 6, or backwards, so PokeUDS does not either.
- **Filters:** All, Game Boy (`.pk1` and `.pk2`), GBA (`.pk3`), DS (`.pk4` and `.pk5`), Gen 6, Gen 7, **Gen 8** (the `.pk8` copies the Escape Rope made)
  and Not legal.
- **Escape Rope** (the filter row's far end) lists everything Sword/Shield can take: the species and forms they
  have (`pokeuds/app/data/swsh_present.json`, from PKHeX: `scripts/swsh_present.py`), and the `.pk8` copies already
  made. **Migrate**'s Generation 8 makes a `.pk8` copy as Pokemon HOME would bring it to Sword/Shield, kept
  beside the original, once (asking again shows that copy). An older record goes through its `.pk7` copy (the
  one made before, else a new one, kept too), as it would through Transporter and Bank to HOME. The copy keeps the
  game it came from, so the Switch games show its origin mark: the Game Boy for a Virtual Console Pokemon, the
  pentagon for a Gen 6 one, the clover for a Gen 7 one (the detail shows it as **Origin mark** on a `.pk7`/`.pk8`).
  PokeUDS does not trade with a Switch: export the `.pk8` for PKHeX or a Switch save. Nothing goes to BDSP's `.pb8`.

Levels of stored Gen 6/7 records (which carry no level byte) come from their experience and the species'
growth rate (`pokeuds/species.py`, taken from PKHeX.Core).

## The launcher

The Windows app is two programs in one folder, its home: `PokeUDS.exe`, a small launcher (`packaging/launcher`, C,
built by `scripts/build_exe.py` with MSVC), and `_internal/PokeUDS-app.exe`, the app (PyInstaller, built flat so its
Python sits beside it in `_internal`). The app cannot start away from the files beside it, and players drag
`PokeUDS.exe` to the Desktop; before the launcher that broke the app. The launcher finds the app wherever it is:

| | |
|---|---|
| `_internal\PokeUDS-app.exe` beside the launcher | starts it: the folder as it was unzipped |
| the saved home | the app writes its folder to `%LOCALAPPDATA%\PokeUDS\home.txt` (one line, UTF-8) each time it starts (`pokeuds/app/home.py`), so a launcher moved out afterwards opens it |
| a search | the launcher's own folder, Desktop, Downloads and Documents, two folders deep (an update's `Data\update` copy is skipped): one PokeUDS folder found is used |
| none, or several | a dialog lists the ones found, or asks for the `_internal` folder that came in the download (the folder holding it counts too); the app then saves it |

With no arguments the launcher starts the app in its folder and exits. With arguments it hands them over as they
are, with its standard input and output, waits, and returns the app's exit code: `PokeUDS.exe --cli ...` works from a
command prompt, and an older app's updater (below) gets its helper. Two copies of the folder are two players; the
saved home is the last one started.

The data stays in the home whatever starts the app: `Bank`, `Data` and `received` sit beside `PokeUDS.exe` and
`_internal` (`home.install_folder`), never beside wherever the launcher was moved. `home.txt` is the one thing the
app writes outside its folder.

Above every page, until used or closed, a banner offers a desktop shortcut: "Start PokeUDS from your desktop?",
**Create desktop shortcut** (`gui/shortcut.py`, Settings' `shortcut_banner`). It makes `PokeUDS.lnk` on the Desktop
(the one Windows reports, OneDrive's too) pointing at the home's launcher, through PowerShell's `WScript.Shell`. It
shows only in the packaged Windows app, started from its home with the launcher there, and only while the Desktop
has no `PokeUDS.lnk`; Settings > Desktop shortcut has the same button after the banner is gone. The Mac app needs no
launcher: a `.app` bundle moves whole.

## Updates

`pokeuds/app/update.py`, `gui/updates.py`. At start (Settings > Updates, on by default) the app asks GitHub for
PokeUDS's releases; one above this version adds a green **Update** entry at the foot of the rail, as pokeldn's
does: clicking it asks to update now (or, for the Mac app and a source run, opens the release page). A bar above
the pages shows only the download's progress and the restart, and once, how the last update went. Settings >
Updates > **Check now** asks again. The design is pokeldn's: the release's
`SHA256SUMS` must list `PokeUDS-windows.zip`'s checksum (a mismatch is refused), the zip unpacks into
`Data/update/new` (every name under `PokeUDS/`, none climbing out), and the new app runs as a helper
(`_internal/PokeUDS-app.exe --apply-update`) that waits for the old app and its children (the window, PKHeX, a
trade) to quit, replaces the app and opens it again through the launcher.

| | |
|---|---|
| what is replaced | only what the release ships: `PokeUDS.exe` (the launcher), `_internal` (the app), `LICENSE.txt` |
| never touched | `Bank` (its `.gts` GTS listings and `.info` too), `Data`, `received`, `plugins` (ldnd.exe and linux-firmware), and anything else in the folder |
| a failure | the old files go back; the next start says what happened |
| pre-releases | offered (PokeUDS's releases are `v0.*`); a draft never is |
| the Mac app, a source run | the Update entry opens the release page instead |
| an unwritable folder (Program Files) | Download instead of Update now |

The checksum shows the download is whole; it does not prove who made the release. An app before 0.1.4 has no
updater: from it, the next version is downloaded once by hand.

An app from before the launcher updates to it on its own: the release's top level is still `PokeUDS.exe` and
`_internal`, which its updater replaces as always, and it starts the new `PokeUDS.exe --apply-update` as the helper,
which is the launcher now and hands the arguments to the new app beside it. A folder already broken by moving the
old `PokeUDS.exe` out of it cannot start, so cannot update: put the exe back, or unzip the new version over it.

## Pokemon sprites

The builder's preview, the bank (each row and the chosen Pokemon) and Mystery Gift (each card and the gift)
show the Pokemon's sprite, shiny when it is. They come from PokeAPI's sprite collection
(github.com/PokeAPI/sprites, as pokeldn's app gets its own): none ship with PokeUDS; each is downloaded
once, when it is first shown or ahead of that, and kept in `<data>/sprites` (`normal/`, `shiny/`). Gen 6/7 forms with a look of their
own (Alolan forms, Unown's letters, Rotom, Arceus's types...) get theirs; other forms show the species.

A sprite on its way shows a highlight moving over its place, as pokeldn's does. Measured on Windows in 2026-12, a sprite
took 690 ms, 390 of them to open its connection: connections are now kept, a reply that takes over 450 ms is asked for on a
second one too, and the first answer counts. Opening the builder also downloads the rest of the game's sprites behind it
(up to about 1,900 of 0.9 KB each for Sun and Moon), those near the chosen species first, giving way to any on show; a
species picked after that shows at once.

A sprite is never needed: offline, the preview keeps a placeholder and the app does not ask again for a minute;
a sprite PokeAPI does not have is not asked for again for a week. Only a small, plain PNG is kept, rebuilt from
the chunks that draw it. **Settings > Pokemon sprites** turns downloading off; the sprites already kept still show.
A sprite that arrives is drawn into its own placeholder: the page is not rebuilt, so a long list (Mystery Gift's
cards) neither flickers nor scrolls back to the top while its sprites come in, and Mystery Gift shows a bar,
"Downloading sprites: 40 of 100", the first time they download (`gui/views/sprite.py`).
Code: `pokeuds/app/sprites.py` (the cache), `gui/views/sprite.py` (the preview).

## Performance

### The start

The window is a process of its own, Flet's client, and takes about half a second to come up. `gui/main.py` opens it
first, importing nothing but Flet; the app (`gui/shell.py`), its pages and the Flet modules they use load while it
does. The bank's files are read on a thread once the first page is there. On Linux the window shows after 0.51 s,
where loading the app before it took 0.63; an empty Flet window takes 0.47.

### The pages

Flet compares a page with what the window has and sends the difference, but a control the window has not seen goes
whole, with everything in it. Measured in 2026-12 on Linux, with 600 Pokemon in the bank:

| cost | rule |
|---|---|
| a page made all its controls anew on each click: 490 ms and 880 KB to select a Pokemon in the bank, five seconds to draw 100 of the GTS's listings | a page keeps its parts, and makes a row again only when what it shows changes (`Kept` and `Rows`, `gui/views/rows.py`): 22 ms and 15 KB, and 22 ms |
| a long list sent every row it had, so it stopped at 150 or 300 | it starts with the rows a window has room for and adds the next ones as it is scrolled near its end (`LongRows`): nothing is left out, and the Bank page opens in 70 ms instead of 600 |
| Flet looks for changes in every control a page holds, so each click took longer the further a list had been scrolled: 100 ms with all 600 rows there | each row is in a `Row`, which Flet passes over (`isolated`): 28 ms. What changes inside one, such as a sprite that arrives, is drawn with its own `update` |
| each line of a run drew the page again: 15 ms on the Trade page, 440 with the Bank page open | what a run says within 50 ms is drawn once (`App.soon`), its lines in the log box alone, which keeps them in blocks of 25 (`gui/views/log.py`) |
| the bank read all its files each time it was drawn | a record is read again only when the time, size or number of its files changes (`Bank.entries`) |
| a check that ended drew its page even when the player had left it | `common.redraw` draws only what the window shows; a page is drawn when it opens |

`tests/test_window.py` opens the app on a real Flet session (`tests/flet_window.py`) and checks what a click, a run's
line and a worker's answer send the window. A page built with no window, as in the other tests, shows none of that.

### The builder

The builder's pick boxes hold thousands of entries (four move lists, the items, the species). Three rules keep it
quick, as pokeldn's do (its docs/gui.md, Performance), measured in 2026-11:

| cost | rule |
|---|---|
| Flet ends an event handler that calls no `update()` with an update of the whole page, a diff of every entry in Python: 50 to 190 ms each with the builder open. Each box reports its text when it reaches the window, so opening the builder queued about a second of them before a click was handled | a handler that updates what it changes itself, or changes nothing on screen, calls `quiet()` (`gui/views/pickbox.py`): every pick box event and the builder's inputs |
| the window keeps every entry of every box built and rebuilds a box's whole list whenever the box changes (its focus, its value, a key): the builder's seven long boxes held about 340 MB in the window (476 MB open, 140 MB closed) and slowed each click | a pick box of `LAZY_FROM` (100) entries or more holds its own entry alone; it gets its whole list when the pointer first comes over it (or Tab focuses it) and keeps it: 148 MB with the builder opened, and a species pick costs the window about 28 ms instead of 65. A list that arrives on the click itself closes the menu and drops the keys typed after it, so the pointer, which always comes first, fetches it. It never gives the list back: a menu opened by the arrow leaves the box unfocused and the pointer off it, and giving the list back then closed the menu. A finger comes over nothing first, so its first tap brings the list and its second opens it; the GTS page's list of the bank is a plain one there (`common.by_finger`), open at the first |
| a pick redrew the whole builder, sending every list again, and a quick second click landed on boxes about to be replaced | a pick draws what it changes in place (the species: its sprite and the emptied move boxes); the builder redraws only when a message or a closest build goes away |

Flet was not the cause: with these rules the builder's window measured the same on Flet 1.1.2 and 1.0.5 (about
225 MB with the builder open and its Pokemon list used, against 485 MB on either with every list sent), so the app
went back to 1.1.2 after a test on 1.0.5.

Leaving a pick box with Tab after typing part of a name picks the first match, but its filtered list stays open
until the next click: Flet has no way to close it, and the redraw that used to close it was the lag.

## The demo radio

Debug, Demo radio, picks a simulated 3DS (Red, Blue, Yellow, Gold, Gold in the Time Capsule, Crystal, X, Sun,
Ultra Moon). Runs then go to `--radio demo:<title>`. A Game Boy title is a modelled console hosting from the VC link
menu, on a simulated air, through the real UDS, Pia and Game Boy code; X and Sun are PokeUDS's own Gen 6 and Gen 7
engines playing a console in the PSS and the Festival Plaza. Each trades once and leaves. It is for trying the app
and for development, and proves nothing about a real console. It needs no console keys.

It also picks a simulated DS (Platinum, HeartGold; White for BW / B2W2, which PokeUDS calls), for the DS games' pages: it stands in for the ESP32 board in front
of PokeUDS's real Union Room host, and a scripted DS joins, trades once (from the queue, by Touch Trade, or online with
a second PokeUDS that has one too) and leaves (docs/online.md, The DS games).

## Screenshots

`POKEUDS_GUI_WEB=8550 python -m gui` serves the app to a browser instead of opening a window, to this computer only. It prints
the address to open, which ends in a secret path, new at each start; any other path answers Not Found. `POKEUDS_GUI_TOKEN`
sets the path instead (16 or more letters, digits, `-` or `_`). Add `POKEUDS_GUI_HOST=0.0.0.0` to reach it from another machine
(a phone on the same network, a preview pane), at that computer's address and the same path. There is no login and the
connection is not encrypted, so only do that on a network you trust.
