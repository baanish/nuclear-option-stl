# Nuclear Option to STL

Turn the aircraft, helicopters, missiles, bombs and pods in your own Steam copy of Nuclear Option into STLs. The game can stay closed.

No game content is included. Exported models are for personal use only. Do not share them. The MeshLib package installed by pip is licensed for noncommercial, evaluation and educational use.

## Export everything

With 64-bit Python 3.13 on Windows, open a terminal in this folder and run:

```powershell
python -m pip install -r requirements.txt
python nuclear_option_stl.py "C:\Program Files (x86)\Steam\steamapps\common\Nuclear Option"
```

Use your game folder, or omit it to find Steam automatically. Look in `output` for one folder per model and pose, each 150 mm long including any overhanging blades or stores. Allow 2.2 GB for the full set. Existing model folders and shared files are skipped. For a fresh set after changing settings or updating the script, add `--output "fresh-prints"`.

For one model at a different size:

```powershell
python nuclear_option_stl.py --list
python nuclear_option_stl.py --model Revoker --scale 1:72 --output "my-prints"
```

Use `--length 180` instead of `--scale` for a 180 mm model.

## Which files to print

Choose the clean aircraft or its **(default loadout)** folder. The latter uses the game's default pylon stations, including wingtip rails. Aircraft with no external pylon stores in their default loadout only get a clean folder.

The Alkyon has swept and unswept wings, the Ibis has folded and unfolded rotors, and the Vortex has forward-flight and VTOL poses. Each pose comes clean and loaded.

- **Plain:** print `plain-left.stl` and `plain-right.stl`. The Revoker uses `plain-nose.stl` and `plain-tail.stl` instead.
- **On a stand:** print the two `display-` halves and the shared `stand.stl` in `output`. For the Revoker, use `display-nose.stl` and `display-tail.stl`. Point the nose toward the wide end of the base for a 15° climb. The stand's 4 mm peg fits a 4.5 mm socket under the model, with 0.5 mm of spare depth.
- **One piece:** use `plain.stl` or `display.stl` instead of the halves.

## Snap the halves together

The parts have been sliced in OrcaSlicer but not physically printed. Test the fit before printing a model. Print two copies of `fit-test.stl` and one `clip.stl` as oriented, without supports. Try PETG for the flexible clip. Press it halfway into one test block, then press the other block on. The clip is designed to flex and catch without glue.

If the first layer spreads into the slot, use your slicer's elephant foot compensation before adjusting the fit. If necessary, scale only the clip's width (Y) a few percent down for a looser fit or up for a tighter one.

For a model, print **two copies of `clip.stl`** and the two matching halves. Import the halves as separate objects, cut faces down. Start with a 0.4 mm nozzle and 0.2 mm layers. Use supports for overhangs, but keep the clip pockets clear. In OrcaSlicer, turn on **Don't support bridges** and check the first layers in the preview.

Start with **Normal (auto)** supports. These pairs were sliced with **Tree (auto)** instead:

- Plain and display: 25mm Rotary Cannon (460 rounds) and 30mm Rotary Cannon (1200 rounds).
- Plain only: Q-4D Hammerhead and clean VL-49 Tarantula.
- Display only: 57mm Cannon (50 rounds) and VT-7 Vagrant (default loadout).

Remove supports, seat a clip halfway into each pocket on one half, then align the other half and press near the clips. Don't force thin wings or rotors. The clips and stand stay the same size at every export scale. Use `--length` or `--scale` instead of resizing just the model in your slicer. If a model has no room for two clips, the script names it and saves flat halves for gluing. Use its one-piece STL to avoid glue.

## What it reads and writes

The script reads Steam's install path and library list for automatic detection, then Unity assets and managed DLL metadata under `NuclearOption_Data`. It writes only STL files inside the output folder, outside the game. It doesn't start the game, contact a server or need administrator rights.

## Limits

Tested with Nuclear Option 0.35.4. The script uses the highest-detail exterior, omits landing gear and closes the gear doors. It doesn't run animations, open internal bays or read player presets. The split versions of three hollow gun pods have extra material inside to hold the clips.

The script builds a skin around the triangles, keeps the largest connected outer surface and restores the requested length. `--thickness 1` sets a nominal 1 mm skin in print space. This rounds edges and can close narrow gaps. Very large models use a coarser grid. Detached details can disappear.

`--raw` exports only the original open surfaces for editing into separate `(raw)` folders, without splitting or adding a stand. Even a slicer's hole repair can leave gaps through the raw wings.
