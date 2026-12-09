// The card editor's schema: every field a Gen 6/7 Wonder Card holds, as JSON, both ways (docs/wonder_cards.md);
// the DS games' Gen 4/5 cards are in CardEditorDs.cs.
//
//   card        {fields} -> the card (and the full file) built from them, and what it gives
//   card_fields {data | key} -> any card as {fields}, so an official card or a file can be opened and changed
//
// A card built from card_fields' output is the same card byte for byte (scripts/check_gifts.py checks all of
// PKHeX's). Stats are not stored in a card: the game computes them from species, level, nature, IVs and EVs.
// Six-stat lists (ivs, evs) are in display order: HP, Attack, Defense, Sp. Atk, Sp. Def, Speed.
//
// An egg is kind "pokemon" with is_egg; kind "egg" is that with official event eggs' defaults (level 1, from
// "a Pokemon Center", met nowhere yet).
// Card:     card_id, title (36 characters; the field holds 37), text (the card text index at 0x50: a message of the game's own),
//           date (yyyy-mm-dd), kind ("pokemon", "item"; Gen 7 also "bp", "beans"), versions (RestrictVersion
//           bits: 1 X/Sun, 2 Y/Moon, 4 AS/US, 8 OR/UM; 0 all), restrict_language (full file only),
//           multi_obtain, once_per_day (Gen 7), repeatable (Gen 7), card_flags (raw byte 0x52), extra_66.
// Full file: distribution_text (what the receiving screen says; "" for the default), halo (its halo effect).
// Pokemon:  species, form, level, met_level, is_egg, egg_location, met_location, ball, held_item, moves[4],
//           relearn[4], nickname, language (0: the receiver's), ot (""/absent: the receiver; then tid, sid,
//           ot_gender), origin_game (0: the receiver's), shiny ("random", "always", "never", "fixed" with pid),
//           encryption_constant (0: random), nature (-1 random), gender (-1 random, 0 male, 1 female, 2 none),
//           ability ("1", "2", "hidden", "random12", "random12h"), ivs[6] (-1 random), perfect_ivs (1-3, with
//           random ivs), evs[6], contest[6] (cool, beauty, cute, smart, tough, sheen), ribbons[names],
//           memory {intensity, memory, variable, feeling}.
// Items:    items [{item, quantity}] (Gen 6 one, Gen 7 up to six); bp: quantity; beans: bean, quantity.

using System.Text.Json.Nodes;
using PKHeX.Core;

static partial class Program
{
    static readonly string[] RibbonNames =
    [
        "champion_battle", "champion_regional", "champion_national", "country", "national", "earth", "world", "event",
        "champion_world", "birthday", "special", "souvenir", "wishing", "classic", "premier",
    ];

    static string RibbonProperty(string name) => name switch
    {
        "champion_battle" => "RibbonChampionBattle", "champion_regional" => "RibbonChampionRegional",
        "champion_national" => "RibbonChampionNational", "country" => "RibbonCountry", "national" => "RibbonNational",
        "earth" => "RibbonEarth", "world" => "RibbonWorld", "event" => "RibbonEvent", "champion_world" => "RibbonChampionWorld",
        "birthday" => "RibbonBirthday", "special" => "RibbonSpecial", "souvenir" => "RibbonSouvenir",
        "wishing" => "RibbonWishing", "classic" => "RibbonClassic", "premier" => "RibbonPremier",
        _ => throw new ArgumentException($"no ribbon {name}"),
    };

    static bool GetRibbon(Fields c, string name) => c.Bool(RibbonProperty(name));

    static void SetRibbon(Fields c, string name, bool on) => c.Set(RibbonProperty(name), on);

    // Card IVs are stored HP, Atk, Def, Spe, SpA, SpD; the schema uses the display order HP, Atk, Def, SpA, SpD, Spe.
    static readonly int[] DisplayToCard = [0, 1, 2, 4, 5, 3];

    static int[] SixFrom(JsonNode? node, int missing) =>
        Enumerable.Range(0, 6).Select(i => node is JsonArray a && i < a.Count && a[i] is { } v ? (int)v : missing).ToArray();

    // -- fields -> card -----------------------------------------------------------------------

