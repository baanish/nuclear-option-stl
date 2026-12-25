# Nuclear Option to STL

Turn the aircraft, helicopters, missiles, bombs and pods in your own Steam copy of Nuclear Option into STLs. The game can stay closed.

## Export everything

With 64-bit Python 3.13 on Windows, open a terminal in this folder and run:

```powershell
python -m pip install -r requirements.txt
python nuclear_option_stl.py "C:\Program Files (x86)\Steam\steamapps\common\Nuclear Option"
```

Use your game folder, or omit it to find Steam automatically. Look in `output` for the models, each scaled to 150 mm nose to tail. Existing files are skipped. For a fresh set, add `--output "my-prints"`.

For one model at a different size:

```powershell
python nuclear_option_stl.py --list
python nuclear_option_stl.py --model Revoker --scale 1:72 --output "my-prints"
```

Use `--length 180` instead of `--scale` for a 180 mm model.

## What it reads and writes

The script reads Steam's install path and library list, then Unity assets and managed DLL metadata under `NuclearOption_Data`. It writes only a new STL in the output folder, outside the game. It doesn't start the game, contact a server or need administrator rights.

## Before printing

The script uses the highest-detail exterior in its saved pose, omits landing gear and closes the gear doors. Some wings and rotors are stored folded. It doesn't run animations or add a weapon loadout.

The script builds a skin around the triangles, keeps the largest connected outer surface and restores the requested length. `--thickness 1` sets a nominal 1 mm skin in print space. This rounds edges and can close narrow gaps. Very large models use a coarser grid. Detached details can disappear.

Check the layers in your slicer. `--raw` exports the original open surfaces instead of rebuilding them. These are for editing: even a slicer's hole repair can leave gaps through the wings.

No game content is included. Keep exported models for personal use. MeshLib's pip distribution is licensed for noncommercial, evaluation and educational use.
