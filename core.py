"""
ESP32 Flasher backend.

Everything that is not UI lives here: serial-port watching, chip identification,
the firmware/library catalog, downloads, Arduino sketch compilation and flashing.
The UI talks to this through the Controller class and receives updates as events.
"""
from __future__ import annotations

import json
import os
import platform
import queue
import re
import shutil
import subprocess
import sys
import tarfile
import threading
import time
import urllib.request
import zipfile
from pathlib import Path

import serial
import serial.tools.list_ports

import boardinfo
import importer

# --------------------------------------------------------------------------- paths

FROZEN = getattr(sys, "frozen", False)
IS_MAC = sys.platform == "darwin"
IS_LINUX = sys.platform.startswith("linux")


def _user_data_dir() -> Path:
    """Per-user writable folder: used by the packaged Mac/Linux apps (their bundle is read-only)."""
    if os.name == "nt":
        return Path(os.environ.get("LOCALAPPDATA") or Path.home() / "AppData" / "Local") / "ESP32 Flasher"
    if IS_MAC:
        return Path.home() / "Library" / "Application Support" / "ESP32 Flasher"
    return Path(os.environ.get("XDG_DATA_HOME") or Path.home() / ".local" / "share") / "esp32-flasher"


def _writable(folder: Path) -> bool:
    try:
        folder.mkdir(parents=True, exist_ok=True)
        probe = folder / ".write-test"
        probe.write_text("ok")
        probe.unlink()
        return True
    except OSError:
        return False


def _app_dir() -> Path:
    """Writable folder for library, downloads, tools and settings.
    From source: the project folder. Windows .exe: next to the exe (portable), unless that's
    read-only (e.g. Program Files). Mac .app / Linux build: the per-user data folder."""
    if os.environ.get("ESP32_FLASHER_HOME"):
        return Path(os.environ["ESP32_FLASHER_HOME"]).expanduser().resolve()
    if not FROZEN:
        here = Path(__file__).resolve().parent
        return here if _writable(here) else _user_data_dir()
    if os.name == "nt":
        here = Path(sys.executable).resolve().parent
        if _writable(here):
            return here
    return _user_data_dir()


APP_DIR = _app_dir()
# Read-only bundled resources (ui/, catalog.json, bundled sketches). Same as APP_DIR unless frozen.
RES_DIR = Path(getattr(sys, "_MEIPASS", None) or (Path(sys.executable).resolve().parent if FROZEN
                                                    else Path(__file__).resolve().parent))

# Your uploads (never part of the git repo - library/ is in .gitignore).
LIB_DIR = APP_DIR / "library"
# Examples that ship with the app (sketches/, micropython/), read-only.
BUNDLED_LIB_DIR = RES_DIR / "examples"
DOWNLOAD_DIR = APP_DIR / "downloads"
TOOLS_DIR = APP_DIR / "tools"
BUILD_DIR = APP_DIR / "cache" / "sketch-builds"
SETTINGS_FILE = APP_DIR / "settings.json"
CATALOG_FILE = RES_DIR / "catalog.json"

USER_AGENT = "ESP32-Flasher/1.0"
ESP32_BOARD_INDEX = "https://espressif.github.io/arduino-esp32/package_esp32_index.json"

# --------------------------------------------------------------------------- chip facts

CHIP_LABELS = {
    "esp32": "ESP32", "esp32s2": "ESP32-S2", "esp32s3": "ESP32-S3", "esp32c2": "ESP32-C2",
    "esp32c3": "ESP32-C3", "esp32c5": "ESP32-C5", "esp32c6": "ESP32-C6", "esp32h2": "ESP32-H2",
    "esp32p4": "ESP32-P4", "esp32c61": "ESP32-C61", "esp8266": "ESP8266",
}
ARDUINO_FQBN = {
    "esp32": "esp32:esp32:esp32", "esp32s2": "esp32:esp32:esp32s2", "esp32s3": "esp32:esp32:esp32s3",
    "esp32c3": "esp32:esp32:esp32c3", "esp32c5": "esp32:esp32:esp32c5", "esp32c6": "esp32:esp32:esp32c6",
    "esp32h2": "esp32:esp32:esp32h2", "esp32p4": "esp32:esp32:esp32p4",
}
# Chips whose native USB can carry Serial (needs CDCOnBoot when the board has no UART bridge).
NATIVE_USB_CHIPS = {"esp32s2", "esp32s3", "esp32c3", "esp32c5", "esp32c6", "esp32h2", "esp32p4"}
BOOTLOADER_OFFSET = {"esp32": 0x1000, "esp32s2": 0x1000, "esp32c5": 0x2000, "esp32p4": 0x2000}

# USB vendor IDs of the USB-serial bridges found on ESP32 boards.
USB_BRIDGES = {
    0x10C4: "CP210x", 0x1A86: "CH340 / CH9102", 0x0403: "FTDI",
    0x303A: "Espressif native USB", 0x067B: "PL2303",
}


def chip_key(text: str) -> str:
    """'ESP32-S3' -> 'esp32s3', 'ESP8266EX' -> 'esp8266'."""
    key = re.sub(r"[^a-z0-9]", "", text.lower())
    return "esp8266" if key.startswith("esp8266") else key


# --------------------------------------------------------------------------- esptool plumbing

def _esptool_major() -> int:
    try:
        from importlib.metadata import version
        return int(version("esptool").split(".")[0])
    except Exception:
        return 4


ESPTOOL_V5 = _esptool_major() >= 5


def _c(name: str) -> str:
    """esptool v5 uses dashed command/option values, v4 used underscores."""
    return name if ESPTOOL_V5 else name.replace("-", "_")


def esptool_cmd(args: list[str]) -> list[str]:
    if FROZEN:  # the exe re-launches itself in esptool mode (see app.py)
        return [sys.executable, "--run-esptool", *args]
    return [sys.executable, "-u", "-m", "esptool", *args]


def mpremote_cmd(args: list[str]) -> list[str]:
    """mpremote copies files onto a board running MicroPython."""
    if FROZEN:  # the packaged app re-launches itself in mpremote mode (see app.py)
        return [sys.executable, "--run-mpremote", *args]
    return [sys.executable, "-u", "-m", "mpremote", *args]


def mpremote_available() -> bool:
    if FROZEN:
        return True
    try:
        import importlib.util
        return importlib.util.find_spec("mpremote") is not None
    except Exception:
        return False


ANSI_RE = re.compile(r"\x1b\[[0-9;?]*[ -/]*[@-~]")
_NO_WINDOW = 0x08000000 if os.name == "nt" else 0  # CREATE_NO_WINDOW


def run_process(cmd: list[str], on_line, cancel: threading.Event | None = None, cwd=None,
                timeout: float | None = None) -> int:
    """Run a process, calling on_line(text) for every line (\\r or \\n terminated).
    With a timeout the process is killed after that many seconds (returns a non-zero code)."""
    env = dict(os.environ, PYTHONUNBUFFERED="1", PYTHONIOENCODING="utf-8", NO_COLOR="1", TERM="dumb")
    proc = subprocess.Popen(
        cmd, stdout=subprocess.PIPE, stderr=subprocess.STDOUT, stdin=subprocess.DEVNULL,
        cwd=cwd, env=env, creationflags=_NO_WINDOW,
    )
    timer = threading.Timer(timeout, proc.kill) if timeout else None
    if timer:
        timer.daemon = True
        timer.start()
    try:
        return _pump(proc, on_line, cancel)
    finally:
        if timer:
            timer.cancel()


def _pump(proc, on_line, cancel) -> int:
    buf = b""
    while True:
        if cancel is not None and cancel.is_set():
            proc.kill()
            proc.wait()
            raise JobCancelled()
        chunk = proc.stdout.read1(4096)
        if not chunk:
            break
        buf += chunk
        parts = re.split(rb"[\r\n]", buf)
        buf = parts.pop()
        for p in parts:
            line = ANSI_RE.sub("", p.decode("utf-8", "replace")).rstrip()
            if line:
                on_line(line)
    if buf.strip():
        on_line(ANSI_RE.sub("", buf.decode("utf-8", "replace")).rstrip())
    return proc.wait()


class JobCancelled(Exception):
    pass


class JobError(Exception):
    def __init__(self, message: str, hint: str = ""):
        super().__init__(message)
        self.hint = hint


def esptool_hint(output: str) -> str:
    o = output.lower()
    if "failed to connect" in o or "no serial data received" in o or "wrong boot mode" in o:
        return ("The board didn't enter download mode. Hold the BOOT button, press Upload, "
                "and let go once you see 'Connecting...'. Also try a different USB cable (some are charge-only).")
    if IS_LINUX and ("permission denied" in o or "errno 13" in o):
        return serial_permission_hint()
    if ("could not open port" in o or "access is denied" in o or "permissionerror" in o or "port is busy" in o
            or "resource busy" in o or "errno 16" in o):
        others = "PuTTY" if os.name == "nt" else "screen, minicom"
        extra = (" On Linux, ModemManager can grab new boards for a few seconds after you plug them in. "
                 "Wait a moment and try again.") if IS_LINUX else ""
        return (f"Couldn't open the port. Close Arduino IDE, {others} or any other serial monitor using this board, "
                "or unplug it and plug it back in." + extra)
    if "chip stopped responding" in o or "timed out" in o or "invalid head of packet" in o:
        return "The connection dropped mid-transfer. Pick a lower baud rate (e.g. 115200) and try again."
    if "wrong --chip" in o or "this chip is" in o:
        return "This firmware was built for a different chip than the one connected."
    return ""