    static JsonObject BuildCard(Game game, JsonObject r)
    {
        if (game.Generation is not (4 or 5 or 6 or 7))
            throw new ArgumentException("custom cards are Gen 4 to 7");
        var card = game.Generation >= 6 ? MakeCard(game, r) : MakeDsCard(game, r);     // CardEditorDs.cs
        return GiftReply(game, card, r, custom: true);
    }

    static DataMysteryGift MakeCard(Game game, JsonObject r)
    {
        if ((string?)r["kind"] == "egg")
        {
            // An egg is a Pokemon card with the egg flag, set as official event eggs are: level 1, from "a Pokemon
            // Center", no met place until it hatches (one there fails PKHeX's met-date check).
            r = (JsonObject)r.DeepClone();
            r["kind"] = "pokemon";
            r["is_egg"] = true;
            r["level"] ??= 1;
            r["met_level"] ??= 1;
            r["met_location"] ??= 0;
            r["egg_location"] ??= 40010;
        }
        var six = game.Generation == 6;
        DataMysteryGift card = six ? new WC6(new byte[CardSize]) : new WC7(new byte[CardSize]);
        var c = new Fields(card);
        var kind = (string?)r["kind"] ?? "pokemon";
        c.Set("CardID", Math.Clamp((int?)r["card_id"] ?? 2000, 0, 0xFFFF));
        c.Set("CardTitle", (string?)r["title"] ?? "PokeUDS gift");
        // The field holds 37 characters with no terminator; real cards use at most 36 (the app's limit).
        if (((string?)r["title"] ?? "").Length > 37)
            throw new ArgumentException("a card title is at most 36 characters");
        card.Data[0x50] = (byte)((int?)r["text"] ?? (six ? 43 : 44));          // the most used official card text
        c.Set("Date", (string?)r["date"] is { Length: > 0 } d ? DateOnly.Parse(d) : DateOnly.FromDateTime(DateTime.Today));
        c.Set("CardType", kind switch
        {
            "pokemon" => 0, "item" => 1,
            "beans" when !six => 2, "bp" when !six => 3,                     // Gen 7: 2 Poke Beans, 3 Battle Points
            _ => throw new ArgumentException(six ? $"Gen 6 cards give a Pokemon or an item, not {kind}" : $"no card kind {kind}"),
        });
        c.Set("RestrictVersion", (byte)((int?)r["versions"] ?? 0));
        c.Set("RestrictLanguage", (byte)((int?)r["restrict_language"] ?? 0));
        // 0x53: whether the card can be received again; Gen 7 cards also hold 2 there, so a number is kept as is.
        card.Data[0x53] = r["multi_obtain"] switch
        {
            null => 0,
            JsonValue v when v.TryGetValue(out bool b) => (byte)(b ? 1 : 0),
            var v => (byte)(int)v!,
        };
        if (card is WC7 w7)
        {
            if (r["repeatable"] is not null) w7.GiftRepeatable = (bool)r["repeatable"]!;
            if (r["once_per_day"] is not null) w7.GiftOncePerDay = (bool)r["once_per_day"]!;
        }
        if ((int?)r["card_flags"] is { } flags)
            card.Data[0x52] = (byte)flags;
        card.Data[0x66] = (byte)((int?)r["extra_66"] ?? 0xFF);                // 0xFF on every distributed card
        card.Data[0x64] = (byte)((int?)r["extra_64"] ?? 0);                   // 1 only on PKHeX's own demo stand-ins
        switch (kind)
        {
            case "pokemon": FillPokemon(game, card, r); break;
            case "item": FillItems(game, card, r); break;
            case "bp": ((WC7)card).BP = Math.Clamp((int?)r["quantity"] ?? 1, 1, 9999); break;
            case "beans":
                ((WC7)card).Bean = (int?)r["bean"] ?? 0;
                ((WC7)card).Quantity = Math.Clamp((int?)r["quantity"] ?? 1, 0, 999);
                break;
        }
        return card;
    }

