# Changelog

All notable changes to stlfix are listed here. The format follows
[Keep a Changelog](https://keepachangelog.com/en/1.1.0/), and versions follow
[Semantic Versioning](https://semver.org/).

## [Unreleased]

## [2.2.1] - 2026-12-13

### Added
- PyPI releases now carry signed provenance (PyPI attestations), so anyone can check that a
  download was built by this project's GitLab pipeline from a specific commit.
- README: a note that the GitHub repository is a read-only mirror.

## [2.2.0] - 2026-12-13

### Added
- stlfix is now on PyPI: `pipx install stlfix` or `uv tool install stlfix`.
- Pushing a version tag publishes to PyPI automatically from GitLab CI (Trusted Publishing,
  no stored passwords or tokens). CI also builds and checks the package on every push.
- README: a "Known limitations" section.
- README: a before/after example with Bambu Studio screenshots.

### Changed
- `stlfix --update` explains how to upgrade when stlfix was installed with pipx, uv or pip.

## [2.1.0] - 2026-12-13

### Added
- README: a "Why stlfix?" section (including why it avoids copyleft dependencies), status
  badges, credits (including that stlfix is written with Claude's help) and a privacy note.
- `requirements.txt` with tested, pinned dependency versions, used by the installer and CI.
- `CONTRIBUTING.md`.

### Changed
- Dropped the PyMeshFix dependency (AGPL-3.0). stlfix now closes holes with its own code,
  so stlfix and all its dependencies are under permissive licenses. Holes too odd-shaped to
  patch go to the rebuild step.
- The rebuild step now straightens out flipped faces first, so it gives the right result on
  meshes with mixed-up face directions.

## [2.0.1] - 2026-12-13

### Removed
- The installer no longer edits shell startup files to remove the alias that 1.x versions
  created. If you installed 1.x, delete the `alias stlfix=` line from `~/.zshrc` yourself.

### Added
- README: a "How it compares" table and a "Reporting a problem" section.
- An issue template for repair problems.

## [2.0.0] - 2026-12-13

stlfix now focuses on one job: repairing meshes, for any slicer and any printer.

### Removed
- `--hollow` and `--orient`. Hollowing, drain holes and orientation are built into
  Chitubox, Lychee, Bambu Studio, PrusaSlicer and OrcaSlicer.
- `--resin` and the printability notes (bed size, thin walls, trapped-resin hints). These
  were tied to specific printers, and slicers already check them.

### Added
- `-o`/`--output` to choose the output file.
- `-q`/`--quiet` for scripts.
- Short options `-c` (`--check`) and `-h` (`--help`).
- One tab-separated result line per input on stdout (`STATUS INPUT OUTPUT`). Progress and
  details now go to stderr.
- Documented exit codes: 0 all good, 1 something still broken, 2 usage error.

### Changed
- The installer now works on macOS and Linux with zsh, bash, fish or sh. It installs a real
  `stlfix` command in `~/.local/bin` instead of a shell alias, so it also works from scripts,
  `find -exec` and `xargs`.
- The progress spinner only appears in an interactive terminal.

## [1.2.0] - 2026-12-13

### Added
- `--hollow` and `--orient` (removed again in 2.0.0).
- A test suite (`tests/`) and GitLab CI that runs it on every push.

## [1.1.0] - 2026-12-13

First public release.

### Added
- Repair of STL, 3MF and OBJ files: flipped faces, holes, stray triangles, overlapping parts,
  and a rebuild fallback for shredded meshes.
- 3MF files are repaired in place, keeping plates and settings.
- `--check`, folder mode, `--stl`, `--rebuild` and `--update`.
