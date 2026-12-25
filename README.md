# Nuclear Option to STL

Export an aircraft, helicopter, missile, bomb or pod from your own Steam copy of Nuclear Option. The game can stay closed. **Check the sliced layers before printing.** The STL preserves the game's separate parts, not a watertight solid.

## Export a Revoker

With 64-bit Python 3.13 on Windows, open a terminal in this folder and run:

```powershell
python -m pip install -r requirements.txt
python nuclear_option_stl.py list
python nuclear_option_stl.py export "FS-12 Revoker" --scale 1:72
```

This writes `output/Fighter1.stl`, about 221 mm long. Use the key or name from `list`, or a unique part of the name. Existing files are never overwritten.

- For a specific nose-to-tail length instead of a scale, use `--length 180` (millimetres). The default scale is `1:72`.
- To change the output folder, add `--output "my-prints"`.
- If Steam detection fails, add `--game "D:\SteamLibrary\steamapps\common\Nuclear Option"` to either command, using your game's folder.

## What it reads and writes

The script reads Steam's install path and library list, then Unity assets and managed DLL metadata under `NuclearOption_Data`. It writes only a new STL in the output folder, outside the game. It doesn't start the game, contact a server or need administrator rights.

## Before printing

The script uses the highest-detail exterior in its saved pose, omits landing gear and closes the gear doors. Some wings and rotors are stored folded. It doesn't run animations or add a weapon loadout.

`--thickness 0.8` gives isolated flat sheets and gently curved single skins 0.8 mm of depth **after scaling**. Use `--thickness 0` to skip this. The setting isn't a minimum wall thickness: it leaves already thin solids, sharply curved surfaces and sheets joined to larger meshes alone.

Holes, overlapping shells and internal faces remain. OrcaSlicer 2.3 generated toolpaths for a 1:72 Revoker but left large gaps in both wings. Inspect the toolpaths and repair the mesh if needed.

No game content is included. Keep exported models for personal use.
