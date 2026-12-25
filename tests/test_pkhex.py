"""The PKHeX helper end to end. Skipped unless it is built (dotnet build -c Release services/pkhex)."""

import pytest

from pokeuds import gbpk, pkhex, pkx

pytestmark = pytest.mark.skipif(pkhex.helper_path() is None, reason="the PKHeX helper is not built")


@pytest.fixture(scope="module")
def helper():
    h = pkhex.Helper()
    yield h
    h.close()


def test_ping_and_lists(helper):
    assert helper.ping().startswith("26.")
    rby = helper.lists("rby")
    assert len(rby["species"]) == 151 and not rby["natures"]
    xy = helper.lists("xy")
    assert len(xy["species"]) == 721 and len(xy["natures"]) == 25 and xy["balls"]


@pytest.mark.parametrize("game,species,level", [("xy", 25, 30), ("oras", 383, 45), ("sm", 785, 60), ("usum", 25, 20),
                                                ("rby", 6, 36), ("gsc", 157, 40)])
def test_builds_are_legal_and_load_in_pokeuds(helper, game, species, level):
    built = helper.build(game, species, level=level, trainer={"ot": "ASH", "tid": 1234, "sid": 4321})
    assert built.legal, built.report
    assert built.summary["species"] == species and built.summary["level"] == level
    if game in ("rby", "gsc"):
        record = gbpk.Record.from_file(built.data)
        assert record.dex == species and record.level == level and gbpk.decode_name(record.ot_name) == "ASH"
    else:
        record = pkx.decrypt(built.data) if not pkx.checksum_valid(built.data) else built.data
        assert pkx.checksum_valid(record) and pkx.summary(record).species == species


def test_wishes(helper):
    built = helper.build("xy", 25, level=30, shiny=True, nature=3, nickname="Sparky")
    assert built.legal and built.summary["shiny"] and built.summary["nature"] == "Adamant"
    assert built.summary["nickname"] == "Sparky"
    with pytest.raises(ValueError):
        helper.build("xy", 722)                        # Rowlet is not in X/Y


def test_check_reads_both_generations(helper):
    built = helper.build("gsc", 155, level=5)
    again = helper.check("gsc", built.data)
    assert again.legal and again.summary["species_name"] == "Cyndaquil"


def plain(data: bytes) -> bytes:
    return data if pkx.checksum_valid(data) else pkx.decrypt(data)


@pytest.mark.parametrize("game,species,level,vc,origin", [("rby", 6, 36, "red", "Red"), ("rby", 151, 50, "blue", None), ("rby", 25, 30, "yellow", "Yellow"),
                                                          ("gsc", 157, 40, "silver", "Silver"), ("gsc", 251, 30, "gold", None)])
def test_virtual_console_pokemon_migrate_as_transporter_moves_them(helper, game, species, level, vc, origin):
    built = helper.build(game, species, level=level, trainer={"ot": "ASH", "tid": 1234})
    moved = helper.migrate("sm", built.data, game, vc_game=vc, trainer={"ot": "PLAYER", "tid": 5, "sid": 6})
    s = moved.summary
    assert moved.legal, moved.report
    assert moved.extension == "pk7" and s["species"] == species and s["level"] == level and s["ot_name"] == built.summary["ot_name"]
    assert s["ball"].startswith("Pok") and s["ivs"].count(31) >= (5 if species in (151, 251) else 3)
    assert "Virtual Console" in moved.encounter
    assert origin is None or s["origin"] == origin              # a Pokemon with Crystal's met data is always Crystal's
    assert pkx.summary(plain(moved.data)).species == species


def test_gen6_pokemon_migrate_as_bank_moves_them(helper):
    for game, species, level in (("xy", 25, 40), ("oras", 383, 45)):
        built = helper.build(game, species, level=level, trainer={"ot": "ASH", "tid": 1234, "sid": 4321})
        for trainer in ({"ot": "ASH", "tid": 1234, "sid": 4321}, {"ot": "PLAYER"}):    # its own OT, or another
            moved = helper.migrate("usum", built.data, game, trainer=trainer)
            assert moved.legal, moved.report
            assert moved.extension == "pk7" and moved.summary["species"] == species


