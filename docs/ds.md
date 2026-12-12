# Generations 4 and 5: the DS games

PokeUDS trades with Diamond, Pearl, Platinum, HeartGold, SoulSilver (Gen 4) and Black, White, Black 2, White 2 (Gen 5)
in the Union Room, over DS local wireless. A real DS (or a 3DS playing the cartridge) sees PokeUDS's trainer as another
player in the room. Nothing is installed on the DS, and no console keys are needed: a DS's link is not encrypted.

Status: **experimental, traded on hardware**:
- **Gen 4:** trades with a retail DS on an ESP32-S3, with an earlier build of the firmware.
- **Gen 5:** a trade with a retail Black on an ESP32-S3 (2026-12-02). Not yet tried with White, Black 2 or White 2.
- **Online and Touch Trade** (Gen 4 and Gen 5) pass their tests against a simulated DS but have not been tried on a real DS.

A DS trade can end with a communication error: ask again.

## What you need

- **The ESP32 board, with the firmware PokeUDS includes (0.2.6 on).** On the Board page, choose the board and install.
  The version is called 2.1-uds; the Board page says when a board has an older one. The USB Wi-Fi adapter and plugin
  radios cannot trade with a DS: turn them off on the Plugins page.
- **A trainer name the DS can show:** the first 7 letters of the name in Settings, in the game's own character set.
  The Trade page says so when a name does not fit.
- **For Gen 5, PKHeX** (the app includes it), unless you queue three Pokemon: see [Gen 5](#gen-5-black-white-black-2-white-2).

PokeUDS can only host a DS's link, never join one, so the Trade page grays out **Joins** for the DS games (its tooltip
says why). Each generation's Union Room works around that differently, so the steps on the DS differ too.

## Gen 4: Diamond, Pearl, Platinum, HeartGold, SoulSilver

On the Trade page, pick **DPPt / HGSS**, queue the `.pk4` files to offer, and press **Start** in the session panel.

1. On the DS, go into the Union Room. PokeUDS's trainer stands in the room.
2. Walk up to it, talk to it and choose **Trade**. PokeUDS says yes to a trade and no to anything else.
3. In the trade room, pick a Pokemon from PokeUDS's party and offer one of yours. PokeUDS offers the queue's next
   Pokemon and confirms as soon as the DS does; the choice is yours.
4. After a trade the room opens again with the queue's next Pokemon, until you leave.

```bash
python -m pokeuds ds trade dppt_hgss --radio esp32 --offer my.pk4
```