    static void FillItems(Game game, DataMysteryGift card, JsonObject r)
    {
        var items = (r["items"]?.AsArray() ?? []).Select(n => ((int?)n?["item"] ?? 0, (int?)n?["quantity"] ?? 1)).ToList();
        if (items.Count == 0 && (int?)r["item"] is { } single)                 // the short form: item, quantity
            items.Add((single, (int?)r["quantity"] ?? 1));
        if (items.Count == 0 || items.Any(i => i.Item1 <= 0))
            throw new ArgumentException("an item card needs an item");
        if (card is WC6 w6)
        {
            if (items.Count > 1)
                throw new ArgumentException("a Gen 6 card holds one item");
            w6.ItemID = items[0].Item1;
            w6.Quantity = Math.Clamp(items[0].Item2, 0, 999);
            return;
        }
        var w7 = (WC7)card;
        if (items.Count > 6)
            throw new ArgumentException("a Gen 7 card holds up to six items");
        for (var i = 0; i < items.Count; i++)
        {
            w7.SetItem(i, (ushort)items[i].Item1);
            w7.SetQuantity(i, (ushort)Math.Clamp(items[i].Item2, 0, 999));
        }
    }

    static void FillPokemon(Game game, DataMysteryGift card, JsonObject r)
    {
        var species = (ushort)((int?)r["species"] ?? throw new ArgumentException("a Pokemon card needs a species"));
        if (species == 0 || species > game.Save().MaxSpeciesID)
            throw new ArgumentException($"species {species} is not in this game");
        var c = new Fields(card);
        c.Set("Species", species);
        c.Set("Form", (byte)((int?)r["form"] ?? 0));
        c.Set("Level", (byte)Math.Clamp((int?)r["level"] ?? 10, 1, 100));
        if (card is WC7 extra)
            extra.AdditionalItem = (ushort)((int?)r["additional_item"] ?? 0);  // a second item handed over with the Pokemon
        var metLevel = (byte)Math.Clamp((int?)r["met_level"] ?? c.Int("Level"), 0, 100);
        if (card is WC7 w7) w7.MetLevel = metLevel; else card.Data[0xA8] = metLevel;      // Gen 6: not named by PKHeX
        c.Set("IsEgg", (bool?)r["is_egg"] ?? false);
        c.Set("EggLocation", (ushort)((int?)r["egg_location"] ?? 0));
        c.Set("Location", (ushort)((int?)r["met_location"] ?? 40001));              // "a lovely place", as most event cards
        c.Set("Ball", (byte)((int?)r["ball"] ?? 4));
        c.Set("HeldItem", (int?)r["held_item"] ?? 0);
        var moves = SixFrom(r["moves"], 0).Take(4).Select(m => (ushort)m).ToArray();
        if (r["moves"] is null || moves.All(m => m == 0))
            moves = GetLevelUpMoves(game, species, (byte)c.Int("Level")).Concat(new ushort[4]).Take(4).ToArray();
        c.Set("Move1", moves[0]);
        c.Set("Move2", moves[1]);
        c.Set("Move3", moves[2]);
        c.Set("Move4", moves[3]);
        var relearn = SixFrom(r["relearn"], 0).Take(4).Select(m => (ushort)m).ToArray();
        c.Set("RelearnMove1", relearn[0]);
        c.Set("RelearnMove2", relearn[1]);
        c.Set("RelearnMove3", relearn[2]);
        c.Set("RelearnMove4", relearn[3]);
        if ((string?)r["nickname"] is { Length: > 0 } nick)
        {
            if (nick.Length > 12)
                throw new ArgumentException("a nickname is at most 12 characters");
            c.Set("Nickname", nick);
        }
        c.Set("Language", (int?)r["language"] ?? 0);
        var ot = (string?)r["ot"] ?? "";
        if (ot.Length > 0)
        {
            if (ot.Length > 12)
                throw new ArgumentException("an OT name is at most 12 characters");
            c.Set("OriginalTrainerName", ot);
            c.Set("TID16", (ushort)((int?)r["tid"] ?? 12345));
            c.Set("SID16", (ushort)((int?)r["sid"] ?? 54321));
            c.Set("OTGender", (byte)((int?)r["ot_gender"] ?? 0));
        }
        else if (r["tid"] is not null || r["ot_gender"] is not null)
        {
            // An opened card: what it holds, as it holds it (some "receiver is the OT" cards carry IDs too).
            c.Set("TID16", (ushort)((int?)r["tid"] ?? 0));
            c.Set("SID16", (ushort)((int?)r["sid"] ?? 0));
            c.Set("OTGender", (byte)((int?)r["ot_gender"] ?? 3));
        }
        else if (game.Generation == 7)
        {
            c.Set("OTGender", (byte)3);        // the cards' "receiver is the OT": name, IDs and gender come from the save
        }
        else if (r["trainer"] is not null && !c.Bool("IsEgg"))
        {
            // Gen 6 has no such marker for a Pokemon (every real non-egg card names its OT, and the game copies the
            // card's IDs), so a card for the trainer names the trainer.
            var tr = Trainer(game, r);
            c.Set("OriginalTrainerName", tr.OT);
            c.Set("TID16", tr.TID16);
            c.Set("SID16", tr.SID16);
            c.Set("OTGender", tr.Gender);
        }
        else
        {
            c.Set("OTGender", (byte)3);
        }
        c.Set("OriginGame", (byte)((int?)r["origin_game"] ?? 0));
        c.Set("PIDType", ((string?)r["shiny"] ?? "random") switch
        {
            "always" => ShinyType6.Always, "never" => ShinyType6.Never, "fixed" => ShinyType6.FixedValue, _ => ShinyType6.Random,
        });
        c.Set("PID", (uint)((long?)r["pid"] ?? 0));
        c.Set("EncryptionConstant", (uint)((long?)r["encryption_constant"] ?? 0));
        card.Data[0xA0] = (byte)((int?)r["nature"] is { } n and >= 0 and < 25 ? n : 0xFF);    // 0xFF: random, as cards store it
        c.Set("Gender", (byte)((int?)r["gender"] is { } g and >= 0 and <= 2 ? g : 3));
        c.Set("AbilityType", ((string?)r["ability"] ?? "random12") switch
        {
            "1" => 0, "2" => 1, "hidden" => 2, "random12h" => 4, _ => 3,
        });
        var ivs = SixFrom(r["ivs"], -1);
        var perfect = Math.Clamp((int?)r["perfect_ivs"] ?? 0, 0, 3);
        var cardIVs = new int[6];
        for (var i = 0; i < 6; i++)
            cardIVs[DisplayToCard[i]] = ivs[i] is >= 0 and <= 31 ? ivs[i] : 0xFF;
        if (perfect > 0)
            cardIVs[0] = 0xFB + perfect;       // 0xFC, 0xFD, 0xFE in the HP byte: 1, 2 or 3 perfect IVs, the rest random
        c.Set("IV_HP", cardIVs[0]);
        c.Set("IV_ATK", cardIVs[1]);
        c.Set("IV_DEF", cardIVs[2]);
        c.Set("IV_SPE", cardIVs[3]);
        c.Set("IV_SPA", cardIVs[4]);
        c.Set("IV_SPD", cardIVs[5]);
        var evs = SixFrom(r["evs"], 0).Select(v => Math.Clamp(v, 0, 252)).ToArray();
        if (evs.Sum() > 510)
            throw new ArgumentException("EVs total at most 510");
        c.Set("EV_HP", evs[0]);
        c.Set("EV_ATK", evs[1]);
        c.Set("EV_DEF", evs[2]);
        c.Set("EV_SPA", evs[3]);
        c.Set("EV_SPD", evs[4]);
        c.Set("EV_SPE", evs[5]);
        var contest = SixFrom(r["contest"], 0).Select(v => (byte)Math.Clamp(v, 0, 255)).ToArray();
        c.Set("ContestCool", contest[0]);
        c.Set("ContestBeauty", contest[1]);
        c.Set("ContestCute", contest[2]);
        c.Set("ContestSmart", contest[3]);
        c.Set("ContestTough", contest[4]);
        c.Set("ContestSheen", contest[5]);
        var ribbons = r["ribbons"] is JsonArray list ? list.Select(x => (string)x!).ToHashSet()
                    : (string?)r["ribbon"] is { Length: > 0 } one ? [one] : ["classic"];
        foreach (var name in ribbons)
            if (!RibbonNames.Contains(name))
                throw new ArgumentException($"no ribbon {name} (one of {string.Join(", ", RibbonNames)})");
        foreach (var name in RibbonNames)
            SetRibbon(c, name, ribbons.Contains(name));
        if (r["memory"] is JsonObject m)
        {
            c.Set("OriginalTrainerMemoryIntensity", (byte)((int?)m["intensity"] ?? 0));
            c.Set("OriginalTrainerMemory", (byte)((int?)m["memory"] ?? 0));
            c.Set("OriginalTrainerMemoryVariable", (ushort)((int?)m["variable"] ?? 0));
            c.Set("OriginalTrainerMemoryFeeling", (byte)((int?)m["feeling"] ?? 0));
        }
    }