@pytest.mark.parametrize("language,byte", [("en", 2), ("fr", 3), ("it", 4), ("de", 5), ("es", 7)])
def test_a_vc_pokemon_keeps_its_games_language(helper, language, byte):
    """The language of the VC title it came from (pokeuds/games/vc.py), legal with the console region that suits it."""
    built = helper.build("rby", 25, level=20, nickname="SPARKY", trainer={"ot": "ASH", "tid": 1234})
    moved = helper.migrate("sm", built.data, "rby", vc_game="red", trainer={"ot": "PLAYER", "tid": 5, "sid": 6},
                           language=language)
    assert moved.legal, moved.report
    assert plain(moved.data)[0xE3] == byte                      # PK7's language


@pytest.mark.parametrize("game,language,ot", [("rby", "jp", "サトシ"), ("gsc", "jp", "サトシ"), ("gsc", "kr", "골드")])
def test_japanese_and_korean_records_are_read_checked_and_migrated(helper, game, language, ot):
    """PokeUDS's Japanese (59/63-byte) and Korean records, as PKHeX reads them: names and all, legal, and still
    legal in Gen 7 with their language. (A Korean record whose OT is in Latin letters is not: PKHeX finds a Korean
    game's OT must use its own characters.)"""
    from pokeuds import gbpk
    from pokeuds.vc import gbtext

    english = gbpk.Record.from_file(helper.build(game, 25, level=20, trainer={"ot": "ASH", "tid": 1234}).data)
    moved = english.in_language("en", language)
    record = gbpk.Record(moved.generation, moved.data, gbtext.encode(ot, language), moved.nickname, moved.family)
    checked = helper.check(game, record.to_file())
    assert checked.legal, checked.report
    assert checked.summary["nickname"] == {"jp": "ピカチュウ", "kr": "피카츄"}[language] and checked.summary["ot_name"] == ot
    vc = "red" if game == "rby" else "gold"
    migrated = helper.migrate("sm", record.to_file(), game, vc_game=vc, trainer={"ot": "PLAYER", "tid": 5, "sid": 6},
                              language=language)
    assert migrated.legal, migrated.report
    assert plain(migrated.data)[0xE3] == {"jp": 1, "kr": 8}[language] and migrated.summary["ot_name"] == ot


def test_what_cannot_migrate(helper):
    gold = helper.build("gsc", 152, level=5)
    with pytest.raises(ValueError):
        helper.migrate("xy", gold.data, "gsc")                     # nothing official goes to Gen 6
    with pytest.raises(ValueError):
        helper.migrate("sm", gold.data, "gsc", vc_game="red")      # Red is not a Gen 2 game
    pikachu = bytearray(plain(helper.build("oras", 25, level=20).data))
    cosplay = bytearray(pikachu)
    cosplay[0x1D] = (cosplay[0x1D] & 7) | (1 << 3)                 # Cosplay Pikachu, Rock Star: Bank keeps it in Gen 6
    with pytest.raises(ValueError, match="Cosplay"):
        helper.migrate("sm", pkx.fix_checksum(bytes(cosplay)), "oras")
    egg = bytearray(pikachu)
    egg[0x77] |= 0x40                                              # the IV word's egg bit
    with pytest.raises(ValueError, match="Egg"):
        helper.migrate("sm", pkx.fix_checksum(bytes(egg)), "oras")



# The origin game (PK7 0xDF, PK8 0xDE) is what the Gen 7 and Switch games draw the origin mark from: the Game Boy for
# the Virtual Console games (35-41), the pentagon for Gen 6 (24-27), the clover for Gen 7 (30-33).
ORIGIN_CASES = [("rby", 25, 30, "red", 35), ("rby", 25, 30, "blue", 36), ("rby", 25, 30, "yellow", 38),
                ("gsc", 25, 30, "gold", 39), ("gsc", 25, 30, "silver", 40), ("gsc", 25, 30, "crystal", 41),
                ("xy", 25, 40, None, None), ("oras", 383, 45, None, None)]


