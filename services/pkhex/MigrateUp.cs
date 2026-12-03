// One generation up, as the games and Poke Transporter do it, with PKHeX.Core's copies of them:
//
//   {"cmd":"migrate","game":"dppt_hgss","from":"gen3","data":"<base64 .pk3>"}       -> the .pk4 (Pal Park)
//   {"cmd":"migrate","game":"bw_b2w2","from":"dppt_hgss","data":"<base64 .pk4>"}    -> the .pk5 (the Poke Transfer Lab)
//   {"cmd":"migrate","game":"xy","from":"bw_b2w2","data":"...","trainer":{...}}     -> the .pk6 (Poke Transporter, then Bank)
//
// Where it came from stays as it was: its game, OT and IDs, PID, ball, language and fateful encounter flag. Pal Park
// and the Transfer Lab replace the met place, level and date, as the games do; Transporter leaves them. Gen 6 shows no
// origin mark for any of these: its pentagon is for the Gen 6 games alone.
//
// The games refuse a Pokemon knowing an HM move (Gen 3 -> 4 and 4 -> 5). Here the copy does what the player would have
// done first: it forgets the HM moves, as the Move Deleter would have it do. One that knew nothing else gets the moves
// it would know at its level. A held item never goes along (PokeUDS's rule; Pal Park's own takes it). "notes" in the
// reply lists what the copy lost. Refused: an Egg, a Spiky-eared Pichu, and a Kyurem still fused.

using System.Text.Json.Nodes;
using PKHeX.Core;

static partial class Program
{
    static JsonObject MigrateUp(Game game, JsonObject request)
    {
        var from = Games.GetValueOrDefault((string?)request["from"] ?? "") ?? throw new ArgumentException("unknown source game");
        if (from.Generation != game.Generation - 1 || from.Generation is < 3 or > 5)
            throw new ArgumentException($"only a Gen {Math.Max(3, game.Generation - 1)} Pokemon moves to Gen {game.Generation}");
        var context = from.Generation switch { 3 => EntityContext.Gen3, 4 => EntityContext.Gen4, _ => EntityContext.Gen5 };
        var pk = EntityFormat.GetFromBytes(Convert.FromBase64String((string)request["data"]!), context);
        // Colosseum, XD, Battle Revolution and Ranch records are other formats: the bank holds none.
        if (pk is not (PK3 or PK4 or PK5) || pk.Format != from.Generation || pk.Species == 0)
            throw new ArgumentException($"not a Gen {from.Generation} record PKHeX can read");
        if (pk.IsEgg)
            throw new ArgumentException("an Egg cannot be moved: hatch it first");
        var name = Name(Strings.Species, pk.Species);
        if (pk.Species == (int)Species.Kyurem && pk.Form != 0)
            throw new ArgumentException("this Kyurem is fused: separate it with the DNA Splicers first");

        var notes = new JsonArray();
        LeaveItem(pk, from, notes);

        var t = request["trainer"]?.AsObject() ?? new JsonObject();
        var trainer = new SimpleTrainerInfo(game.Versions[0])
        {
            OT = (string?)t["ot"] ?? "POKEUDS",
            TID16 = (ushort)((int?)t["tid"] ?? 12345),
            SID16 = (ushort)((int?)t["sid"] ?? 54321),
            Gender = (byte)((int?)t["gender"] ?? 0),
            Language = (int?)t["language"] ?? (int)LanguageID.English,
            Generation = (byte)game.Generation,
            Context = game.Generation switch { 4 => EntityContext.Gen4, 5 => EntityContext.Gen5, _ => EntityContext.Gen6 },
        };
        PKM? moved;
        EntityConverterResult result;
        lock (MigrateLock)          // the converter reads the trainer from a static
        {
            RecentTrainerCache.SetRecentTrainer(trainer);
            moved = EntityConverter.ConvertToType(pk, game.Blank().GetType(), out result);
        }
        if (moved is null || moved.GetType() != game.Blank().GetType())
            throw new ArgumentException(result switch
            {
                EntityConverterResult.IncompatibleForm when pk.Species == (int)Species.Pichu => "a Spiky-eared Pichu cannot leave HeartGold and SoulSilver",
                EntityConverterResult.IncompatibleForm => $"this form of {name} cannot move to Gen {game.Generation}",
                EntityConverterResult.IncompatibleSpecies => $"{name} cannot move to Gen {game.Generation}",
                _ => $"PKHeX could not move it ({result})",
            });
        var kept = new[] { moved.Move1, moved.Move2, moved.Move3, moved.Move4 };
        var lost = new[] { pk.Move1, pk.Move2, pk.Move3, pk.Move4 }.Where(m => m != 0 && !kept.Contains(m)).ToList();
        if (kept.All(m => m == 0))
            notes.Add("all its moves were HM moves, so it now knows " + string.Join(", ", DefaultMoves(moved)));
        else
            foreach (var move in lost)
                notes.Add($"it forgot {Name(Strings.Move, move)}, an HM move");

        moved.ResetPartyStats();
        moved.RefreshChecksum();
        var reply = Describe(game, moved, new LegalityAnalysis(moved), null);
        reply["notes"] = notes;
        return reply;
    }

