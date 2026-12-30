# Mystery Gift

PokeUDS can send a Mystery Gift to a Gen 4, 5, 6 or 7 game over local wireless, the way a store or event did. The
Virtual Console games cannot take one this way. This page starts with how to send a gift; the technical details follow.

## Send a gift

You need an ESP32 board with PokeUDS's firmware on it ([First start](guide.md#first-start)), and:

- **DS games:** no keys.
- **X/Y and ORAS:** your `aes_keys.txt`, chosen in Settings.
- **Sun/Moon and USUM:** your `aes_keys.txt`, and the signing key from your own dump of the Gen 7 Local Distributor.
  In Settings, under **Gen 7 Mystery Gift Key**, press **Choose distributor** and pick the dump. You do this once.

Then:

1. Open **Gifts** and pick the game. For a DS game, pick **Nintendo DS**, then the DS game.
2. Choose a card: **Official events** lists real event cards, **Open a card** takes a card file, and **Build your own**
   makes a custom one.
3. For a DS game, set **The DS game's language** to the cartridge's: the game ignores a gift for another language.
4. Under **Send over local wireless**, press **Start sending**.
5. On the console, open **Mystery Gift**, then **Receive Gift**:
   - **3DS games:** choose **Get via Local Wireless**.
   - **DS games:** choose the wireless option, not Wi-Fi.
6. When the game has the gift, press **Stop sending**. Any number of consoles can take it before then.

If the card gives a Pokemon, you can also keep it in the bank or offer it in a trade from the same page. Items and
Battle Points can only go as a gift. If something fails, see [Troubleshooting](troubleshooting.md#trades-and-gifts).

## What has been tested

| games | received on a retail console | not yet tried |
|---|---|---|
| Gen 4 (DS) | official cards, and a custom item card | custom Pokemon cards; some of the games; the French, German, Italian and Spanish versions are unconfirmed |
| Gen 5 (DS) | gifts on Black and Black 2 | White and White 2; custom cards made in PokeUDS |
| Gen 6 (3DS) | a gift on X | ORAS |
| Gen 7 (3DS) | an official card on Sun, sent as a recording of the real distributor's message; the one PokeUDS makes for that card is identical | USUM |

## Technical details

What each game PokeUDS covers can receive as a Mystery Gift, over which link, and whether PokeUDS could
stand in for the distributor; how pokeldn does it for the Switch; and what PokeUDS does today: cards
read, made and checked (the Gifts page and `pokeuds gift`), their Pokemon sent by trade, and Gen 6/7 cards sent over local
wireless as a distributor sends them (`pokeuds gift distribute`; the Gen 7 beacon and the distributor's
OPSSR signature are decoded and reproduced).

## Summary

| games | Mystery Gift over | what it gives | PokeUDS could distribute? |
|---|---|---|---|
| Red / Blue / Yellow (VC) | (none) | Gen 1 has no Mystery Gift | no |
| Gold / Silver / Crystal (VC) | the 3DS's **infrared** port, between two consoles | items and decorations | no: infrared, not wireless |
| X / Y, Omega Ruby / Alpha Sapphire | **local wireless** from a distributor (store and event distributions), and the internet | Pokemon, items | yes: the format is decoded, and a retail X has received a gift from PokeUDS (see below) |
| Sun / Moon, Ultra Sun / Ultra Moon | **local wireless** from a distributor (event distributions), and the internet | Pokemon, items, Festival Coins, Poke Beans, BP | yes: the beacon and the OPSSR signature are decoded; PokeUDS signs its Gen 7 cards (see below) |
| Diamond / Pearl / Platinum, HeartGold / SoulSilver, Black / White, Black 2 / White 2 (DS) | **DS local wireless** from a distributor, and Nintendo WFC (Wi-Fi, closed in 2014) | Pokemon, items, Gen 4 seals, accessories and Pokétch apps | yes, over DS local wireless (below): working, Gen 4 and Gen 5 (2026-11-17) |

The Switch games' local gifts run over LDN, which is pokeldn's territory; the 3DS games use UDS.

## Gen 2 (Virtual Console): infrared

On the Game Boy Color, Mystery Gift used the cartridge-to-cartridge infrared port. The 3DS Virtual
Console keeps it by routing it through the 3DS's own infrared transceiver (pret's pokecrystal builds the
VC version with patches around `Infrared_ExchangeMysteryGiftData`). Two 3DS consoles running Gold,
Silver or Crystal can exchange gifts face to face; there is no wireless path.