@pytest.mark.parametrize("game,species,level,vc,version", ORIGIN_CASES)
def test_migrated_pokemon_keep_their_origin_game_in_gen_7_and_in_sword_shield(helper, game, species, level, vc, version):
    from pokeuds import pk8

    trainer = {"ot": "PLAYER", "tid": 5, "sid": 6}
    built = helper.build(game, species, level=level, trainer={"ot": "ASH", "tid": 1234, "sid": 4321})
    if version is None:                                             # Gen 6: the game it was built in, X or Omega Ruby
        version = plain(built.data)[0xDF]
        assert version in (24, 25, 26, 27)
    gen7 = helper.migrate("sm", built.data, game, vc_game=vc, trainer=trainer)
    assert gen7.legal, gen7.report
    assert plain(gen7.data)[0xDF] == version
    for handler in (trainer, {"ot": "ASH", "tid": 1234, "sid": 4321}):    # another trainer, or its own OT
        swsh = helper.migrate("swsh", plain(gen7.data)[:pkx.STORED_SIZE], "sm", trainer=handler)
        assert swsh.legal, swsh.report
        assert swsh.extension == "pk8" and len(swsh.data) == pk8.PARTY_SIZE
        record = pk8.plain(swsh.data)
        assert record[pk8.VERSION] == version and pk8.summary(record).species == species
        assert pk8.summary(record).level == level and swsh.summary["ot_name"] == built.summary["ot_name"]


def test_gen_7_pokemon_go_to_sword_shield_with_the_clover(helper):
    from pokeuds import pk8

    for game, species, form in (("sm", 785, 0), ("usum", 26, 1)):          # Tapu Koko, Alolan Raichu
        built = helper.build(game, species, level=60, form=form, trainer={"ot": "ASH", "tid": 1234, "sid": 4321})
        swsh = helper.migrate("swsh", plain(built.data), game, trainer={"ot": "PLAYER"})
        assert swsh.legal, swsh.report
        record = pk8.plain(swsh.data)
        assert record[pk8.VERSION] == plain(built.data)[0xDF] and pk8.summary(record).form == form
        again = helper.check("swsh", pk8.encrypt(pk8.to_stored(record)))     # PKHeX reads PokeUDS's encryption
        assert again.legal and again.summary["species"] == species


def test_what_cannot_go_to_sword_shield(helper):
    typhlosion = helper.build("sm", 157, level=40)
    with pytest.raises(ValueError, match="not in Sword or Shield"):
        helper.migrate("swsh", plain(typhlosion.data), "sm")
    gold = helper.build("gsc", 25, level=5)
    with pytest.raises(ValueError, match="Gen 7 first"):
        helper.migrate("swsh", gold.data, "gsc")                     # HOME takes Gen 7 records here


def test_the_banks_sword_shield_table_is_pkhexs(helper):
    from pokeuds.app import bank

    present = {species: frozenset(forms) for species, forms in helper.request("present", game="swsh")["present"]}
    assert present == bank.swsh_present()


PASTE = """=== [gen7] Team ===

Sparky (Raichu-Alola) (M) @ Aloraichium Z
Ability: Surge Surfer
Level: 50
Shiny: Yes
EVs: 252 SpA / 4 SpD / 252 Spe
Timid Nature
- Psychic
- Thunderbolt
- Focus Blast
- Nasty Plot

Mimikyu @ Life Orb
Ability: Disguise
Jolly Nature
- Swords Dance
- Play Rough
- Shadow Claw
- Notamove
"""


