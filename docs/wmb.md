# The GBA page: sending a GBA hypervisor to a stock DS from the ESP32

The ESP32-S3 hosts DS Download Play on its own and sends a GBA hypervisor (GBARunner3, started from
RAM) to a stock DS with a GBA cartridge in Slot 2. The DS boots the cartridge in DS mode. Experimental,
and not in any release.

## How it works

A stock DS runs only Nintendo-signed Download Play programs. HaxxStation gets around that with the DS
Download Station: `dspatch` (Gericom's patcher) replaces one of the station's demos with the
hypervisor and puts a stub over the client's RSA check, so the station serves an unsigned program.

Transfers run in two stages, as from a real DS Download Station:

1. **Download Play boot.** The board advertises the station client in DS beacons, takes the DS's
   association (ESP-IDF's own SoftAP does that part), and runs the multiboot exchange: user name, RSA
   block, then the client in 504-byte blocks. The DS reboots into the client.
2. **Download Station.** The client reconnects and asks for `demomenu`. The board sends the menu, the
   user picks the GBARunner3 entry (`rom0000d`), and the board sends it. The DS then boots it.

The sender is **ShinyGati's DSPlayGBA firmware** (MIT, `esp32-s3-sender-main`), moved to ESP-IDF 6.1 as
`dlplay-sender` (not on GitHub yet). Its key point is that the board answers each
DS reply with the MP ACK **inside its Wi-Fi receive callback**. The DS needs that ACK within tens of
microseconds, so no design that sends frames over USB from the PC can keep up. That is why PokeUDS's own
over-USB hosts (`wmb send`, `station send`, melonDS's bridge) never got past the menu, and why they are
no longer on the page.

## On the page

PokeUDS includes the sender firmware and the hypervisor. You give two files of your own:

- **GBA BIOS**: your 16 KiB dump (`bios.bin`, from a GBA or GBA SP; SHA-1 `300C20DF…`). Another 16 KiB
  file is used with a note, as GBARunner3 does not check it.
- **DS Download Station dump**: Volume 1 (USA), SHA-1 `F18B55F3…`. PokeUDS never ships it.

**Build and flash firmware** (`pokeuds dlplay build --bios … --station … --flash`):

1. puts the BIOS into the included GBARunner3 (the 16 KiB slot its copy leaves empty),
2. does dspatch's work in Python (`pokeuds/games/ds/dspatch.py`, a port of Gericom's tool): the
   patched demo `rom0000d` and the demo menu,
3. takes the station's own client (`mb/ds_demo_client.srl`) from the dump,
4. packs them with HaxxStation's icon into the sender's distribution (`DSGBA001`) and saves one file,
   `Data/download-play/dsgba-sender-<time>.bin`: the sender at 0x0, 0xFF, the distribution at 0x200000,
5. writes it to the ESP32-S3 (the S3 only) and shows the board's log: one line per state change and
   every 2 s (`waiting`, `client-download`, `menu-data`, `game-data`, `complete`, ...).

**Flash a firmware you built** (`pokeuds dlplay flash FILE`) writes a saved one again, with no build. The
last one built is chosen for you. `pokeuds dlplay watch` shows the log alone.

On the DS, with the cartridge in: DS Download Play, then HaxxStation, then the GBARunner3 entry.

The board then runs the sender, not the trading firmware. Install that again on the Board page before a
trade or a Mystery Gift.

Checked: from the BIOS and station dump, the distribution PokeUDS builds is byte-identical to the one
that downloaded to 100% on hardware (2026-12-01), dspatch's demo and menu included
(`tests/test_dlplay_firmware.py`).

## The hypervisor

- **Now (included):** GBARunner3 for a Slot-2 cartridge, booted from RAM (ShinyGati's DSPlayGBA v4
  build), kept as `pokeuds/app/data/dlplay/gbarunner3-slot2ram-v4.nds` with its BIOS bytes zeroed; the
  `.json` beside it says where they go. It saves to the cartridge's own flash or SRAM. Gericom has given
  permission to use dspatch and GBARunner3 (2026-12-05).
- **Next:** GBARunner 3 Celio (v1.1.0). It hooks the Pokemon games'
  own cable-link routine (Ruby/Sapphire, Emerald, FireRed/LeafGreen, English) and sends the 8-word
  cable commands over the DS's Wi-Fi, 2-4 players. Today it goes to an ESP32 access point, then to a
  PC and the Celio server on the internet. Its Slot 2 build reads `/_gba/bios.bin` from the R4's SD
  card, so it needs a RAM-boot variant with an empty BIOS slot before PokeUDS can include it.
- **Plan:** one raw-frame link transport for both DS to DS (one DS hosts the room, no ESP32) and DS to
  Switch (the ESP32 hosts, the RFU Cable Wrapper is seat 0 and the DS joins as seat 1).

## Firmware

Build (ESP-IDF 6.1, from PowerShell):

```powershell
. <ESP-IDF 6.1>\export.ps1
idf.py -C <dlplay-sender> -B <build folder> set-target esp32s3 build
```

Then merge it into `pokeuds/app/data/dlplay/dlplay-sender-esp32s3.bin` (`esptool merge-bin` with the
build's `flash_args`), the image PokeUDS includes. `POKEUDS_DLPLAY_SENDER` points at another one for a
test.

Changes from ShinyGati's sender:

- ESP-IDF 6.1 instead of the pinned 5.5.6. The raw-frame check is replaced as VC-Adapter's `radio.c`
  does (`-zmuldefs`), so no driver libraries are rewritten.
- No Duration hook: the radio sends Duration 0 for these frames either way, and the DS accepts it.
- The distribution is read from the `assets` partition, not embedded at build time.

Built 2026-12-05; **not yet run on hardware**.

## Open items

- **The end of the transfer.** On 2026-12-01 the game streamed to 100%, then the DS left during the
  completion handshake and showed an error. Suspects: the sender ends the game with `0xFFFF` and no
  FINISH frame, while a real station ends a demo with `0xFFFE` and then a type-`0x11` FINISH frame
  (`station.py`). Not yet changed.
- **On hold: the sender in the default firmware** (an on/off toggle that any trade or gift turns off).
  It is a DS-for-GBA feature only, so a separate sender, built and flashed when needed, is less trouble
  (POKEUDS_ROADMAP.md, Part 7).

## Earlier approaches (kept in the CLI, off the page)

`wmb capture/learn/send` (a learned replay of a host DS's frames over the 2.2 firmware's game-WMB host)
and `station learn/send` (the station's menu/LZO frames paced by PokeUDS over the raw radio, or one
command at a time through the 2.1 firmware's NiFi host). Both send frames from the PC, so the MP ACK is
always late; the DS stalled at "Looking for software". `wmb build` still runs dspatch.exe; the GBA page
no longer needs it. The station protocol notes they were built on
are in `pokeuds/games/ds/station.py`.
