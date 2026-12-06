# What the GBA page's sender firmware is made of

- **GBARunner3** © 2023-2025 Gericom, <https://github.com/Gericom/GBARunner3>: the GBA hypervisor sent to the DS
  (`gbarunner3-slot2ram-v4.nds`, Shinygati's Slot-2 RAM-boot build with the BIOS left empty). Used by
  permission.
- **dspatch** © 2017 Gericom, <https://github.com/Gericom/dspatch>: the DS Download Station patcher, ported to Python
  as `pokeuds/games/ds/dspatch.py`. Used by permission.
- **DSPlayGBA** sender © 2026 Shinygati, MIT (`LICENSE-DSPlayGBA.txt`): the ESP32 firmware
  (`dlplay-sender-esp32s3.bin`), moved to ESP-IDF 6.1. Its Download Station message layout follows FIX94's Wii DS
  ROM Sender, © 2017 FIX94, MIT (`LICENSE-FIX94.txt`).

The GBA BIOS and the Download Station dump are the player's own and are never included.