def test_paste_reads_sets_for_each_game(helper):
    from pokeuds.app import builder

    raichu, mimikyu = builder.paste("sm", PASTE, helper=helper)
    assert raichu.usable and not raichu.errors and (raichu.species, raichu.form, raichu.form_name) == (26, 1, "Alola")
    assert raichu.fields["nature"] == 10 and raichu.fields["ability"] == "1" and raichu.fields["shiny"]
    assert raichu.names["held_item_name"] == "Aloraichium Z" and len(raichu.fields["moves"]) == 4
    assert raichu.fields["evs"] == [0, 0, 0, 252, 4, 252] and raichu.fields["ivs"] == [31] * 6 and not raichu.notes
    assert mimikyu.usable and mimikyu.errors == ["Move not recognized: Notamove"] and len(mimikyu.fields["moves"]) == 3
    # X/Y has no Alolan form, no Surge Surfer, no Z-Crystal and no Mimikyu: each is said, none is silently dropped.
    raichu6, mimikyu6 = builder.paste("xy", PASTE, helper=helper)
    assert raichu6.usable and raichu6.form == 0 and "held_item" not in raichu6.fields
    assert {"Raichu-Alola is not in this game.", "Raichu cannot have Surge Surfer in this game.",
            "Aloraichium Z is not in this game."} <= set(raichu6.errors)
    assert not mimikyu6.usable and "Mimikyu is not in this game." in mimikyu6.errors
    # Gen 2 numbers its items apart; natures and abilities are notes there.
    (snorlax,) = builder.paste("gsc", "Snorlax @ Leftovers\nAbility: Thick Fat\nAdamant Nature\n- Rest\n- Curse",
                               helper=helper)
    assert snorlax.names["held_item_name"] == "Leftovers" and "nature" not in snorlax.fields
    assert any("Natures start" in n for n in snorlax.notes) and any("Abilities start" in n for n in snorlax.notes)
    assert builder.paste("xy", "\n\n=== Team ===\n\n", helper=helper) == []


def test_a_pasted_alolan_form_builds_legal(helper):
    from pokeuds.app import builder

    raichu = builder.paste("sm", PASTE, helper=helper)[0]
    built = builder.build(raichu.apply(builder.Wish("sm")), builder.Trainer(), helper=helper)
    assert built.legal, built.report
    s = built.summary
    assert (s["species"], s["form"], s["level"], s["shiny"]) == (26, 1, 50, True)
    assert s["ability"] == "Surge Surfer" and s["nature"] == "Timid" and s["held_item"] == "Aloraichium Z"
    (snorlax,) = builder.paste("gsc", "Snorlax @ Leftovers\n- Rest", helper=helper)
    gen2 = builder.build(snorlax.apply(builder.Wish("gsc")), builder.Trainer(), helper=helper)
    assert gen2.legal and gen2.summary["held_item"] == "Leftovers"      # named from Gen 2's own item list


def test_builds_with_ivs_evs_and_dvs(helper):
    tr = {"ot": "ASH", "tid": 1234, "sid": 4321}
    six = helper.build("xy", 25, level=50, trainer=tr, ivs=[31, 0, 31, 31, 31, 31], evs=[0, 0, 4, 252, 0, 252])
    assert six.legal and six.summary["ivs"] == [31, 0, 31, 31, 31, 31] and six.summary["evs"] == [0, 0, 4, 252, 0, 252]
    assert six.summary["hidden_power"] == "Dragon"
    gb = helper.build("gsc", 143, level=50, trainer=tr, ivs=[-1, 15, 14, 13, 13, 12], evs=[1000] * 6)
    assert gb.legal and gb.summary["ivs"][1:] == [15, 14, 13, 13, 12] and gb.summary["evs"] == [1000] * 6
    with pytest.raises(ValueError, match="all five stats"):            # stat experience in one stat only
        helper.build("rby", 25, level=50, trainer=tr, evs=[1000, 0, 0, 0, 0, 0])
    with pytest.raises(ValueError, match="510"):
        helper.build("xy", 25, level=50, trainer=tr, evs=[252, 252, 252, 0, 0, 0])