    // Every move that is an HM in a Gen 3 or Gen 4 game.
    static readonly ushort[] HmMoves = [(ushort)Move.Cut, (ushort)Move.Fly, (ushort)Move.Surf, (ushort)Move.Strength, (ushort)Move.Flash,
        (ushort)Move.RockSmash, (ushort)Move.Waterfall, (ushort)Move.Dive, (ushort)Move.Whirlpool, (ushort)Move.Defog, (ushort)Move.RockClimb];

    // A Pokemon left with no moves gets what it would know at its level: the last four moves it has learned, without any
    // HM move (the next generation up would take that away again). -> their names
    static List<string> DefaultMoves(PKM pk)
    {
        pk.RefreshChecksum();
        var level = new ushort[4];
        MoveListSuggest.GetSuggestedCurrentMoves(new LegalityAnalysis(pk), level, MoveSourceType.LevelUp);
        var learnset = GameData.GetLearnSource(pk.Context == EntityContext.Gen4 ? GameVersion.Pt : GameVersion.B2)
            .GetLearnset(pk.Species, pk.Form);
        var known = learnset.GetMoveRange(pk.CurrentLevel).ToArray().Reverse().Distinct();      // the latest first
        var moves = level.Concat(known).Where(m => m != 0 && !HmMoves.Contains(m)).Distinct().Take(4).ToArray();
        if (moves.Length == 0)
            throw new ArgumentException("it knows only HM moves and learns no others by its level: teach it another move first");
        var set = new ushort[4];
        moves.CopyTo(set, 0);
        pk.SetMoves(set);
        pk.HealPP();
        return moves.Select(m => Name(Strings.Move, m)).ToList();
    }

    // A held item stays behind on every step. A form the item or the party alone keeps goes with it: Giratina's Origin
    // Forme, Arceus's plates, Genesect's drives, Silvally's memories, and Shaymin's Sky Forme (a boxed one is in its Land Forme).
    static void LeaveItem(PKM pk, Game from, JsonArray notes)
    {
        if (pk.HeldItem != 0)
        {
            notes.Add($"it left its {Name(Strings.GetItemStrings(pk.Context, from.Versions[0]), pk.HeldItem)} behind");
            pk.HeldItem = 0;
        }
        if (pk.Form != 0 && (Species)pk.Species is (Species.Giratina or Species.Arceus or Species.Genesect or Species.Silvally or Species.Shaymin))
        {
            var slot = pk.AbilityNumber >> 1;
            pk.Form = 0;
            pk.RefreshAbility(slot);
        }
        pk.RefreshChecksum();
    }
}
