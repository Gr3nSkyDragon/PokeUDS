// A game's save file read for its Pokemon (docs/gui.md, The bank: Importing a save file).
//
//   {"cmd":"save","data":"<base64>","name":"main"}   -> the save's game and every Pokemon in its party and boxes
//
// Each Pokemon is a record as the bank keeps it ("extension", "data" as the "check" reply gives it), with where it
// was ("box" counted from 1, or null for the party; "slot" counted from 1). Nothing is checked or changed: the
// Python side keeps what the bank can hold. PKHeX tells the game from the file's size and contents; "name" helps it
// with a few that need the file's name.

using System.Text.Json.Nodes;
using PKHeX.Core;

static partial class Program
{
    static JsonObject SaveDump(JsonObject request)
    {
        var data = Convert.FromBase64String((string?)request["data"] ?? throw new ArgumentException("no data"));
        if (!SaveUtil.TryGetSaveFile(data, out var sav, (string?)request["name"]))
            throw new ArgumentException("not a save file PKHeX knows");
        var pokemon = new JsonArray();
        void Add(PKM pk, int? box, int slot)
        {
            if (pk.Species == 0)
                return;
            var record = new byte[pk.SIZE_PARTY];
            pk.WriteDecryptedDataParty(record);
            pokemon.Add(new JsonObject
            {
                ["extension"] = pk.Extension,
                ["data"] = Convert.ToBase64String(record),
                ["box"] = box,
                ["slot"] = slot,
                ["species"] = pk.Species,
                ["egg"] = pk.IsEgg,
                ["checksum"] = pk.ChecksumValid,
            });
        }
        if (sav.HasParty)
            for (var i = 0; i < sav.PartyCount; i++)
                Add(sav.GetPartySlotAtIndex(i), null, i + 1);
        if (sav.HasBox)
            for (var box = 0; box < sav.BoxCount; box++)
                for (var slot = 0; slot < sav.BoxSlotCount; slot++)
                    Add(sav.GetBoxSlotAtIndex(box, slot), box + 1, slot + 1);
        return new JsonObject
        {
            ["ok"] = true,
            ["game"] = GameInfo.GetVersionName(sav.Version),
            ["generation"] = sav.Generation,
            ["language"] = sav.Language,
            ["trainer"] = sav.OT,
            ["pokemon"] = pokemon,
        };
    }
}
