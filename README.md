# stlfix

A small command-line tool that repairs 3D-printing models that slicers like Bambu Studio flag
("non-manifold edges", "reversed faces", holes) and points out printing problems.

Fixes non-manifold edges, reversed (flipped) faces, inside-out parts and small holes,
removes stray loose triangles, and merges overlapping pieces (like a filler cube) into one clean solid.
Your original file is never changed; you get `name_fixed.stl` next to it.
Reads `.stl`, `.3mf` and `.obj`. A 3MF comes back as a 3MF (`name_fixed.3mf`) with your
plates, print settings and filament choices kept. Add `--stl` if you want a plain STL instead.

It first tries an exact patch-up. If the mesh is too tangled for that (common after
a cut plus a Mesh Boolean), it rebuilds the part as one clean solid. The rebuilt
part stays within about 0.05 mm of the original. Add `--rebuild` to go straight to that step.

## Install (macOS)
Paste this into Terminal:
```
curl -fsSL https://gitlab.com/bathiggs/stlfix/-/raw/main/install-stlfix.sh | sh
```
If macOS pops up "install command line developer tools", click Install, wait, then paste the line again.
When it finishes, open a new Terminal window (or run `source ~/.zshrc`).

Everything lives in `~/.stlfix` (its own private Python, so your system Python isn't touched),
plus one `alias stlfix=` line in `~/.zshrc`.

Later, `stlfix --update` gets the newest version.

## Use
```
stlfix ~/Downloads/vent.stl              fix one file
stlfix ~/Downloads/vent.3mf              fix inside a 3MF (plates and settings kept)
stlfix ~/Downloads/models                fix every .stl/.3mf/.obj in a folder
stlfix --check ~/Downloads/models        just report, don't write anything
stlfix --resin ~/Downloads/mini.stl      resin checks for the Photon
stlfix --resin --hollow 2 --orient mini.stl   hollow to 2 mm walls, add drain holes, best tilt
stlfix --update                          get the newest version
stlfix --help                            all options
```
Tip: type `stlfix `, then drag a file or folder from Finder into the Terminal window.

What it tells you:
- **Before / After**: the mesh problems found and whether they're gone. ✓ means clean.
- **Printability notes**: the part is too big for the bed (X1C, or the Photon with `--resin`),
  or has walls thinner than the printer handles well (0.8 mm FDM, 0.4 mm resin), with where the thinnest spot is.
- **Resin mode** also finds sealed hollows that would trap liquid resin, and suggests where to put
  a drain hole and a vent hole.
- With several files, a summary table at the end.

Extras:
- **`--hollow 2`** hollows a solid part to 2 mm walls (any thickness from 0.5 to 20) and drills
  a 3 mm drain hole at the bottom of each hollow and a vent hole at the top. It tells you how much
  resin that saves. Meant for resin printing; FDM slicers already use infill.
- **`--orient`** tries 500 rotations and picks the one that needs the least support. FDM favours
  laying big flat faces on the bed. With `--resin` it favours a tilt that avoids big flat layers (suction).
  For STLs the rotation is applied to the saved file. For 3MFs it prints the angles to type into your slicer.

Files that are already clean are left alone, with no `_fixed` copy written.

## Development
Tests live in `tests/` and run automatically on GitLab on every push (see `.gitlab-ci.yml`).
To run them yourself: `~/.stlfix/bin/python -m pip install pytest && ~/.stlfix/bin/python -m pytest -q tests`

## Uninstall
`rm -rf ~/.stlfix` and delete the `alias stlfix=` line from `~/.zshrc`.

## Requirements
macOS (or Linux) with Python 3 and an internet connection for the first install. The installer sets up its own private copy of everything it needs
in `~/.stlfix`, so it doesn't touch your system Python.

## License
MIT. See `LICENSE`.
