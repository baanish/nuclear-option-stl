# Nuclear Option to STL

Turn the aircraft, helicopters, missiles, bombs and pods in your own Steam copy of Nuclear Option into STLs. The game can stay closed.

## Export everything

With 64-bit Python 3.13 on Windows, open a terminal in this folder and run:

```powershell
python -m pip install -r requirements.txt
python nuclear_option_stl.py "C:\Program Files (x86)\Steam\steamapps\common\Nuclear Option"
```

Use your game folder, or omit it to find Steam automatically. Look in `output` for one folder per model, each scaled to 150 mm nose to tail. Allow about 2 GB for the full set. Folders that already contain STLs are skipped. For a fresh set, add `--output "my-prints"`.

For one model at a different size:

```powershell
python nuclear_option_stl.py --list
python nuclear_option_stl.py --model Revoker --scale 1:72 --output "my-prints"
```

Use `--length 180` instead of `--scale` for a 180 mm model.

## Which files to print

Choose the clean aircraft or its **(default loadout)** folder. The latter uses the game's default pylon stations, including wingtip rails. Aircraft with no external pylon stores in their default loadout only get a clean folder.

- **Plain:** print `plain-left.stl` and `plain-right.stl`. The Revoker uses `plain-nose.stl` and `plain-tail.stl` instead.
- **On a stand:** print the two `display-` halves and the shared `stand.stl` in `output`. For the Revoker, use `display-nose.stl` and `display-tail.stl`. Point the nose toward the wide end of the base for a 15° climb. The stand's 4 mm peg fits a 4.5 mm socket under the model, with 0.5 mm of spare depth.
- **One piece:** use `plain.stl` or `display.stl` instead of the halves.

Import the halves as separate objects and keep them flat on their cut faces. Start with a 0.4 mm nozzle, 0.2 mm layers and supports. In OrcaSlicer 2.3, use **Tree (auto)** supports for both versions of the 30mm Rotary Cannon (1200 rounds) and the plain Q-4D Hammerhead. Normal supports can stall during slicing on those plates.

Check the layer preview, especially rotors, missiles and trailing edges. Remove supports, dry-fit the two matching halves and glue the flat faces together. Keep glue out of the socket. Dry-fit the peg without forcing it. The stand and socket stay the same size at every scale.

## What it reads and writes

The script reads Steam's install path and library list for automatic detection, then Unity assets and managed DLL metadata under `NuclearOption_Data`. It writes only STL files inside the output folder, outside the game. It doesn't start the game, contact a server or need administrator rights.

## Limits

Tested with Nuclear Option 0.35.4. The script uses the highest-detail exterior, omits landing gear and closes the gear doors. It unfolds the Ibis rotors and sweeps the Alkyon wings back while keeping the pods facing forward. Other parts keep their saved pose. It doesn't run animations, open internal bays or read player presets.

The script builds a skin around the triangles, keeps the largest connected outer surface and restores the requested length. `--thickness 1` sets a nominal 1 mm skin in print space. This rounds edges and can close narrow gaps. Very large models use a coarser grid. Detached details can disappear.

`--raw` exports only the original open surfaces for editing, without splitting or adding a stand. Even a slicer's hole repair can leave gaps through the raw wings.

No game content is included. Keep exported models for personal use. MeshLib's pip distribution is licensed for noncommercial, evaluation and educational use.
