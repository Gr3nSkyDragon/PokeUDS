"""Radio backends. ``open_radio`` turns a command-line spec into a radio:

- ``esp32`` or ``esp32:COM4``: an ESP32-S3 running esp32-uds-bridge (found by USB ID if no port); ``esp32:ble`` or
  ``esp32:ble:NAME`` the same over Bluetooth LE (the 2.1-ble firmware, ``ble.py``); ``esp32:socket://HOST:PORT`` any
  stream that carries it (the iOS app's Bluetooth).
- ``ldnd`` or ``ldnd:\\\\.\\pipe\\name``: a USB Wi-Fi adapter through legacy ldnd.exe 0.0.5 (Windows).
- ``demo:red`` (any VC title; ``gold-tc`` for the Time Capsule; ``x``, ``y``, ``or``, ``as``; ``sun``, ``moon``, ``us``,
  ``um``): a simulated 3DS, no hardware.
- ``demo:platinum`` (or ``diamond``, ``pearl``, ``heartgold``, ``soulsilver``; Gen 5's ``black``, ``white``,
  ``black2``, ``white2``): a simulated DS in the Union Room, for ``ds trade`` (``demo_ds``).
"""

from __future__ import annotations

from .base import DISCOVERY_CHANNELS, Radio, RxFrame


def open_radio(spec: str) -> Radio:
    kind, _, arg = spec.partition(":")
    kind = kind.lower()
    if kind == "esp32":
        from .esp32 import Esp32Radio

        radio = Esp32Radio(arg or None)
        radio.open()
        return radio
    if kind == "ldnd":
        from .ldnd import DEFAULT_PIPE, LdndRadio

        return LdndRadio(arg or DEFAULT_PIPE)
    if kind == "demo":
        from .demo_ds import ALL_GAMES as DS_GAMES

        if arg.lower() in DS_GAMES:          # a simulated DS (the DS games' trades)
            from .demo_ds import DemoDsRadio

            return DemoDsRadio(arg)
        from .demo import DemoRadio

        return DemoRadio(arg)
    from .. import plugins

    if (radio := plugins.open_radio(kind, arg)) is not None:      # a plugin's radio (docs/plugins.md)
        return radio
    raise ValueError(f"unknown radio {spec!r}: use esp32[:PORT], ldnd[:PIPE], demo:TITLE or a plugin's radio")


__all__ = ["DISCOVERY_CHANNELS", "Radio", "RxFrame", "open_radio"]
