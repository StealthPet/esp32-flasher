"""
Build a standalone ESP32 Flasher for the OS you run this on (no Python needed on the target computer).

    python build.py

  Windows -> dist/ESP32-Flasher-Windows.zip   (ESP32 Flasher/ESP32 Flasher.exe inside)
  macOS   -> dist/ESP32-Flasher-macOS.zip     (ESP32 Flasher.app inside; Apple Silicon or Intel = the Mac you build on)
  Linux   -> dist/ESP32-Flasher-Linux.tar.gz  (run ./ESP32\\ Flasher, or ./install-shortcut.sh for the app menu)

PyInstaller can't cross-compile, so each OS is built on that OS (GitHub Actions does all three:
see .github/workflows/build.yml).
"""
import os
import platform
import shutil
import subprocess
import sys
import tarfile
from pathlib import Path

HERE = Path(__file__).resolve().parent
NAME = "ESP32 Flasher"
SYSTEM = platform.system()


def run(cmd):
    print("+", " ".join(str(c) for c in cmd), flush=True)
    subprocess.run(cmd, check=True, cwd=HERE)


def main():
    sep = os.pathsep
    cmd = [sys.executable, "-m", "PyInstaller", "--noconfirm", "--clean", "--onedir", "--windowed",
           "--name", NAME,
           "--collect-all", "esptool", "--collect-all", "mpremote",
           "--hidden-import", "serial.tools.list_ports",
           "--hidden-import", "projects", "--hidden-import", "ota", "--hidden-import", "improv",
           "--hidden-import", "firmware_sources", "--hidden-import", "usbdrivers", "--hidden-import", "flashview", "--hidden-import", "espnowkeys", "--hidden-import", "screens",
           "--add-data", f"ui{sep}ui", "--add-data", f"catalog.json{sep}.", "--add-data", f"examples{sep}examples"]
    if SYSTEM == "Windows":
        cmd += ["--icon", "ui/app.ico"]
    elif SYSTEM == "Darwin":
        cmd += ["--icon", "ui/app.icns", "--osx-bundle-identifier", "io.github.stealthpet.esp32flasher"]
    else:  # Linux: the packaged app uses Qt for its window (self-contained, no WebKitGTK needed)
        cmd += ["--hidden-import", "webview.platforms.qt", "--hidden-import", "qtpy"]
    run(cmd + ["app.py"])

    dist = HERE / "dist"
    if SYSTEM == "Windows":
        out = shutil.make_archive(str(dist / "ESP32-Flasher-Windows"), "zip", dist, NAME)
    elif SYSTEM == "Darwin":
        out = dist / "ESP32-Flasher-macOS.zip"
        out.unlink(missing_ok=True)
        # ditto keeps the .app's symlinks and permissions intact
        run(["ditto", "-c", "-k", "--sequesterRsrc", "--keepParent", str(dist / f"{NAME}.app"), str(out)])
    else:
        app_dir = dist / NAME
        shutil.copy2(HERE / "ui" / "app.png", app_dir / "esp32-flasher.png")
        script = app_dir / "install-shortcut.sh"
        script.write_text("""#!/usr/bin/env bash
# Adds ESP32 Flasher to your app menu.
here="$(cd "$(dirname "$0")" && pwd)"
apps="${XDG_DATA_HOME:-$HOME/.local/share}/applications"; mkdir -p "$apps"
cat > "$apps/esp32-flasher.desktop" <<EOF
[Desktop Entry]
Type=Application
Name=ESP32 Flasher
Comment=Flash firmware, Arduino sketches and MicroPython to ESP32 boards
Exec="$here/ESP32 Flasher"
Icon=$here/esp32-flasher.png
Terminal=false
Categories=Development;Electronics;
EOF
echo "Added ESP32 Flasher to your app menu."
""", newline="\n")
        script.chmod(0o755)
        out = dist / "ESP32-Flasher-Linux.tar.gz"
        with tarfile.open(out, "w:gz") as t:
            t.add(app_dir, arcname="ESP32-Flasher")
    print(f"\nDone: {out}")


if __name__ == "__main__":
    main()