def serial_group(device: str = "") -> str:
    """The group that owns serial ports on this Linux system (dialout on Debian/Ubuntu, uucp on Arch)."""
    try:
        import grp
        if device and os.path.exists(device):
            return grp.getgrgid(os.stat(device).st_gid).gr_name
        for name in ("dialout", "uucp"):
            try:
                grp.getgrnam(name)
                return name
            except KeyError:
                pass
    except Exception:
        pass
    return "dialout"


def serial_permission_hint(device: str = "") -> str:
    g = serial_group(device)
    return (f"Your user isn't allowed to use serial ports yet. Run:  sudo usermod -aG {g} $USER  "
            "then log out and back in (or restart). You only need to do this once.")


def port_accessible(device: str) -> bool:
    if os.name == "nt" or not os.path.exists(device):
        return True
    return os.access(device, os.R_OK | os.W_OK)


# macOS lists a few serial ports that are never a board.
_IGNORED_PORT_WORDS = ("bluetooth-incoming-port", "debug-console", "wlan-debug")

def mpremote_hint(output: str) -> str:
    o = output.lower()
    if "no space" in o or "enospc" in o or "errno 28" in o:
        return "The board's filesystem is full. Remove some files (e.g. with Thonny) or wipe the board."
    if "could not enter raw repl" in o or "failed to access" in o or "could not open" in o:
        return ("The board didn't answer. Close Thonny or any other program using the port, "
                "unplug the board, plug it back in and try again.")
    if IS_LINUX and ("permission denied" in o or "errno 13" in o):
        return serial_permission_hint()
    return "See the log for details. Unplugging the board and trying again often helps."


# --------------------------------------------------------------------------- http

def http_get_text(url: str, timeout=20) -> str:
    req = urllib.request.Request(url, headers={"User-Agent": USER_AGENT})
    with urllib.request.urlopen(req, timeout=timeout) as r:
        return r.read().decode("utf-8", "replace")


def http_download(url: str, dest: Path, on_progress=None, cancel: threading.Event | None = None,
                  attempts: int = 5):
    """Download to dest. Connections that drop early are resumed (HTTP Range) and the final size
    is checked against what the server announced, so a truncated file is never kept."""
    dest.parent.mkdir(parents=True, exist_ok=True)
    tmp = dest.with_suffix(dest.suffix + ".part")
    tmp.unlink(missing_ok=True)
    done, total = 0, 0
    last_error: Exception | None = None
    for attempt in range(attempts):
        headers = {"User-Agent": USER_AGENT}
        if done:
            headers["Range"] = f"bytes={done}-"
        try:
            with urllib.request.urlopen(urllib.request.Request(url, headers=headers), timeout=30) as r:
                if done and r.status != 206:      # server ignored Range: start over
                    done = 0
                if r.status == 206:
                    m = re.search(r"/(\d+)", r.headers.get("Content-Range", ""))
                    total = int(m.group(1)) if m else total
                else:
                    total = int(r.headers.get("Content-Length") or 0)
                with open(tmp, "ab" if done else "wb") as f:
                    while True:
                        if cancel is not None and cancel.is_set():
                            f.close()
                            tmp.unlink(missing_ok=True)
                            raise JobCancelled()
                        chunk = r.read(65536)
                        if not chunk:
                            break
                        f.write(chunk)
                        done += len(chunk)
                        if on_progress:
                            on_progress(done, total)
        except JobCancelled:
            raise
        except Exception as e:  # dropped connection, timeout, IncompleteRead...
            last_error = e
        if done and (not total or done >= total):
            os.replace(tmp, dest)
            return
        time.sleep(min(2 * (attempt + 1), 6))
    tmp.unlink(missing_ok=True)
    got = f"{done / 1e6:.1f} of {total / 1e6:.1f} MB" if total else f"{done / 1e6:.1f} MB"
    raise JobError(f"Download kept failing ({got}): {last_error or 'connection closed early'}",
                   "Check your internet connection and try again.")


# --------------------------------------------------------------------------- events

class Events:
    def __init__(self):
        self.q: queue.Queue = queue.Queue()

    def emit(self, type_: str, **data):
        data["type"] = type_
        self.q.put(data)

    def drain(self, limit=400) -> list[dict]:
        out = []
        try:
            while len(out) < limit:
                out.append(self.q.get_nowait())
        except queue.Empty:
            pass
        return out


# --------------------------------------------------------------------------- settings

DEFAULT_SETTINGS = {
    "baud": 460800,
    "auto_identify": True,
    "auto_monitor": True,
    "monitor_baud": 115200,
    "erase_default": None,   # None = follow each firmware's recommendation
    "sketch_options": {},    # remembered non-secret sketch option values per package
}


def load_settings() -> dict:
    s = dict(DEFAULT_SETTINGS)
    try:
        s.update(json.loads(SETTINGS_FILE.read_text("utf-8")))
    except Exception:
        pass
    return s


def save_settings(s: dict):
    try:
        SETTINGS_FILE.write_text(json.dumps(s, indent=2), "utf-8")
    except Exception:
        pass


# --------------------------------------------------------------------------- catalog / library

def slugify(text: str) -> str:
    return re.sub(r"[^a-z0-9]+", "-", text.lower()).strip("-") or "firmware"


class Catalog:
    """Merges catalog.json firmware with local packages in library/."""

    def __init__(self):
        self.firmware: dict[str, dict] = {}
        self.libraries: list[dict] = []
        self.packages: dict[str, dict] = {}
        self.reload()

    def reload(self):
        data = json.loads(CATALOG_FILE.read_text("utf-8"))
        self.firmware = {f["id"]: f for f in data.get("firmware", [])}
        self.libraries = data.get("libraries", [])
        self.packages = {}
        seen_dirs = []
        for root in (BUNDLED_LIB_DIR, LIB_DIR):
            if not root.exists() or root.resolve() in seen_dirs:
                continue
            seen_dirs.append(root.resolve())
            # Packages in library/ marked "imported" are the user's own (removable).
            user_root = root.resolve() == LIB_DIR.resolve()
            for entry in self._entries(root):
                pkg = self._load_package(entry, user_root)
                if pkg:
                    self.packages[pkg["id"]] = pkg

    @staticmethod
    def _entries(root: Path) -> list[Path]:
        """Packages live in library/firmware/ and library/sketches/ (older loose ones at the top)."""
        out = []
        for entry in sorted(root.iterdir()):
            if entry.name in (importer.FIRMWARE_DIR, importer.SKETCH_DIR, importer.MICROPYTHON_DIR) and entry.is_dir():
                out += sorted(entry.iterdir())
            elif entry.name != importer.ARDUINO_LIB_DIR:
                out.append(entry)
        return out

    @staticmethod
    def user_libraries() -> list[dict]:
        """Arduino libraries the user uploaded into library/arduino-libraries/."""
        out = []
        base = LIB_DIR / importer.ARDUINO_LIB_DIR
        if not base.is_dir():
            return out
        for d in sorted(base.iterdir()):
            if not d.is_dir() or d.name.startswith("."):
                continue
            props = {}
            pf = d / "library.properties"
            if pf.exists():
                for line in pf.read_text("utf-8", errors="replace").splitlines():
                    k, sep, v = line.partition("=")
                    if sep:
                        props[k.strip()] = v.strip()
            out.append({"name": props.get("name", d.name), "folder": d.name,
                        "version": props.get("version", ""),
                        "description": props.get("sentence", "Uploaded library"),
                        "category": "Uploaded", "uploaded": True})
        return out

    def _load_package(self, path: Path, user_root: bool) -> dict | None:
        if path.name.startswith((".", "_")):
            return None
        if path.is_file() and path.suffix.lower() == ".bin":
            # A loose merged image dropped into library/
            return {
                "id": "bin-" + slugify(path.stem), "dir": str(path.parent), "kind": "custom",
                "meta": {"name": path.stem, "files": [{"offset": "0x0", "file": path.name}]},
                "user": user_root, "path": str(path),
            }
        if not path.is_dir():
            return None
        meta_file = path / "package.json"
        meta = {}
        if meta_file.exists():
            try:
                meta = json.loads(meta_file.read_text("utf-8"))
            except Exception:
                return None
        inos = list(path.rglob("*.ino"))
        bins = list(path.glob("*.bin"))
        if meta.get("type") == "arduino" or (not meta and inos):
            kind = "sketch"
        elif meta.get("type") == "micropython" or (not meta and any(path.glob("*.py"))):
            kind = "micropython"
        elif meta.get("files") or meta.get("builds"):
            kind = "custom"
        elif bins:
            meta.setdefault("files", [{"offset": "0x0", "file": bins[0].name}])
            kind = "custom"
        else:
            return None
        meta.setdefault("name", path.name)
        return {"id": slugify(path.name), "dir": str(path), "kind": kind, "meta": meta,
                "user": user_root and bool(meta.get("imported")), "path": str(path)}

    # -- cached downloads ----------------------------------------------------
    @staticmethod
    def cached_file(fw_id: str, chip: str) -> Path | None:
        d = DOWNLOAD_DIR / fw_id / chip
        if not d.exists():
            return None
        bins = sorted(d.glob("*.bin"), key=lambda p: p.stat().st_mtime, reverse=True)
        return bins[0] if bins else None

    def items(self) -> list[dict]:
        out = []
        for fw in self.firmware.values():
            chips = list(fw.get("builds", {}).keys())
            out.append({
                "id": "fw:" + fw["id"], "source": "firmware", "name": fw["name"],
                "icon": fw.get("icon", "📦"), "category": fw.get("category", "Firmware"),
                "tagline": fw.get("tagline", ""), "description": fw.get("description", ""),
                "homepage": fw.get("homepage", ""), "chips": chips,
                "cached": [c for c in chips if self.cached_file(fw["id"], c)],
                "erase": bool(fw.get("erase", False)), "options": [], "libraries": [],
            })
        mp_chips = list(self.firmware.get("micropython", {}).get("builds", {}).keys())
        for pkg in self.packages.values():
            m = pkg["meta"]
            if pkg["kind"] == "micropython":
                out.append({
                    "id": "pkg:" + pkg["id"], "source": "python", "name": m.get("name"),
                    "icon": m.get("icon", "🐍"), "category": m.get("category", "MicroPython"),
                    "tagline": m.get("tagline", ""), "description": m.get("description", ""),
                    "homepage": m.get("homepage", ""), "chips": m.get("chips") or mp_chips, "cached": [],
                    "erase": False, "options": m.get("options", []), "libraries": [],
                    "removable": pkg["user"],
                })
                continue
            if pkg["kind"] == "sketch":
                chips = m.get("chips") or [c for c in ARDUINO_FQBN if c not in ("esp32c5", "esp32p4")]
            else:
                chips = m.get("chips") or (list(m["builds"].keys()) if m.get("builds") else [])
            out.append({
                "id": "pkg:" + pkg["id"], "source": "sketch" if pkg["kind"] == "sketch" else "custom",
                "name": m.get("name"), "icon": m.get("icon", "🧪" if pkg["kind"] == "sketch" else "💾"),
                "category": m.get("category", "Arduino Sketch" if pkg["kind"] == "sketch" else "My Firmware"),
                "tagline": m.get("tagline", ""), "description": m.get("description", ""),
                "homepage": m.get("homepage", ""), "chips": chips, "cached": chips,
                "erase": bool(m.get("erase", False)), "options": m.get("options", []),
                "libraries": m.get("libraries", []), "removable": pkg["user"],
            })
        return out