def test_a_pasted_spread_builds_legal(helper):
    from pokeuds.app import builder

    (magnezone,) = builder.paste("sm", "Magnezone @ Choice Specs\nAbility: Magnet Pull\nLevel: 50\n"
                                       "EVs: 4 HP / 252 SpA / 252 Spe\nModest Nature\nIVs: 0 Atk\n- Thunderbolt\n"
                                       "- Hidden Power [Fire]", helper=helper)
    assert magnezone.fields["ivs"] == [31, 0, 31, 30, 31, 30] and magnezone.fields["evs"] == [4, 0, 0, 252, 0, 252]
    built = builder.build(magnezone.apply(builder.Wish("sm")), builder.Trainer(), helper=helper)
    assert built.legal and built.summary["hidden_power"] == "Fire" and built.summary["ivs"] == [31, 0, 31, 30, 31, 30]
    # Gen 2: named DVs (moved to Hidden Power Ice), the stat experience Showdown means (unnamed ones at the most).
    (snorlax,) = builder.paste("gsc", "Snorlax @ Leftovers\nIVs: 26 Atk / 30 Def\nEVs: 252 HP / 100 Atk\n- Rest\n"
                                      "- Hidden Power [Ice]", helper=helper)
    assert snorlax.fields["evs"] == [63504, 10000, 65535, 65535, 65535, 65535]
    gen2 = builder.build(snorlax.apply(builder.Wish("gsc")), builder.Trainer(), helper=helper)
    assert gen2.legal and gen2.summary["hidden_power"] == "Ice"
    (plain,) = builder.paste("gsc", "Snorlax\n- Rest", helper=helper)    # no IVs line: the encounter rolls the DVs
    assert "ivs" not in plain.fields


AROMATISSE = """Aromatisse @ Lum Berry
Ability: Healer
EVs: 252 HP / 252 Def / 4 SpA
Relaxed Nature
IVs: 0 Atk / 0 Spe
- Odor Sleuth
- Dazzling Gleam
- Moonblast
- Trick Room"""


def test_a_trade_evolution_is_given_its_trade(helper):
    """Aromatisse evolves only by trade: built from a wild Spritzee, it is traded to a partner and back, and is legal
    with every wish of the paste, still the player's."""
    from pokeuds.app import builder

    (pasted,) = builder.paste("xy", AROMATISSE, helper)
    built = builder.build(pasted.apply(builder.Wish(game="xy")), builder.Trainer("ASH", 1234, 4321), helper)
    s = built.summary
    assert built.legal and built.changes == [] and any("traded" in f.lower() for f in built.fixes)
    assert s["level"] == 100 and s["moves"] == ["Odor Sleuth", "Dazzling Gleam", "Moonblast", "Trick Room"]
    assert s["ability"] == "Healer" and s["nature"] == "Relaxed" and s["ivs"] == [31, 0, 31, 31, 31, 0]
    assert s["ot_name"] == "ASH"
    pk = plain(built.data)
    assert pk[0x93] == 0                             # PK6's current handler: back with its original trainer
    machamp = helper.build("oras", 68, trainer={"ot": "ASH", "tid": 1234, "sid": 4321})
    assert machamp.legal and machamp.summary["level"] == 28 and "Wild" in machamp.encounter      # traded, and Machoke's level
    assert len(machamp.fixes) == 2


def test_an_egg_move_gets_its_relearn_move(helper):
    built = helper.build("xy", 25, level=30, moves=[344, 85], trainer={"ot": "ASH", "tid": 1234, "sid": 4321})
    assert built.legal and "Volt Tackle" in built.summary["moves"] and any("relearnable" in f for f in built.fixes)


