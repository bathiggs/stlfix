# stlfix

[![tests](https://gitlab.com/bathiggs/stlfix/badges/main/pipeline.svg)](https://gitlab.com/bathiggs/stlfix/-/pipelines)
[![release](https://gitlab.com/bathiggs/stlfix/-/badges/release.svg)](https://gitlab.com/bathiggs/stlfix/-/releases)
[![license: MIT](https://img.shields.io/badge/license-MIT-blue.svg)](LICENSE)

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

## How it repairs

1. **Patch-up (exact).** Closes holes, fixes face direction, drops loose scraps, and merges
   overlapping pieces into one solid. The shape is unchanged.
2. **Rebuild (fallback).** If the mesh is too tangled to patch, it works out what is inside the
   part and wraps a fresh surface around it. The result stays within about 0.05 mm of the
   original on typical parts, well below what printers can resolve. Use `--rebuild` to force this step.

Each saved file is read back and re-checked before stlfix reports success.

## Install (macOS or Linux)

```sh
curl -fsSL https://gitlab.com/bathiggs/stlfix/-/raw/main/install-stlfix.sh | sh
```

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

### Things stlfix deliberately doesn't do

Orientation, supports, hollowing, drain holes, bed fitting and slicing belong to your slicer,
and every major slicer already does them well. stlfix just makes sure the mesh it receives is valid.

## Reporting a problem

If stlfix can't fix a file, or the result looks wrong, please
[open an issue](https://gitlab.com/bathiggs/stlfix/-/issues/new). Include the slicer's error
message and the stlfix output, and attach the file if you can share it.

## Development

Tests live in `tests/` and run on GitLab CI on every push (`.gitlab-ci.yml`). To run them locally:

```sh
~/.stlfix/bin/python -m pip install pytest
~/.stlfix/bin/python -m pytest -q tests
```

See [CHANGELOG.md](CHANGELOG.md) for what changed between versions.

## Uninstall

```sh
rm -rf ~/.stlfix ~/.local/bin/stlfix
```

## License

MIT. See `LICENSE`.
