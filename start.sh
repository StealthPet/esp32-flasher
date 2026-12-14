#!/usr/bin/env bash
# ESP32 Flasher launcher for macOS and Linux.
#   ./start.sh                     run the app (first run sets up a private Python environment in .venv)
#   ./start.sh --install-shortcut  Linux: add ESP32 Flasher to your app menu
#   ./start.sh --self-test         check everything works without opening a window
set -euo pipefail
cd "$(dirname "$0")"
HERE="$(pwd)"
VENV="$HERE/.venv"
OS="$(uname -s)"

say()  { printf '\033[1;35m▸\033[0m %s\n' "$*" >&2; }
fail() { printf '\033[1;31m✗ %s\033[0m\n' "$*" >&2; exit 1; }

# --- find Python 3.10+ ------------------------------------------------------------
PY=""
for c in "${PYTHON:-}" python3.13 python3.12 python3.11 python3.10 python3 python; do
  [ -n "$c" ] || continue
  if command -v "$c" >/dev/null 2>&1 && "$c" -c 'import sys; sys.exit(sys.version_info < (3, 10))' 2>/dev/null; then
    PY="$(command -v "$c")"; break
  fi
done
if [ -z "$PY" ]; then
  if [ "$OS" = "Darwin" ]; then
    fail "Python 3.10 or newer is needed. Get it from https://www.python.org/downloads/macos/ (or: brew install python)"
  else
    fail "Python 3.10 or newer is needed. Ubuntu/Debian: sudo apt install python3 python3-venv   Fedora: sudo dnf install python3   Arch: sudo pacman -S python"
  fi
fi

# --- Linux: menu shortcut ---------------------------------------------------------
if [ "${1:-}" = "--install-shortcut" ]; then
  [ "$OS" = "Linux" ] || fail "--install-shortcut is for Linux. On macOS, double-click 'Start ESP32 Flasher.command' or use the .app from Releases."
  apps="${XDG_DATA_HOME:-$HOME/.local/share}/applications"
  mkdir -p "$apps"
  cat > "$apps/esp32-flasher.desktop" <<EOF
[Desktop Entry]
Type=Application
Name=ESP32 Flasher
Comment=Flash firmware and Arduino sketches to ESP32 boards
Exec="$HERE/start.sh"
Icon=$HERE/ui/app.png
Terminal=false
Categories=Development;Electronics;
Keywords=esp32;arduino;micropython;tasmota;flash;
StartupWMClass=ESP32 Flasher
EOF
  chmod +x "$apps/esp32-flasher.desktop"
  command -v update-desktop-database >/dev/null && update-desktop-database "$apps" >/dev/null 2>&1 || true
  say "Added 'ESP32 Flasher' to your app menu."
  exit 0
fi

# --- first run: private environment -------------------------------------------------
gtk_ok() {  # can the system Python show a WebKitGTK window?
  "$PY" - <<'EOF' 2>/dev/null
import gi
gi.require_version("Gtk", "3.0")
try:
    gi.require_version("WebKit2", "4.1")
except ValueError:
    gi.require_version("WebKit2", "4.0")
from gi.repository import Gtk, WebKit2
EOF
}

if [ ! -x "$VENV/bin/python" ] || [ ! -f "$VENV/.ready" ]; then
  say "First run: setting up ESP32 Flasher (one time, needs internet)..."
  rm -rf "$VENV"
  extra=()
  if [ "$OS" = "Linux" ]; then
    if gtk_ok; then
      say "Using your system's WebKitGTK for the window."
      "$PY" -m venv --system-site-packages "$VENV" >/dev/null 2>&1 || true
    else
      say "WebKitGTK not found, so the window will use Qt (bigger download, about 150 MB)."
      say "Tip: on Ubuntu/Debian, 'sudo apt install python3-gi gir1.2-webkit2-4.1' makes this lighter."
      "$PY" -m venv "$VENV" >/dev/null 2>&1 || true
      extra=("pywebview[qt]")
    fi
  else
    "$PY" -m venv "$VENV" >/dev/null 2>&1 || true
  fi
  if [ ! -x "$VENV/bin/python" ] || ! "$VENV/bin/python" -m pip --version >/dev/null 2>&1; then
    rm -rf "$VENV"
    ver="$("$PY" -c 'import sys; print(f"{sys.version_info[0]}.{sys.version_info[1]}")')"
    fail "Couldn't create a Python environment. Ubuntu/Debian: sudo apt install python${ver}-venv   (or python3-venv), then run ./start.sh again."
  fi
  "$VENV/bin/python" -m pip install --upgrade pip --quiet --disable-pip-version-check
  "$VENV/bin/python" -m pip install -r requirements.txt ${extra[@]+"${extra[@]}"} --quiet --disable-pip-version-check \
    || { rm -rf "$VENV"; fail "Installing the Python packages failed (see above). Check your internet connection and try again."; }
  touch "$VENV/.ready"
  say "Setup done."
fi

# --- Linux: serial port permission (one-time hint) ------------------------------------
if [ "$OS" = "Linux" ] && [ "$(id -u)" != "0" ]; then
  grp=""
  for g in dialout uucp; do getent group "$g" >/dev/null 2>&1 && { grp="$g"; break; }; done
  if [ -n "$grp" ] && ! id -nG | tr ' ' '\n' | grep -qx "$grp"; then
    say "Heads-up: to flash boards your user must be in the '$grp' group. Run once:"
    say "    sudo usermod -aG $grp \$USER    (then log out and back in)"
  fi
fi

exec "$VENV/bin/python" app.py "$@"
