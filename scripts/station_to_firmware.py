"""Convert a learned station program into the ESP32 WMB host's program.

Usage: python scripts/station_to_firmware.py gbarunner3.station gbarunner3-firmware.wmb

The handshake becomes the firmware's name/RSA/final bodies; the 0x1E menu and 0x1F demo bodies
become the numbered packets the ESP32 sends at hardware speed.
"""
import sys
from pathlib import Path

from pokeuds.games.ds import station, wmb

if len(sys.argv) != 3:
    print(__doc__)
    raise SystemExit(2)

source = station.StationProgram.load(sys.argv[1])
firmware = wmb.from_station(source, source=str(sys.argv[1]))
out = firmware.save(Path(sys.argv[2]))
print(f"wrote {out}: {firmware.summary()}")
print(f"  handshake name {len(firmware.name)}, RSA {len(firmware.rsa)}, final {len(firmware.final)}")