PokeUDS's radios (an ESP32-S3's Wi-Fi, a USB Wi-Fi adapter) cannot reach the infrared port. Doing it
would need infrared hardware on the PC side, the 3DS infrared framing the VC emulator uses, and Gen 2's
gift exchange on top. What it would give, items and decorations from a fixed table, is small. **Not
worth pursuing**; Gen 2 trades already deliver any Pokemon or held item.

## Gen 6 and 7: local wireless

### What is known

- **The containers.** A gift as a distributor sends it is a "full" file: **784 bytes (0x310)**, a
  **520-byte (0x208) distribution header** followed by the **264-byte (0x108) card** (PKHeX.Core's
  `WC6Full` / `WC7Full`, `GiftStart` = 0x208). The header is mapped below ("The full file"). The card is
  the familiar `.wc6` / `.wc7`: card ID, title, date, the Pokemon or item, and its flags (one per save, once
  a day, already received). Event archives keep most cards in both forms.
- **The link.** All 3DS local wireless is UDS, so a local distribution is UDS: either a session the game
  joins (as with the PSS and the Festival Plaza), or beacons alone, as Sword and Shield do it (next
  section). PokeUDS has both sides: beacons it sends on its own timer, and the join, CCMP and data channels.
- **The games' side.** Receiving is a menu in each game's Mystery Gift: the game looks for a nearby
  distribution, lists what it finds, and saves the card it accepts. A Gen 6/7 game cannot distribute; only
  Nintendo's distribution software (official, event-only) does.
- **What X looks for** (Pokemon X in Azahar, Mystery Gift > Get via Local Wireless, about 70 s with nothing
  in range, 2026-11-05): it starts UDS and only scans, never hosts, polling the beacons every 0.3 s for
  **comm id 0x00055D10**, the PSS's own (profiles/xy.toml), with **network id 255** (any) and no MAC
  filter. So a distribution is a network of the Gen 6 comm id, told apart from the PSS presence (id 2) and
  the trade network (id 1) by its beacon data (below, "The Gen 6 distribution, on the air"). Gen 7 not
  looked at yet.


### The full file

The header, as Project Pokemon mapped it from RAM dumps of local wireless events (theSLAYER, 2017), checked
against every full file PKHeX.Core embeds (422 Gen 6, 801 Gen 7):