- `--offer` repeats: the trade queue, one Pokemon per trade, in order.
- **Online** (experimental): `--online-code 1234`. The DS sees a far-away player's party as PokeUDS's, and PokeUDS picks
  and answers as the partner's DS does. Each Pokemon passes PKHeX first. The relay room is `gen4`, so all five games
  meet there ([online.md](online.md#the-ds-games)).
- **Touch Trade** (experimental): `--touch-trade`. The DS is its own partner: its party comes back as PokeUDS's, so it
  receives its own Pokemon and a trade evolution happens there.
- Neither Online nor Touch Trade takes `--offer`, and nothing is kept from them.
- On the Trade page these are the Online and Touch Trade switches.

## Gen 5: Black, White, Black 2, White 2

In Gen 5 the DS that walks up to another hosts, and the one it talks to joins. PokeUDS cannot join a DS, so here PokeUDS
does the calling.

On the Trade page, pick **BW / B2W2**, queue the `.pk5` files to offer, and press **Start**.

1. On the DS, go into the Union Room and **wait**. Don't walk up to PokeUDS's trainer: that would make your DS host,
   which PokeUDS cannot join.
2. PokeUDS hears the DS, calls it and asks for a trade. The request shows up on the DS: say yes.
3. In the trade room, both sides offer three Pokemon:
   - PokeUDS offers the queue's first three.
   - PokeUDS takes the **first** Pokemon your DS offers.
   - Your DS picks one of PokeUDS's three.
4. After each trade the room opens again with the queue's next Pokemon.

The game offers exactly three different Pokemon, so a queue with fewer than three is filled up with fodder: an Abra
named Wrapper and an Absol named Optimism, level 5, built legal by PKHeX with PokeUDS's trainer as their original
trainer. If you pick a fodder, that is what you get, and a new one takes its place.

```bash
python -m pokeuds ds trade bw_b2w2 --radio esp32 --offer first.pk5 --offer second.pk5
```

- `--as black` (white, black2, white2): the game PokeUDS's trainer plays.
- PokeUDS hosts on channel 13 and names the first Union Room DS it hears in its beacon.
- **Online** (experimental): `--online-code 1234`. Your DS is offered your partner's three, theirs yours; PokeUDS picks
  what the partner's DS picks and answers as it does. Each Pokemon passes PKHeX first; one that fails is replaced by a
  stand-in, and picking that means no. PokeUDS calls your DS only once a partner is there. The relay room is `gen5`
  ([online.md](online.md#the-ds-games)).
- **Touch Trade** (experimental): `--touch-trade`. PokeUDS offers your DS's own three back and picks the one your DS
  picks, so it receives its own Pokemon and a trade evolution (Boldore, Gurdurr, or one holding its item) happens there.
  Karrablast and Shelmet evolve only when traded for each other, so not this way.
- Neither takes `--offer`, and nothing is kept from them.

## What arrives

What the DS sends lands in the **Bank** (`Gen 4` and `Gen 5`) and in the `received` folder, as `.pk4` and `.pk5`. The
Bank can carry a Pokemon forward from there: Gen 3 to 4, 4 to 5, 5 to 6, as the games' own transfers do
([gui.md](gui.md#the-bank)). A Gen 3 Pokemon picked for a DS game on the Trade page is migrated first, after asking.
The GTS does not list `.pk4` or `.pk5`: migrate them to a 3DS format first ([online.md](online.md)). Mystery Gifts for the DS games are on the Gifts page, under Nintendo DS
([mystery_gift.md](mystery_gift.md)).

## Without a DS

The Debug page's simulated DS stands in for the board. It answers PokeUDS's real Union Room host as the board would,
asks for a trade, offers the first of its party, says yes, evolves what a trade evolves and leaves:

```bash
python -m pokeuds ds trade dppt_hgss --radio demo:platinum --offer my.pk4
```

```bash
python -m pokeuds ds trade bw_b2w2 --radio demo:white --offer my.pk5
```

Gen 4: `demo:` diamond, pearl, platinum, heartgold or soulsilver. Gen 5: black, white, black2 or white2.

## The layers

Both generations use the DS's multiplayer (MP) frames: the host polls (CMDs) and each client replies. What the games put
in them differs.

| | Gen 4 | Gen 5 |
|---|---|---|
| the Union Room | PokeUDS's beacon shows its trainer (GGID `0x333`, the game's 92-byte user info); the DS walks up and joins | PokeUDS's beacon names the DS it calls; the named DS joins |
| a CMD | five 38-byte slots, one per machine; the host relays every machine's data to the others | Nintendo's WM data sharing: five 90-byte slots, sent in lockstep, one set per DS packet |
| a message | `[cmd u8][data]`, commands numbered per screen | command u16, size u16, destination u8, then the data, split over packets |
| the trade room | both send their whole party, then each picks one of the other's and both answer | each offers three, then picks one of the partner's offers and both answer |
| module | `pokeuds/games/ds/union.py`, `gen4comm.py`, `gen4trade.py` | `gen5comm.py`, `gen5trade.py` |

Each module's docstring has the details:
- Gen 4 was read from pokeplatinum's code and checked against a melonDS capture of a Platinum host trading with a
  retail HeartGold.
- Gen 5 was decoded from three captures of a retail Black and a retail White trading in the Union Room.

PokeUDS replays them message for message (`tests/test_ds_*.py`).