def test_the_closest_build_says_what_changed(helper):
    trainer = {"ot": "ASH", "tid": 1234, "sid": 4321}
    with pytest.raises(ValueError):
        helper.build("xy", 6, level=50, moves=[147, 53], trainer=trainer)           # Spore: never, without fix
    spore = helper.build("xy", 6, level=50, moves=[147, 53], trainer=trainer, fix=True)
    assert spore.legal and spore.summary["moves"][0] == "Flamethrower" and spore.changes == [
        "Left out Spore: no legal Charizard in X/Y knows it with the rest."]
    mewtwo = helper.build("xy", 150, level=70, ivs=[0, 0, 0, 0, 0, 0], trainer=trainer, fix=True)
    assert mewtwo.legal and mewtwo.summary["ivs"][:3] == [0, 0, 0] and len(mewtwo.changes) == 1     # three fixed at 31
    zygarde = helper.build("xy", 718, level=70, shiny=True, trainer=trainer, fix=True)
    assert zygarde.legal and not zygarde.summary["shiny"] and zygarde.changes == ["It is not shiny: no legal one can be."]
    assert zygarde.summary["move_ids"][0] and zygarde.summary["ball_id"] == 4


def test_a_build_in_another_language(helper, tmp_path):
    """The builder's language: PKHeX names the species in it, a Japanese Gen 2 record is the 63-byte Japanese file,
    and the bank keeps a Korean one's language (its size does not tell)."""
    from pokeuds import gbpk
    from pokeuds.app import bank, builder

    b = bank.Bank(tmp_path / "bank")
    jp = builder.build(builder.Wish(game="gsc", species=25, level=20, language="jp"), builder.Trainer("サトシ"), helper)
    assert jp.legal and len(jp.data) == gbpk.PK2_SIZE_JP and jp.summary["nickname"] == "ピカチュウ"
    kept = builder.keep(jp, b, builder.Wish(game="gsc", language="jp"))
    assert kept.meta["language"] == "jp" and kept.nickname == "ピカチュウ" and kept.ot == "サトシ"
    kr = builder.build(builder.Wish(game="gsc", species=25, level=20, language="kr"), builder.Trainer("골드"), helper)
    entry = builder.keep(kr, b, builder.Wish(game="gsc", language="kr"))
    assert kr.legal and entry.meta["language"] == "kr" and entry.nickname == "피카츄" and entry.ot == "골드"
    fr = builder.build(builder.Wish(game="sm", species=25, level=20, language="fr"), builder.Trainer("SACHA"), helper)
    assert fr.legal and fr.summary["nickname"] == "Pikachu" and plain(fr.data)[0xE3] == 3
    zh = builder.build(builder.Wish(game="usum", species=25, level=20, language="zh-hans"), builder.Trainer("小智"), helper)
    assert zh.legal and zh.summary["nickname"] == "皮卡丘"


@pytest.mark.parametrize("game,species,from_species", [("xy", 478, "Snorunt"), ("sm", 758, "Salandit"),
                                                       ("oras", 292, "Nincada")])
def test_gender_locked_evolutions_come_from_their_pre_evolution(helper, game, species, from_species):
    """Froslass and Salazzle come only from a female, Shedinja is genderless from a gendered Nincada: each is built
    from its wild pre-evolution, not refused or made an event."""
    built = helper.build(game, species, level=50, trainer={"ot": "ASH", "tid": 1234, "sid": 4321})
    assert built.legal and from_species in built.encounter and "Wild" in built.encounter
    assert built.summary["gender"] == ("none" if species == 292 else "female")


# -- one generation up: Pal Park, the Poke Transfer Lab, Poke Transporter (services/pkhex/MigrateUp.cs) --------------

UP = {"gen3": "dppt_hgss", "dppt_hgss": "bw_b2w2", "bw_b2w2": "xy"}
KEPT = ("species", "level", "nickname", "shiny", "gender", "ot_name", "tid", "ivs", "evs", "nature", "ball", "origin")


def patched(data: bytes, gen: int, species: int | None = None, form: int | None = None, item: int | None = None,
            moves: tuple = ()) -> bytes:
    from pokeuds import pk45

    out = bytearray(data)
    if species is not None:
        out[0x08:0x0A] = species.to_bytes(2, "little")
    if item is not None:
        out[0x0A:0x0C] = item.to_bytes(2, "little")
    if form is not None:
        out[0x40] = out[0x40] & 7 | form << 3
    for i, move in enumerate(moves):
        out[0x28 + 2 * i:0x2A + 2 * i] = move.to_bytes(2, "little")
    return pk45.fix_checksum(bytes(out))