| Offset | Size | Holds |
|---|---|---|
| 0x000 | 4 | the games that may receive it: bits 1 X / Sun, 2 Y / Moon, 4 Alpha Sapphire / Ultra Sun, 8 Omega Ruby / Ultra Moon (0x001-0x003 zero in all) |
| 0x004 | 0x1FA | the distribution text the receiving screen shows: UTF-16, `\n` line breaks, NUL-terminated (up to 506 bytes seen) |
| 0x1FE | 1 | 1: a halo effect while receiving (7 Gen 6 cards, 17 Gen 7, Marshadow and Ash's Pikachu among them) |
| 0x1FF | 1 | the language it is limited to; 0 any (0 in all) |
| 0x200 | 1 | 1: receivable once a day (mostly, not always, the Gen 7 card's own once-a-day flag) |
| 0x201 | 1 | the card's place in a set |
| 0x202 | 2 | **CRC-16/CCITT-FALSE** (poly 0x1021, init 0xFFFF, gflnet's) of all 784 bytes with this field zero, little-endian: every one of the 1223 matches |
| 0x204 | 1 | the number of cards in a set (one more than the set holds: receivable once although repeatable) |
| 0x205 | 1 | Gen 6: 0x46; Gen 7: a weight for picking from a random set, mostly 0 |
| 0x206 | 2 | 0x46 0x46 |
| 0x208 | 0x108 | the card |

The game takes a distribution whole (up to 20 full files, 0x310 apart in its memory) and picks from it: at
random from a random set, else every card. The official distributors check the checksum.

PokeUDS writes the whole header (`services/pkhex/Gifts.cs`): an official card gets the header of PKHeX's own
full file of it (its real distribution text, in its language), byte for byte; a card opened from a full file
keeps that file's header; a new card gets "<what it gives> will be given to you as a gift!", the fixed bytes,
and the card's once-a-day flag. The card editor's **distribution text** and **halo** fields change it, and the
checksum is always computed anew. A card that several official files share (3 Gen 6, 13 Gen 7, with
different texts) takes the first one's header.

### How pokeldn does it, and what that suggests

pokeldn has local Mystery Gift working for Sword/Shield (and FireRed/LeafGreen's Mystery Gift over Friend
on the Switch's GBA releases), and simulated gifts for the Switch games that have none ([pokeldn's
docs](https://github.com/Decryptu/pokeldn): `swsh_gift.md`, `gift_simulated.md`, `gifts.md`):

- **Sword/Shield: the card travels in beacons.** The distributor joins nothing and opens no session. It
  advertises an LDN network whose 384 bytes of advertise data carry the card in fragments (a CRC-16/ARC
  framed body, a ten-byte header with the message length, fragment count and index and a CRC of the
  whole message, 300 bytes of card per fragment: a 720-byte WC8 is three). The receiving game only scans
  (`nn::ldn::Scan` about forty times a minute, never `Connect`), reassembles, checks the CRCs and the
  card's own fields, and stores it. **No signature**: CRCs only, so a card built by pokeldn is accepted.
  The beacon side lives in Game Freak's network library (`BeaconCommunication`).
- **Simulated gifts** for Let's Go, BDSP, Legends Arceus, Scarlet/Violet and Legends Z-A, which take no
  local card: the trade host offers a fresh legal copy of an event Pokemon from PKHeX.Core's embedded
  event database, made for the receiving trainer where the card leaves the OT open ("Your OT").
- **Custom gifts**: a form builds a WC8 (Pokemon, egg, items, clothing, BP, money) or an FRLG card, saved
  in pokeldn's `.pokegift` container or as the native file.

The 3DS games are by the same developer, on an earlier version of the same library family, so the same
design is a fair first guess for Gen 6/7: **cards in beacon application data, the receiver scanning
only.** A UDS beacon carries at most 200 (0xC8) bytes of application data, so a 784-byte full file would
take at least four fragments. The guess is cheap to test (next sections) and, if it holds, a distributor
in PokeUDS is mostly beacons, which both radios already send.

### The Gen 6 distribution, on the air

Read off a real local distribution of card 165 (an Omega Ruby / Alpha Sapphire card); the reassembled message
matched that event's `.wc6full` byte for byte. `pokeuds/games/gen6/delivery.py` has it, with the capture as its test.

- **The network.** The distributor hosts a UDS network of the Gen 6 comm id **0x00055D10** (X/Y and ORAS alike),
  network id **2**, room for 2, on channel 11, and never needs anyone to join: the game scans. The gift is in the
  beacons' **184 bytes of application data**, one fragment per beacon, the fragments taking turns.
- **A fragment:**

  | Offset | Size | Holds |
  |---|---|---|
  | 0x00 | 2 | CRC-16/CCITT-FALSE (init 0xFFFF) of bytes 0x02-0xB7, little-endian |
  | 0x02 | 6 | `07 01 18 01 02 41` (0x18: the header's size) |
  | 0x08 | 8 | a distribution id (meaning unknown; PokeUDS sends the one seen) |
  | 0x10 | 4 | 0x5A8 (meaning unknown; the same) |
  | 0x14 | 2 | the card's id |
  | 0x16 | 1 | the number of fragments |
  | 0x17 | 1 | this fragment's index |
  | 0x18 | 160 | this fragment's slice of the message, the last one padded with zeros |

- **The message:** u32 the full file's size (784), u32 the compressed size, then the `.wc6full` compressed with
  Nintendo's **LZ10** (0x10, a 24-bit size, flag bytes most significant bit first; a reference is a 4-bit length
  less 3 and a 12-bit distance less 1). A typical card compresses to about 300 bytes: two fragments.
- **No signature.** CRCs only, as on the Switch. Whether the game also checks the two unknown header words is
  for a live test to show. The gift data is not encrypted either: the UDS link has AES-CCMP (the keyslot
  0x2D key), but the beacon's application data is the plain LZ10 message, which is why PokeUDS can send a
  Gen 6 gift without any extra key.

`pokeuds gift distribute xy CARD` (or `oras`) sends a gift this way: a `.wc6full`, a `.wc6`, or a card from
`gift list`. On the 3DS: Mystery Gift, Receive Gift, Get via Local Wireless.

### The Gen 7 distribution, on the air

Read off a real Gen 7 distributor (title 00040000001A8900, "Gen 7 Local Distributor", a modified Sun/Moon)
in Azahar while it broadcast card 289, the 20th-anniversary Shaymin; two separate runs produced the same
bytes. `pokeuds/games/gen7/delivery.py` has it; the capture verified the format during development, and the
unit-test vector is synthetic (the Python signer reproduces the captured signature byte for byte).

- **The network.** The distributor hosts a UDS network of the Gen 7 comm id **0x00164810** (Sun/Moon's and
  USUM's, the Festival Plaza's own), network id **2**, room for **2**, on channel **11**, with **200 bytes**
  of application data. The receiving game scans; it never joins.
- **A fragment (200 bytes):**

  | Offset | Size | Holds |
  |---|---|---|
  | 0x00 | 2 | CRC-16/USB (reflected 0x8005, init 0xFFFF, xorout 0xFFFF) of bytes 0x02-0xC7 |
  | 0x02 | 6 | `78 01 02 1E 02 41` (constant) |
  | 0x08 | 8 | a distribution id (the captured distributor's; the same in both runs) |
  | 0x10 | 4 | 0xBA8 (constant in the capture; Gen 6's word was 0x5A8) |
  | 0x14 | 4 | the card's id (u16), the fragment count (u8), this fragment's index (u8) |
  | 0x18 | 160 | this fragment's slice of the message, the last one zero-padded |
  | 0xB8 | 16 | zero padding (part of the CRC) |

  The tag is the distributor's own checksum function (0x36D9CC; CRC-16/USB over 198 bytes) and both
  captured fragments matched it during development. PokeUDS computed a different CRC before this, which is
  the likely reason a retail 3DS did not list its distributions at all.

- **The message:** u32 the full file's size (784), u32 the compressed size, then the `.wc7full` compressed
  with LZ10 and **OPSSR-signed**. Two fragments carry a typical card.
- **The date, corrected by the GDB trace.** The extdata's `haishin/1` carries date `00 00 00`, but that is
  not what goes on the air: at split time the app stamps the **event's date** into the card. For card 289
  the runtime full file (captured at `0x41D2F0`) has date `23 c1 02` = **2018-05-15** and CRC `d2 56`,
  differing from the extdata file only at those five bytes. PokeUDS therefore keeps the card's own date and
  CRC by default; `gen7.delivery.sanitized` remains available for callers that want the date cleared.
- **Game restrictions still apply.** The extdata's Searing Groudon card is version byte `2` (Moon only);
  a Sun game will not show it, however the date is set. The Chinese Greninja is version `15` (all games)
  and dated 2016-06-06, which PokeUDS keeps.
- **PokeUDS's beacon:** `pokeuds gift distribute sm CARD` (or `usum`) hosts the Gen 7 network, signs the
  compressed message and cycles the fragments; the fragment header (0x02-0x17) matches the capture byte for
  byte.

**The signature, solved from the game source.** The source of the Gen 7 game (the `niji_project` in the
`git_program170525momiji` tree) contains `NetStatic/NetLib/source/Delivery/Wireless/`: the splitter
(`DeliveryWirelessBeaconSplitter.cpp`) and the receiver (`DeliveryWirelessBeaconBinder.cpp`). The splitter
signs the compressed stream with `mw::zorro::OpssrCmcSha1_Sign`, overhead 8, RSA-768, using the public key
`0x66B279` and the private key `0x66B2F7`; Nintendo's Zorro readme describes it as **OPSSR with an AES-CMC
keyed permutation and SHA-1**, and `extlib/ctr/CTR_MW-Zorro/tools/sign.pl` is the reference implementation.
The signer keeps the first `len(compressed) - 88` bytes clear and replaces the last 88 with a **96-byte RSA
block** that recovers them (the digest's first 8 bytes are part of the signed block), so the signed stream
is `compressed + 8` bytes. That is the "8-byte tail": not a checksum, but the end of the RSA block.

`gen7.delivery.opssr_sign` is a faithful Python port (AES-CMC, SHA-1, raw RSA-768). It reproduces the real
distributor's captured message **byte for byte**, including the tail `66 33 d7 72 f5 65 00 c5`, and
`opssr_verify` recovers the compressed stream. The retail game verifies/recoveres the block with the public
key before decompressing, so PokeUDS now signs every Gen 7 message.

**Where the private key lives.** The 126-byte public key is embedded in `gen7/keys.py` (it is public).
The RSA private exponent is **not** in the repository: it is the distributor app's own key, kept in a
gitignored local file — `rsa_d_key.txt` next to your `aes_keys.txt`, or the legacy
`pokeuds/games/gen7/delivery_key.py`. Without it the verifier still works, but `fragments` raises a clear
error instead of sending an unsigned message.

- **Easiest:** run `python scripts/extract_gen7_key.py "Gen 7 Local Distributor.cxi" --keys aes_keys.txt`
  (a decrypted CCI, `.cci` or `.3ds`, or the extracted `code.bin` work too: the key is found wherever it sits).
  It writes `rsa_d_key.txt` next to `aes_keys.txt` (or `--out`), and PokeUDS reads it there. The GUI's
  Settings page has a **Gen 7 Mystery Gift Key** section below Console keys that asks for the distributor,
  runs the same extraction, lets you choose where to save `rsa_d_key.txt`, and remembers it. Retail
  Sun/Moon/USUM (and their CIAs/CCIs) contain only the public key — point the script at the distributor
  (00040000001A8900), not at a retail game.
- **It is not in `aes_keys.txt`.** That file holds the console's UDS AES key (keyslot 0x2D) for the
  local-wireless encryption. The OPSSR key is data inside the distributor app.
- **In the app:** the private key is the 461-byte PKCS#1 `RSAPrivateKey` DER at VA `0x66B2F7` in the app's `.code`
  (00040000001A8900); the public key is the 126-byte DER at `0x66B279`. In the decrypted CXI, `.code`
  starts at file offset `0x3000` and maps at VA `0x100000`, so the private DER is at
  `0x3000 + (0x66B2F7 - 0x100000) = 0x56E2F7`.
- **With GodMode9:** dump the installed title's decrypted ExeFS/`code.bin` (title 00040000001A8900) and
  read `0x56B2F7..0x56B4C4`; GM9 has no named "extract RSA key" function. The public key is
  `0x56B279..0x56B2F7`. If you already have the decrypted CXI, reading those offsets is enough.
- **Install it:** the extractor writes `d=<hex>` to `rsa_d_key.txt`; PokeUDS loads that file
  automatically from beside `aes_keys.txt`, from the working directory, or from `POKEUDS_GEN7_KEY`. The
  legacy `delivery_key.py` (a module with `RSA_D`) still works if you prefer it.

**Verified on a retail 3DS** (Sun): the real distributor's captured Shaymin message, replayed through
PokeUDS's own beacons, completes and shows the card. PokeUDS's own message for the same card is now the
same 314 bytes, signature included.

### What is not known

1. Nothing about the signature: the source and the reference tool pin it down, and PokeUDS's output matches
   the real distributor's. The only open point is the game's own `bDoVerifySign` setting on a retail build
   (it verifies, since the retail receiver recovers the signature before decompressing).

PokeUDS will not use or point to leaked copies of Nintendo's distribution software.

## Gen 4 and 5 (DS): the gift files

The DS games' Wi-Fi Mystery Gift ("Receive via Wi-Fi", "Receive via Nintendo WFC") downloaded a gift file from
Nintendo's `dls1.nintendowifi.net`, which closed in 2014. PokeUDS does not stand in for that server (an earlier
version did; it needed a Wii certificate dump and an open access point, and was never tried on a DS). The files
matter anyway: DS local wireless (below) carries exactly the same bytes.

### DS Wi-Fi gift files

The helper makes each official Gen 4/5 card PKHeX.Core embeds (`MGDB_G4`, `MGDB_G5`) into the file the game
downloads, and opens such files again (`gift` with game `dp`, `pt`, `hgss`, `bw` or `b2w2`; its `wifi_data`).
Both layouts were worked out by comparing PKHeX's cards with the files dwc_network_server_emulator serves
(2026-11-12). Of the files PKHeX has the card for, 238 of 240 Gen 4 files and all 52 Gen 5 files match the
layouts below byte for byte. The two Gen 4 files that differ are both card 153 (one byte in the PGT's
unencrypted head). All 339 files the helper opened came back byte for byte, including the 47 whose cards PKHeX
lacks.

**Gen 4 `.myg`, 936 bytes.**

| offset | what |
|---|---|
| 0x000 | the card information's first 0x50 bytes (the PCD's 0x104-0x153: its title onward) |
| 0x050 | the 856-byte `.pcd` as PKHeX writes it, the PGT's Pokemon encrypted as the game keeps it |

There is no checksum of its own. A card's games are its `CardCompatibility`, a bit per game id (HeartGold 7,
SoulSilver 8, Diamond 10, Pearl 11, Platinum 12): `0xC00` is Diamond and Pearl, `0x1D80` all five. PKHeX.Core
26.10.18's `PCD.CanBeReceivedByVersion` reads it otherwise (no card for Pearl, Platinum or SoulSilver), so the
helper reads the bits itself.

**Gen 5 `.bin`, 720 bytes.**

| offset | what |
|---|---|
| 0x000 | the 204-byte `.pgf`, its received date (0xAC, four bytes) zero |
| 0x0CC | the games that may receive it, u32: the card's `RestrictVersion` << 20 (`0x300000` Black and White, `0xC00000` Black 2 and White 2; written `0xF00000` for a card with none). 50 of the 52 files match; the other two are French re-releases sent to all four games |
| 0x0D0 | the distribution text, 0x1FA bytes: UTF-16, `0xFFFE` a line break, `0xFFFF` its end and the fill after it |
| 0x2CA | zero in every file seen (as are 0x2CC and 0x2CD); meaning unknown |
| 0x2CB | the language it is for: the card's `RestrictLanguage` (every file); for a card with none, the trainer's |
| 0x2CE | CRC-16/CCITT-FALSE of bytes 0x000-0x2CD, little-endian (every file) |

PKHeX keeps a `.pgf`'s `RestrictVersion` and `RestrictLanguage` beside its 204 bytes, not in them: a `.bin` carries
both, and a bare `.pgf` takes them from PKHeX's copy of the same card. A made `.bin`'s text is what the card gives
("Darkrai\nwill be given to you as a gift!") unless `distribution_text` is given. The official texts are not in
PKHeX. A Gen 5 card opened from a `.bin` is undated, as the file holds it.

The event galleries keep the same files under other names: a **`.wc4`** is a `.pcd` (856 bytes), sometimes with its
Pokemon stored unencrypted, which PokeUDS reads either way (all 247 of PKHeX's Gen 4 Pokemon cards read alike both
ways); a **`.wc5full`** is a `.bin` (720 bytes). Of 100 `.wc5full` files from Shinygati's collection, 63 are exactly
what PokeUDS makes; the other 37 were kept after receiving, with a received date and a checksum not renewed, both of
which PokeUDS puts right before sending.

Unmeasured: whether the games check anything these files don't show (the three zero bytes), and the gender signs
and other characters the game draws from its own code points, which the text writer doesn't map.

## Gen 4 and 5 (DS): local wireless

The DS games also took gifts from a nearby distributor, as stores and events sent them (Mystery Gift, Receive Gift,
the wireless option rather than Wi-Fi). The distributor broadcasts 802.11 beacons with Nintendo's DS vendor element
(OUI `00:09:BF`); each carries one 112-byte fragment of the gift and the game collects them. Nobody joins.

PokeUDS's sender (`pokeuds/games/ds/delivery.py`, `pokeuds gift distribute dp|pt|hgss|bw|b2w2`, and the Gifts page's
fifth game, **Nintendo DS**) is ported from Shinygati's
[PokeLDN-Bluetooth](https://github.com/Shinygati/PokeLDN-Bluetooth) fork of pokeldn (AGPL-3.0): `Gen4.java` and
`Gen5.java` for the encoders, `firmware/esp32/main/ds_compat.c` for the beacon. Those credit an unpublished DS sender.
**Working** (2026-11-17):

- **Gen 4**, PokeUDS's port on a retail DS (an ESP32 on firmware 2.0-uds, sent from the Gifts page): official cards,
  and a custom Gen 4 item card made with PokeUDS's own builder.
- **Gen 5**, confirmed by Shinygati, whose sender PokeUDS's is ported from, and with PokeUDS itself by a user in Black
  and Black 2 (reported 2026-11-20).
- **Custom cards of both generations**, confirmed by Shinygati with cards made by their own tools, not PokeUDS's
  builder. PokeUDS's own Gen 4 Pokemon cards and custom Gen 5 cards are not yet tried on a DS.

**The gift is the Wi-Fi gift file above**, byte for byte: Gen 4's 936-byte `.myg`, Gen 5's 720-byte `.bin`. So every
card the helper makes for Wi-Fi can go over local wireless too.

- **Gen 4:** the `.myg`'s 16-bit add-and-rotate checksum and the sender's MAC (`02:00:00:00:00:01`, fixed) make an
  8-byte RC4 key; the encrypted file goes in nine fragments of 104 bytes, and a tenth (index `0xFFFF`) carries its
  first 0x50 bytes in the clear. Each fragment starts with the checksum, its index and `0x3A8`. The beacon's GGID
  depends on the cartridge's language: English `0x00400318`, Japanese `0x00000345`, Korean `0x00C00018`; French,
  German, Italian and Spanish `0x008000CD` to `0x008000D0`, which the source marks as provisional.
- **Gen 5:** the `.bin` with its received date and used flag cleared, the cartridge's language at 0x2CB and its CRC
  renewed; nine fragments of 84 bytes, each XORed with the LCG stream (0x41C64E6D, 0x6073) under its own key (from
  0x13579BDF by 0x6C078965, +1). Each carries a CRC-16 of the whole fragment and of its data, its index, the
  language and the game mask. GGID `0x1380`. The fork numbers German 4 and Italian 5; PokeUDS uses PKHeX's numbers
  (Italian 4, German 5), as its `.bin` does.
- **The beacon:** 164 bytes of body, broadcast from and with BSSID the sender's MAC, on channel 7: rates 1 and 2 Mbps,
  the DS parameter set, a TIM, and the vendor element (`DD 88 00 09 BF 00`, then the GGID, payload size 112, type 0
  for Gen 4 and 1 for Gen 5). The layout is in the module's docstring.
- **The pace:** one beacon, one fragment, every 10 ms (Gen 4) or 21 ms (Gen 5), as the fork's firmware sends them.

**No firmware change.** PokeUDS builds each beacon and sends it through the firmware's raw transmit (2.0-uds and 2.1-uds alike)
(`TX_FRAME`, at 1 Mbps), paced from the PC. The board's own beacon timer (`SET_BEACON`) is a fixed 102.4 ms and
holds one frame, so it is not used. The PC's pace was good enough for the Gen 4 test, so no firmware that cycles
the fragments itself is planned.

Still to measure on a DS with PokeUDS itself: White and White 2, the other Gen 4 games, and the European Gen 4 GGIDs.

## What works today

### Cards

The PKHeX helper reads, makes and checks Gen 6/7 cards (`services/pkhex/Gifts.cs`, docs/pkhex.md):

| request | what it does |
|---|---|
| `gifts` | the official cards PKHeX.Core embeds for a game (one per card, species and form; `all` for every card, items and revisions too, with their bytes) |
| `gift` | an official card (by key) or a `.wc6`/`.wc7`/full file, made into its Pokemon for the trainer and checked |
| `card` | a card from the editor's fields, and the Pokemon it gives |
| `card_fields` | any card (official or a file) as the editor's fields, which rebuild it byte for byte |

PKHeX.Core 26.10.18 carries 838 Gen 6 and 937 Gen 7 cards. A card that names its own OT gives a Pokemon
traded from that trainer; one that leaves it open makes the receiver the OT (in Gen 7 the card marks this
with OT gender 3; in Gen 6 only eggs do it). The card reaches the versions in `RestrictVersion`, a bit
mask: 1 X / Sun, 2 Y / Moon, 4 Alpha Sapphire / Ultra Sun, 8 Omega Ruby / Ultra Moon, 0 all.

### Official events

The Gifts page lists every card PKHeX.Core carries for the game: Pokemon and eggs, items (the Eon Ticket, the Liberty
Pass, the Enigma Stone), Battle Points, and Gen 4's other gifts (the Secret Key, Member Card and Oak's Letter,
Pokéwalker courses, a Pokétch app). Each copy of an event in another language is its own entry. The Azure Flute is not
in PKHeX's database, so it is not listed; a card file of it opens with **Open a card**.

- **Keys:** a Pokemon card keeps the key every PokeUDS has used (card id, species, form: `0547-384-0`); another
  language's copy of it is `-2`, `-3`..., and other cards are named by what they give (`0017-secretkey0`,
  `2046-item574-3`). A copy with a title already listed is a revision and is left out (`gift list --all` shows them).
- **Filters**, on one row with the search box: languages (tick several; the list follows each tick), what it gives (**Pokemon/Eggs** or **Items/Key Items**), and for Pokemon, shininess (always, never, may
  be; a fixed PID counts as shiny or not for the card's own OT) and **Non-legendary** or **Legendary/Mythical** (PKHeX's
  lists; sub-legendaries count as legendary). The Pokemon filters go away with Items/Key Items chosen.
- **Language** (`pokeuds/app/giftlang.py`), the first that knows:
  1. **The event archive.** Project Pokemon's [EventsGallery](https://github.com/projectpokemon/EventsGallery) keeps
     every Wonder Card in a folder per language. `scripts/event_languages.py` matches its files to PKHeX's cards by
     fingerprint (the card's bytes less what receiving it changes) and writes only the languages to
     `pokeuds/app/data/event_languages.json`: 3,035 of the 3,043 cards PKHeX lists (2026-11-19, EventsGallery
     f1f3095). Every real event went out in one language; the few filed under several are PKHeX's placeholders.
  2. **The card**: every Gen 5 card states it, a Gen 4 card through its Pokemon.
  3. **The title**: Japanese, Korean and Chinese by their writing, the European languages by their words (910 right
     of the 956 cards whose language is known, 29 not placed).
  A card none of them places (PKHeX's own "Simulated Pokemon Bank" stand-ins) is listed only with no language ticked.

The list (or the editor) scrolls on its own; the gift panel beside it, with Start sending, stays in view.

### The gift Pokemon by trade (simulated gifts)

As pokeldn does for the Switch games without local gifts: the card's Pokemon, made as the builder's
trainer (Trade page, Build one) would receive it, goes into the bank and from there into a trade. The Gifts page has three ways
in: **Official events** (searchable and filtered, below), **Open a card** (`.wc6`/`.wc7`/`.wc6full`/`.wc7full`; for the
DS games `.pcd`/`.wc4`/`.myg` and `.pgf`/`.wc5full`/`.bin`) and **Build your own**; each shows what the card gives, PKHeX's verdict, Keep its Pokemon in the bank, Offer in a trade,
and Save the card (264 bytes) or the full file (784 bytes). From the command line:

```bash
python -m pokeuds gift list oras --search rayquaza
```

```bash
python -m pokeuds gift make oras 0547-384-0 --save-card rayquaza.wc6
```

```bash
python -m pokeuds gift show sm "Munchlax.wc7" --ot DANA --tid 2468 --sid 1357
```

What a trade cannot give: items, Festival Coins, Poke Beans and BP, and the card in the game's album.

### Custom cards

**Build your own** on the Gifts page edits every field a card holds: the title, the card text, the date, the
games, how often it can be received, and a Pokemon down to its nature, ability, ball, held item (and Gen 7's
second item), moves and relearn moves, IVs (or a number of perfect ones), EVs, ribbons, OT, met place,
language, PID and contest stats; or up to six items (Gen 7; one in Gen 6) with their amounts, Battle Points,
or Poke Beans. Preview shows the Pokemon it gives, with the stats the game will work out. **Customize** opens
any official card or card file in the editor. A gift is saved as a `.udsgift` (to open and change later) and
exported as the card itself (`.wc6`/`.wc7`, or the 784-byte full file). The whole format, byte by byte, and
what a card cannot hold (stats, a message of your own, a background) are in
[docs/wonder_cards.md](wonder_cards.md).

The DS games' cards are built the same way, under the Gifts page's **Nintendo DS** game: a Gen 4 or Gen 5 card
giving a Pokemon (Gen 5 also an egg) or an item, sent to a DS from the page. What each holds is in
[docs/wonder_cards.md](wonder_cards.md), "The DS games' cards".

A custom card's Pokemon can go by trade today, but **PKHeX flags it** ("Unable to match to a Mystery Gift in
the database"): no such event existed, and a check such as the GTS's, or a future one, would refuse it.
Whether a game accepts a custom card over local wireless is the signature question above. If it does (as
Sword/Shield do), these files are what a PokeUDS distributor would send.

### Testing

`tests/test_gifts.py` runs a sample of each game's official cards through every path (card file, full
file, conversion, legality, the bank) whenever the helper is built. `scripts/check_gifts.py OUT_DIR` runs
all of them and writes each as a file, about a minute; it also rebuilds each from the editor's fields:

| game | cards | Pokemon and eggs legal | items | BP |
|---|---:|---:|---:|---:|
| X / Y | 704 | all | | |
| Omega Ruby / Alpha Sapphire | 771 | all | | |
| Sun / Moon | 668 | all | | |
| Ultra Sun / Ultra Moon | 484 | all | | |
| total | 2,627 | 2,132 | 454 | 41 |

The DS games' cards, each made into its Wi-Fi file and opened again (2026-11-12; the trainer in the card's own
language where it has one; not part of `scripts/check_gifts.py` yet):

| game | cards | Pokemon and eggs legal | items and other |
|---|---:|---:|---:|
| Diamond / Pearl | 529 | all 233 | 296 |
| Platinum | 161 | all 139 | 22 |
| HeartGold / SoulSilver | 154 | all 128 | 26 |
| Black / White | 613 | all 604 | 9 |
| Black 2 / White 2 | 224 | all 224 | |

Every one comes back byte for byte from its Wi-Fi file. `tests/test_gifts.py` also pins the SHA-256 of three real
files (Diamond/Pearl card 10, HeartGold/SoulSilver card 24, Black/White card 28) and makes each from PKHeX's card.

Every card comes back byte for byte from its `.wc6`/`.wc7` and from its full file. Three things the run
found and PokeUDS now handles:

- PKHeX gives the unhatched eggs of card 142 (Japanese Mega Evolution eggs, 2016) a met date its own check
  refuses; an unhatched egg's met date is cleared.
- PKHeX stamps today's date into its embedded cards that carry none (355 of ORAS's): such a card lists with
  no date, and a card exported from PKHeX's database carries the stamped date, not the event's.
- PKHeX's "Simulated Pokemon Bank" entries (card 0000) are its own stand-ins for Pokemon Bank gifts, not
  distributions; they are listed last.

In Gen 1 and 2 the event Pokemon come from the builder (Build one), which falls back to PKHeX's event encounters
(`pokeuds build rby mew --level 5`: "Event Gift (Mew)", legal; Crystal's Celebi is the GS Ball's, in
Ilex Forest), and go by trade.
