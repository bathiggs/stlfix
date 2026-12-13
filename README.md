# stlfix

[![tests](https://gitlab.com/bathiggs/stlfix/badges/main/pipeline.svg)](https://gitlab.com/bathiggs/stlfix/-/pipelines)
[![release](https://gitlab.com/bathiggs/stlfix/-/badges/release.svg)](https://gitlab.com/bathiggs/stlfix/-/releases)
[![PyPI](https://img.shields.io/pypi/v/stlfix.svg)](https://pypi.org/project/stlfix/)
[![license: MIT](https://img.shields.io/badge/license-MIT-blue.svg)](https://gitlab.com/bathiggs/stlfix/-/blob/main/LICENSE)

Repair broken 3D-printing meshes from the command line.

`stlfix` does one thing: it takes a model that your slicer flags with errors such as
*non-manifold edges*, *reversed faces* or *open edges* and writes a clean, watertight copy.
It works with any slicer (Bambu Studio, PrusaSlicer, OrcaSlicer, Cura, Chitubox, Lychee, …)
and any printer, FDM or resin.

- Reads **STL**, **3MF** and **OBJ**. A 3MF comes back as a 3MF with everything else in it
  (plates, settings, other parts) kept.
- Fixes flipped and inside-out faces, holes, stray triangles, and overlapping parts. It also
  fixes the badly shredded meshes that cuts and booleans can leave behind.
- Keeps intentional hollows hollow.
- Never modifies the input file.

## Before and after

A 120 mm fan cover that was cut and filled in Bambu Studio. **Before**, the slicer reports
2,714 non-manifold edges, 252 open edges and reversed faces, and asks for a third-party repair tool:

![Bambu Studio showing 2714 non-manifold edges, 252 open edges and reversed faces](https://gitlab.com/bathiggs/stlfix/-/raw/main/docs/before.png)

stlfix finds the mesh too shredded to patch, so it rebuilds it:

```
$ stlfix outlet_cover.3mf
▶ outlet_cover.3mf
  Found 1 part(s) inside the 3MF.
  Before:
    open (hole) edges    1049
    non-manifold edges   2702
    watertight           False
  This mesh is too tangled to patch, so rebuilding it as one clean solid.
  ✓ Rebuilding solid (can take up to a minute) (12.4s)
  Rebuilt at 0.10 mm detail.
  After:
    open (hole) edges    0
    non-manifold edges   0
    watertight           True
fixed	outlet_cover.3mf	outlet_cover_fixed.3mf
```

**After**, no errors. Same size, screw holes intact, and the volume matches the intended
part (57,203 mm³; the broken mesh's 59,437 mm³ was inflated by overlapping slivers):

![Bambu Studio showing the repaired part with no errors](https://gitlab.com/bathiggs/stlfix/-/raw/main/docs/after.png)

(Output shortened. stlfix's own counts differ slightly from Bambu's because it first welds
duplicate points and drops zero-size slivers.)

## Why stlfix?

Plenty of tools can repair a mesh. stlfix was built for the cases where they fall short.

- **It handles 3MF properly.** Most repair tools only read STL, or they flatten a 3MF into
  bare geometry. stlfix repairs the meshes inside the 3MF and leaves everything else
  untouched: plates, print settings, filament assignments and other parts. You open the fixed
  file in your slicer and carry on.
- **It fixes meshes that other tools give up on.** Cutting a part and filling it, or running a
  mesh boolean, can leave hundreds of overlapping slivers. Patch-style repair tools stall or
  make it worse on those. stlfix notices when patching won't work and rebuilds the solid from
  what's actually inside it, staying within about 0.05 mm of the original.
- **It checks its own work.** Every saved file is read back the way a slicer reads it and
  re-checked before stlfix calls it fixed. If it can't fully fix something, it says so instead
  of quietly handing you a half-repaired file.
- **It doesn't need a particular OS or slicer.** Some slicers' built-in "fix model" only works on
  Windows or through an online service. stlfix runs locally on macOS and Linux, and its output
  works in any slicer.
- **It's a proper command-line tool.** One result line per file on stdout, progress on stderr,
  and meaningful exit codes. Fix a whole folder, use it in `find`/`xargs`, or put it in a
  script or a CI job.
- **It does one thing.** No orienting, supporting or slicing; your slicer already does those well.
  stlfix only makes sure the mesh you hand your slicer is valid.
- **It's permissively licensed all the way down.** stlfix is MIT, and every library it installs is MIT, BSD, Apache-2.0
  or MPL-2.0. Early versions used a popular repair library licensed under the AGPL, a
  copyleft license that would have passed its obligations on to anyone building stlfix into
  their own app or service. Rather than accept that, stlfix now closes holes with its own
  deliberately simple code, written from scratch without reference to that library (a fan of
  triangles across each hole), and hands anything harder to its rebuild step. You can embed it, bundle it or ship
  it without license surprises.

## How it repairs

1. **Patch-up (exact).** Closes holes, fixes face direction, drops loose scraps, and merges
   overlapping pieces into one solid. The shape is unchanged.
2. **Rebuild (fallback).** If the mesh is too tangled to patch, it works out what is inside the
   part and wraps a fresh surface around it. The result stays within about 0.05 mm of the
   original on typical parts, well below what printers can resolve. Use `--rebuild` to force this step.

Each saved file is read back and re-checked before stlfix reports success.

## Install (macOS or Linux)

If you already use [pipx](https://pipx.pypa.io) or [uv](https://docs.astral.sh/uv/), install
stlfix from [PyPI](https://pypi.org/project/stlfix/):

```sh
pipx install stlfix        # or: uv tool install stlfix
```

Update later with `pipx upgrade stlfix` (or `uv tool upgrade stlfix`). Plain `pip install stlfix`
works inside a virtual environment; on many Macs and Linux systems pip refuses to install into
the system Python, which is why pipx or uv is the easy route.

Not a Python user? The one-line installer sets everything up for you, including Python if needed:

```sh
curl -fsSL https://gitlab.com/bathiggs/stlfix/-/raw/main/install-stlfix.sh | sh
```

(Prefer to read an install script before running it? It's [install-stlfix.sh](https://gitlab.com/bathiggs/stlfix/-/blob/main/install-stlfix.sh),
about 80 lines of plain shell.)

This creates a private Python environment in `~/.stlfix` (your system Python is untouched) and a
`stlfix` command in `~/.local/bin`, which is added to your `PATH` if needed. Open a new terminal
afterwards. On macOS, if you're asked to install the command line developer tools, click Install
and run the line again. On Linux you need `python3` with `venv` (e.g. `sudo apt install python3-venv`).

Windows isn't supported directly; it should work under WSL.

## Usage

```
stlfix [options] FILE|FOLDER ...
```

```sh
stlfix part.stl              # writes part_fixed.stl
stlfix part.3mf              # writes part_fixed.3mf
stlfix ~/models              # every .stl/.3mf/.obj in the folder
stlfix -o clean.stl part.stl # choose the output name
stlfix --check ~/models      # report only, write nothing
```

| Option | |
|---|---|
| `-c`, `--check` | report problems only; write nothing |
| `-o`, `--output F` | output file (single input only) |
| `-q`, `--quiet` | no progress or details, only result lines and errors |
| `--stl` | from a 3MF, write a plain STL instead |
| `--rebuild` | skip the patch-up and rebuild as one solid |
| `--update` | replace stlfix with the newest version from this repo |
| `--version`, `-h`/`--help` | |

### Output and exit status

Progress and details go to **stderr**. Each input gets one tab-separated line on **stdout**:

```
STATUS	INPUT	OUTPUT
```

`STATUS` is `clean`, `fixed`, `broken` (with `--check`), `partial`, `failed` or `missing`.
`OUTPUT` is the file written, or `-`.

Exit status: `0` if everything is clean or fixed, `1` if anything is still broken, failed or
missing, and `2` for usage errors. That makes it easy to script:

```sh
stlfix -q --check ~/Downloads | grep -v '^clean'   # which downloads need repair?
find . -name '*.stl' -exec stlfix -q {} +          # fix a whole tree
```

### How it compares

| | stlfix | ADMesh | MeshLab / Blender / Meshmixer | Slicer's built-in repair |
|---|---|---|---|---|
| Command line, scriptable | ✓ | ✓ | – (GUI) | – |
| STL / OBJ | ✓ | STL only | ✓ | ✓ |
| Repairs 3MF in place, keeps plates & settings | ✓ | – | – | – |
| Untangles shredded meshes from cuts/booleans | ✓ (rebuild) | – | manual | varies; some are Windows-only |
| Keeps intentional hollows | ✓ | – | manual | varies |

### Known limitations

- **The rebuild step trades a little sharpness for reliability.** Edges soften by about half the
  rebuild's detail size. That's about 0.05 mm on typical parts and grows on very large ones
  (stlfix prints the detail size it used). Features thinner than that size can disappear.
- **The rebuild step is heavier.** It can take up to a minute, use a few GB of memory on large or
  complex parts, and produce more triangles (and a bigger file) than the original.
- **Big holes are patched flat.** Holes are closed with a simple fan of triangles, which suits
  the usual missing-triangle holes. A large hole in a curved surface gets a flat patch, not a
  smooth one.
- **Parts that touch only along an edge or a point** can't be made fully valid, because that
  contact is non-manifold by nature. stlfix tells you when this happens; overlap them slightly
  (0.1 mm or more) in your CAD program or slicer.
- **In 3MF files, only the mesh is replaced.** Painted colors, seams or supports on a
  *repaired* part are reset (parts that were already clean keep theirs). Other 3MF extensions
  such as textures or per-triangle materials aren't preserved on repaired parts either.
- **OBJ textures and materials are dropped**, since the output is an STL.
- **Units are taken as millimetres**, which is what nearly all slicers assume.
- **Platforms:** tested on macOS and Linux. Windows should work under WSL but
  isn't tested.

Found another one? [Open an issue](https://gitlab.com/bathiggs/stlfix/-/issues/new).

### Things stlfix deliberately doesn't do

Orientation, supports, hollowing, drain holes, bed fitting and slicing belong to your slicer,
and every major slicer already does them well. stlfix just makes sure the mesh it receives is valid.

## Reporting a problem

If stlfix can't fix a file, or the result looks wrong, please
[open an issue](https://gitlab.com/bathiggs/stlfix/-/issues/new). Include the slicer's error
message and the stlfix output, and attach the file if you can share it.

stlfix lives on [GitLab](https://gitlab.com/bathiggs/stlfix). The
[GitHub copy](https://github.com/bathiggs/stlfix) is a read-only mirror, so please file issues on GitLab.

## Privacy

stlfix works entirely on your computer. It never uploads your models. The only time it goes
online is `--update`, which downloads the newest `stlfix.py` from this repository
(if you installed with pipx, uv or pip, that tool handles updates instead).

## Development

Tests live in `tests/` and run on GitLab CI on every push (`.gitlab-ci.yml`). To run them locally:

```sh
~/.stlfix/bin/python -m pip install pytest
~/.stlfix/bin/python -m pytest -q tests
```

Dependency versions are pinned in `requirements.txt`, and the installer and CI both use it.
See [CONTRIBUTING.md](https://gitlab.com/bathiggs/stlfix/-/blob/main/CONTRIBUTING.md) to propose a change and [CHANGELOG.md](https://gitlab.com/bathiggs/stlfix/-/blob/main/CHANGELOG.md)
for what changed between versions.

## Uninstall

```sh
pipx uninstall stlfix                      # if you used pipx (or: uv tool uninstall stlfix)
rm -rf ~/.stlfix ~/.local/bin/stlfix       # if you used the one-line installer
```

## Credits

stlfix was designed and is maintained by bathiggs, and written with the help of
[Claude](https://claude.ai) (Anthropic) as a coding assistant. Every change is checked by the
automated test suite before release.

It stands on the shoulders of these libraries:
[trimesh](https://trimesh.org) (MIT),
[Manifold](https://github.com/elalish/manifold) (Apache-2.0),
[scikit-image](https://scikit-image.org) (BSD),
[fast-simplification](https://github.com/pyvista/fast-simplification) (MIT),
NumPy, SciPy, lxml, Rtree and NetworkX.

## License

MIT. See `LICENSE`. All of stlfix's dependencies use permissive licenses
(MIT, BSD, Apache-2.0, and MPL-2.0 for the certificate bundle).