# --------------------------------------------------------------------------- arduino-cli

# Headers whose library name doesn't match the file name (the rest are found by searching).
HEADER_LIBRARIES = {
    "DHT.h": "DHT sensor library", "DHT_U.h": "DHT sensor library",
    "Adafruit_Sensor.h": "Adafruit Unified Sensor", "Adafruit_GFX.h": "Adafruit GFX Library",
    "Adafruit_I2CDevice.h": "Adafruit BusIO", "Adafruit_SPIDevice.h": "Adafruit BusIO",
    "U8g2lib.h": "U8g2", "U8x8lib.h": "U8g2", "TinyGPS++.h": "TinyGPSPlus",
    "ESPAsyncWebServer.h": "ESP Async WebServer", "AsyncTCP.h": "Async TCP",
    "HX711.h": "HX711 Arduino Library", "BlynkSimpleEsp32.h": "Blynk",
    "DallasTemperature.h": "DallasTemperature", "OneWire.h": "OneWire",
    "Adafruit_NeoPixel.h": "Adafruit NeoPixel", "FastLED.h": "FastLED",
    "ArduinoJson.h": "ArduinoJson", "PubSubClient.h": "PubSubClient",
    "LiquidCrystal_I2C.h": "LiquidCrystal I2C", "ESP32Servo.h": "ESP32Servo",
    "IRremoteESP8266.h": "IRremoteESP8266", "IRremote.hpp": "IRremote", "MFRC522.h": "MFRC522",
    "SSD1306Wire.h": "ESP8266 and ESP32 OLED driver for SSD1306 displays",
    "TFT_eSPI.h": "TFT_eSPI", "WiFiManager.h": "WiFiManager", "NTPClient.h": "NTPClient",
    "RTClib.h": "RTClib", "BH1750.h": "BH1750", "Adafruit_BME280.h": "Adafruit BME280 Library",
    "Adafruit_BMP280.h": "Adafruit BMP280 Library", "Adafruit_SSD1306.h": "Adafruit SSD1306",
}

# e.g. "esp32:esp-rv32@2512 279.70 MiB / 919.32 MiB   30.43% 18m13s"
CLI_PROGRESS_RE = re.compile(r"^(?P<what>.+?)\s+[\d.]+ \w?i?B / [\d.]+ \w?i?B\s+(?P<pct>[\d.]+)%")


class ArduinoCli:
    def __init__(self, log, progress=None):
        self.log = log
        self.progress = progress or (lambda text, pct: None)
        self._lib_index_updated = False

    @staticmethod
    def find() -> str | None:
        exe = "arduino-cli.exe" if os.name == "nt" else "arduino-cli"
        candidates = [TOOLS_DIR / exe]
        on_path = shutil.which("arduino-cli")
        if on_path:
            candidates.append(Path(on_path))
        if os.name == "nt":
            ide_tail = Path("Arduino IDE/resources/app/lib/backend/resources/arduino-cli.exe")
            for base in (os.environ.get("ProgramFiles"), os.environ.get("LOCALAPPDATA") and
                         str(Path(os.environ["LOCALAPPDATA"]) / "Programs")):
                if base:
                    candidates.append(Path(base) / ide_tail)
        elif sys.platform == "darwin":
            candidates.append(Path("/Applications/Arduino IDE.app/Contents/Resources/app/lib/backend/resources/arduino-cli"))
        for c in candidates:
            if c.exists():
                return str(c)
        return None

    def install(self, on_progress, cancel):
        system, machine = platform.system(), platform.machine().lower()
        if system == "Windows":
            name = "arduino-cli_latest_Windows_64bit.zip"
        elif system == "Darwin":
            name = "arduino-cli_latest_macOS_ARM64.tar.gz" if machine in ("arm64", "aarch64") else "arduino-cli_latest_macOS_64bit.tar.gz"
        else:
            name = "arduino-cli_latest_Linux_ARM64.tar.gz" if machine in ("arm64", "aarch64") else "arduino-cli_latest_Linux_64bit.tar.gz"
        url = "https://downloads.arduino.cc/arduino-cli/" + name
        archive = TOOLS_DIR / name
        self.log(f"Downloading arduino-cli from {url}")
        http_download(url, archive, on_progress, cancel)
        exe = "arduino-cli.exe" if os.name == "nt" else "arduino-cli"
        try:
            if name.endswith(".zip"):
                with zipfile.ZipFile(archive) as z:
                    z.extract(exe, TOOLS_DIR)
            else:
                with tarfile.open(archive) as t:
                    t.extract(t.getmember(exe), TOOLS_DIR)
                (TOOLS_DIR / exe).chmod(0o755)
        except (zipfile.BadZipFile, tarfile.TarError, KeyError) as e:
            (TOOLS_DIR / exe).unlink(missing_ok=True)
            raise JobError(f"The arduino-cli download was damaged ({e}).", "Click 'Set up now' again to retry.")
        finally:
            archive.unlink(missing_ok=True)
        self.log("arduino-cli installed.")

    def run(self, args: list[str], cancel=None, quiet=False) -> tuple[int, str]:
        exe = self.find()
        if not exe:
            raise JobError("arduino-cli is not installed.", "Click 'Set up Arduino toolchain' in the Sketches tab.")
        lines: list[str] = []

        def on_line(l):
            m = CLI_PROGRESS_RE.match(l)
            if m:  # download progress -> progress meter, not the log
                self.progress(f"Downloading {m.group('what')}", float(m.group("pct")))
                return
            lines.append(l)
            if not quiet:
                self.log(l)
        rc = run_process([exe, *args], on_line, cancel)
        return rc, "\n".join(lines)

    def has_esp32_core(self) -> bool:
        rc, out = self.run(["core", "list"], quiet=True)
        return rc == 0 and "esp32:esp32" in out

    def ensure_core(self, cancel):
        if self.has_esp32_core():
            return
        self.log("Installing the ESP32 Arduino core (one-time, ~1.5-2 GB download - grab a coffee)...")
        rc, _ = self.run(["core", "update-index", "--additional-urls", ESP32_BOARD_INDEX], cancel)
        if rc != 0:
            raise JobError("Could not update the Arduino board index.", "Check your internet connection.")
        # Big download from GitHub: retry on dropped connections. arduino-cli keeps finished
        # packages in its staging folder, so each retry only fetches what's still missing.
        for attempt in range(1, 5):
            rc, _ = self.run(["core", "install", "esp32:esp32", "--additional-urls", ESP32_BOARD_INDEX], cancel)
            if rc == 0:
                return
            if attempt < 4:
                self.log(f"Download interrupted - retrying ({attempt}/3)...", "warn")
                time.sleep(3 * attempt)
        raise JobError("Installing the ESP32 Arduino core failed.",
                       "Check your internet connection and free disk space (~4 GB), then click 'Set up now' again.")

    def installed_libraries(self) -> dict[str, str]:
        if not self.find():
            return {}
        rc, out = self.run(["lib", "list", "--format", "json"], quiet=True)
        if rc != 0:
            return {}
        try:
            data = json.loads(out)
        except json.JSONDecodeError:
            return {}
        rows = data.get("installed_libraries", []) if isinstance(data, dict) else (data or [])
        result = {}
        for row in rows:
            lib = row.get("library", row)
            if lib.get("name"):
                result[lib["name"]] = lib.get("version", "")
        return result

    def _update_index(self, cancel=None):
        if not self._lib_index_updated:
            self.run(["lib", "update-index"], cancel, quiet=True)
            self._lib_index_updated = True

    def library_for_header(self, header: str, cancel=None) -> str | None:
        """Best guess at which Arduino library provides e.g. 'Adafruit_BME280.h'."""
        if header in HEADER_LIBRARIES:
            return HEADER_LIBRARIES[header]
        self._update_index(cancel)
        stem = header.rsplit(".", 1)[0]
        rc, out = self.run(["lib", "search", stem, "--format", "json"], cancel, quiet=True)
        try:
            libs = json.loads(out[out.index("{"):]).get("libraries", []) if rc == 0 else []
        except (ValueError, AttributeError):
            return None

        def norm(s):
            return re.sub(r"library$", "", re.sub(r"[^a-z0-9+]", "", s.lower()))
        want = norm(stem)
        best, best_score = None, 0
        for lib in libs:
            name = lib.get("name", "")
            provides = (lib.get("latest") or {}).get("provides_includes") or []
            score = (4 if norm(name) == want else 0) + (2 if header in provides else 0) \
                + (1 if norm(name).startswith(want) else 0)
            if score > best_score:
                best, best_score = name, score
        return best if best_score >= 2 else None

    def install_library(self, name: str, cancel=None):
        self._update_index(cancel)
        rc, out = self.run(["lib", "install", name], cancel)
        if rc != 0:
            raise JobError(f"Could not install library '{name}'.", out.strip().splitlines()[-1] if out.strip() else "")

    def uninstall_library(self, name: str):
        rc, out = self.run(["lib", "uninstall", name])
        if rc != 0:
            raise JobError(f"Could not remove library '{name}'.")