    // -- card -> fields -----------------------------------------------------------------------

    static JsonObject CardFieldsReply(Game game, JsonObject request)
    {
        MysteryGift gift;
        byte[]? header = null;
        if ((string?)request["key"] is { } key)
            gift = KeyedGift(game, key);
        else
            gift = CardFromBytes(game, Convert.FromBase64String((string)request["data"]!), out header);
        var card = (DataMysteryGift)gift;
        if (game.Generation is 4 or 5)
            return new JsonObject { ["ok"] = true, ["fields"] = DsCardFields(game, card, header) };
        var fields = CardFields(game, card);
        // The distribution header's own fields: from the full file the card came from, or PKHeX's official one.
        var bytes = card.Data.ToArray();
        var full = header is not null ? [.. header, .. bytes] : OfficialFullFile(game.Generation, bytes);
        fields["distribution_text"] = full is null ? "" : GetDistributionText(full);
        fields["halo"] = full is not null && full[FullHalo] == 1;
        return new JsonObject { ["ok"] = true, ["fields"] = fields };
    }

    static JsonObject CardFields(Game game, DataMysteryGift card)
    {
        var c = new Fields(card);
        var six = card is WC6;
        var kind = c.Int("CardType") switch { 0 => "pokemon", 1 => "item", 2 when !six => "beans", 3 when !six => "bp", _ => "other" };
        var f = new JsonObject
        {
            ["card_id"] = c.Int("CardID"),
            ["title"] = c.Str("CardTitle"),
            ["text"] = card.Data[0x50],
            ["date"] = ((DateOnly?)c.Get("Date"))?.ToString("yyyy-MM-dd") ?? "",
            ["kind"] = kind,
            ["versions"] = c.Int("RestrictVersion"),
            ["restrict_language"] = c.Int("RestrictLanguage"),
            ["multi_obtain"] = card.Data[0x53] is 0 or 1 ? card.Data[0x53] == 1 : card.Data[0x53],
            ["card_flags"] = card.Data[0x52],
            ["extra_66"] = card.Data[0x66],
            ["extra_64"] = card.Data[0x64],
        };
        if (card is WC7 w7)
        {
            f["repeatable"] = w7.GiftRepeatable;
            f["once_per_day"] = w7.GiftOncePerDay;
        }
        switch (kind)
        {
            case "item":
                var items = new JsonArray();
                if (card is WC6 w6)
                    items.Add(new JsonObject { ["item"] = w6.ItemID, ["quantity"] = w6.Quantity });
                else
                    for (var i = 0; i < 6 && ((WC7)card).GetItem(i) != 0; i++)
                        items.Add(new JsonObject { ["item"] = (int)((WC7)card).GetItem(i), ["quantity"] = (int)((WC7)card).GetQuantity(i) });
                f["items"] = items;
                break;
            case "bp":
                f["quantity"] = ((WC7)card).BP;
                break;
            case "beans":
                f["bean"] = ((WC7)card).Bean;
                f["quantity"] = ((WC7)card).Quantity;
                break;
            case "pokemon":
                f["species"] = c.Int("Species");
                f["form"] = c.Int("Form");
                f["level"] = c.Int("Level");
                f["met_level"] = card is WC7 m7 ? m7.MetLevel : card.Data[0xA8];
                if (card is WC7 a7)
                    f["additional_item"] = (int)a7.AdditionalItem;
                f["is_egg"] = c.Bool("IsEgg");
                f["egg_location"] = c.Int("EggLocation");
                f["met_location"] = c.Int("Location");
                f["ball"] = c.Int("Ball");
                f["held_item"] = c.Int("HeldItem");
                f["moves"] = new JsonArray(c.Int("Move1"), c.Int("Move2"), c.Int("Move3"), c.Int("Move4"));
                f["relearn"] = new JsonArray(c.Int("RelearnMove1"), c.Int("RelearnMove2"), c.Int("RelearnMove3"), c.Int("RelearnMove4"));
                f["nickname"] = c.Str("Nickname");
                f["language"] = c.Int("Language");
                var ot = c.Str("OriginalTrainerName");
                f["ot"] = ot;
                f["tid"] = c.Int("TID16");
                f["sid"] = c.Int("SID16");
                f["ot_gender"] = c.Int("OTGender");
                f["origin_game"] = c.Int("OriginGame");
                f["shiny"] = (ShinyType6)c.Get("PIDType") switch
                {
                    ShinyType6.Always => "always", ShinyType6.Never => "never", ShinyType6.FixedValue => "fixed", _ => "random",
                };
                f["pid"] = (long)(uint)c.Get("PID");
                f["encryption_constant"] = (long)(uint)c.Get("EncryptionConstant");
                f["nature"] = card.Data[0xA0] < 25 ? card.Data[0xA0] : -1;
                f["gender"] = c.Int("Gender") is var gender and <= 2 ? gender : -1;
                f["ability"] = c.Int("AbilityType") switch { 0 => "1", 1 => "2", 2 => "hidden", 4 => "random12h", _ => "random12" };
                int[] raw = [c.Int("IV_HP"), c.Int("IV_ATK"), c.Int("IV_DEF"), c.Int("IV_SPE"), c.Int("IV_SPA"), c.Int("IV_SPD")];
                f["perfect_ivs"] = raw[0] is >= 0xFC and <= 0xFE ? raw[0] - 0xFB : 0;
                f["ivs"] = new JsonArray(DisplayToCard.Select(i => (JsonNode)(raw[i] <= 31 ? raw[i] : -1)).ToArray());
                f["evs"] = new JsonArray(c.Int("EV_HP"), c.Int("EV_ATK"), c.Int("EV_DEF"), c.Int("EV_SPA"), c.Int("EV_SPD"), c.Int("EV_SPE"));
                f["contest"] = new JsonArray(c.Int("ContestCool"), c.Int("ContestBeauty"), c.Int("ContestCute"), c.Int("ContestSmart"),
                                             c.Int("ContestTough"), c.Int("ContestSheen"));
                f["ribbons"] = new JsonArray(RibbonNames.Where(n => GetRibbon(c, n)).Select(n => (JsonNode)n).ToArray());
                f["memory"] = new JsonObject
                {
                    ["intensity"] = c.Int("OriginalTrainerMemoryIntensity"), ["memory"] = c.Int("OriginalTrainerMemory"),
                    ["variable"] = c.Int("OriginalTrainerMemoryVariable"), ["feeling"] = c.Int("OriginalTrainerMemoryFeeling"),
                };
                break;
        }
        return f;
    }
}

/// <summary>A card's properties by name, by reflection: what `dynamic` did for the WC6/WC7 fields they share, which
/// ahead-of-time builds (the Android app's helper) cannot do. Values are converted to the property's own type.</summary>
sealed class Fields(object target)
{
    System.Reflection.PropertyInfo Property(string name)
    {
        for (var type = target.GetType(); type is not null; type = type.BaseType)
            if (type.GetProperty(name, System.Reflection.BindingFlags.Public | System.Reflection.BindingFlags.Instance
                                       | System.Reflection.BindingFlags.DeclaredOnly) is { } found)
                return found;
        throw new MissingMemberException(target.GetType().Name, name);
    }

    public object? Get(string name) => Property(name).GetValue(target);
    public int Int(string name) => Convert.ToInt32(Get(name));
    public bool Bool(string name) => (bool)Get(name)!;
    public string Str(string name) => (string?)Get(name) ?? "";

    public void Set(string name, object value)
    {
        var property = Property(name);
        var type = Nullable.GetUnderlyingType(property.PropertyType) ?? property.PropertyType;
        property.SetValue(target, type.IsInstanceOfType(value) ? value
                                  : type.IsEnum ? Enum.ToObject(type, value) : Convert.ChangeType(value, type));
    }
}
