#!/bin/sh
# Installs the `stlfix` command for the current user (macOS or Linux).
#
#   curl -fsSL https://gitlab.com/bathiggs/stlfix/-/raw/main/install-stlfix.sh | sh
#
# or, from a checkout:  sh install-stlfix.sh
#
# Puts a private Python environment in ~/.stlfix and a small `stlfix`
# launcher in ~/.local/bin. Nothing outside your home folder is touched.
set -e
RAW="https://gitlab.com/bathiggs/stlfix/-/raw/main"
HERE="$(cd "$(dirname "$0")" && pwd)"
DEST="${STLFIX_HOME:-$HOME/.stlfix}"
BIN="$HOME/.local/bin"
PKGS="trimesh pymeshfix manifold3d scipy networkx numpy lxml scikit-image fast-simplification rtree certifi"

trap '[ $? -ne 0 ] && echo "✗ Install did not finish. Copy everything above into an issue at https://gitlab.com/bathiggs/stlfix/-/issues"' EXIT

if ! command -v python3 >/dev/null 2>&1 || ! python3 -c 'import venv' 2>/dev/null; then
  if [ "$(uname)" = "Darwin" ]; then
    echo "Python 3 isn't set up yet. A macOS window will offer to install the"
    echo "Command Line Developer Tools: click Install, wait, then run this again."
    xcode-select --install 2>/dev/null || true
  else
    echo "stlfix needs Python 3 with the venv module. Install it with your package"
    echo "manager (for example: sudo apt install python3 python3-venv), then run this again."
  fi
  exit 1
fi

echo "Setting up in $DEST (takes a minute or two)..."
rm -rf "$DEST" "$DEST-boot"
if [ -z "$FORCE_UV" ] && python3 -c 'import sys; sys.exit(sys.version_info < (3, 10))'; then
  echo "[1/3] Creating a private Python environment..."
  python3 -m venv "$DEST"
  "$DEST/bin/pip" install --quiet --disable-pip-version-check --upgrade pip
  echo "[2/3] Downloading mesh libraries (the slow part)..."
  "$DEST/bin/pip" install --disable-pip-version-check --progress-bar on $PKGS
else
  # The system Python is too old, so fetch a private, newer one with uv.
  echo "Your Python is older than 3.10, so stlfix gets its own (your system Python is untouched)."
  echo "[1/3] Getting a newer Python..."
  python3 -m venv "$DEST-boot"
  "$DEST-boot/bin/pip" install --quiet --disable-pip-version-check uv
  "$DEST-boot/bin/uv" venv --python 3.12 "$DEST"
  echo "[2/3] Downloading mesh libraries (the slow part)..."
  "$DEST-boot/bin/uv" pip install --python "$DEST/bin/python" $PKGS
  rm -rf "$DEST-boot"
fi

echo "[3/3] Installing the stlfix command..."
if [ "$(basename "$0")" = "install-stlfix.sh" ] && [ -f "$HERE/stlfix.py" ]; then
  cp "$HERE/stlfix.py" "$DEST/stlfix.py"
else
  curl -fsSL "$RAW/stlfix.py" -o "$DEST/stlfix.py"
fi
mkdir -p "$BIN"
cat > "$BIN/stlfix" <<LAUNCHER
#!/bin/sh
exec "$DEST/bin/python" -W ignore "$DEST/stlfix.py" "\$@"
LAUNCHER
chmod +x "$BIN/stlfix"

# Older versions used an alias in ~/.zshrc; remove it so the command above is used.
for rc in "$HOME/.zshrc" "$HOME/.bashrc" "$HOME/.bash_profile"; do
  if [ -f "$rc" ] && grep -q "alias stlfix=" "$rc"; then
    grep -v "alias stlfix=" "$rc" > "$rc.stlfix-tmp" && cat "$rc.stlfix-tmp" > "$rc" && rm -f "$rc.stlfix-tmp"
  fi
done

# Make sure ~/.local/bin is on PATH for future terminals.
case ":$PATH:" in
  *":$BIN:"*) ON_PATH=1 ;;
  *) ON_PATH=0 ;;
esac
if [ "$ON_PATH" = 0 ]; then
  case "$(basename "${SHELL:-sh}")" in
    zsh)  RC="$HOME/.zshrc" ;;
    bash) if [ "$(uname)" = "Darwin" ]; then RC="$HOME/.bash_profile"; else RC="$HOME/.bashrc"; fi ;;
    fish) RC="" ; mkdir -p "$HOME/.config/fish"
          grep -qs "fish_add_path $BIN" "$HOME/.config/fish/config.fish" || \
            echo "fish_add_path $BIN" >> "$HOME/.config/fish/config.fish" ;;
    *)    RC="$HOME/.profile" ;;
  esac
  if [ -n "$RC" ]; then
    grep -qs 'HOME/.local/bin' "$RC" || echo 'export PATH="$HOME/.local/bin:$PATH"' >> "$RC"
  fi
  echo "Done. Open a new terminal window, then run:  stlfix --help"
else
  echo "Done. Run:  stlfix --help"
fi