# --------------------------------------------------------------------------- serial monitor

class SerialMonitor:
    def __init__(self, events: Events):
        self.events = events
        self.port: str | None = None
        self._ser: serial.Serial | None = None
        self._stop = threading.Event()
        self._thread: threading.Thread | None = None

    @property
    def running(self) -> bool:
        return self._thread is not None and self._thread.is_alive()

    def start(self, port: str, baud: int):
        self.stop()
        self.port = port
        self._stop.clear()
        self._thread = threading.Thread(target=self._run, args=(port, baud), daemon=True)
        self._thread.start()

    def stop(self):
        self._stop.set()
        if self._thread:
            self._thread.join(timeout=2)
        self._thread = None
        self.port = None

    def send(self, text: str):
        if self._ser and self._ser.is_open:
            self._ser.write((text + "\r\n").encode("utf-8"))

    def _open(self, port, baud) -> serial.Serial | None:
        # Native-USB boards re-enumerate after reset, so retry for a few seconds.
        deadline = time.time() + 6
        while not self._stop.is_set() and time.time() < deadline:
            try:
                s = serial.Serial()
                s.port, s.baudrate, s.timeout = port, baud, 0.1
                s.dtr = False  # don't hold the chip in reset / boot mode
                s.rts = False
                s.open()
                return s
            except (serial.SerialException, OSError):
                time.sleep(0.4)
        return None

    def _run(self, port: str, baud: int):
        self.events.emit("monitor", state="opening", port=port, baud=baud)
        ser = self._open(port, baud)
        if not ser:
            text = f"Couldn't open {port}."
            if not port_accessible(port):
                text += " " + serial_permission_hint(port)
            self.events.emit("monitor", state="error", port=port, text=text)
            return
        self._ser = ser
        self.events.emit("monitor", state="open", port=port, baud=baud)
        buf = b""
        last_flush = time.time()
        try:
            while not self._stop.is_set():
                try:
                    data = ser.read(1024)
                except (serial.SerialException, OSError):
                    self.events.emit("monitor", state="error", port=port, text="Device disconnected.")
                    return
                if data:
                    buf += data
                if buf and (b"\n" in buf or time.time() - last_flush > 0.25):
                    text = buf.decode("utf-8", "replace")
                    buf = b""
                    last_flush = time.time()
                    self.events.emit("serial", text=ANSI_RE.sub("", text))
        finally:
            self._ser = None
            try:
                ser.close()
            except Exception:
                pass
            self.events.emit("monitor", state="closed", port=port)


# --------------------------------------------------------------------------- controller

