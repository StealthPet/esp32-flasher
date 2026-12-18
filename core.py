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
import urllib.error
import urllib.parse
import urllib.request
import zipfile
from pathlib import Path

import serial
import serial.tools.list_ports

import boardinfo
import firmware_sources
import usbdrivers
import importer

# --------------------------------------------------------------------------- paths

FROZEN = getattr(sys, "frozen", False)
IS_MAC = sys.platform == "darwin"
IS_WIN = os.name == "nt"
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


def open_path(path) -> None:
    """Show a folder in Explorer / Finder / the file manager."""
    if os.name == "nt":
        os.startfile(path)
    elif sys.platform == "darwin":
        subprocess.Popen(["open", str(path)])
    else:
        subprocess.Popen(["xdg-open", str(path)])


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
                timeout: float | None = None, env_extra: dict | None = None) -> int:
    """Run a process, calling on_line(text) for every line (\\r or \\n terminated).
    With a timeout the process is killed after that many seconds (returns a non-zero code)."""
    env = dict(os.environ, PYTHONUNBUFFERED="1", PYTHONIOENCODING="utf-8", NO_COLOR="1", TERM="dumb", **(env_extra or {}))
    env = {k: v for k, v in env.items() if v is not None}  # None in env_extra removes a variable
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
            if entry.name in importer.LIBRARY_DIRS and entry.is_dir():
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
        if meta.get("type") in ("esphome", "platformio", "circuitpython", "espruino", "lua"):
            kind = meta["type"]
        elif not meta and (path / "platformio.ini").exists():
            kind = "platformio"
        elif meta.get("type") == "arduino" or (not meta and inos):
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
    def cached_parts(fw_id: str, chip: str) -> list[tuple[int, Path]] | None:
        """What's already downloaded for this firmware + chip, or None."""
        d = DOWNLOAD_DIR / fw_id / chip
        meta = d / "parts.json"
        if meta.exists():
            try:
                parts = [(int(p["offset"]), d / p["file"]) for p in json.loads(meta.read_text("utf-8"))["parts"]]
                if parts and all(f.exists() for _, f in parts):
                    return parts
            except (ValueError, KeyError, OSError):
                pass
            return None
        # single-file downloads from older versions of the app
        bins = sorted(d.glob("*.bin"), key=lambda p: p.stat().st_mtime, reverse=True) if d.exists() else []
        if not bins:
            return None
        b = (Catalog._catalog_build(fw_id, chip) or {})
        if "url" in b or "page" in b:
            return [(int(b.get("offset", "0x0"), 16), bins[0])]
        return None

    @staticmethod
    def _catalog_build(fw_id: str, chip: str) -> dict | None:
        try:
            cat = json.loads((RES_DIR / "catalog.json").read_text("utf-8"))
            return next((f["builds"].get(chip) for f in cat["firmware"] if f["id"] == fw_id), None)
        except (OSError, ValueError, KeyError):
            return None

    @staticmethod
    def cached_file(fw_id: str, chip: str) -> Path | None:
        parts = Catalog.cached_parts(fw_id, chip)
        return parts[-1][1] if parts else None

    ESPNOW_KINDS = ("micropython", "circuitpython", "espruino", "lua", "sketch", "platformio")
    _espnow_cache: dict = {}

    def espnow_info(self, pkg_id: str) -> dict | None:
        """Raw ESP-NOW settings (with key bytes) of one library project, or None."""
        import espnowkeys
        pkg = self.packages.get(pkg_id)
        if not pkg or pkg["kind"] not in self.ESPNOW_KINDS or not Path(pkg["dir"]).is_dir():
            return None
        folder = Path(pkg["dir"])
        try:
            stamp = tuple(sorted((str(f), f.stat().st_mtime_ns, f.stat().st_size)
                                 for f in espnowkeys._source_files(folder)))
        except OSError:
            return None
        hit = self._espnow_cache.get(pkg_id)
        if hit and hit[0] == stamp:
            return hit[1]
        try:
            info = espnowkeys.scan(folder)
        except Exception:
            info = None
        self._espnow_cache[pkg_id] = (stamp, info)
        return info

    def espnow_summaries(self) -> dict[str, dict]:
        """{"pkg:<id>": what the UI shows about its ESP-NOW link, including which projects it pairs with}"""
        import espnowkeys
        infos = {pid: self.espnow_info(pid) for pid in self.packages}
        infos = {k: v for k, v in infos.items() if v}
        name = lambda pid: self.packages[pid]["meta"].get("name", pid)
        out = {}
        for pid, rel in espnowkeys.partners(infos).items():
            s = espnowkeys.summary(infos[pid])
            s["paired"] = [{"id": "pkg:" + b, "name": name(b)} for b in rel["paired"]]
            s["near"] = [{"id": "pkg:" + n["id"], "name": name(n["id"]), "differs": n["differs"]} for n in rel["near"]]
            s["editable"] = bool(self.packages[pid]["user"]) and bool(infos[pid]["pmk"] or infos[pid]["lmk"])
            out["pkg:" + pid] = s
        return out

    def items(self) -> list[dict]:
        out = []
        for fw in self.firmware.values():
            chips = list(fw.get("builds", {}).keys())
            out.append({
                "id": "fw:" + fw["id"], "source": "firmware", "kind": "firmware", "name": fw["name"],
                "icon": fw.get("icon", "📦"), "category": fw.get("category", "Firmware"),
                "tagline": fw.get("tagline", ""), "description": fw.get("description", ""),
                "homepage": fw.get("homepage", ""), "chips": chips,
                "cached": [c for c in chips if self.cached_file(fw["id"], c)],
                "erase": bool(fw.get("erase", False)), "options": [], "libraries": [],
            })
        fw_chips = lambda fid: list(self.firmware.get(fid, {}).get("builds", {}).keys())
        script_chips = {"micropython": fw_chips("micropython"), "circuitpython": fw_chips("circuitpython"),
                        "espruino": fw_chips("espruino"), "lua": ["esp8266", "esp32"]}
        script_icon = {"micropython": "🐍", "circuitpython": "🟣", "espruino": "🟨", "lua": "🌙"}
        for pkg in self.packages.values():
            m = pkg["meta"]
            if pkg["kind"] in script_chips:
                out.append({
                    "id": "pkg:" + pkg["id"], "source": "python", "kind": pkg["kind"], "name": m.get("name"),
                    "icon": m.get("icon", script_icon[pkg["kind"]]), "category": m.get("category", "MicroPython"),
                    "tagline": m.get("tagline", ""), "description": m.get("description", ""),
                    "homepage": m.get("homepage", ""), "chips": m.get("chips") or script_chips[pkg["kind"]], "cached": [],
                    "erase": False, "options": m.get("options", []), "libraries": [],
                    "removable": pkg["user"],
                })
                continue
            if pkg["kind"] == "sketch":
                chips = m.get("chips") or [c for c in ARDUINO_FQBN if c not in ("esp32c5", "esp32p4")]
            elif pkg["kind"] in ("esphome", "platformio"):
                chips = m.get("chips") or list(CHIP_LABELS)
            else:
                chips = m.get("chips") or (list(m["builds"].keys()) if m.get("builds") else [])
            out.append({
                "id": "pkg:" + pkg["id"], "kind": pkg["kind"],
                "source": "sketch" if pkg["kind"] in ("sketch", "esphome", "platformio") else "custom",
                "name": m.get("name"), "icon": m.get("icon", "🧪" if pkg["kind"] == "sketch" else "💾"),
                "category": m.get("category", "Arduino Sketch" if pkg["kind"] == "sketch" else "My Firmware"),
                "tagline": m.get("tagline", ""), "description": m.get("description", ""),
                "homepage": m.get("homepage", ""), "chips": chips, "cached": chips,
                "erase": bool(m.get("erase", False)), "options": m.get("options", []),
                "libraries": m.get("libraries", []), "removable": pkg["user"],
            })
        links = self.espnow_summaries()
        for it in out:
            if it["id"] in links:
                it["espnow"] = links[it["id"]]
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
        self.driver_issues: list[dict] = []  # Windows: ESP USB chips plugged in with no working driver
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
            try:
                issues = usbdrivers.problems()
            except Exception:
                issues = self.driver_issues
            if issues != self.driver_issues:
                if issues and not self.driver_issues:
                    i = issues[0]
                    self.log(f"⚠ {i['name']} is plugged in, but Windows has no working driver for it ({i['reason']}), "
                             f"so no COM port appears. {i['how']} Then unplug the board and plug it back in.", "warn")
                self.driver_issues = issues
                self.events.emit("ports", ports=ports, devices=self.devices, appeared=[], driver_issues=issues)
            if ports != self.ports:
                self.ports = ports
                for gone in old - new:
                    self.devices.pop(gone, None)
                    self._identify_failed.discard(gone)
                appeared = [p for p in ports if p["device"] in new - old and p["likely"]]
                self.events.emit("ports", ports=ports, devices=self.devices,
                                 appeared=[p["device"] for p in appeared], driver_issues=self.driver_issues)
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
        cmd = esptool_cmd(["--port", port, "--after", _c("hard-reset"), _c("flash-id")])
        rc = run_process(cmd, on_line, self._cancel)
        if rc != 0:
            # A port that was just closed (or briefly opened by other software) can be busy for a moment: try once more
            time.sleep(1.5)
            lines.clear()
            rc = run_process(cmd, on_line, self._cancel)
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

    def upload_many(self, item_id: str, ports: list[str], opts: dict) -> dict:
        """Flash the same thing to several boards, one after another."""
        ports = [p for p in dict.fromkeys(ports or []) if p]
        if len(ports) < 2:
            return self.upload(item_id, ports[0] if ports else "", opts)

        def job():
            ok, failed = [], []
            for i, port in enumerate(ports, 1):
                self.log(f"━━━ Board {i} of {len(ports)}: {port} ━━━", "accent")
                try:
                    self._upload(item_id, port, dict(opts or {}, monitor=False, improv=False))
                    ok.append(port)
                except JobCancelled:
                    raise
                except JobError as e:
                    failed.append(port)
                    self.log(f"✖ {port}: {e}" + (f" ({e.hint})" if e.hint else ""), "err")
                except Exception as e:
                    failed.append(port)
                    self.log(f"✖ {port}: {e}", "err")
            self.log(f"Flashed {len(ok)} of {len(ports)} boards" + (f"; failed: {', '.join(failed)}" if failed else ""),
                     "success" if not failed else "warn")
            if not ok:
                raise JobError("None of the boards could be flashed.", "See the log for each board.")
            return f"Flashed {len(ok)} of {len(ports)} boards" + (f" ({len(failed)} failed)" if failed else "")
        return self._start_job("Upload", job)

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
        self._espnow_note(item_id)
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
            files = self._fetch_firmware(fw, chip)
            label = fw["name"]
        else:
            pkg = self.catalog.packages[key]
            meta = pkg["meta"]
            erase = opts.get("erase", meta.get("erase", False))
            label = meta.get("name", key)
            if pkg["kind"] == "micropython":
                return self._upload_python(pkg, port, dev, opts)
            if pkg["kind"] in ("circuitpython", "espruino", "lua"):
                import projects
                return getattr(projects, f"upload_{pkg['kind']}")(self, pkg, port, dev, opts)
            if pkg["kind"] == "sketch":
                files = self._compile_sketch(pkg, chip, opts.get("options", {}), dev)
            elif pkg["kind"] == "esphome":
                import projects
                files = projects.build_esphome(self, pkg, chip, opts.get("options", {}))
            elif pkg["kind"] == "platformio":
                import projects
                files = projects.build_platformio(self, pkg, chip, opts.get("options", {}))
            else:
                files = self._custom_files(pkg, chip)

        verified = self._flash(port, chip, files, int(opts.get("baud") or self.settings.get("baud", 460800)),
                               bool(erase), flash_size=fw.get("flash_size") if source == "fw" else None)
        self.log(f"✔ {label} flashed to {dev['chip_label']}!", "success")
        self._set_current(port, {"name": label, "id": key if source == "fw" else None, "version": "",
                                 "label": label, "empty": False})
        if self.settings.get("auto_monitor", True) and opts.get("monitor", True):
            time.sleep(0.6)
            self.monitor.start(port, int(self.settings.get("monitor_baud", 115200)))
        if opts.get("improv", True) and (fw.get("improv") if source == "fw" else pkg["meta"].get("improv")):
            self.events.emit("improv_offer", port=port, name=label)
        return f"{label} is on your {dev['chip_label']}" + (" · verified ✓" if verified else "")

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
            fw_files = self._fetch_firmware(mp, chip)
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
    def _fetch_firmware(self, fw: dict, chip: str, force=False) -> list[tuple[int, Path]]:
        """Download (or reuse) every file a firmware needs for this chip -> [(offset, path)]."""
        builds = fw.get("builds", {})
        self._check_chip(list(builds.keys()), chip, fw["name"])
        b = builds[chip]
        folder = DOWNLOAD_DIR / fw["id"] / chip
        cached = Catalog.cached_parts(fw["id"], chip)
        fixed = "url" in b and not b.get("zip_member")
        # Fixed "latest" URLs are refreshed weekly; everything else is checked for a newer version.
        if cached and not force and fixed and time.time() - cached[0][1].stat().st_mtime < 7 * 86400:
            self.log(f"Using cached {', '.join(p.name for _, p in cached)}")
            return cached
        self.stage("download", f"Finding latest {fw['name']}...", 0)
        try:
            version, parts = firmware_sources.resolve(b, chip, http_get_text)
            meta_file = folder / "parts.json"
            if cached and not force and meta_file.exists():
                old = json.loads(meta_file.read_text("utf-8"))
                if version and old.get("version") == version:
                    self.log(f"Using cached {fw['name']} {version}")
                    return cached
                if not version and time.time() - old.get("time", 0) < 7 * 86400:
                    self.log(f"Using cached {fw['name']} (checked this week)")
                    return cached
            if version:
                self.log(f"Latest {fw['name']}: {version}")
            tmp = folder / ".incoming"
            shutil.rmtree(tmp, ignore_errors=True)
            tmp.mkdir(parents=True, exist_ok=True)
            names: list[str] = []
            out: list[dict] = []
            for i, part in enumerate(parts, 1):
                name = firmware_sources.file_name(part["url"])
                if name in names:
                    name = f"{i}-{name}"
                names.append(name)
                dest = tmp / name
                label = f"{name} ({i}/{len(parts)})" if len(parts) > 1 else name
                self.log(f"Downloading {part['url']}")

                def prog(done, total, label=label):
                    pct = done * 100 / total if total else None
                    self.stage("download", f"Downloading {label} · {done / 1e6:.1f} MB", pct)
                http_download(part["url"], dest, prog, self._cancel)
                if part.get("zip_member"):
                    self.stage("download", f"Unpacking {name}...", None)
                    dest = firmware_sources.extract_member(dest, part["zip_member"], tmp)
                out.append({"offset": part["offset"], "file": dest.name})
            # swap the new set in, drop the old one
            for old in folder.glob("*"):
                if old.is_file():
                    old.unlink(missing_ok=True)
            for item in out:
                (tmp / item["file"]).replace(folder / item["file"])
            shutil.rmtree(tmp, ignore_errors=True)
            meta_file.write_text(json.dumps({"version": version, "parts": out, "time": time.time()}, indent=1), "utf-8")
            self.events.emit("catalog_changed")
            return [(p["offset"], folder / p["file"]) for p in out]
        except JobCancelled:
            raise
        except Exception as e:
            if cached:
                self.log(f"Offline? ({e}) - using cached {', '.join(p.name for _, p in cached)}", "warn")
                return cached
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
        port = self.port_info(dev.get("port"))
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
        flags = [f for f in m.get("build_flags", []) if re.fullmatch(r"-D\w+(=[\w.]+)?", str(f))]
        uses_tft_espi = "TFT_eSPI" in m.get("libraries", []) or any(
            "TFT_eSPI.h" in f.read_text("utf-8", "replace") for f in sketch_dir.rglob("*")
            if f.suffix.lower() in (".ino", ".h", ".cpp") and f.stat().st_size < 512_000)
        if uses_tft_espi and not any("VSPI_HOST" in f for f in flags):
            # TFT_eSPI 2.5 uses SPI host names the ESP32 Arduino core 3+ no longer has
            flags += ["-DVSPI_HOST=SPI3_HOST", "-DHSPI_HOST=SPI2_HOST"]
        flags = " ".join(flags)
        if flags:  # e.g. TFT_eSPI pins from Screen setup
            cmd += ["--build-property", f"compiler.cpp.extra_flags={flags}",
                    "--build-property", f"compiler.c.extra_flags={flags}"]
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
        app = next((p for p in out_dir.glob("*.ino.bin")), None)
        boot = next(iter(out_dir.glob("*.bootloader.bin")), None)
        parts = next(iter(out_dir.glob("*.partitions.bin")), None)
        fs = None
        if (sketch_dir / "data").is_dir() and values.get("upload_fs", True):
            fs = self._littlefs_image(sketch_dir / "data", parts, work)
        if merged:
            files = [(0x0, self._trim_image(merged, limit=fs[0] if fs else None))]
        elif app and boot and parts:
            files = [(BOOTLOADER_OFFSET.get(chip, 0x0), boot), (0x8000, parts), (0x10000, app)]
        else:
            raise JobError("Compiler output is incomplete (no firmware image found).")
        return files + ([fs] if fs else [])

    @staticmethod
    def _trim_image(path: Path, limit: int | None = None) -> Path:
        """arduino-cli pads merged images to the whole flash with 0xFF. Writing that padding is slow and would
        wipe the filesystem partition, so drop it (rounded up to a 4 KB sector), and stop at `limit`."""
        data = path.read_bytes()
        end = len(data.rstrip(b"\xff"))
        end = min(len(data), (end + 0xFFF) & ~0xFFF)
        if limit is not None:
            if end > limit:
                raise JobError("The program overlaps the filesystem partition.", "Choose a bigger app partition scheme.")
            end = min(end, limit)
        if end == len(data):
            return path
        out = path.with_name(path.name.replace(".merged.bin", ".flash.bin"))
        out.write_bytes(data[:end])
        return out

    def _littlefs_image(self, data_dir: Path, partitions_bin: Path | None, work: Path) -> tuple[int, Path]:
        """Pack a sketch's data/ folder into a LittleFS image for its filesystem partition."""
        import projects
        where = projects._fs_offset(partitions_bin) if partitions_bin else None
        if not where:
            raise JobError("This sketch has a data/ folder, but its partition scheme has no filesystem partition.",
                           "Pick a partition scheme with SPIFFS/LittleFS, or untick 'Also upload the data/ folder'.")
        offset, size = where
        used = sum(f.stat().st_size for f in data_dir.rglob("*") if f.is_file())
        if used > size * 0.9:
            raise JobError(f"The data/ folder ({used // 1024} KB) doesn't fit the {size // 1024} KB filesystem partition.")
        tool = None
        for base in (Path(os.environ.get("LOCALAPPDATA", "")) / "Arduino15", Path.home() / ".arduino15",
                     Path.home() / "Library" / "Arduino15"):
            found = sorted(base.glob("packages/esp32/tools/mklittlefs/*/mklittlefs*"))
            if found:
                tool = found[-1]
                break
        if not tool:
            raise JobError("mklittlefs wasn't found (it comes with the ESP32 Arduino core).",
                           "Press 'Set up Arduino tools' again, then retry.")
        out = work / "littlefs.bin"
        self.stage("compile", f"Packing data/ into a {size // 1024} KB filesystem image...", None)
        lines: list[str] = []
        rc = run_process([str(tool), "-c", str(data_dir), "-p", "256", "-b", "4096", "-s", str(size), str(out)],
                         lines.append, self._cancel)
        if rc != 0 or not out.exists():
            raise JobError("Building the filesystem image failed.", "\n".join(lines[-3:]))
        self.log(f"data/ folder ({used // 1024} KB) packed as LittleFS for {hex(offset)}", "info")
        return offset, out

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
    # flashing over Wi-Fi (OTA) -------------------------------------------------------
    def ota_scan(self) -> dict:
        def job():
            import ota
            self.stage("connect", "Looking for boards on your network...", None)
            devs = ota.discover(3.5, self._cancel)
            self.events.emit("ota_devices", devices=devs)
            return f"Found {len(devs)} board{'s' if len(devs) != 1 else ''} on the network"
        return self._start_job("Wi-Fi flash", job)

    def ota_flash(self, item_id: str, target: dict, opts: dict) -> dict:
        ip = str((target or {}).get("ip", "")).strip()
        chip = (target or {}).get("chip")
        if not re.fullmatch(r"[\w.\-:]+", ip):
            return {"ok": False, "error": "Enter the board's IP address or name."}
        if chip not in CHIP_LABELS:
            return {"ok": False, "error": "Choose which chip the board has."}

        def job():
            import ota, projects
            method = target.get("method") or "http"
            source, _, key = item_id.partition(":")
            label = (self.catalog.firmware[key]["name"] if source == "fw" else self.catalog.packages[key]["meta"]["name"])
            self.log(f"━━━ {label} → {ip} over Wi-Fi ━━━", "accent")
            pkg = self.catalog.packages.get(key) if source == "pkg" else None
            if pkg and pkg["kind"] == "esphome" and method == "esphome":
                return projects.esphome_ota(self, pkg, chip, opts.get("options", {}), ip)
            if pkg and pkg["kind"] in ("micropython", "circuitpython", "espruino", "lua"):
                raise JobError("Scripts are copied over USB, not Wi-Fi.", "Plug the board in to update its scripts.")
            files = self._files_for(item_id, chip, opts, {"chip": chip, "port": None})[0]
            work = APP_DIR / "cache" / "ota"
            work.mkdir(parents=True, exist_ok=True)
            image = ota.app_image(files, chip, work)
            info = importer.inspect_bin(image)
            if info.get("chip") and info["chip"] != chip:
                raise JobError(f"That build is for {CHIP_LABELS.get(info['chip'])}, not {CHIP_LABELS[chip]}.")
            size = image.stat().st_size
            self.log(f"Sending {image.name} ({size // 1024} KB) by {'ArduinoOTA' if method == 'espota' else 'web updater'}", "info")

            def prog(done, total):
                self.stage("flash", f"Sending over Wi-Fi · {done // 1024} / {total // 1024} KB", done * 100 / total)
            try:
                if method == "espota":
                    port = int(target.get("port") or (8266 if chip == "esp8266" else 3232))
                    ota.espota_upload(ip, port, image, target.get("password", ""), prog, self._cancel)
                elif method == "esphome":
                    raise ota.OtaError("Boards running ESPHome are updated from their ESPHome project (upload its .yaml), "
                                       "or through their web server if it's turned on (choose 'Web updater').")
                else:
                    ota.http_upload(ip, image, method, target.get("password", ""), prog, int(target.get("port") or 80))
            except ota.OtaError as e:
                raise JobError(f"Over-the-air update failed: {e}",
                               "Check the board is on the same network, and that this computer's firewall allows the app.")
            self.log(f"✔ {label} sent to {ip}. The board restarts with it in a few seconds.", "success")
            return f"{label} is on {target.get('name') or ip}"
        return self._start_job("Wi-Fi flash", job)

    def _files_for(self, item_id: str, chip: str, opts: dict, dev: dict) -> tuple[list[tuple[int, Path]], str, bool]:
        """Build or fetch everything flashing item_id needs -> (files, label, erase)."""
        source, _, key = item_id.partition(":")
        if source == "fw":
            fw = self.catalog.firmware[key]
            return self._fetch_firmware(fw, chip), fw["name"], bool(opts.get("erase", fw.get("erase", False)))
        pkg = self.catalog.packages[key]
        m = pkg["meta"]
        values = opts.get("options", {})
        if pkg["kind"] == "sketch":
            files = self._compile_sketch(pkg, chip, values, dev)
        elif pkg["kind"] in ("esphome", "platformio"):
            import projects
            files = getattr(projects, f"build_{pkg['kind']}")(self, pkg, chip, values)
        else:
            files = self._custom_files(pkg, chip)
        return files, m.get("name", key), bool(opts.get("erase", m.get("erase", False)))

    # Wi-Fi setup over USB (Improv) ---------------------------------------------------
    def _improv_session(self, port: str):
        import improv
        if self.monitor.running:
            self.monitor.stop()
            time.sleep(0.3)
        self._check_port(port)
        self.stage("connect", "Asking the board about Wi-Fi setup...", None)
        try:
            imp = improv.Improv(port, 115200, self._cancel)
        except Exception as e:
            raise JobError(f"Couldn't open {port}: {e}", "Close any other program using the port.")
        info = imp.hello(20)
        if not info:
            imp.close()
            raise JobError("This firmware doesn't support Wi-Fi setup over USB.",
                           "Use the board's own setup instead: most firmware opens a Wi-Fi hotspot you can join "
                           "from your phone (see its description).")
        what = " ".join(x for x in (info["firmware"], info["version"]) if x) or "The board"
        self.log(f"{what} supports Wi-Fi setup over USB ({info['state']})", "info")
        return imp, info

    def wifi_scan(self, port: str) -> dict:
        def job():
            import improv
            imp, info = self._improv_session(port)
            try:
                self.stage("connect", "Looking for Wi-Fi networks...", None)
                try:
                    nets = imp.scan()
                except improv.ImprovError:
                    nets = []  # older firmware can't scan; the name is typed in instead
            finally:
                imp.close()
            self.events.emit("improv", port=port, info=info, networks=nets)
            self._resume_monitor(port)
            return f"Found {len(nets)} Wi-Fi network{'s' if len(nets) != 1 else ''}" if nets else "Ready for Wi-Fi details"
        return self._start_job("Wi-Fi setup", job)

    def wifi_setup(self, port: str, ssid: str, password: str) -> dict:
        ssid = (ssid or "").strip()
        if not ssid:
            return {"ok": False, "error": "Choose or type the Wi-Fi network name."}

        def job():
            import improv
            imp, info = self._improv_session(port)
            try:
                self.stage("connect", f"Connecting the board to {ssid}...", None)
                self.log(f"Sending Wi-Fi details for '{ssid}' to the board", "accent")
                try:
                    urls = imp.provision(ssid, password or "")
                except improv.ImprovError as e:
                    raise JobError(f"Wi-Fi setup failed: {e}.", "Check the password, and that it's a 2.4 GHz network "
                                                               "(ESP32 boards can't use 5 GHz).")
            finally:
                imp.close()
            self.settings["last_ssid"] = ssid
            save_settings(self.settings)
            self.log(f"✓ The board joined '{ssid}'" + (f": {', '.join(urls)}" if urls else ""), "success")
            self.events.emit("improv", port=port, info=info, connected=True, ssid=ssid, urls=urls)
            self._resume_monitor(port)
            return f"Connected to {ssid}" + (f" · {urls[0]}" if urls else "")
        return self._start_job("Wi-Fi setup", job)

    def _resume_monitor(self, port: str):
        if self.settings.get("auto_monitor", True):
            time.sleep(0.3)
            self.monitor.start(port, int(self.settings.get("monitor_baud", 115200)))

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

    # -- what's on the board -------------------------------------------------------------
    def board_contents(self, port: str) -> dict:
        """Partition map, programs, saved settings and filesystems. Read-only."""
        def job():
            import flashview
            dev = self._prepare_read(port)
            self.log(f"━━━ Reading what's on the {dev['chip_label']} on {port} ━━━", "accent")
            self.stage("read", "Connecting...", None)
            try:
                with flashview.BoardReader(port, int(self.settings.get("baud", 460800)), self._cancel) as r:
                    info = flashview.scan(r, dev["chip"], self._flash_bytes(dev.get("flash")),
                                          lambda t: self.stage("read", t, None))
            except InterruptedError:
                raise JobCancelled()
            except Exception as e:
                raise JobError(f"Couldn't read the board: {e}", "Close other programs using the port, or hold BOOT and try again.")
            info.update(port=port, chip=dev["chip"], chip_label=dev["chip_label"], flash=dev.get("flash"),
                        time=time.strftime("%H:%M:%S"))
            self.events.emit("board_contents", **info)
            apps = [p for p in info["partitions"] if p["group"] == "app" and not p["app"]["empty"]]
            settings = sum(len(p.get("settings") or []) for p in info["partitions"])
            return (f"{len(info['partitions'])} partitions · {len(apps)} program{'s' if len(apps) != 1 else ''}"
                    f" · {settings} saved setting{'s' if settings != 1 else ''}")
        return self._start_job("Board contents", job)

    def board_files(self, port: str, region: dict) -> dict:
        """Read one filesystem region (from the board_contents scan) and list its files."""
        try:
            label = str(region["label"])[:40]
            part = {"offset": int(region["offset"]), "size": int(region["size"]), "subtype": int(region.get("subtype", 0))}
        except (KeyError, TypeError, ValueError):
            return {"ok": False, "error": "Read the board again first."}
        if part["offset"] % 0x1000 or part["size"] % 0x1000 or not 0x1000 <= part["size"] <= 0x4000000:
            return {"ok": False, "error": "That region doesn't look like a filesystem."}

        def job():
            import flashview
            dev = self._prepare_read(port)
            flash = self._flash_bytes(dev.get("flash"))
            if flash and part["offset"] + part["size"] > flash:
                raise JobError("That region is past the end of this board's flash. Read the board again.")
            with flashview.BoardReader(port, int(self.settings.get("baud", 460800)), self._cancel) as r:
                fmt = flashview.fs_format(r.read(part["offset"], min(0x2000, part["size"])), part["subtype"])
                if fmt == "empty":
                    self.events.emit("board_files", port=port, label=label, format=fmt, files=[], folder="")
                    return f"{label} is empty"
                if fmt not in ("littlefs", "spiffs"):
                    raise JobError(f"{label} uses a {fmt.upper()} filesystem, which the app can't list yet.")
                self.log(f"Reading the {part['size'] // 1024} KB {fmt} filesystem in {label}...", "accent")
                t0 = time.time()

                def prog(done, total):
                    left = (total - done) * (time.time() - t0) / max(done, 1)
                    self.stage("read", f"Reading files from {label} · {done // 1024} / {total // 1024} KB"
                               + (f" · about {left:.0f} s left" if done > 65536 else ""), done * 100 / total)
                try:
                    data = r.read(part["offset"], part["size"], prog)
                except InterruptedError:
                    raise JobCancelled()
            work = APP_DIR / "cache" / "board-files" / f"{dev['chip']}-{re.sub(r'[^\w.-]+', '_', label)}"
            shutil.rmtree(work, ignore_errors=True)
            work.mkdir(parents=True, exist_ok=True)
            (work / "image.bin").write_bytes(data)
            try:
                files = flashview.unpack_fs(work / "image.bin", fmt, part["size"], work / "files")
            except (OSError, FileNotFoundError) as e:
                raise JobError(str(e))
            self.events.emit("board_files", port=port, label=label, format=fmt, files=files,
                             folder=str(work / "files"))
            total = sum(f["size"] for f in files)
            self.log(f"✔ {len(files)} file{'s' if len(files) != 1 else ''} in {label} ({total / 1024:.1f} KB)", "success")
            return f"{len(files)} file{'s' if len(files) != 1 else ''} in {label}"
        return self._start_job("Board files", job)

    def open_board_files(self, folder: str) -> dict:
        root = (APP_DIR / "cache" / "board-files").resolve()
        path = Path(folder).resolve()
        if root not in path.parents or not path.is_dir():
            return {"ok": False, "error": "Those files aren't there any more. Read them again."}
        open_path(path)
        return {"ok": True}

    def _prepare_read(self, port: str) -> dict:
        if not port:
            raise JobError("No board connected.")
        if self.monitor.running and self.monitor.port == port:
            self.monitor.stop()
        self._check_port(port)
        dev = self.devices.get(port)
        if not dev:
            self._identify(port, quiet=True, probe=False)
            dev = self.devices[port]
        return dev

    def run_from_ram(self, port: str, path: str) -> dict:
        """Load a program into RAM and start it: nothing on the flash changes, and a reset brings the old one back."""
        def job():
            img = Path(path)
            if not img.is_file():
                raise JobError("That file doesn't exist any more.")
            chip = importer.ram_only(img)
            if not chip:
                raise JobError("That program can't run from RAM.",
                               "Only programs linked to run from RAM can (built with esptool elf2image from a RAM-linked "
                               "ELF, like test stubs). Normal firmware has to be flashed.")
            if self.monitor.running:
                self.monitor.stop()
            self._check_port(port)
            dev = self.devices.get(port)
            if dev and dev.get("chip") and dev["chip"] != chip:
                raise JobError(f"That program is for {CHIP_LABELS.get(chip, chip)}, but the board is "
                               f"{CHIP_LABELS.get(dev['chip'], dev['chip'])}.")
            self.log(f"━━━ Running {img.name} from RAM on {port} ━━━", "accent")
            self.stage("flash", "Loading into RAM...", None)
            lines: list[str] = []
            # --no-stub: esptool's own helper program lives in RAM too and would collide with the one being loaded
            rc = run_process(esptool_cmd(["--chip", chip, "--port", port, "--baud", str(self.settings.get("baud", 460800)),
                                          "--no-stub", "--after", _c("no-reset"), _c("load-ram"), str(img)]),
                             lambda l: (lines.append(l), self.log(l, "dim")), self._cancel)
            if rc != 0:
                raise JobError("Loading into RAM failed.", esptool_hint("\n".join(lines)))
            self.log("✔ Running from RAM. Press the board's reset button to go back to the program on its flash.", "success")
            if self.settings.get("auto_monitor", True):
                self.monitor.start(port, int(self.settings.get("monitor_baud", 115200)))
            return f"{img.name} is running from RAM"
        return self._start_job("Run from RAM", job)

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

    def _flash(self, port: str, chip: str, files: list[tuple[int, Path]], baud: int, erase: bool,
               flash_size: str | None = None):
        args = ["--chip", chip, "--port", port, "--baud", str(baud),
                "--before", _c("default-reset"), "--after", _c("hard-reset"), _c("write-flash")]
        if flash_size:  # e.g. "detect": re-flag the bootloader for this board's real flash size
            args += ["--flash-size" if ESPTOOL_V5 else "--flash_size", flash_size]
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
        return self._report_upload(results)

    def _report_upload(self, results: list[dict]) -> dict:
        for r in results:
            if r["status"] == "skipped":
                self.log(f"Upload: skipped {r['name']} - {r['detail']}", "warn")
            else:
                self.log(f"Upload: {r['status']} {r['kind']} '{r['name']}' -> {r['where']} ({r['detail']})", "ok")
        for r in results:
            if r["status"] != "skipped" and r.get("id"):
                self._espnow_note("pkg:" + str(r["id"]).split(":")[-1], uploaded=True)
        self.events.emit("catalog_changed")
        if any(r["kind"] == "library" for r in results):
            self.events.emit("libraries_changed")
        self.events.emit("uploaded", results=results, user_libraries=self.catalog.user_libraries())
        return {"ok": True, "results": results}

    # ESP-NOW links -------------------------------------------------------------------
    def _espnow_note(self, item_id: str, uploaded: bool = False) -> None:
        """One log line about a project's ESP-NOW link (never the keys themselves)."""
        if not item_id.startswith("pkg:"):
            return
        try:
            s = self.catalog.espnow_summaries().get(item_id)
        except Exception:
            return
        if not s:
            return
        bits = [f"channel {s['channel']}" if s["channel"] else "channel not set in the code",
                f"tag {s['tag']}" if s["tag"] else None,
                "encrypted" if s["pmk"] and s["lmk"] else "not fully encrypted"]
        who = (" · pairs with " + ", ".join(p["name"] for p in s["paired"])) if s["paired"] else \
              (" · no other project in your library has the same keys" if s["pmk"] or s["lmk"] else "")
        self.log("📶 ESP-NOW link: " + " · ".join(b for b in bits if b) + who, "accent")
        for w in s["warnings"]:
            self.log("   ⚠ " + w, "warn")
        for n in s["near"]:
            self.log(f"   ⚠ {n['name']} uses some of the same settings, but its {', '.join(n['differs'])} "
                     "differ, so the two boards won't talk to each other.", "warn")
        if uploaded and s["paired"]:
            self.log("   Flash every board in the pair, so they all have the same keys.", "dim")

    def espnow_new_keys(self, item_ids: list[str], channel=None, source: str | None = None) -> dict:
        """Write the same PMK + LMK (and optionally channel) into these projects, so they pair.
        The keys are new random ones, or copied from the `source` project."""
        import espnowkeys
        ids = [str(i).split(":", 1)[-1] for i in (item_ids or [])]
        src = None
        if source:
            sid = str(source).split(":", 1)[-1]
            src = self.catalog.espnow_info(sid)
            if not src or not (src["pmk"] or src["lmk"]):
                return {"ok": False, "error": "That project has no keys to copy."}
        if not ids:
            return {"ok": False, "error": "Pick at least one project."}
        try:
            channel = int(channel) if channel not in (None, "", "keep") else None
        except (TypeError, ValueError):
            return {"ok": False, "error": "The channel must be a number from 1 to 13."}
        if channel is not None and not 1 <= channel <= 13:
            return {"ok": False, "error": "The channel must be a number from 1 to 13."}
        with self._upload_lock:
            targets = []
            for pid in ids:
                pkg = self.catalog.packages.get(pid)
                info = self.catalog.espnow_info(pid)
                if not pkg or not info:
                    return {"ok": False, "error": f"{pid} doesn't use ESP-NOW."}
                if not pkg["user"]:
                    return {"ok": False, "error": f"{pkg['meta'].get('name', pid)} is a built-in example. "
                                                  "Upload your own copy to change its keys."}
                if not (info["pmk"] or info["lmk"]):
                    return {"ok": False, "error": f"No keys were found in {pkg['meta'].get('name', pid)}'s code "
                                                  "to replace. Add a PMK and LMK setting first."}
                if channel is not None and not info["channel"]:
                    return {"ok": False, "error": f"{pkg['meta'].get('name', pid)} doesn't set its channel "
                                                  "in a way the app can change. Leave the channel as it is."}
                targets.append((pid, pkg, info))
            link = espnowkeys.new_link(channel=channel)
            if src:   # copy: its keys, tag and (unless a channel was picked) its channel
                for what in ("pmk", "lmk"):
                    if src[what]:
                        link[what] = src[what]["value"]
                link["tag"] = src["tag"]["value"] if src["tag"] else None
                if channel is None and src["channel"]:
                    link["channel"] = src["channel"]["value"]
            changed = []
            for pid, pkg, info in targets:
                try:
                    done = espnowkeys.apply(Path(pkg["dir"]), info, link)
                except (ValueError, OSError, UnicodeDecodeError) as e:
                    return {"ok": False, "error": f"Couldn't update {pkg['meta'].get('name', pid)}: {e}",
                            "changed": changed}
                changed.append({"name": pkg["meta"].get("name", pid), "where": done})
                self.catalog._espnow_cache.pop(pid, None)
        names = " and ".join(c["name"] for c in changed) if len(changed) <= 2 else f"{len(changed)} projects"
        src_name = src and self.catalog.packages[str(source).split(":", 1)[-1]]["meta"].get("name", source)
        self.log((f"🔑 Keys from {src_name} copied into {names}" if src else f"🔑 New ESP-NOW keys written into {names}") + (f" (channel {channel})" if channel else "") + ".", "success")
        for c in changed:
            self.log(f"   {c['name']}: " + ", ".join(c["where"]), "dim")
        self.log("   Flash every one of these boards again. Boards with the old keys can't talk to them any more. "
                 "The files you originally uploaded from aren't changed.", "dim")
        self.events.emit("catalog_changed", items=self.catalog.items())
        return {"ok": True, "changed": changed, "fp": espnowkeys.link_id(espnowkeys.scan(Path(targets[0][1]["dir"])))}

    def espnow_pair(self, pairs: list[dict], channel=None, opts: dict | None = None, source: str | None = None) -> dict:
        """Pair boards that are all plugged in now: make fresh keys, write them into each board's project
        (the same project, or different ones such as a transmitter and a receiver), then flash every board."""
        try:
            pairs = [{"port": str(x["port"]), "item": "pkg:" + str(x["item"]).split(":", 1)[-1]} for x in (pairs or [])]
        except (KeyError, TypeError):
            return {"ok": False, "error": "Choose a project for each board."}
        ports = [x["port"] for x in pairs]
        if len(pairs) < 2:
            return {"ok": False, "error": "Plug in at least two boards and choose a project for each."}
        if len(set(ports)) != len(ports):
            return {"ok": False, "error": "Each board can only be in the pairing once."}
        connected = {p["device"] for p in self.ports}
        missing = [p for p in ports if p not in connected]
        if missing:
            return {"ok": False, "error": f"{', '.join(missing)} isn't plugged in. Both boards must be connected at the same time."}
        for x in pairs:
            info = self.catalog.espnow_info(x["item"].split(":", 1)[1])
            if not info:
                return {"ok": False, "error": f"{x['item'][4:]} doesn't use ESP-NOW."}
        opts = dict(opts or {})

        def job():
            # 1. make sure every board answers before any keys change
            for i, x in enumerate(pairs, 1):
                self.stage("connect", f"Checking board {i} of {len(pairs)} on {x['port']}...", None)
                if self.monitor.running:
                    self.monitor.stop()
                self._check_port(x["port"])
                if x["port"] not in self.devices:
                    self._identify(x["port"], quiet=True, probe=False)
                if x["port"] not in self.devices:
                    raise JobError(f"The board on {x['port']} didn't answer.", "Check its cable, then try again. No keys were changed.")
            # 2. fresh keys into every project used
            items = list(dict.fromkeys(x["item"] for x in pairs))
            r = self.espnow_new_keys(items, channel, source)
            if not r.get("ok"):
                raise JobError(r.get("error", "Couldn't write the new keys."))
            # 3. flash each board with its own project
            done, failed = [], []
            names = {it["id"]: it["name"] for it in self.catalog.items()}
            saved = self.settings.get("sketch_options", {})
            for i, x in enumerate(pairs, 1):
                name = names.get(x["item"], x["item"])
                self.log(f"━━━ Pairing board {i} of {len(pairs)}: {name} → {x['port']} ━━━", "accent")
                try:
                    self._upload(x["item"], x["port"], dict(opts, monitor=False, improv=False,
                                                         options=dict(saved.get(x["item"][4:], {}))))
                    done.append(f"{name} on {x['port']}")
                except JobCancelled:
                    raise
                except Exception as e:
                    failed.append(x["port"])
                    self.log(f"✖ {x['port']}: {e}" + (f" ({e.hint})" if isinstance(e, JobError) and e.hint else ""), "err")
            if failed:
                raise JobError(f"Paired {len(done)} of {len(pairs)} boards. {', '.join(failed)} still has the old keys.",
                               "Fix the problem shown in the log, then flash that board with its project again "
                               "(the new keys are already in it).")
            self.log(f"🔗 Paired: {' + '.join(done)}. They now share new keys" + (f" on channel {channel}" if channel not in (None, '', 'keep') else "") + ".", "success")
            return f"Paired {len(done)} boards" + (" with the copied keys" if source else " with new keys")
        return self._start_job("Pairing", job)

    # ------------------------------------------------------------------ screen setup
    SCREEN_KINDS = ("sketch", "micropython")

    def _screen_pkg(self, item_id: str) -> tuple[str, dict]:
        pid = str(item_id or "").split(":", 1)[-1]
        pkg = self.catalog.packages.get(pid)
        if not pkg or pkg["kind"] not in self.SCREEN_KINDS:
            raise ValueError("Pick an Arduino sketch or a MicroPython project.")
        return pid, pkg

    @staticmethod
    def _fetch_small(url: str) -> bytes:
        """Download a small file (a MicroPython screen driver) into memory."""
        req = urllib.request.Request(url, headers={"User-Agent": USER_AGENT})
        with urllib.request.urlopen(req, timeout=30) as r:
            data = r.read(2_000_001)
        if len(data) > 2_000_000:
            raise ValueError("That download is too big to be a screen driver.")
        return data

    def screen_catalog(self) -> dict:
        """Screens, module pin rows, chips, and the projects a screen can be set up in."""
        import screens
        out = screens.catalog()
        projects = []
        for pid, pkg in self.catalog.packages.items():
            if pkg["kind"] not in self.SCREEN_KINDS:
                continue
            m = pkg["meta"]
            has_opts = any(screens._role_for_name(o.get("key", "")) for o in m.get("options", []))
            if not pkg["user"] and not has_opts:
                continue  # the app's own examples can't be edited
            projects.append({"id": "pkg:" + pid, "name": m.get("name", pid), "kind": pkg["kind"],
                             "user": bool(pkg["user"])})
        out["projects"] = sorted(projects, key=lambda p: (not p["user"], p["name"].lower()))
        out["saved"] = self.settings.get("screens", {})
        return out

    def screen_pins(self, chip: str, setup: dict) -> dict:
        """The signals this screen needs, a pin menu for each, suggested pins and a check of the chosen ones."""
        import screens
        if chip not in screens.CHIPS:
            return {"ok": False, "error": f"Screen setup doesn't know the {CHIP_LABELS.get(chip, chip)} yet."}
        try:
            screen, size, header = screens._setup(setup or {})
        except ValueError as e:
            return {"ok": False, "error": str(e)}
        roles = screens.header_roles(header)
        return {"ok": True, "roles": roles, "suggested": screens.suggest(chip, setup),
                "menus": {r["role"]: screens.pin_menu(chip, r["role"]) for r in roles},
                "check": screens.check(chip, setup)}

    def screen_check(self, chip: str, setup: dict) -> dict:
        import screens
        try:
            out = {"ok": True, **screens.check(chip, setup or {})}
            try:
                out["mp_driver"] = screens.mp_driver_for(setup or {}, chip)
            except (ValueError, KeyError, TypeError):
                out["mp_driver"] = None
            return out
        except (ValueError, KeyError, TypeError) as e:
            return {"ok": False, "error": str(e)}

    def _screen_plan(self, item_id: str, setup: dict, chip: str):
        import screens
        pid, pkg = self._screen_pkg(item_id)
        chk = screens.check(chip, setup)
        if not chk["ok"]:
            raise ValueError("Fix the pins marked in red first.")
        plan = screens.plan(Path(pkg["dir"]), pkg["kind"], setup, chip, options=pkg["meta"].get("options", []))
        if plan["mode"] != "options" and not pkg["user"]:
            raise ValueError("This is one of the app's own examples, so its code can't be changed. "
                             "Make a screen test project instead, or upload your own copy.")
        return pid, pkg, plan

    @staticmethod
    def _plan_view(folder: Path, plan: dict) -> dict:
        """The plan as the UI shows it: one before / after per changed line."""
        lines: dict[tuple, dict] = {}
        texts: dict[str, str] = {}
        for c in plan.get("changes", []):
            key = (c["file"], c["line"])
            if c["start"] == c["end"] and not c["old"]:  # a new line
                lines[(c["file"], c["line"], "add")] = {"file": c["file"], "line": c["line"], "before": "",
                                                       "after": c["new"].strip()}
                continue
            text = texts.setdefault(c["file"], (folder / c["file"]).read_text("utf-8"))
            ls = text.rfind("\n", 0, c["start"]) + 1
            le = text.find("\n", c["start"])
            le = le if le >= 0 else len(text)
            row = lines.setdefault(key, {"file": c["file"], "line": c["line"], "before": text[ls:le].strip(),
                                         "_edits": [], "_ls": ls, "_text": text[ls:le]})
            row["_edits"].append((c["start"] - ls, c["end"] - ls, c["new"]))
        out = []
        for row in sorted(lines.values(), key=lambda r: (r["file"], r["line"])):
            if "_edits" in row:
                t = row["_text"]
                for a, b, new in sorted(row["_edits"], reverse=True):
                    t = t[:a] + new + t[b:]
                row = {"file": row["file"], "line": row["line"], "before": row["before"], "after": t.strip()}
            out.append(row)
        return {"mode": plan["mode"], "lines": out, "adds": plan.get("adds", []), "notes": plan.get("notes", []),
                "libs": plan.get("libs", []), "missing": plan.get("missing", []),
                "options": {k: {"label": v["label"], "value": v["value"]} for k, v in plan.get("options", {}).items()},
                "build_flags": plan.get("build_flags", [])}

    def screen_plan(self, item_id: str, setup: dict, chip: str) -> dict:
        """What Screen setup would change in a project (nothing is changed yet)."""
        try:
            pid, pkg, plan = self._screen_plan(item_id, setup, chip)
            if not plan.get("ok", True):
                return {"ok": False, "error": " ".join(plan.get("notes", [])) or "Can't set up this screen here."}
            return {"ok": True, **self._plan_view(Path(pkg["dir"]), plan)}
        except (ValueError, OSError, KeyError) as e:
            return {"ok": False, "error": str(e)}

    def screen_apply(self, item_id: str, setup: dict, chip: str) -> dict:
        """Write the screen's pins (and, if there's no screen code yet, the code) into a project."""
        import screens
        try:
            pid, pkg, plan = self._screen_plan(item_id, setup, chip)
            name = pkg["meta"].get("name", pid)
            screen, size, header = screens._setup(setup)
            if plan["mode"] == "options":
                vals = self.settings.setdefault("sketch_options", {}).setdefault(pid, {})
                for key, o in plan["options"].items():
                    vals[key] = f"0x{o['value']:02X}" if o["role"] == "addr" else o["value"]
                done = [f"{k} = {vals[k]}" for k in plan["options"]]
            else:
                if not plan.get("ok", True):
                    raise ValueError(" ".join(plan.get("notes", [])))
                res = screens.apply(Path(pkg["dir"]), pkg["kind"], setup, chip, fetch=self._fetch_small,
                                    entry=pkg["meta"].get("entry"))
                done = res.get("done", [])
            self.settings.setdefault("screens", {})[pid] = {k: setup.get(k) for k in ("screen", "size", "header", "pins", "addr")}
            save_settings(self.settings)
        except (ValueError, OSError, KeyError, urllib.error.URLError) as e:
            return {"ok": False, "error": str(e)}
        self.log(f"🖥️ {screen['name']} {size['label']} set up in {name}: " + ("; ".join(done) or "nothing needed changing"),
                 "success")
        for n in plan.get("notes", []):
            self.log("   " + n, "warn")
        self.catalog.reload()
        self.events.emit("catalog_changed", items=self.catalog.items())
        return {"ok": True, "mode": plan["mode"], "done": done, "item_id": "pkg:" + pid,
                "sketch_options": self.settings.get("sketch_options", {}).get(pid)}

    def screen_new(self, kind: str, setup: dict, chip: str) -> dict:
        """A new test project for the screen, in the library."""
        import screens
        if kind not in self.SCREEN_KINDS:
            return {"ok": False, "error": "Pick Arduino or MicroPython."}
        try:
            if not screens.check(chip, setup)["ok"]:
                raise ValueError("Fix the pins marked in red first.")
            screen, size, header = screens._setup(setup)
            sub = importer.SKETCH_DIR if kind == "sketch" else importer.MICROPYTHON_DIR
            dest = importer._unique_dir(LIB_DIR / sub, importer.slugify(f"screen-test-{screen['id']}"),
                                        set(self.catalog.packages))
            screens.new_project(dest, kind, setup, chip, fetch=self._fetch_small)
        except (ValueError, OSError, urllib.error.URLError) as e:
            return {"ok": False, "error": str(e)}
        self.settings.setdefault("screens", {})[dest.name] = {k: setup.get(k) for k in ("screen", "size", "header", "pins", "addr")}
        save_settings(self.settings)
        self.catalog.reload()
        self.events.emit("catalog_changed", items=self.catalog.items())
        self.log(f"🖥️ Made a screen test project for the {screen['name']}: library/{sub}/{dest.name}", "success")
        return {"ok": True, "item_id": "pkg:" + dest.name}

    def screen_from_board(self, port: str) -> dict:
        """Copy the scripts off a board running MicroPython into a new library project."""
        def job():
            import flashview
            dev = self._prepare_read(port)
            self.log(f"━━━ Reading the scripts on the {dev['chip_label']} on {port} ━━━", "accent")
            self.stage("read", "Connecting...", None)
            try:
                with flashview.BoardReader(port, int(self.settings.get("baud", 460800)), self._cancel) as r:
                    info = flashview.scan(r, dev["chip"], self._flash_bytes(dev.get("flash")),
                                          lambda t: self.stage("read", t, None))
                    fs = [p for p in info["partitions"] if p["group"] == "fs" and p.get("format") in ("littlefs", "spiffs")]
                    if not fs:
                        raise JobError("There are no files on this board to read.",
                                       "Scripts live on boards running MicroPython. An Arduino program is compiled "
                                       "before it's flashed, so its code isn't on the board: pick the sketch from "
                                       "your library instead.")
                    part = fs[0]
                    t0 = time.time()

                    def prog(done, total):
                        left = (total - done) * (time.time() - t0) / max(done, 1)
                        self.stage("read", f"Reading files · {done // 1024} / {total // 1024} KB"
                                   + (f" · about {left:.0f} s left" if done > 65536 else ""), done * 100 / total)
                    data = r.read(part["offset"], part["size"], prog)
            except InterruptedError:
                raise JobCancelled()
            work = APP_DIR / "cache" / "board-files" / f"{dev['chip']}-scripts"
            shutil.rmtree(work, ignore_errors=True)
            work.mkdir(parents=True)
            (work / "image.bin").write_bytes(data)
            src = work / "board-scripts"
            files = flashview.unpack_fs(work / "image.bin", part["format"], part["size"], src)
            if not any(f["path"].endswith(".py") for f in files):
                raise JobError("The board has files, but no Python scripts.")
            with self._upload_lock:
                results = importer.Sorter(LIB_DIR, set(self.catalog.packages)).add_paths([str(src)])
                made = next((r for r in results if r["status"] != "skipped" and r.get("id")), None)
                if not made:
                    raise JobError("Couldn't add the board's scripts to the library.")
                pid = str(made["id"]).split(":")[-1]
                meta_file = LIB_DIR / importer.MICROPYTHON_DIR / pid / "package.json"
                if meta_file.exists():
                    meta = json.loads(meta_file.read_text("utf-8"))
                    meta["name"] = f"Scripts from the {dev['chip_label']} ({time.strftime('%d %b %H:%M')})"
                    meta_file.write_text(json.dumps(meta, indent=2, ensure_ascii=False), "utf-8")
                self.catalog.reload()
            self.events.emit("catalog_changed", items=self.catalog.items())
            self.events.emit("screen_project", item_id="pkg:" + pid)
            n = sum(1 for f in files if f["path"].endswith(".py"))
            self.log(f"✔ Copied {len(files)} file{'s' if len(files) != 1 else ''} ({n} Python) off the board "
                     f"into library/{importer.MICROPYTHON_DIR}/{pid}", "success")
            return f"{n} script{'s' if n != 1 else ''} copied off the board"
        return self._start_job("Board scripts", job)

    def espnow_lines(self, item_id: str) -> dict:
        """The exact lines holding a project's link settings, to copy back into the original source."""
        pid = str(item_id).split(":", 1)[-1]
        info = self.catalog.espnow_info(pid)
        pkg = self.catalog.packages.get(pid)
        if not info or not pkg:
            return {"ok": False, "error": "That project doesn't use ESP-NOW."}
        rows = []
        for what in ("channel", "tag", "pmk", "lmk"):
            k = info.get(what)
            if not k:
                continue
            text = (Path(pkg["dir"]) / k["file"]).read_text("utf-8", errors="replace")
            start = text.rfind("\n", 0, k["start"]) + 1
            end = text.find("\n", k["end"])
            rows.append({"what": what, "file": k["file"], "line": k["line"],
                         "text": text[start:end if end >= 0 else len(text)].rstrip("\r")})
        return {"ok": True, "lines": rows}

    # install from a link -------------------------------------------------------------
    GITHUB_RE = re.compile(r"^https?://(?:www\.)?github\.com/([\w.-]+)/([\w.-]+?)(?:\.git)?"
                           r"(?:/(releases(?:/tag/([^/?#]+)|/latest)?|tree/([^?#]+)|blob/([^?#]+)))?/?(?:[?#].*)?$")
    FILE_EXT = (".bin", ".zip", ".ino", ".py", ".mpy", ".json", ".yaml", ".yml", ".js", ".lua", ".h", ".cpp", ".c")

    def import_link(self, url: str) -> dict:
        """Install from a link: a GitHub repo / release / file, a project's web-install page,
        an ESP Web Tools manifest, or a direct link to a .bin / .zip / sketch / script."""
        url = (url or "").strip().strip("<>\"'")
        if re.fullmatch(r"[\w.-]+/[\w.-]+", url):  # owner/repo
            url = "https://github.com/" + url
        if url.startswith(("github.com/", "www.")):
            url = "https://" + url
        if not re.match(r"^https?://[^\s/]+\.[^\s]+$", url):
            return {"ok": False, "error": "That doesn't look like a web link."}

        def job():
            work = APP_DIR / "cache" / "link-import" / str(int(time.time() * 1000))
            work.mkdir(parents=True, exist_ok=True)
            try:
                self.log(f"Importing {url}", "accent")
                fetch = lambda u: self._link_download(u, work)
                paths, source = self._resolve_link(url, work, fetch)
                self.stage("download", "Sorting what was downloaded...", None)
                with self._upload_lock:
                    results = importer.Sorter(LIB_DIR, set(self.catalog.packages), fetch=fetch,
                                              source_url=source).add_paths([str(p) for p in paths])
                    self.catalog.reload()
                self._report_upload(results)
                added = [r for r in results if r["status"] != "skipped"]
                if not added:
                    raise JobError("Nothing that can be flashed was found at that link.",
                                   results[0]["detail"] if results else "")
                return f"Imported {len(added)} item{'s' if len(added) > 1 else ''} from the link"
            finally:
                shutil.rmtree(work, ignore_errors=True)
        return self._start_job("Import link", job)

    def _link_download(self, url: str, work: Path, name: str | None = None) -> Path:
        name = name or firmware_sources.file_name(url)
        dest = work / "files" / name
        n = 1
        while dest.exists():
            n += 1
            dest = work / "files" / f"{n}-{name}"
        self.log(f"Downloading {url}", "dim")

        def prog(done, total):
            self.stage("download", f"Downloading {name} · {done / 1e6:.1f} MB", done * 100 / total if total else None)
        http_download(url, dest, prog, self._cancel)
        return dest

    def _resolve_link(self, url: str, work: Path, fetch) -> tuple[list[Path], str | None]:
        """-> (local files/folders to sort, URL a manifest's relative paths are based on)."""
        self.stage("download", "Looking at the link...", None)
        gh = self.GITHUB_RE.match(url)
        if gh:
            return self._resolve_github(gh, work, fetch)
        path_part = urllib.parse.urlparse(url).path.lower()
        if path_part.endswith(self.FILE_EXT):
            f = fetch(url)
            return [f], url if f.suffix.lower() == ".json" else None
        # a web page: look for an ESP Web Tools install button, or links to firmware
        html = http_get_text(url)
        m = re.search(r"<esp-web-install-button[^>]*\smanifest\s*=\s*[\"']([^\"']+)", html, re.I)
        if m:
            murl = urllib.parse.urljoin(url, m.group(1))
            self.log(f"Found an install button: {murl}", "info")
            return [fetch(murl)], murl
        links = sorted(set(urllib.parse.urljoin(url, h) for h in
                           re.findall(r"href=[\"']([^\"']+\.(?:bin|zip|json))[\"'#?]", html, re.I)))
        links = [l for l in links if "manifest" in l.lower() or l.lower().endswith(".bin")][:8]
        if not links:
            raise JobError("No firmware or install button found on that page.",
                           "Some install pages build their files in JavaScript. Try a link to the project's "
                           "GitHub page, its releases, or a .bin file.")
        return [fetch(l) for l in links], None

    def _resolve_github(self, gh: re.Match, work: Path, fetch) -> tuple[list[Path], str | None]:
        owner, repo, kind, tag, tree, blob = gh.groups()
        api = f"https://api.github.com/repos/{owner}/{repo}"
        if blob:  # one file
            return [fetch(f"https://raw.githubusercontent.com/{owner}/{repo}/{blob}")], None
        if not tree:
            try:
                rel = json.loads(http_get_text(f"{api}/releases/tags/{tag}" if tag else f"{api}/releases/latest"))
            except Exception:
                rel = None
                if kind and kind.startswith("releases"):
                    raise JobError(f"{owner}/{repo} has no published releases.", "Paste the repository link instead.")
            if rel and rel.get("assets"):
                picked = self._pick_assets(rel["assets"])
                if picked:
                    self.log(f"{owner}/{repo} release {rel.get('tag_name')}: {', '.join(a['name'] for a in picked)}", "info")
                    return [fetch(a["browser_download_url"]) for a in picked], None
        # no usable release: take the source code
        ref, sub = "HEAD", ""
        if tree:
            ref, _, sub = tree.partition("/")
        self.log(f"Downloading the source of {owner}/{repo}" + (f" ({tree})" if tree else ""), "info")
        z = self._link_download(f"https://codeload.github.com/{owner}/{repo}/zip/{ref}", work, f"{repo}.zip")
        if not sub:
            return [z], None
        out = work / "src"
        importer.safe_extract(z, out)
        tops = [d for d in out.iterdir() if d.is_dir()]
        target = (tops[0] if len(tops) == 1 else out) / sub
        if not target.exists():
            raise JobError(f"{sub} wasn't found in {owner}/{repo}.")
        return [target], None

    def _pick_assets(self, assets: list[dict]) -> list[dict]:
        """Release files worth importing. Manifests win; huge lists are narrowed to the connected chip."""
        junk = re.compile(r"\.(?:elf|map|sha256|md5|sig|txt|uf2|hex|tar\.gz|tgz|gz)$|source code", re.I)
        assets = [a for a in assets if not junk.search(a["name"])]
        manifests = [a for a in assets if a["name"].lower().endswith(".json") and "manifest" in a["name"].lower()]
        if manifests:
            return manifests[:4]
        cands = [a for a in assets if a["name"].lower().endswith((".bin", ".zip"))]
        if len(cands) <= 8:
            return cands
        chips = {d["chip"] for d in self.devices.values() if d.get("chip")}
        if chips:
            def tokens(c):
                t = c.replace("esp32", "")
                return [c, "esp32-" + t if t else "esp32", f"_{t}", f"-{t}"] if t else ["esp32", "esp32_", "esp32."]
            narrowed = [a for a in cands for c in chips if any(tok in a["name"].lower() for tok in tokens(c))]
            narrowed = list({a["name"]: a for a in narrowed}.values())
            if 0 < len(narrowed) <= 8:
                return narrowed
        raise JobError(f"That release has {len(cands)} different firmware files.",
                       "Open the release page, right-click the file for your board, choose 'Copy link', and paste that.")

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
