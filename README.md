# Item to All The Commands code

`item_to_atc.py` converts an item's text into the code that the **Import** button in All The Commands' Item Creator
reads. You can copy the item in Path of Exile, Path of Building or Craft of Exile.

```powershell
py item_to_atc.py
```

1. Copy the item: Ctrl+C or Ctrl+Alt+C in game, the item text in Path of Building, or the copied item in Craft of Exile.
2. Run the script. It converts what's on the clipboard and puts the code back on the clipboard.
3. In game, open All The Commands → Item Creator and click **Import**.

If the text has several items, each one becomes its own line, and Import makes them all.

## Options

| | |
|---|---|
| `item.txt` / `-` | Read a file, or standard input, instead of the clipboard. |
| `--passives N` | A cluster jewel's passive count when the text doesn't give it (Craft of Exile leaves it out). Without this, the jewel's minimum is used. |
| `--pretty` | Print the code indented. The clipboard still gets one line. |
| `--no-copy` | Leave the clipboard alone. |
| `--import-file` | Also write the code to `%LOCALAPPDATA%\LocalExile\all-the-commands\import.txt`. Import reads that file when the clipboard has no code. |
| `--localexile PATH` | Where LocalExile is. The default is `LOCALEXILE`, then `..\..\LocalExile` from the script's folder. |
| `--refresh` | Read LocalExile's item data again. |

## How it works

The bases, modifiers, roll ranges and modifier wording all come from your own LocalExile, so the ids are ones your
server knows. On first use, and after LocalExile changes, the script runs `app\GameServer.Gateway.exe crafter`. That
takes about 5 seconds, can run while LocalExile is running, and saves the result in `catalog.jsonl` next to the
script.

Each modifier line is read back through the game's own wording to get the stat values. The script then picks the
modifiers that explain every line best. It prefers mods in the base's affix pool whose roll range holds the value,
and it respects the prefix and suffix limits. Lines marked crafted (by `(crafted)` or `{crafted}`) look at the bench
crafts first.

- **Values:** they're kept as copied, even outside a mod's range, and the script prints a warning when that happens.
- **Fractured lines** are marked fractured.
- **Implicits:** the base's own implicits come first. Eldritch implicits are only used when the text says
  "Searing Exarch Item" or "Eater of Worlds Item".
- **Influences, Synthesised, Mirrored, Split and Corrupted** carry over.
- **Path of Building ranges:** `{range:0.5}+(100-119)` gives the value at that point in the range.
- **Cluster jewels:** the type comes from the base and its "Added Small Passive Skills grant" line. Craft of Exile
  names the type instead of the base ("Mana Reservation"), so in that case the script works out the size and type
  from the name and the notables, and tells you what it chose. A missing jewel socket line gets the size's usual
  socket.
- **Uniques** are made by name, and the game rolls their values again.
- **Gems** keep their level and quality.
- **Currency and other items** are made by name.

## Limits

- **Ctrl+C can't tell a hybrid from two separate mods.** For example, "+32 to Evasion Rating" and "+25 to maximum
  Life" on boots could be one mod or two. The script picks one of the two, and the stats come out the same either
  way. Ctrl+Alt+C names each mod, so it's exact.
- **Two mods that both add to the same line** (life from a prefix and a crafted mod, say) show as one total in game.
  That total can't always be split, so it may come out as one mod or be left out with a warning.
- **Map mods:** the visible line is right, but the mod's hidden quantity and rarity can differ. Some map mods share a
  line and differ only in those.
- **Lab enchantments, anointments and unique-only mods** aren't in the crafter's data. Those lines are left out with
  a warning.

Tested by converting 1,500 random items, each written as Ctrl+C, Ctrl+Alt+C and Path of Building text, back into
codes. 96% came back with the same mods. All the other non-map items came back with the same stats through other mods
(hybrids). The only mismatches were maps.

## License

Public domain, under the [Unlicense](LICENSE).