class Controller:
    def __init__(self):
        for d in (LIB_DIR / importer.FIRMWARE_DIR, LIB_DIR / importer.SKETCH_DIR, LIB_DIR / importer.MICROPYTHON_DIR,
                  LIB_DIR / importer.ARDUINO_LIB_DIR, DOWNLOAD_DIR):
            d.mkdir(parents=True, exist_ok=True)
        self.events = Events()
        self._last_partitions: list[dict] = []
        self.settings = load_settings()
        self.catalog = Catalog()
        self.arduino = ArduinoCli(self.log, lambda text, pct: self.stage("download", text, pct))
        self.monitor = SerialMonitor(self.events)
        self.ports: list[dict] = []
        self.devices: dict[str, dict] = {}   # port -> identified device info
        self._job_lock = threading.Lock()
        self._upload_lock = threading.Lock()
        self._job_name: str | None = None
        self._cancel = threading.Event()
        self._identify_failed: set[str] = set()
        threading.Thread(target=self._watch_ports, daemon=True).start()

    # -- helpers ---------------------------------------------------------------
    def log(self, text: str, level: str = "info"):
        self.events.emit("log", text=text, level=level)

    def stage(self, stage: str, text: str = "", progress: float | None = None):
        self.events.emit("job", stage=stage, text=text, progress=progress, job=self._job_name)

    @property
    def busy(self) -> bool:
        return self._job_name is not None

    def _start_job(self, name: str, fn, *args) -> dict:
        if not self._job_lock.acquire(blocking=False):
            return {"ok": False, "error": f"Busy with: {self._job_name}"}
        self._job_name = name
        self._cancel.clear()

        def runner():
            try:
                result = fn(*args)
                self.events.emit("job", stage="done", job=name, text=(result or "Done!"), progress=100)
            except JobCancelled:
                self.events.emit("job", stage="cancelled", job=name, text="Cancelled.")
            except JobError as e:
                self.log(str(e), "error")
                if e.hint:
                    self.log(e.hint, "hint")
                self.events.emit("job", stage="error", job=name, text=str(e), hint=e.hint)
            except Exception as e:  # unexpected: still report it in the UI
                self.log(f"{type(e).__name__}: {e}", "error")
                self.events.emit("job", stage="error", job=name, text=str(e), hint="")
            finally:
                self._job_name = None
                self._job_lock.release()
        threading.Thread(target=runner, daemon=True).start()
        return {"ok": True}

    def cancel(self):
        self._cancel.set()

    # -- ports -----------------------------------------------------------------
    def _scan(self) -> list[dict]:
        out = []
        for p in serial.tools.list_ports.comports():
            if any(w in p.device.lower() for w in _IGNORED_PORT_WORDS):
                continue
            bridge = USB_BRIDGES.get(p.vid or -1)
            desc = p.description if p.description and p.description != "n/a" else p.device
            out.append({
                "device": p.device, "description": desc,
                "vid": p.vid, "pid": p.pid, "likely": bridge is not None,
                "bridge": bridge or ("USB serial" if p.vid else "Built-in / unknown"),
                "native_usb": p.vid == 0x303A,
                "no_access": not port_accessible(p.device),
            })
        out.sort(key=lambda d: (not d["likely"], d["device"]))
        return out

    def _watch_ports(self):
        while True:
            try:
                ports = self._scan()
            except Exception:
                ports = self.ports
            old = {p["device"] for p in self.ports}
            new = {p["device"] for p in ports}
            if ports != self.ports:
                self.ports = ports
                for gone in old - new:
                    self.devices.pop(gone, None)
                    self._identify_failed.discard(gone)
                appeared = [p for p in ports if p["device"] in new - old and p["likely"]]
                self.events.emit("ports", ports=ports, devices=self.devices,
                                 appeared=[p["device"] for p in appeared])
                if appeared and self.settings.get("auto_identify") and not self.busy and not self.monitor.running:
                    time.sleep(0.8)  # let the driver settle
                    self.identify(appeared[0]["device"])
            time.sleep(1.2)

    def port_info(self, port: str) -> dict | None:
        return next((p for p in self.ports if p["device"] == port), None)

    # -- identify --------------------------------------------------------------
    def _check_port(self, port: str):
        """Linux: fail early with the one-line fix when the user can't open serial ports."""
        if not port_accessible(port):
            self.events.emit("device", port=port, state="failed")
            raise JobError(f"No permission to open {port}.", serial_permission_hint(port))

    def identify(self, port: str) -> dict:
        return self._start_job("Identify", self._identify, port)

    def _identify(self, port: str, quiet=False, probe=True):
        if self.monitor.running and self.monitor.port == port:
            self.monitor.stop()
        self._check_port(port)
        self.stage("connect", f"Talking to {port}...")
        self.events.emit("device", port=port, state="probing")
        lines: list[str] = []

        def on_line(l):
            lines.append(l)
            if not quiet:
                self.log(l, "dim")
        rc = run_process(esptool_cmd(["--port", port, "--after", _c("hard-reset"), _c("flash-id")]),
                         on_line, self._cancel)
        out = "\n".join(lines)
        if rc != 0:
            self.events.emit("device", port=port, state="failed")
            raise JobError(f"Couldn't identify a chip on {port}.", esptool_hint(out))
        detected = re.findall(r"Detecting chip type\.\.\.\s*(ESP[\w-]+)", out)
        desc = re.search(r"(?:Chip type:|Chip is)\s*(.+)", out)
        feats = re.search(r"Features:\s*(.+)", out)
        mac = re.search(r"MAC:\s*([0-9a-fA-F:]{17})", out)
        flash = re.search(r"Detected flash size:\s*(\S+)", out)
        crystal = re.search(r"Crystal (?:frequency:|is)\s*(\S+)", out)
        name = detected[-1] if detected else (desc.group(1).split(" ")[0] if desc else "Unknown")
        info = {
            "port": port, "chip": chip_key(name), "chip_label": CHIP_LABELS.get(chip_key(name), name),
            "description": desc.group(1).strip() if desc else name,
            "features": feats.group(1).strip() if feats else "",
            "mac": mac.group(1).upper() if mac else "", "flash": flash.group(1) if flash else "?",
            "crystal": crystal.group(1) if crystal else "",
        }
        info["psram"] = "PSRAM" in info["features"].upper()
        info["current"] = None
        info["checking"] = True
        info["suggestions"] = boardinfo.suggest(info, self.catalog.items())
        self.devices[port] = info
        self.events.emit("device", state="ready", **info)
        if not probe or info["chip"] == "esp8266":
            # ESP8266 has no partition table to read, and its version text is ~600 KB in: too slow to check
            info["checking"] = False
            self.events.emit("device", state="ready", **info)
            return f"Found {info['chip_label']} on {port}"

        # Then look at what's already on it, and refine the suggestions.
        self.stage("connect", f"Checking what's on the {info['chip_label']}...")
        info["security"] = self._read_security(port)
        current = self._read_current_firmware(port, info["chip"])
        info["partitions"] = self._last_partitions
        info.update(current=current, checking=False,
                    suggestions=boardinfo.suggest(info, self.catalog.items(), current))
        self.events.emit("device", state="ready", **info)
        if current:
            self.log(f"{info['chip_label']} on {port} is running: {current['label']}", "info")
        return f"Found {info['chip_label']} on {port}" + (f" running {current['label']}" if current else "")

    def _set_current(self, port: str, current: dict):
        """Record what we just put on the board (after flashing / wiping) and refresh suggestions."""
        dev = self.devices.get(port)
        if not dev:
            return
        dev.update(current=current, checking=False,
                   suggestions=boardinfo.suggest(dev, self.catalog.items(), current))
        self.events.emit("device", state="ready", **dev)

    def _read_security(self, port: str) -> dict | None:
        """Flash encryption / secure boot state (esptool get-security-info). None = chip can't say (ESP32)."""
        lines: list[str] = []
        rc = run_process(esptool_cmd(["--port", port, "--after", _c("no-reset"), _c("get-security-info")]),
                         lines.append, self._cancel, timeout=40)
        out = "\n".join(lines)
        if rc != 0:
            if "secure download mode" in out.lower():
                return {"supported": True, "secure_download": True, "flash_encryption": None, "secure_boot": None}
            return None

        def flag(name):
            m = re.search(name + r":\s*(Enabled|Disabled)", out, re.I)
            return None if not m else m.group(1).lower() == "enabled"
        return {"supported": True, "flash_encryption": flag("Flash Encryption"), "secure_boot": flag("Secure Boot"),
                "secure_download": False}

    def _read_current_firmware(self, port: str, chip: str) -> dict | None:
        """Read the partition table + start of the running app (~100 KB, a few seconds)."""
        self._last_partitions = []
        img = boardinfo.FlashImage()
        tmp = BUILD_DIR.parent / "probe"
        tmp.mkdir(parents=True, exist_ok=True)

        def dump(offset: int, size: int) -> bool:
            out = tmp / f"{port.replace('/', '_')}-{offset:x}.bin"
            rc = run_process(esptool_cmd(["--chip", chip, "--port", port, "--baud", str(self.settings.get("baud", 460800)),
                                          "--after", _c("hard-reset"), _c("read-flash"), hex(offset), hex(size), str(out)]),
                             lambda l: None, self._cancel)
            if rc != 0 or not out.exists():
                return False
            img.add(offset, out.read_bytes())
            out.unlink(missing_ok=True)
            return True

        def read(offset: int, size: int) -> bytes:
            if not img.covers(offset, size) and not dump(offset, size):
                raise OSError("read failed")
            return img.read(offset, size)

        try:
            # one read covers the partition table, otadata and the start of a 0x10000 app
            if not dump(boardinfo.PART_TABLE_OFFSET, 0x10000 + boardinfo.APP_SCAN_BYTES - boardinfo.PART_TABLE_OFFSET):
                return None
            self._last_partitions = boardinfo.parse_partitions(
                img.read(boardinfo.PART_TABLE_OFFSET, boardinfo.PART_TABLE_SIZE))
            return boardinfo.read_current_firmware(read)
        except Exception as e:
            self.log(f"Couldn't check the current firmware ({e})", "dim")
            return None

    # -- upload ------------------------------------------------------------------
    def upload(self, item_id: str, port: str, opts: dict) -> dict:
        if not port:
            return {"ok": False, "error": "No board connected."}
        return self._start_job("Upload", self._upload, item_id, port, opts or {})

    def _upload(self, item_id: str, port: str, opts: dict):
        if self.monitor.running:
            self.monitor.stop()
        self._check_port(port)
        dev = self.devices.get(port)
        if not dev:
            self.log(f"Identifying board on {port}...")
            self._identify(port, quiet=True, probe=False)
            dev = self.devices[port]
        chip = dev["chip"]
        sec = dev.get("security") or {}
        if sec.get("flash_encryption"):
            raise JobError("This board has flash encryption turned on.",
                           "Ordinary firmware won't start on it. Flash it with your project's encrypted build tools "
                           "(e.g. idf.py encrypted-flash) instead.")
        if sec.get("secure_download"):
            raise JobError("This board is in Secure Download Mode.",
                           "It only accepts firmware signed for it, so it can't be flashed from here.")
        self.log(f"Target: {dev['chip_label']} on {port} (flash {dev['flash']})", "accent")

        source, _, key = item_id.partition(":")
        if source == "fw":
            fw = self.catalog.firmware[key]
            erase = opts.get("erase", fw.get("erase", False))
            files = [self._fetch_firmware(fw, chip)]
            label = fw["name"]
        else:
            pkg = self.catalog.packages[key]
            meta = pkg["meta"]
            erase = opts.get("erase", meta.get("erase", False))
            label = meta.get("name", key)
            if pkg["kind"] == "micropython":
                return self._upload_python(pkg, port, dev, opts)
            if pkg["kind"] == "sketch":
                files = self._compile_sketch(pkg, chip, opts.get("options", {}), dev)
            else:
                files = self._custom_files(pkg, chip)

        self._flash(port, chip, files, int(opts.get("baud") or self.settings.get("baud", 460800)), bool(erase))
        self.log(f"✔ {label} flashed to {dev['chip_label']}!", "success")
        self._set_current(port, {"name": label, "id": key if source == "fw" else None, "version": "",
                                 "label": label, "empty": False})
        if self.settings.get("auto_monitor", True):
            time.sleep(0.6)
            self.monitor.start(port, int(self.settings.get("monitor_baud", 115200)))
        return f"{label} is on your {dev['chip_label']}"

    # MicroPython projects ---------------------------------------------------------
    def _mp_ping(self, port: str, attempts: int = 2) -> bool:
        """Is MicroPython answering on this port? (Interrupts whatever script is running.)"""
        for i in range(attempts):
            self._cancel_check()
            out: list[str] = []
            run_process(mpremote_cmd(["connect", port, "exec", "import sys; print('MP-OK', sys.implementation.name)"]),
                        out.append, self._cancel, timeout=15)
            if any("MP-OK micropython" in l for l in out):
                return True
            if i < attempts - 1:
                time.sleep(2)
        return False

    def _cancel_check(self):
        if self._cancel.is_set():
            raise JobCancelled()

    def _stage_python(self, pkg: dict, values: dict) -> Path:
        """Copy the project to a staging folder, add config.py from the options and main.py if asked."""
        meta = pkg["meta"]
        stage = APP_DIR / "cache" / "mp-stage" / pkg["id"]
        if stage.exists():
            shutil.rmtree(stage)
        shutil.copytree(pkg["dir"], stage, ignore=shutil.ignore_patterns(
            "package.json", "*.pyc", *importer.SKIP_NAMES))
        config = [o for o in meta.get("options", []) if o.get("key") != "run_on_boot"]
        if config:
            lines = ["# Generated by ESP32 Flasher from the options you chose."]
            for o in config:
                k, t = o["key"], o.get("type", "text")
                v = values.get(k, o.get("default", ""))
                if t == "int":
                    try:
                        v = int(str(v).strip())
                    except ValueError:
                        raise JobError(f"'{o.get('label', k)}' must be a whole number.")
                elif t == "bool":
                    v = v in (True, "true", "1", 1, "on")
                else:
                    v = str(v)
                lines.append(f"{k} = {v!r}")
            (stage / "config.py").write_text("\n".join(lines) + "\n", "utf-8")
        entry = meta.get("entry")
        run_on_boot = values.get("run_on_boot", True) not in (False, "false", "0", 0, "off")
        if entry and entry != "main.py" and run_on_boot and (stage / entry).exists():
            shutil.copy2(stage / entry, stage / "main.py")
        return stage

    def _upload_python(self, pkg: dict, port: str, dev: dict, opts: dict):
        meta = pkg["meta"]
        name = meta.get("name", pkg["id"])
        chip = dev["chip"]
        if not mpremote_available():
            self.stage("connect", "Installing the MicroPython file tool (one time)...", None)
            self.log("Installing mpremote, the official MicroPython file tool (one time)...", "accent")
            rc = run_process([sys.executable, "-m", "pip", "install", "--disable-pip-version-check", "mpremote>=1.22"],
                             lambda l: self.log(l, "dim"), self._cancel, timeout=300)
            if rc != 0 or not mpremote_available():
                raise JobError("Couldn't install the MicroPython file tool (mpremote).",
                               "Check your internet connection, or run:  pip install mpremote")
        stage = self._stage_python(pkg, opts.get("options", {}) or {})
        files = [f for f in stage.rglob("*") if f.is_file()]
        self.stage("connect", "Checking for MicroPython on the board...", None)
        if not self._mp_ping(port):
            mp = self.catalog.firmware.get("micropython")
            if not mp:
                raise JobError("This board isn't running MicroPython.", "Flash MicroPython first, then try again.")
            self._check_chip(list(mp.get("builds", {})), chip, "MicroPython")
            self.log(f"MicroPython isn't on this {dev['chip_label']} yet, so it's being installed first.", "accent")
            fw_files = [self._fetch_firmware(mp, chip)]
            self._flash(port, chip, fw_files, int(opts.get("baud") or self.settings.get("baud", 460800)), True)
            self._set_current(port, {"name": "MicroPython", "id": "micropython", "version": "",
                                     "label": "MicroPython", "empty": False})
            self.stage("connect", "Waiting for MicroPython to start...", None)
            time.sleep(2)
            if not self._mp_ping(port, attempts=6):
                raise JobError("MicroPython was installed but isn't answering yet.",
                               "Unplug the board, plug it back in and press FLASH again.")
        items = sorted(p.name for p in stage.iterdir())
        self.stage("write", f"Copying {len(files)} file{'s' if len(files) != 1 else ''} to the board...", 0)
        self.log(f"Copying {name} to the board: {', '.join(items)}", "accent")
        done, lines = 0, []

        def on_line(l):
            nonlocal done
            lines.append(l)
            self.log(l, "dim")
            if l.startswith("cp "):
                done += 1
                self.stage("write", f"Copying files ({min(done, len(files))}/{len(files)})...",
                           min(99.0, done * 100 / max(len(files), 1)))
        rc = run_process(mpremote_cmd(["connect", port, "fs", "cp", "-r", *items, ":", "+", "reset"]),
                         on_line, self._cancel, cwd=str(stage), timeout=600)
        if rc != 0:
            raise JobError("Copying the files to the board failed.", mpremote_hint("\n".join(lines)))
        self.stage("write", "Done", 100)
        self.log(f"✔ {name} copied to {dev['chip_label']} and restarted!", "success")
        self._set_current(port, {"name": "MicroPython", "id": "micropython", "version": "",
                                 "label": f"MicroPython running {name}", "empty": False})
        if self.settings.get("auto_monitor", True):
            time.sleep(1.5)
            self.monitor.start(port, 115200)
        return f"{name} is on your {dev['chip_label']}"

    def _check_chip(self, chips: list[str], chip: str, name: str):
        if chips and chip not in chips:
            supported = ", ".join(CHIP_LABELS.get(c, c) for c in chips)
            raise JobError(f"{name} doesn't support {CHIP_LABELS.get(chip, chip)}.",
                           f"Supported chips: {supported}.")

    # firmware from the catalog ---------------------------------------------------
    def _fetch_firmware(self, fw: dict, chip: str, force=False) -> tuple[int, Path]:
        builds = fw.get("builds", {})
        self._check_chip(list(builds.keys()), chip, fw["name"])
        b = builds[chip]
        offset = int(b.get("offset", "0x0"), 16)
        cached = Catalog.cached_file(fw["id"], chip)
        fixed_url = "url" in b
        # Fixed "latest" URLs are refreshed weekly; scraped URLs carry a version in the filename.
        if cached and not force and fixed_url and time.time() - cached.stat().st_mtime < 7 * 86400:
            self.log(f"Using cached {cached.name}")
            return offset, cached
        self.stage("download", f"Finding latest {fw['name']}...", 0)
        try:
            if fixed_url:
                url = b["url"]
            else:
                html = http_get_text(b["page"])
                found = re.findall(b["pattern"], html)
                if not found:
                    raise JobError(f"Couldn't find a {fw['name']} build on {b['page']}.")
                url = b.get("base", "") + found[0]
            filename = url.rsplit("/", 1)[-1]
            dest = DOWNLOAD_DIR / fw["id"] / chip / filename
            if dest.exists() and not fixed_url and not force:
                self.log(f"Using cached {filename}")
                return offset, dest
            self.log(f"Downloading {url}")

            def prog(done, total):
                pct = done * 100 / total if total else None
                self.stage("download", f"Downloading {filename} · {done / 1e6:.1f} MB", pct)
            http_download(url, dest, prog, self._cancel)
            for old in dest.parent.glob("*.bin"):  # keep only the newest build
                if old != dest:
                    old.unlink(missing_ok=True)
            self.events.emit("catalog_changed")
            return offset, dest
        except JobCancelled:
            raise
        except Exception as e:
            if cached:
                self.log(f"Offline? ({e}) - using cached {cached.name}", "warn")
                return offset, cached
            if isinstance(e, JobError):
                raise
            raise JobError(f"Download failed: {e}", "Check your internet connection. Once downloaded, firmware works offline.")

    def download_all(self) -> dict:
        return self._start_job("Download all", self._download_all)

    def _download_all(self):
        jobs = [(fw, chip) for fw in self.catalog.firmware.values() for chip in fw.get("builds", {})]
        for i, (fw, chip) in enumerate(jobs, 1):
            self.log(f"[{i}/{len(jobs)}] {fw['name']} for {CHIP_LABELS.get(chip, chip)}")
            self._fetch_firmware(fw, chip)
        self.events.emit("catalog_changed")
        return f"{len(jobs)} firmware builds ready offline"

    # custom / imported packages ----------------------------------------------------
    def _custom_files(self, pkg: dict, chip: str) -> list[tuple[int, Path]]:
        m, d = pkg["meta"], Path(pkg["dir"])
        if m.get("builds"):
            self._check_chip(list(m["builds"].keys()), chip, m["name"])
            entries = m["builds"][chip]
        else:
            self._check_chip(m.get("chips", []), chip, m["name"])
            entries = m.get("files", [])
        files = []
        for e in entries:
            p = d / e["file"]
            if not p.exists():
                raise JobError(f"Missing file {p.name} in package {m['name']}.")
            files.append((int(str(e.get("offset", "0x0")), 16), p))
        return files

    # arduino sketches -------------------------------------------------------------
    def _write_options_header(self, dest: Path, option_defs: list[dict], values: dict):
        lines = ["// Generated by ESP32 Flasher from the options you chose.", "#pragma once"]
        for o in option_defs:
            k = o["key"]
            v = values.get(k, o.get("default", ""))
            t = o.get("type", "text")
            if t == "int":
                try:
                    v = int(str(v).strip())
                except ValueError:
                    raise JobError(f"'{o.get('label', k)}' must be a whole number.")
                lines.append(f"#define {k} {v}")
            elif t == "hex":
                try:
                    v = int(str(v).strip(), 0)
                except ValueError:
                    raise JobError(f"'{o.get('label', k)}' must be a number like 0x3C.")
                lines.append(f"#define {k} {hex(v)}")
            elif t == "bool":
                lines.append(f"#define {k} {1 if v in (True, 'true', '1', 1, 'on') else 0}")
            else:
                s = str(v).replace("\\", "\\\\").replace('"', '\\"')
                lines.append(f'#define {k} "{s}"')
        dest.write_text("\n".join(lines) + "\n", "utf-8")

    @staticmethod
    def _prune_build_cache(keep: Path, limit: int = 8):
        """Each sketch+chip build folder is ~85 MB; keep only the most recently used few."""
        if not BUILD_DIR.is_dir():
            return
        dirs = sorted((d for d in BUILD_DIR.iterdir() if d.is_dir() and d != keep),
                      key=lambda d: d.stat().st_mtime, reverse=True)
        for old in dirs[limit - 1:]:
            shutil.rmtree(old, ignore_errors=True)
        if keep.exists():
            os.utime(keep)  # mark as recently used

    def _compile_sketch(self, pkg: dict, chip: str, values: dict, dev: dict) -> list[tuple[int, Path]]:
        m = pkg["meta"]
        self._check_chip(m.get("chips", []), chip, m["name"])
        if chip not in ARDUINO_FQBN:
            raise JobError(f"Arduino sketches aren't supported on {CHIP_LABELS.get(chip, chip)}.")
        self._ensure_toolchain()
        for lib in m.get("libraries", []):
            self.stage("compile", f"Library: {lib}")
            self.arduino.install_library(lib, self._cancel)

        # Copy sketch to a build area so options.h doesn't touch the library copy.
        src = Path(pkg["dir"])
        ino = src / f"{src.name}.ino"  # Arduino's rule: main file is named after its folder
        if not ino.exists():
            ino = next(iter(sorted(src.rglob("*.ino"))), None)
        if not ino:
            raise JobError(f"No .ino file found in {src}.")
        work = BUILD_DIR / f"{pkg['id']}-{chip}"
        self._prune_build_cache(keep=work)
        sketch_dir = work / "sketch" / ino.stem
        if sketch_dir.exists():
            shutil.rmtree(sketch_dir)
        shutil.copytree(ino.parent, sketch_dir)
        self._write_options_header(sketch_dir / "options.h", m.get("options", []), values)

        # remember non-secret option values for next time
        keep = {o["key"]: values[o["key"]] for o in m.get("options", [])
                if o.get("type") != "password" and o["key"] in values}
        self.settings.setdefault("sketch_options", {})[pkg["id"]] = keep
        save_settings(self.settings)

        board_opts = []
        port = self.port_info(dev["port"])
        if chip in NATIVE_USB_CHIPS and port and port["native_usb"]:
            board_opts.append("CDCOnBoot=cdc")  # Serial over the chip's own USB port
        if m.get("partition"):
            board_opts.append(f"PartitionScheme={m['partition']}")
        fqbn = ARDUINO_FQBN[chip] + (":" + ",".join(board_opts) if board_opts else "")

        out_dir = work / "out"
        shutil.rmtree(out_dir, ignore_errors=True)
        first = not (work / "build").exists()
        self.stage("compile", f"Compiling {m['name']} for {CHIP_LABELS[chip]}..."
                   + (" (first build takes a few minutes)" if first else ""), None)
        self.log(f"arduino-cli compile --fqbn {fqbn}", "dim")
        cmd = ["compile", "--fqbn", fqbn, "--build-path", str(work / "build"), "--output-dir", str(out_dir)]
        user_libs = LIB_DIR / importer.ARDUINO_LIB_DIR
        if user_libs.is_dir() and any(user_libs.iterdir()):
            cmd += ["--libraries", str(user_libs)]  # libraries the user uploaded
        tried: set[str] = set()
        while True:
            rc, out = self.arduino.run(cmd + [str(sketch_dir)], self._cancel)
            if rc == 0:
                break
            if self._cancel.is_set():
                raise JobError("Cancelled.")
            missing = re.search(r"fatal error: ([\w./+\-]+\.h(?:pp)?): No such file", out)
            header = missing.group(1).rsplit("/", 1)[-1] if missing else None
            if not header or header in tried or len(tried) >= 6:
                hint = (f"No library provides {header}. Upload the library's .zip to add it."
                        if header else "Check the code for typos; the first error is usually the real one.")
                raise JobError("Compile failed - see the log above.", hint)
            tried.add(header)
            self.stage("compile", f"Looking for the library that provides {header}...", None)
            lib = self.arduino.library_for_header(header, self._cancel)
            if not lib:
                raise JobError(f"Compile failed: {header} is missing.",
                               f"No library provides {header}. Upload the library's .zip to add it.")
            self.log(f"{header} is missing - installing library '{lib}' and trying again", "warn")
            self.stage("compile", f"Installing {lib}...", None)
            self.arduino.install_library(lib, self._cancel)
            self.events.emit("libraries_changed")
            self.stage("compile", f"Compiling {m['name']} for {CHIP_LABELS[chip]}...", None)
        merged = next(iter(out_dir.glob("*.merged.bin")), None)
        if merged:
            return [(0x0, merged)]
        app = next((p for p in out_dir.glob("*.ino.bin")), None)
        boot = next(iter(out_dir.glob("*.bootloader.bin")), None)
        parts = next(iter(out_dir.glob("*.partitions.bin")), None)
        if not (app and boot and parts):
            raise JobError("Compiler output is incomplete (no firmware image found).")
        return [(BOOTLOADER_OFFSET.get(chip, 0x0), boot), (0x8000, parts), (0x10000, app)]

    def _ensure_toolchain(self):
        if not self.arduino.find():
            self.stage("download", "Downloading arduino-cli...", 0)
            self.arduino.install(lambda d, t: self.stage("download", f"arduino-cli · {d / 1e6:.1f} MB",
                                                         d * 100 / t if t else None), self._cancel)
        self.stage("compile", "Checking ESP32 Arduino core...", None)
        self.arduino.ensure_core(self._cancel)

    def setup_toolchain(self) -> dict:
        return self._start_job("Toolchain setup", self._setup_toolchain)

    def _setup_toolchain(self):
        self._ensure_toolchain()
        libs = sorted({lib for p in self.catalog.packages.values() for lib in p["meta"].get("libraries", [])})
        for i, lib in enumerate(libs, 1):
            self.stage("compile", f"Library {i}/{len(libs)}: {lib}", i * 100 / max(len(libs), 1))
            self.arduino.install_library(lib, self._cancel)
        self.events.emit("libraries_changed")
        return "Arduino toolchain ready - sketches can now be compiled offline"

    # libraries tab ---------------------------------------------------------------
    def library_state(self) -> dict:
        return {"cli": bool(self.arduino.find()), "installed": self.arduino.installed_libraries(),
                "uploaded": self.catalog.user_libraries()}

    def install_library(self, name: str) -> dict:
        def job():
            if not self.arduino.find():
                self._ensure_toolchain()
            entry = next((l for l in self.catalog.libraries if l["name"] == name), {})
            for dep in entry.get("depends", []):
                self.arduino.install_library(dep, self._cancel)
            self.stage("compile", f"Installing {name}...", None)
            self.arduino.install_library(name, self._cancel)
            self.events.emit("libraries_changed")
            return f"Installed {name}"
        return self._start_job(f"Install {name}", job)

    def uninstall_library(self, name: str) -> dict:
        def job():
            self.arduino.uninstall_library(name)
            self.events.emit("libraries_changed")
            return f"Removed {name}"
        return self._start_job(f"Remove {name}", job)

    # flashing ----------------------------------------------------------------------
    # board tools ------------------------------------------------------------------
    @staticmethod
    def _flash_bytes(text: str) -> int | None:
        m = re.match(r"(\d+)\s*([KM])B", str(text or ""), re.I)
        if not m:
            return None
        return int(m.group(1)) * (1024 * 1024 if m.group(2).upper() == "M" else 1024)

    def backup(self, port: str) -> dict:
        """Read the whole flash into library/firmware/backup-... so it can be flashed back later."""
        def job():
            if self.monitor.running:
                self.monitor.stop()
            self._check_port(port)
            dev = self.devices.get(port)
            if not dev:
                self._identify(port, quiet=True, probe=False)
                dev = self.devices[port]
            size = self._flash_bytes(dev.get("flash"))
            if not size:
                raise JobError("Couldn't tell how big this board's flash is.", "Press ↻ to identify the board again.")
            baud = int(self.settings.get("baud", 460800))
            stamp = time.strftime("%Y%m%d-%H%M%S")
            dest = LIB_DIR / importer.FIRMWARE_DIR / f"backup-{dev['chip']}-{stamp}"
            dest.mkdir(parents=True, exist_ok=True)
            out = dest / "backup.bin"
            est = f", about {max(1, round(size * 10 / baud / 60))} min"
            self.log(f"Backing up {dev.get('flash', 'the')} flash of the {dev['chip_label']} on {port}{est}...", "accent")
            self.stage("read", "Reading the board's flash...", 0)
            lines: list[str] = []
            pct_re = re.compile(r"\((\d+(?:\.\d+)?)\s?%\)|(\d+(?:\.\d+)?)\s?%")

            def on_line(l):
                lines.append(l)
                m = pct_re.search(l)
                if m:
                    self.stage("read", "Reading the board's flash...", min(99.0, float(m.group(1) or m.group(2))))
                    return
                self.log(l, "dim")
            try:
                rc = run_process(esptool_cmd(["--chip", dev["chip"], "--port", port, "--baud", str(baud),
                                              "--after", _c("hard-reset"), _c("read-flash"), "0",
                                              hex(size), str(out)]),
                                 on_line, self._cancel)
            except JobCancelled:
                shutil.rmtree(dest, ignore_errors=True)
                raise
            if rc != 0 or not out.exists() or out.stat().st_size == 0:
                shutil.rmtree(dest, ignore_errors=True)
                raise JobError("Backup failed.", esptool_hint("\n".join(lines)))
            import hashlib
            md5 = hashlib.md5(out.read_bytes()).hexdigest()
            current = (dev.get("current") or {}).get("label")
            label = time.strftime("%d %b %H:%M")
            meta = {"name": f"Backup · {dev['chip_label']} · {label}", "type": "firmware", "imported": True,
                    "icon": "🗄️", "category": "Backups",
                    "tagline": f"Full flash backup ({out.stat().st_size // (1024 * 1024)} MB)"
                               + (f" of {current}" if current else ""),
                    "description": (f"Everything that was on the {dev['chip_label']} (MAC {dev.get('mac', '?')}) on "
                                    f"{time.strftime('%d %B %Y at %H:%M')}"
                                    + (f", running {current}" if current else "")
                                    + f". Flash it to put the board back exactly as it was. MD5 {md5}."),
                    "chips": [dev["chip"]], "files": [{"offset": "0x0", "file": "backup.bin"}], "erase": False}
            (dest / "package.json").write_text(json.dumps(meta, indent=2, ensure_ascii=False), "utf-8")
            self.catalog.reload()
            self.events.emit("catalog_changed", items=self.catalog.items())
            self.log(f"✓ Backup saved to {dest.relative_to(APP_DIR).as_posix()} (MD5 {md5}). It's under My Uploads.",
                     "success")
            return f"Backup saved: {meta['name']}"
        return self._start_job("Backup", job)

    def reset_settings(self, port: str) -> dict:
        """Erase only the NVS partition(s): saved Wi-Fi, preferences. The program stays."""
        def job():
            if self.monitor.running:
                self.monitor.stop()
            self._check_port(port)
            dev = self.devices.get(port) or {}
            nvs = [p for p in (dev.get("partitions") or []) if p["type"] == 1 and p["subtype"] == 2]
            if not nvs:
                raise JobError("Couldn't find a settings (NVS) partition on this board.",
                               "Press ↻ to re-check the board. Some firmware keeps its settings elsewhere.")
            for p in nvs:
                self.stage("erase", f"Erasing saved settings ({p['label']})...", None)
                self.log(f"Erasing {p['label']} @ {hex(p['offset'])} ({p['size'] // 1024} KB)", "accent")
                lines: list[str] = []
                rc = run_process(esptool_cmd(["--chip", dev["chip"], "--port", port, "--after", _c("hard-reset"),
                                              _c("erase-region"), hex(p["offset"]), hex(p["size"])]),
                                 lambda l: (lines.append(l), self.log(l, "dim")), self._cancel)
                if rc != 0:
                    raise JobError("Resetting the settings failed.", esptool_hint("\n".join(lines)))
            self.log("✓ Saved settings erased. The board restarts with its program and default settings.", "success")
            return "Settings reset"
        return self._start_job("Reset settings", job)

    def erase(self, port: str) -> dict:
        def job():
            if self.monitor.running:
                self.monitor.stop()
            self._check_port(port)
            self.stage("erase", "Erasing the whole flash chip...", None)
            lines = []
            rc = run_process(esptool_cmd(["--port", port, "--after", _c("hard-reset"), _c("erase-flash")]),
                             lambda l: (lines.append(l), self.log(l, "dim")), self._cancel)
            if rc != 0:
                raise JobError("Erase failed.", esptool_hint("\n".join(lines)))
            self._set_current(port, boardinfo.identify_firmware(b""))
            return "Flash wiped clean"
        return self._start_job("Erase", job)

    def _flash(self, port: str, chip: str, files: list[tuple[int, Path]], baud: int, erase: bool):
        args = ["--chip", chip, "--port", port, "--baud", str(baud),
                "--before", _c("default-reset"), "--after", _c("hard-reset"), _c("write-flash")]
        if erase:
            args.append("--erase-all")
        for off, path in files:
            args += [hex(off), str(path)]
        total_files = len(files)
        state = {"done": 0}
        lines: list[str] = []
        pct_re = re.compile(r"(\d+(?:\.\d+)?)\s?%")

        def on_line(l: str):
            lines.append(l)
            if l.startswith("Wrote "):
                state["done"] += 1
            if "hash of data verified" in l.lower():
                state["verified"] = state.get("verified", 0) + 1
            m = pct_re.search(l)
            if m and ("Writing" in l or "[" in l):
                pct = (state["done"] + float(m.group(1)) / 100) / total_files * 100
                self.stage("flash", "Writing firmware...", min(pct, 99.9))
                return  # don't spam the log with every progress line
            if "Connecting" in l:
                self.stage("connect", "Connecting... (hold BOOT if this hangs)", None)
            elif "Erasing" in l or "erase" in l.lower() and "flash" in l.lower():
                self.stage("erase", "Erasing flash...", None)
            self.log(l, "dim")

        self.stage("connect", f"Connecting to {port}...", None)
        for off, path in files:
            self.log(f"→ {path.name} @ {hex(off)}  ({path.stat().st_size / 1024:.0f} KB)")
        rc = run_process(esptool_cmd(args), on_line, self._cancel)
        if rc != 0:
            raise JobError("Flashing failed.", esptool_hint("\n".join(lines)))
        if state.get("verified", 0) >= total_files:
            self.log(f"✓ Verified: the board's flash was checked against the file{'s' if total_files > 1 else ''} (MD5)", "success")
            self.stage("flash", "Verified ✓ rebooting", 100)
        else:
            self.stage("flash", "Written, rebooting", 100)
        return state.get("verified", 0) >= total_files

    # imports -----------------------------------------------------------------------
    def upload_files(self, paths: list[str]) -> dict:
        """Sort uploaded files/folders/zips into library/firmware, sketches, arduino-libraries."""
        paths = [p for p in (paths or []) if p]
        if not paths:
            return {"ok": False, "error": "Nothing to upload."}
        with self._upload_lock:
            try:
                results = importer.Sorter(LIB_DIR, set(self.catalog.packages)).add_paths(paths)
            except Exception as e:  # never let a weird file take the app down
                results = [{"status": "skipped", "kind": None, "name": "upload", "where": None,
                            "detail": f"Upload failed: {e}", "id": None}]
            self.catalog.reload()
        for r in results:
            if r["status"] == "skipped":
                self.log(f"Upload: skipped {r['name']} - {r['detail']}", "warn")
            else:
                self.log(f"Upload: {r['status']} {r['kind']} '{r['name']}' -> {r['where']} ({r['detail']})", "ok")
        self.events.emit("catalog_changed")
        if any(r["kind"] == "library" for r in results):
            self.events.emit("libraries_changed")
        self.events.emit("uploaded", results=results, user_libraries=self.catalog.user_libraries())
        return {"ok": True, "results": results}

    def remove_package(self, item_id: str) -> dict:
        key = item_id.partition(":")[2]
        pkg = self.catalog.packages.get(key)
        if not pkg or not pkg["user"]:
            return {"ok": False, "error": "Only things you uploaded can be removed."}
        target = Path(pkg["path"])
        lib_root = LIB_DIR.resolve()
        if target.resolve() == lib_root or lib_root not in target.resolve().parents:
            return {"ok": False, "error": "Refusing to delete outside the library folder."}
        if target.is_file():
            target.unlink(missing_ok=True)
        else:
            shutil.rmtree(target, ignore_errors=True)
        self.catalog.reload()
        return {"ok": True}

    def remove_user_library(self, folder: str) -> dict:
        base = (LIB_DIR / importer.ARDUINO_LIB_DIR).resolve()
        target = (base / folder).resolve()
        if target.parent != base or not target.is_dir():
            return {"ok": False, "error": "That library isn't in the uploads folder."}
        shutil.rmtree(target, ignore_errors=True)
        self.events.emit("libraries_changed")
        return {"ok": True}