@pytest.mark.parametrize("species,level,kwargs", [(252, 30, {}), (384, 80, {}), (130, 50, {"shiny": True}),
                                                  (25, 40, {"nickname": "Sparky"}), (201, 25, {})])
def test_gen3_pokemon_reach_gen6_with_their_origin_intact(helper, species, level, kwargs):
    built = helper.build("gen3", species, level=level, trainer={"ot": "BRENDAN", "tid": 1234, "sid": 4321}, **kwargs)
    assert built.legal and built.extension == "pk3", built.report
    source, data, steps = "gen3", built.data, 0
    while source in UP:
        moved = helper.migrate(UP[source], data, source, trainer={"ot": "PLAYER", "tid": 5, "sid": 6, "gender": 1})
        assert moved.legal, (UP[source], moved.report)
        want = {k: built.summary[k] for k in KEPT}
        got = {k: moved.summary[k] for k in KEPT}
        if not kwargs.get("nickname"):              # a Gen 3 name in capitals is written the new way from Gen 6 on
            want["nickname"], got["nickname"] = want["nickname"].upper(), got["nickname"].upper()
        assert got == want
        source, data, steps = UP[source], moved.data, steps + 1
    assert steps == 3 and moved.extension == "pk6"
    record = plain(moved.data)
    assert pkx.summary(record).version in (1, 2, 3, 4, 5) and record[0x93] == 1        # its game; the handler has it
    assert record[0x92] == 1 and record[0x78:0x84].decode("utf-16-le") == "PLAYER"


@pytest.mark.parametrize("game", ["dppt_hgss", "bw_b2w2"])
@pytest.mark.parametrize("species,kwargs", [(448, {}), (149, {"shiny": True}), (133, {"nickname": "Vee"})])
def test_ds_pokemon_reach_gen6(helper, game, species, kwargs):
    built = helper.build(game, species, level=60, trainer={"ot": "DAWN", "tid": 777, "sid": 888}, **kwargs)
    assert built.legal, built.report
    source, data = game, built.data
    while source in UP:
        moved = helper.migrate(UP[source], data, source, trainer={"ot": "PLAYER"})
        assert moved.legal, (UP[source], moved.report)
        assert moved.summary["origin"] == built.summary["origin"] and moved.summary["ball"] == built.summary["ball"]
        assert moved.summary["shiny"] == built.summary["shiny"] and moved.summary["tid"] == 777
        source, data = UP[source], moved.data
    assert helper.migrate("sm", plain(data)[:pkx.STORED_SIZE], "xy", trainer={"ot": "PLAYER"}).legal


