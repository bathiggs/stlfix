#!/bin/sh
# Installs the `stlfix` command. Either run it next to stlfix.py:
#   sh install-stlfix.sh
# or straight from GitLab:
#   curl -fsSL https://gitlab.com/bathiggs/stlfix/-/raw/main/install-stlfix.sh | sh
set -e
HERE="$(cd "$(dirname "$0")" && pwd)"
DEST="$HOME/.stlfix"
if ! command -v python3 >/dev/null || ! python3 -c 'import venv' 2>/dev/null; then
  echo "Python 3 isn't set up yet. A macOS window will offer to install the"
  echo "Command Line Developer Tools: click Install, wait, then run this again."
  xcode-select --install 2>/dev/null || true
  exit 1
fi
echo "Setting up in $DEST (takes a minute or two)..."
rm -rf "$DEST" "$DEST-boot"
trap '[ $? -ne 0 ] && echo "✗ Install did not finish. Copy everything above into an issue at https://gitlab.com/bathiggs/stlfix/-/issues"' EXIT
PKGS="trimesh pymeshfix manifold3d scipy networkx numpy lxml scikit-image fast-simplification rtree certifi"
if [ -z "$FORCE_UV" ] && python3 -c 'import sys; sys.exit(sys.version_info < (3, 10))'; then
  echo "[1/3] Creating private Python environment..."
  python3 -m venv "$DEST"
  "$DEST/bin/pip" install --quiet --disable-pip-version-check --upgrade pip
  echo "[2/3] Downloading mesh libraries (the slow part)..."
  "$DEST/bin/pip" install --disable-pip-version-check --progress-bar on $PKGS
else
  # Apple's built-in Python is too old, so fetch a private, newer one with uv.
  echo "Your Mac's built-in Python is too old, so stlfix gets its own (system Python is untouched)."
  echo "[1/4] Getting the installer helper (uv)..."
  python3 -m venv "$DEST-boot"
  "$DEST-boot/bin/pip" install --quiet --disable-pip-version-check uv
  echo "[2/4] Downloading Python 3.12..."
  "$DEST-boot/bin/uv" venv --python 3.12 "$DEST"
  echo "[3/4] Downloading mesh libraries (the slow part)..."
  "$DEST-boot/bin/uv" pip install --python "$DEST/bin/python" $PKGS
  rm -rf "$DEST-boot"
fi
echo "Last step: installing the stlfix command..."
if [ "$(basename "$0")" = "install-stlfix.sh" ] && [ -f "$HERE/stlfix.py" ]; then
  cp "$HERE/stlfix.py" "$DEST/stlfix.py"
else
  curl -fsSL https://gitlab.com/bathiggs/stlfix/-/raw/main/stlfix.py -o "$DEST/stlfix.py"
fi
LINE="alias stlfix='$DEST/bin/python -W ignore $DEST/stlfix.py'"
grep -qF "$DEST/stlfix.py" "$HOME/.zshrc" 2>/dev/null || echo "$LINE" >> "$HOME/.zshrc"
echo "Done. Open a new Terminal window, then run:  stlfix ~/Downloads/yourpart.stl"
