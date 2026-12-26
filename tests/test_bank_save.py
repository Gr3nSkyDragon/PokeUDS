"""Importing a game's save file into the bank (bank.import_save): what PKHeX reads out of it is kept as it is."""

import base64

import pytest

from pokeuds import pkhex
from pokeuds.app import bank
from tests.test_bank import pk6


class FakeHelper:
    """Answers the "save" request as services/pkhex/Saves.cs does, without PKHeX."""

    def __init__(self, pokemon, language=2):
        self.reply = {"ok": True, "game": "Omega Ruby", "generation": 6, "language": language, "trainer": "May",
                      "pokemon": pokemon}
        self.asked = []

    def save(self, data, name=""):
        self.asked.append((data, name))
        return self.reply


def mon(record, extension="pk6", box=1, slot=1):
    return {"extension": extension, "data": base64.b64encode(record).decode(), "box": box, "slot": slot}


def test_every_pokemon_is_banked_once_with_where_it_was(tmp_path):
    save = tmp_path / "main"
    save.write_bytes(b"save bytes")
    b = bank.Bank(tmp_path / "bank")
    helper = FakeHelper([mon(pk6(25, "Sparky"), box=None, slot=1), mon(pk6(133, "Eevee", ec=0x55), box=3, slot=12)])
    result = bank.import_save(b, save, helper)
    assert helper.asked == [(b"save bytes", "main")]
    assert (result.game, result.trainer, len(result.added), result.already, result.skipped) == ("Omega Ruby", "May", 2, 0, [])
    party, boxed = result.added
    assert party.species == "Pikachu" and party.source == "save" and party.origin == str(save)
    assert party.meta["save_slot"] == "party slot 1" and boxed.meta["save_slot"] == "box 3, slot 12"
    assert boxed.meta["save"] == "main" and boxed.meta["save_game"] == "Omega Ruby" and "language" not in boxed.meta
    again = bank.import_save(b, save, helper)
    assert not again.added and again.already == 2 and len(b.entries()) == 2


def test_what_the_bank_cannot_hold_is_left_out_and_said(tmp_path):
    save = tmp_path / "save.sav"
    save.write_bytes(b"x")
    b = bank.Bank(tmp_path / "bank")
    helper = FakeHelper([mon(b"\0" * 260, "pb7", box=1, slot=1), mon(b"\x01" * 232, "pk6", box=2, slot=5),
                         mon(pk6(), box=2, slot=6)])
    result = bank.import_save(b, save, helper)
    assert len(result.added) == 1 and len(result.skipped) == 2
    assert result.skipped[0] == "box 1, slot 1: the bank does not keep .pb7 Pokemon"
    assert result.skipped[1].startswith("box 2, slot 5: ")


def test_a_game_boy_save_gives_its_records_their_language(tmp_path):
    from pokeuds.radio.demo import sample_mon

    record = sample_mon(1, 25, 5, "PIKACHU").to_file()
    save = tmp_path / "red.sav"
    save.write_bytes(b"x")
    b = bank.Bank(tmp_path / "bank")
    result = bank.import_save(b, save, FakeHelper([mon(record, "pk1")], language=5))
    assert result.added[0].meta["language"] == "de"


def test_without_pkhex_it_says_so(tmp_path, monkeypatch):
    save = tmp_path / "save.sav"
    save.write_bytes(b"x")
    monkeypatch.setattr(pkhex, "helper_path", lambda: None)
    monkeypatch.setattr(pkhex, "_shared", None, raising=False)
    with pytest.raises(pkhex.HelperMissing):
        bank.import_save(bank.Bank(tmp_path / "bank"), save)


def test_rows_show_the_own_name_and_the_language_tag(tmp_path):
    b = bank.Bank(tmp_path / "bank")
    plain = bytearray(pk6(133, "Évoli"))
    plain[0xE3] = 3                                     # French
    from pokeuds import pkx

    french, _ = b.deposit(pkx.fix_checksum(bytes(plain)), "pk6", source="imported")
    english, _ = b.deposit(pk6(25, "Pikachu", ec=0x99), "pk6", source="imported")
    assert (french.language, french.own_name()) == ("FRE", "Évoli (Eevee)")
    assert english.own_name() == "Pikachu" and english.describe().startswith("Pikachu Lv")
    assert bank.LANGUAGE_NAMES[french.language] == "French"


def test_gen7_chinese_names_are_shown_as_the_game_shows_them(tmp_path):
    from pokeuds import pkx

    plain = bytearray(pk6(25, ""))
    plain[0x40:0x5A] = "\ue800\ue801".encode("utf-16-le").ljust(26, b"\0")   # 蛋 and 妙 in the games' own codes
    plain[0xE3] = 9
    entry, _ = bank.Bank(tmp_path / "bank").deposit(pkx.fix_checksum(bytes(plain)), "pk7", source="imported")
    assert entry.language == "CHS" and entry.nickname == "蛋妙" and entry.own_name() == "蛋妙 (Pikachu)"
    assert pkx.summary(entry.data()).nickname == "\ue800\ue801"      # what goes back to a game keeps the codes
    assert pkx.shown("Nidoran\ue08f") == "Nidoran♀"


def test_a_helper_that_dies_says_how(tmp_path):
    """On Android a crashed helper was only 'PKHeX stopped answering': the message now carries its exit code and the
    last thing it printed on stderr."""
    import os
    import sys

    import pytest

    from pokeuds import pkhex

    if sys.platform == "win32":
        script = tmp_path / "dies.cmd"
        script.write_text("@echo GC heap initialization failed 1>&2\r\n@exit /b 3\r\n")
    else:
        script = tmp_path / "dies.sh"
        script.write_text("#!/bin/sh\necho GC heap initialization failed >&2\nexit 3\n")
        os.chmod(script, 0o755)
    helper = pkhex.Helper(script)
    for _ in range(2):                  # asked as it dies, and once it is gone
        with pytest.raises(RuntimeError) as failed:
            helper.ping()
        assert "exit code 3" in str(failed.value) and "GC heap initialization failed" in str(failed.value)
