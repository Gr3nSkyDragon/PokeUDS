# Troubleshooting

What to check when a trade or a gift does not work, the problems already known, and how to report a new one.
PokeUDS is an **alpha**: keep backups of anything you trade away.

## Start with the session panel

- **Before you start** lists what is missing, and **Radio** says whether the board or adapter answers (**Check** asks
  it again).
- **Output** shows what PokeUDS did. **Copy the log** puts the whole log on the clipboard; every run's log is also
  kept in the logs folder (`Data/logs` beside the Windows app).

## The app does not open

- **Windows warns about an unknown publisher:** the app is not code-signed yet. Choose **More info**, then
  **Run anyway**.
- **macOS refuses the app:** it is not notarized by Apple. Open it once, then go to System Settings, Privacy &
  Security, and choose **Open Anyway**.
- **Windows says it cannot write to its folder:** move the whole `PokeUDS` folder somewhere you can write, such as
  Documents ([Windows](guide.md#windows)).

## The board

- **It stops answering:** unplug it, plug it back in, and check it on the **Board** page.
- **It is not found:** use its native USB port (often marked USB, not UART). If it still does not show, hold **BOOT**
  while plugging it in, then release it ([Installing the firmware](hardware.md#installing-the-firmware)).
- **An ESP32-S2 does not go into download mode:** PokeUDS cannot reset it there. Use its BOOT and RESET buttons for
  every install.
- **Another program's keys are gone from the board:** installing any firmware erases the keys a board stores. PokeUDS
  uses none of them, but Azahar and uds-esp32-setup users have to store theirs again.

## Trades and gifts

- **PokeUDS only scans, for a 3DS game:** it needs `aes_keys.txt` ([What you need](guide.md#what-you-need)). The DS
  games do not.
- **A DS trade ends with a communication error:** ask again.
- **A DS game cannot be joined:** PokeUDS only hosts the DS games, and needs the ESP32 board for them.
- **On an iPhone, a Gen 5 gift stops with "did not answer START":** not fixed yet. Copy the whole error, then run
  **Check** on the Board page **without unplugging the board** (that erases the reason it restarted), and report both
  with your board's model.

## Other known issues

- A Red, Blue or Yellow save may not be recognized; import its Pokemon as files instead.
- The GBA page does not work yet.
- The USB Wi-Fi adapter is Windows only, and Windows cannot use it for its own Wi-Fi while it has Zadig's driver.
- The AltStore source works with AltStore Classic and SideStore, not AltStore PAL. With a free Apple ID, apps must be
  refreshed every 7 days.

## Report a problem

Open an issue on [GitHub](https://github.com/Gr3nSkyDragon/PokeUDS/issues) with the log, your PokeUDS version, the
game, the console and the board's model.
