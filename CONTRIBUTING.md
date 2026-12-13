# Contributing to stlfix

Thanks for helping! Bug reports with a sample file are the most valuable contribution.

## Reporting a problem
Open an issue using the **Repair_problem** template. Include the slicer's error message, the
`stlfix` output, `stlfix --version`, and the file if you can share it.

## Scope
stlfix does one thing: it turns a broken mesh into a valid one. Features that slicers already
handle well (orientation, supports, hollowing, bed placement, slicing) are out of scope.
If you're unsure, open an issue to discuss it before writing code.

## Making a change
1. Fork the project and create a branch.
2. Set up: `python3 -m venv .venv && .venv/bin/pip install -r requirements.txt pytest`
3. Make your change. If it fixes a bug, add a test in `tests/` that fails without it.
4. Run the tests: `.venv/bin/python -m pytest -q tests`
5. Add a line under **Unreleased** in `CHANGELOG.md`.
6. Open a merge request explaining what changed and why.

## Style
- Keep stdout to one result line per input; everything else goes to stderr through `log()`.
- Keep messages plain and friendly; many users aren't programmers.
- Don't add a dependency without a good reason.