def test_what_stays_behind(helper):
    lucario = helper.build("dppt_hgss", 448, level=60, held_item=234, trainer={"ot": "DAWN"})
    moved = helper.migrate("bw_b2w2", lucario.data, "dppt_hgss")
    assert moved.notes == ["it left its Leftovers behind"] and moved.summary["held_item_id"] == 0
    surfer = patched(lucario.data, 4, item=0, moves=(57, 249, 14, 0))         # Surf and Rock Smash, HMs; Swords Dance
    moved = helper.migrate("bw_b2w2", surfer, "dppt_hgss")
    assert moved.summary["moves"] == ["Swords Dance"]
    assert moved.notes == ["it forgot Surf, an HM move", "it forgot Rock Smash, an HM move"]
    moved = helper.migrate("bw_b2w2", patched(lucario.data, 4, item=0, moves=(57, 249, 70, 431)), "dppt_hgss")
    assert moved.legal, moved.report                # nothing but HMs: the moves it would know at its level
    assert moved.summary["moves"] and not {"Surf", "Rock Smash", "Strength", "Rock Climb"} & set(moved.summary["moves"])
    assert moved.notes == ["all its moves were HM moves, so it now knows " + ", ".join(moved.summary["moves"])]
    origin = helper.migrate("bw_b2w2", patched(lucario.data, 4, species=487, form=1, item=112), "dppt_hgss")
    assert origin.summary["form"] == 0 and origin.summary["ability"] == "Pressure"
    black = helper.build("bw_b2w2", 149, level=60, held_item=234)
    moved = helper.migrate("xy", black.data, "bw_b2w2")
    assert moved.notes == ["it left its Leftovers behind"]
    gba = helper.build("gen3", 130, level=50, held_item=200)
    moved = helper.migrate("dppt_hgss", gba.data, "gen3")
    assert moved.notes == ["it left its Leftovers behind"] and moved.summary["held_item_id"] == 0
    xy = helper.build("xy", 25, level=50, held_item=234)
    gen7 = helper.migrate("sm", plain(xy.data)[:pkx.STORED_SIZE], "xy")
    assert gen7.notes == ["it left its Leftovers behind"] and gen7.summary["held_item_id"] == 0
    sm = helper.build("sm", 25, level=50, held_item=234)
    swsh = helper.migrate("swsh", plain(sm.data)[:pkx.STORED_SIZE], "sm")
    assert swsh.legal and swsh.notes == ["it left its Leftovers behind"] and swsh.summary["held_item_id"] == 0


def test_the_first_move_up_of_a_session_is_like_the_others():
    """The default moveset came from PKHeX's own suggestion, which is wrong the first time it is asked: a Lucario with
    Frenzy Plant."""
    fresh = pkhex.Helper()
    lucario = fresh.build("dppt_hgss", 448, level=60)
    surfer = patched(lucario.data, 4, item=0, moves=(57, 249, 70, 431))
    first, second = (fresh.migrate("bw_b2w2", surfer, "dppt_hgss") for _ in range(2))
    fresh.close()
    assert first.legal and first.summary["moves"] == ["Dragon Pulse", "Close Combat", "Aura Sphere", "Calm Mind"]
    assert second.summary["moves"] == first.summary["moves"]


@pytest.mark.parametrize("species,moves", [(130, (57, 70, 127, 291)), (18, (19, 0, 0, 0)), (235, (57, 19, 15, 70)), (20, (15, 70, 249, 0))])
def test_a_gen3_pokemon_with_only_hm_moves_gets_a_default_moveset(helper, species, moves):
    from pokeuds import pk3

    built = helper.build("gen3", species, level=50, trainer={"ot": "MAY"})
    record = bytearray(built.data)
    record[0x28] = 0
    for i, move in enumerate(moves):
        record[0x2C + 2 * i:0x2E + 2 * i] = move.to_bytes(2, "little")
    source, data = "gen3", pk3.fix_checksum(bytes(record))
    while source in UP:
        moved = helper.migrate(UP[source], data, source)
        assert moved.legal, (UP[source], moved.report)
        assert moved.summary["moves"] and (source == "gen3") == bool(moved.notes)       # replaced once, and kept after
        source, data = UP[source], moved.data


def test_what_cannot_go_up(helper):
    built = helper.build("dppt_hgss", 448, level=60)
    with pytest.raises(ValueError, match="Spiky-eared"):
        helper.migrate("bw_b2w2", patched(built.data, 4, species=172, form=1), "dppt_hgss")
    with pytest.raises(ValueError, match="only a Gen 5"):
        helper.migrate("xy", built.data, "dppt_hgss")                        # no skipping a step
    egg = bytearray(built.data)
    egg[0x3B] |= 0x40
    with pytest.raises(ValueError, match="Egg"):
        helper.migrate("bw_b2w2", patched(bytes(egg), 4), "dppt_hgss")
    black = helper.build("bw_b2w2", 149, level=60)
    with pytest.raises(ValueError, match="fused"):
        helper.migrate("xy", patched(black.data, 5, species=646, form=1), "bw_b2w2")
