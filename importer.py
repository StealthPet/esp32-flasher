"""
Upload sorter: takes whatever the user drops in (files, folders, .zip archives)
works out what each thing is, and files it into the library:

    library/
      firmware/            ready-to-flash .bin images (with offsets worked out)
      sketches/            Arduino sketches (.ino + their tabs/headers)
      arduino-libraries/   Arduino libraries, used automatically when compiling
      micropython/         MicroPython projects (.py files, lib/ folders, web assets) copied to the board

Nothing here talks to the UI; Controller.upload_files() wraps it.
"""
from __future__ import annotations

import json
import re
import shutil
import tempfile
import zipfile
import urllib.parse
from pathlib import Path

import firmware_sources

FIRMWARE_DIR = "firmware"
SKETCH_DIR = "sketches"
ARDUINO_LIB_DIR = "arduino-libraries"
MICROPYTHON_DIR = "micropython"
ESPHOME_DIR = "esphome"
PLATFORMIO_DIR = "platformio"
SCRIPTS_DIR = "scripts"          # CircuitPython, Espruino (.js) and NodeMCU (.lua) projects
LIBRARY_DIRS = (FIRMWARE_DIR, SKETCH_DIR, MICROPYTHON_DIR, ESPHOME_DIR, PLATFORMIO_DIR, SCRIPTS_DIR)
YAML_EXT = {".yaml", ".yml"}
MAX_SCRIPT_PROJECT = 4 * 1024 * 1024
PY_EXT = {".py", ".mpy"}
# Folder names that say nothing about the project - use the parent folder's name instead.
GENERIC_NAMES = {"src", "app", "code", "project", "micropython", "firmware", "device", "board", "esp32", "python"}
# Desktop folders that loose files often come from - not a project name.
NOT_A_NAME = {"downloads", "desktop", "documents", "tmp", "temp", "home"}
MAX_PY_PROJECT = 16 * 1024 * 1024          # bigger than any ESP32 filesystem

# chip_id field of the ESP image extended header
IMAGE_CHIP_IDS = {
    0: "esp32", 2: "esp32s2", 5: "esp32c3", 9: "esp32s3", 12: "esp32c2",
    13: "esp32c6", 16: "esp32h2", 18: "esp32p4", 20: "esp32c61", 23: "esp32c5",
}
BOOTLOADER_OFFSET = {"esp32": 0x1000, "esp32s2": 0x1000, "esp32c5": 0x2000, "esp32p4": 0x2000}
APP_DESC_MAGIC = b"\x32\x54\xcd\xab"     # esp_app_desc_t magic, little endian
PART_TABLE_MAGIC = b"\xaa\x50"
SOURCE_EXT = {".h", ".hpp", ".c", ".cpp", ".cc", ".s", ".S"}
SKIP_NAMES = {"__MACOSX", ".git", ".svn", ".vscode", ".pio", "build", ".DS_Store", "Thumbs.db",
              "__pycache__", ".venv", "venv", ".idea", ".mypy_cache", ".pytest_cache"}
MAX_UNZIPPED = 1024 * 1024 * 1024         # refuse zip bombs bigger than 1 GB
MAX_ZIP_FILES = 20000


class UploadError(Exception):
    pass


# --------------------------------------------------------------------------- helpers

def slugify(text: str) -> str:
    return re.sub(r"[^a-z0-9]+", "-", text.lower()).strip("-") or "upload"


def pretty(stem: str) -> str:
    """'my_weather-station.factory' -> 'My Weather Station Factory'; 'blink.ino.merged' -> 'Blink'."""
    words = [w for w in re.split(r"[\s_\-]+|\.(?=[A-Za-z])", stem)
             if w and w.lower() not in ("ino", "merged")]
    return " ".join(w if re.match(r"v\d", w) or not w.islower() else w[:1].upper() + w[1:]
                    for w in words) or stem


def _skip(p: Path) -> bool:
    return p.name in SKIP_NAMES or p.name.startswith(".")


def _skip_any(p: Path, root: Path) -> bool:
    return any(part in SKIP_NAMES for part in p.relative_to(root).parts)


MP_MODULES = {"machine", "network", "utime", "uasyncio", "neopixel", "esp32", "esp", "bluetooth", "dht",
              "onewire", "ds18x20", "micropython", "umqtt", "urequests", "ujson", "ubinascii", "framebuf", "aioble"}


def _micropython_modules(pys: list[Path]) -> set[str]:
    found = set()
    pat = re.compile(r"^\s*(?:from|import)\s+([A-Za-z_][\w.]*)", re.M)
    for f in pys:
        if f.suffix.lower() != ".py":
            continue
        try:
            text = f.read_text("utf-8", errors="replace")[:200_000]
        except OSError:
            continue
        found |= {m.split(".")[0] for m in pat.findall(text)} & MP_MODULES
    return found


def _guess_entry(top: list[Path]) -> str | None:
    """No main.py: pick the script that looks like the program (not a module the others import)."""
    cands = [f for f in top if f.suffix.lower() == ".py" and f.name.lower() != "boot.py"]
    if not cands:
        return None
    if len(cands) == 1:
        return cands[0].name
    imported = set()
    texts = {}
    for f in cands:
        try:
            texts[f] = f.read_text("utf-8", errors="replace")
        except OSError:
            texts[f] = ""
        imported |= set(re.findall(r"^\s*(?:from|import)\s+(\w+)", texts[f], re.M))
    for f in cands:
        if "__main__" in texts[f] or "while True" in texts[f]:
            if f.stem not in imported:
                return f.name
    roots = [f for f in cands if f.stem not in imported]
    return (roots or cands)[0].name


def _unique_dir(parent: Path, slug: str, taken: set[str]) -> Path:
    name, n = slug, 2
    while (parent / name).exists() or name in taken:
        name = f"{slug}-{n}"
        n += 1
    taken.add(name)
    return parent / name


def chip_label(chip: str | None) -> str:
    if not chip:
        return "any chip"
    return chip.upper().replace("ESP32", "ESP32-").rstrip("-") if chip != "esp32" else "ESP32"


# --------------------------------------------------------------------------- .bin detection

# Address windows that are flash mapped through the cache; a program with no segment in them runs from RAM only.
FLASH_WINDOWS = {
    "esp8266": [(0x40200000, 0x40300000)],
    "esp32": [(0x3F400000, 0x3F800000), (0x400C2000, 0x40C00000)],
    "esp32s2": [(0x3F000000, 0x3FF80000), (0x40080000, 0x40800000)],
    "esp32s3": [(0x3C000000, 0x3E000000), (0x42000000, 0x44000000)],
    "esp32p4": [(0x40000000, 0x4C000000)],
}
DEFAULT_FLASH_WINDOWS = [(0x3C000000, 0x3D000000), (0x42000000, 0x44000000)]  # C2 / C3 / C5 / C6 / C61 / H2


def image_segments(path: Path) -> tuple[str | None, list[tuple[int, int]]] | None:
    """(chip, [(load address, length)]) for an ESP app image, or None if it isn't one."""
    data = path.read_bytes()[:16 * 1024 * 1024]
    if len(data) < 24 or data[0] != 0xE9 or not 1 <= data[1] <= 16:
        return None
    chip = IMAGE_CHIP_IDS.get(int.from_bytes(data[12:14], "little"))
    i = 24 if chip else 8
    if not chip:
        entry = int.from_bytes(data[4:8], "little")
        if not 0x40100000 <= entry < 0x40110000:
            return None
        chip = "esp8266"
    segs = []
    for _ in range(data[1]):
        if i + 8 > len(data):
            return None
        addr, n = int.from_bytes(data[i:i + 4], "little"), int.from_bytes(data[i + 4:i + 8], "little")
        if n > len(data):
            return None
        segs.append((addr, n))
        i += 8 + n
    return chip, segs


def ram_only(path: Path) -> str | None:
    """The chip a RAM-loadable program (all segments in RAM) is for, or None."""
    got = image_segments(path)
    if not got:
        return None
    chip, segs = got
    win = FLASH_WINDOWS.get(chip, DEFAULT_FLASH_WINDOWS)
    if any(lo <= a < hi for a, _ in segs for lo, hi in win):
        return None
    return chip


def inspect_bin(path: Path) -> dict:
    """Read an image's header and say what it is and where it goes.

    Returns {"kind": merged|app|bootloader|partitions|otadata|unknown, "chip", "offset", "note"}.
    """
    with open(path, "rb") as f:
        head = f.read(0x9000)
    size = path.stat().st_size
    name = path.name.lower()

    def chip_at(off: int) -> str | None:
        if len(head) > off + 14 and head[off] == 0xE9:
            return IMAGE_CHIP_IDS.get(int.from_bytes(head[off + 12:off + 14], "little"))
        return None

    if head[:2] == PART_TABLE_MAGIC:
        return {"kind": "partitions", "chip": None, "offset": 0x8000, "note": "partition table"}
    if "boot_app0" in name or "ota_data_initial" in name:
        return {"kind": "otadata", "chip": None, "offset": 0xE000 if "boot_app0" in name else 0xD000,
                "note": "OTA data"}

    # Full image that starts at 0x0 (bootloader sits further in, padded with 0xFF)
    for bl in (0x0, 0x1000, 0x2000):
        chip = chip_at(bl)
        if chip and BOOTLOADER_OFFSET.get(chip, 0x0) == bl and head[0x8000:0x8002] == PART_TABLE_MAGIC:
            return {"kind": "merged", "chip": chip, "offset": 0x0, "note": "complete image"}

    chip = chip_at(0)
    if chip:
        bl = BOOTLOADER_OFFSET.get(chip, 0x0)
        # Full image meant to start at the bootloader address (e.g. MicroPython for ESP32 @ 0x1000)
        if bl and head[0x8000 - bl:0x8000 - bl + 2] == PART_TABLE_MAGIC:
            return {"kind": "merged", "chip": chip, "offset": bl, "note": "complete image"}
        if head[32:36] == APP_DESC_MAGIC:
            return {"kind": "app", "chip": chip, "offset": 0x10000,
                    "note": "app only - keeps the bootloader already on the board"}
        if size <= 0x10000:
            return {"kind": "bootloader", "chip": chip, "offset": bl, "note": "bootloader"}
        return {"kind": "app", "chip": chip, "offset": 0x10000, "note": "app image"}
    # ESP8266 images have no chip ID; their entry point is in the ESP8266's IRAM (0x4010xxxx)
    if head[:1] == b"\xE9" and 0x40100000 <= int.from_bytes(head[4:8], "little") < 0x40110000 and 1 <= head[1] <= 16:
        return {"kind": "merged", "chip": "esp8266", "offset": 0x0, "note": "ESP8266 image"}
    return {"kind": "unknown", "chip": None, "offset": None, "note": "not an ESP32 / ESP8266 firmware image"}


# --------------------------------------------------------------------------- archive handling

def safe_extract(zip_path: Path, dest: Path):
    """Extract a zip, refusing paths that escape dest and absurd sizes."""
    try:
        z = zipfile.ZipFile(zip_path)
    except zipfile.BadZipFile:
        raise UploadError(f"{zip_path.name} isn't a valid .zip file.")
    with z:
        infos = z.infolist()
        if len(infos) > MAX_ZIP_FILES:
            raise UploadError(f"{zip_path.name} has too many files ({len(infos)}).")
        if sum(i.file_size for i in infos) > MAX_UNZIPPED:
            raise UploadError(f"{zip_path.name} unpacks to more than 1 GB.")
        root = dest.resolve()
        for info in infos:
            target = (dest / info.filename).resolve()
            if root != target and root not in target.parents:
                raise UploadError(f"{zip_path.name} contains an unsafe path: {info.filename}")
        z.extractall(dest)


# --------------------------------------------------------------------------- the sorter

# --------------------------------------------------------------------------- board names -> chips
_VARIANT_RE = re.compile(r"esp32[-_]?(c61|s2|s3|c2|c3|c5|c6|h2|p4)(?![0-9])", re.I)
_ESP8266_BOARDS = ("esp8266", "esp8285", "nodemcu", "d1_mini", "d1mini", "d1_r2", "esp12", "esp01", "esp07",
                   "wemos_d1", "huzzah", "esp_wroom_02", "esp210", "thing", "wio_link", "oak", "gen4iod")


def chip_from_board(*names: str) -> str | None:
    """Best guess at the chip from a board / variant / mcu name (PlatformIO, ESPHome, Arduino)."""
    for n in names:
        if not n:
            continue
        m = _VARIANT_RE.search(n)
        if m:
            return "esp32" + m.group(1).lower()
    for n in names:  # lolin_s2_mini, m5stack-atoms3, lolin_c3_mini, um_tinys3 ...
        m = re.search(r"(?:^|[_\-a-z])(c61|s2|s3|c2|c3|c5|c6|h2|p4)(?:[_\-]|$)", (n or "").lower())
        if m and not any(b in (n or "").lower() for b in _ESP8266_BOARDS):
            return "esp32" + m.group(1)
    for n in names:
        low = (n or "").lower()
        if any(b in low for b in _ESP8266_BOARDS) and "32" not in low:  # nodemcu-32s, d1_mini32 are ESP32s
            return "esp8266"
    for n in names:
        low = (n or "").lower()
        if low and ("esp32" in low or "32" in low and any(b in low for b in _ESP8266_BOARDS) or any(b in low for b in ("lolin32", "ttgo", "m5stack", "heltec", "pico32", "wrover",
                                                              "nodemcu-32", "featheresp32", "firebeetle32", "node32"))):
            return "esp32"
    return None


def esphome_config(path: Path) -> dict | None:
    """Read the parts of an ESPHome YAML the app needs (no YAML library: ESPHome uses custom tags)."""
    if path.suffix.lower() not in YAML_EXT or path.name.lower() == "secrets.yaml" or path.stat().st_size > 512 * 1024:
        return None
    try:
        text = path.read_text("utf-8-sig")
    except (UnicodeDecodeError, OSError):
        return None
    top = {m.group(1): m.start() for m in re.finditer(r"(?m)^([A-Za-z_][\w-]*):", text)}
    if "esphome" not in top:
        return None

    def block(key):
        if key not in top:
            return ""
        start = text.index("\n", top[key]) + 1 if "\n" in text[top[key]:] else len(text)
        m = re.search(r"(?m)^\S", text[start:])
        return text[start:start + m.start()] if m else text[start:]

    def val(blk, key):
        m = re.search(rf"(?m)^\s+{key}:\s*[\"']?([^\"'#\n]+?)[\"']?\s*(?:#.*)?$", blk)
        return m.group(1).strip() if m else ""
    eh = block("esphome")
    name = val(eh, "friendly_name") or val(eh, "name")
    platform = next((k for k in ("esp32", "esp8266", "rp2040", "bk72xx", "rtl87xx", "libretiny", "host") if k in top), "")
    if not platform and val(eh, "platform"):
        platform = val(eh, "platform").lower()
    board = val(block(platform), "board") if platform else val(eh, "board")
    variant = val(block(platform), "variant") if platform else ""
    chip = "esp8266" if platform == "esp8266" else chip_from_board(variant, board) or ("esp32" if platform == "esp32" else None)
    if platform and platform not in ("esp32", "esp8266"):
        chip = None
    secrets = sorted(set(re.findall(r"!secret\s+([\w-]+)", text)))
    return {"name": name.replace("${", "").replace("}", "") if name else "", "device": val(eh, "name"),
            "platform": platform, "board": board,
            "chip": chip, "secrets": secrets, "improv": "improv_serial" in top,
            "includes": sorted(set(re.findall(r"!include\s+([\w./-]+)", text)))}


def platformio_envs(ini: Path) -> tuple[list[dict], list[str]]:
    """[{name, board, chip, framework}] for the ESP environments in platformio.ini, and default_envs."""
    import configparser
    cp = configparser.ConfigParser(interpolation=None, strict=False, inline_comment_prefixes=(";", "#"))
    try:
        cp.read_string(ini.read_text("utf-8", errors="replace"))
    except configparser.Error:
        return [], []
    base = dict(cp["env"]) if cp.has_section("env") else {}
    defaults = []
    if cp.has_section("platformio"):
        defaults = [e.strip() for e in re.split(r"[,\s]+", cp["platformio"].get("default_envs", "")) if e.strip()]
    envs = []
    for sec in cp.sections():
        if not sec.startswith("env:"):
            continue
        conf = {**base, **dict(cp[sec])}
        platform = conf.get("platform", "")
        board = conf.get("board", "")
        mcu = conf.get("board_build.mcu", "")
        chip = chip_from_board(mcu, board)
        if "espressif8266" in platform:
            chip = "esp8266"
        elif "espressif32" in platform and not chip:
            chip = "esp32"
        if chip and ("espressif" in platform or not platform):
            envs.append({"name": sec[4:], "board": board, "chip": chip, "framework": conf.get("framework", "")})
    return envs, defaults


def script_kind(files: list[Path]) -> str | None:
    """circuitpython / espruino / lua for a set of top-level files, else None."""
    names = {f.name.lower() for f in files}
    if "code.py" in names or "code.txt" in names:
        return "circuitpython"
    if any(f.suffix.lower() == ".lua" for f in files):
        return "lua"
    if any(f.suffix.lower() == ".js" for f in files) and not any(f.suffix.lower() in (".html", ".htm", ".css") for f in files) \
            and not ({"package.json", "node_modules"} & names):
        return "espruino"
    return None


def web_manifest(path: Path) -> dict | None:
    """An ESP Web Tools manifest (the file behind 'Install' buttons on project websites), or None."""
    if path.suffix.lower() != ".json" or path.stat().st_size > 1024 * 1024:
        return None
    try:
        data = json.loads(path.read_text("utf-8-sig"))
    except (ValueError, UnicodeDecodeError, OSError):
        return None
    if isinstance(data, dict) and isinstance(data.get("builds"), list) and \
            any(isinstance(b, dict) and b.get("chipFamily") and b.get("parts") for b in data["builds"]):
        return data
    return None


class Sorter:
    def __init__(self, lib_dir: Path, taken_ids: set[str], fetch=None, source_url: str | None = None):
        """fetch(url) -> local Path downloads files a manifest points to (None = local files only).
        source_url is where an uploaded manifest came from, so its relative paths can be resolved."""
        self.lib = lib_dir
        self.taken = set(taken_ids)
        self.results: list[dict] = []
        self.fetch = fetch
        self.source_url = source_url

    # public -----------------------------------------------------------------
    def add_paths(self, paths: list[str]) -> list[dict]:
        loose: list[Path] = []
        for raw in paths:
            p = Path(raw)
            if not p.exists():
                self._skip_result(p.name, "file not found")
            elif p.is_dir():
                self._tree(p, label=p.name)
            elif p.suffix.lower() == ".zip":
                self._zip(p)
            else:
                loose.append(p)
        if loose:
            self._loose(loose, label=None)
        if not self.results:
            self._skip_result("upload", "nothing recognisable found")
        return self.results

    # dispatch ---------------------------------------------------------------
    def _zip(self, path: Path):
        with tempfile.TemporaryDirectory(prefix="esp32-upload-") as tmp:
            try:
                safe_extract(path, Path(tmp))
            except UploadError as e:
                return self._skip_result(path.name, str(e))
            root = Path(tmp)
            entries = [e for e in root.iterdir() if not _skip(e)]
            # a zip that just wraps one folder: use the zip's name if the folder is generic
            if len(entries) == 1 and entries[0].is_dir():
                root = entries[0]
            before = len(self.results)
            self._tree(root, label=path.stem)
            if len(self.results) == before:
                self._skip_result(path.name, "no firmware, sketch or library inside")

    def _tree(self, root: Path, label: str):
        """Classify a folder. Stops descending once a folder is claimed as one thing."""
        files = [f for f in root.iterdir() if f.is_file() and not _skip(f)]
        names = {f.name.lower() for f in files}

        if "package.json" in names and self._package(root):
            return
        if "platformio.ini" in names:
            return self._platformio(root, label)
        if "flasher_args.json" in names:
            return self._idf_build(root, label)
        if "library.properties" in names:
            return self._library(root)
        manifests = [f for f in files if web_manifest(f)]
        if manifests:
            return self._loose(files, label=label)
        yamls = [f for f in files if esphome_config(f)]
        if yamls:
            return self._esphome(yamls, root)
        inos = [f for f in files if f.suffix.lower() == ".ino"]
        if inos:
            return self._sketch(root, inos)
        kind = script_kind(files)
        if kind:
            return self._script(root, label, kind)
        if any(f.suffix.lower() in PY_EXT for f in files):
            return self._python(root, label)

        found_before = len(self.results)
        for sub in sorted(d for d in root.iterdir() if d.is_dir() and not _skip(d)):
            self._tree(sub, label=sub.name)
        loose = [f for f in files if f.suffix.lower() == ".bin" or f.suffix in SOURCE_EXT]
        if loose:
            # source files next to sub-projects are probably theirs; only treat them
            # as a library if this folder produced nothing else
            if len(self.results) > found_before:
                loose = [f for f in loose if f.suffix.lower() == ".bin"]
            if loose:
                self._loose(loose, label=label)

    def _loose(self, files: list[Path], label: str | None):
        bins = [f for f in files if f.suffix.lower() == ".bin"]
        inos = [f for f in files if f.suffix.lower() == ".ino"]
        srcs = [f for f in files if f.suffix in SOURCE_EXT]
        pys = [f for f in files if f.suffix.lower() in PY_EXT]
        yamls = [f for f in files if esphome_config(f)]
        if yamls:
            self._esphome(yamls, None)
        secrets = [f for f in files if f.name.lower() == "secrets.yaml"]
        scripts = [f for f in files if f.suffix.lower() in (".js", ".lua")]
        kind = script_kind(pys + scripts)
        if kind:
            self._script_from_files(pys + scripts if kind == "circuitpython" else scripts, label, kind)
            if kind == "circuitpython":
                pys = []  # (.py files next to .js / .lua stay MicroPython)
        manifests = [f for f in files if web_manifest(f)]
        for m in manifests:
            self._manifest(m)
        if manifests:  # the .bin files next to a manifest are its parts
            used = {b for m in manifests for b in self._manifest_local_parts(m)}
            bins = [b for b in bins if b not in used]
        others = [f for f in files if f not in bins and f not in inos and f not in srcs and f not in pys
                  and f not in manifests and f not in yamls and f not in secrets and f not in scripts
                  and f.suffix.lower() not in PY_EXT]
        for o in others:
            self._skip_result(o.name, f"'{o.suffix or o.name}' files aren't supported - "
                                      "upload .bin, .ino, .py, .zip, library source or a folder")
        if pys:
            self._python_from_files(pys, label)
        if inos:
            self._sketch_from_files(inos, srcs)
        elif srcs:
            self._library_from_files(srcs, label)
        if bins:
            by_dir: dict[Path, list[Path]] = {}
            for b in bins:
                by_dir.setdefault(b.parent, []).append(b)
            for d, group in by_dir.items():
                self._bins(group, label or d.name)

    # firmware ---------------------------------------------------------------
    def _bins(self, bins: list[Path], label: str):
        info = {b: inspect_bin(b) for b in bins}
        for b, i in info.items():
            if i["kind"] == "unknown":
                self._skip_result(b.name, i["note"])
        merged = [b for b, i in info.items() if i["kind"] == "merged"]
        for b in merged:
            i = info[b]
            self._firmware(pretty(b.stem), [(i["offset"], b)], i["chip"],
                           f"{chip_label(i['chip'])} · {i['note']} at {hex(i['offset'])}")
        apps = [b for b, i in info.items() if i["kind"] == "app"]
        parts = {i["kind"]: b for b, i in info.items() if i["kind"] in ("bootloader", "partitions", "otadata")}
        if merged and len(merged) == 1 and len(apps) <= 1:
            return  # e.g. an Arduino build folder: the merged image already contains the parts
        if len(apps) == 1 and "bootloader" in parts and "partitions" in parts:
            app = apps[0]
            chip = info[app]["chip"]
            files = [(info[b]["offset"], b) for b in parts.values()] + [(0x10000, app)]
            self._firmware(pretty(app.stem if app.stem.lower() not in ("firmware", "app") else label),
                           files, chip, f"{chip_label(chip)} · bootloader + partitions + app")
            return
        for app in apps:
            self._firmware(pretty(app.stem), [(0x10000, app)], info[app]["chip"],
                           f"{chip_label(info[app]['chip'])} · {info[app]['note']}")
        if not apps and not merged:
            for kind, b in parts.items():
                self._skip_result(b.name, f"a {info[b]['note']} on its own can't be flashed - "
                                          "upload it together with the app .bin")

    def _idf_build(self, root: Path, label: str):
        try:
            args = json.loads((root / "flasher_args.json").read_text("utf-8"))
            chip = args.get("extra_esptool_args", {}).get("chip")
            files = [(int(off, 16), root / rel) for off, rel in args["flash_files"].items()]
        except Exception as e:
            return self._skip_result(f"{label}/flasher_args.json", f"couldn't read it ({e})")
        missing = [str(p.relative_to(root)) for _, p in files if not p.exists()]
        if missing:
            return self._skip_result(label, "ESP-IDF build is missing " + ", ".join(missing))
        app = next((p for off, p in files if off >= 0x10000), files[-1][1])
        self._firmware(pretty(app.stem if app.stem.lower() not in ("firmware", "app") else label),
                       files, chip, f"{chip_label(chip)} · ESP-IDF build, {len(files)} files")

    def _firmware(self, name: str, files: list[tuple[int, Path]], chip: str | None, detail: str):
        dest = _unique_dir(self.lib / FIRMWARE_DIR, slugify(name), self.taken)
        dest.mkdir(parents=True)
        entries, used = [], set()
        for off, src in sorted(files, key=lambda t: t[0]):
            fname = src.name
            if fname in used:  # two files with the same name from different folders
                fname = f"{hex(off)}-{fname}"
            used.add(fname)
            shutil.copy2(src, dest / fname)
            entries.append({"offset": hex(off), "file": fname})
        meta = {"name": name, "type": "firmware", "imported": True, "icon": "💾",
                "category": "My Firmware", "tagline": detail,
                "description": f"Uploaded firmware. {detail}. Files: "
                               + ", ".join(f"{e['file']} @ {e['offset']}" for e in entries) + ".",
                "chips": [chip] if chip else [], "files": entries}
        (dest / "package.json").write_text(json.dumps(meta, indent=2, ensure_ascii=False), "utf-8")
        self._ok("firmware", name, dest, detail, pkg_id=dest.name)

    def _manifest_local_parts(self, path: Path) -> list[Path]:
        data = web_manifest(path) or {}
        out = []
        for b in data.get("builds", []):
            for part in b.get("parts", []):
                ref = str(part.get("path", ""))
                if not ref.startswith(("http://", "https://", "/")):
                    out.append((path.parent / ref).resolve())
        return [p for p in out if p.exists()]

    def _manifest(self, path: Path):
        """Import every chip's build from an ESP Web Tools manifest (downloading parts if needed)."""
        data = web_manifest(path)
        name = str(data.get("name") or pretty(path.stem)).strip() or "Web firmware"
        version = str(data.get("version") or "").strip()
        builds: dict[str, list[tuple[int, Path]]] = {}
        problems = []
        for b in data["builds"]:
            chip = firmware_sources.FAMILY_CHIP.get(b.get("chipFamily"))
            if not chip or chip in builds:
                continue
            files = []
            try:
                for part in b["parts"]:
                    ref, off = str(part["path"]), int(str(part["offset"]), 0)
                    local = (path.parent / ref) if not ref.startswith(("http://", "https://", "/")) else None
                    if local is not None and local.exists():
                        files.append((off, local))
                    elif self.fetch and (self.source_url or ref.startswith(("http://", "https://"))):
                        files.append((off, self.fetch(urllib.parse.urljoin(self.source_url or "", ref))))
                    else:
                        raise UploadError(f"{ref} isn't next to the manifest")
                builds[chip] = files
            except UploadError as e:
                problems.append(f"{b.get('chipFamily')}: {e}")
            except (KeyError, ValueError) as e:
                problems.append(f"{b.get('chipFamily')}: bad entry ({e})")
        if not builds:
            return self._skip_result(path.name, "install manifest, but none of its files could be found"
                                     + (f" ({problems[0]})" if problems else ""))
        dest = _unique_dir(self.lib / FIRMWARE_DIR, slugify(name + (f"-{version}" if version else "")), self.taken)
        dest.mkdir(parents=True)
        meta_builds = {}
        for chip, files in builds.items():
            (dest / chip).mkdir()
            entries, used = [], set()
            for off, src in sorted(files, key=lambda t: t[0]):
                fname = src.name if src.name not in used else f"{hex(off)}-{src.name}"
                used.add(fname)
                shutil.copy2(src, dest / chip / fname)
                entries.append({"offset": hex(off), "file": f"{chip}/{fname}"})
            meta_builds[chip] = entries
        chips = list(meta_builds)
        detail = f"install manifest{' v' + version if version else ''} · " + ", ".join(chip_label(c) for c in chips)
        meta = {"name": name + (f" {version}" if version and version not in name else ""), "type": "firmware",
                "imported": True, "icon": "🌐", "category": "My Firmware", "tagline": detail,
                "description": f"Imported from an ESP Web Tools install manifest"
                               + (f" ({self.source_url})" if self.source_url else "") + ". The right build for "
                               "your chip is picked automatically."
                               + (" Skipped: " + "; ".join(problems) + "." if problems else ""),
                "homepage": self.source_url or "",
                "chips": chips, "builds": meta_builds, "erase": bool(data.get("new_install_prompt_erase", True))}
        (dest / "package.json").write_text(json.dumps(meta, indent=2, ensure_ascii=False), "utf-8")
        self._ok("firmware", meta["name"], dest, detail, pkg_id=dest.name)

    # sketches ---------------------------------------------------------------
    def _sketch(self, root: Path, inos: list[Path]):
        main = next((i for i in inos if i.stem == root.name), None) or sorted(inos)[0]
        name = pretty(main.stem)
        dest = _unique_dir(self.lib / SKETCH_DIR, slugify(main.stem), self.taken)
        shutil.copytree(root, dest, ignore=shutil.ignore_patterns(*SKIP_NAMES, "options.h"))
        self._finish_sketch(dest, main.name, name, len(inos))

    def _sketch_from_files(self, inos: list[Path], srcs: list[Path]):
        main = sorted(inos)[0]
        name = pretty(main.stem)
        dest = _unique_dir(self.lib / SKETCH_DIR, slugify(main.stem), self.taken)
        dest.mkdir(parents=True)
        for f in inos + srcs:
            shutil.copy2(f, dest / f.name)
        self._finish_sketch(dest, main.name, name, len(inos))

    def _finish_sketch(self, dest: Path, main_name: str, name: str, tabs: int):
        # Arduino wants the main .ino named after its folder
        main = dest / main_name
        want = dest / f"{dest.name}.ino"
        if main != want:
            if want.exists():
                want.rename(dest / f"_{want.name}")
            main.rename(want)
        meta_file = dest / "package.json"
        meta = {}
        if meta_file.exists():
            try:
                meta = json.loads(meta_file.read_text("utf-8"))
            except Exception:
                meta = {}
        meta.update({"type": "arduino", "imported": True})
        meta.setdefault("name", name)
        meta.setdefault("icon", "🧪")
        meta.setdefault("category", "My Sketches")
        meta.setdefault("tagline", "Uploaded Arduino sketch")
        meta.setdefault("description", "Your own Arduino sketch. It's compiled for the connected board "
                                       "when you flash it; missing libraries are installed automatically.")
        if (dest / "data").is_dir() and not any(o.get("key") == "upload_fs" for o in meta.get("options", [])):
            meta.setdefault("options", []).append({"key": "upload_fs", "label": "Also upload the data/ folder (LittleFS)",
                                                   "type": "bool", "default": True, "full": True,
                                                   "hint": "web pages and other files the sketch reads with LittleFS"})
        meta_file.write_text(json.dumps(meta, indent=2, ensure_ascii=False), "utf-8")
        extra = f", {tabs} tabs" if tabs > 1 else ""
        if (dest / "data").is_dir():
            extra += ", with a data/ folder"
        self._ok("sketch", meta["name"], dest, f"Arduino sketch{extra}", pkg_id=dest.name)

    # MicroPython ------------------------------------------------------------
    def _python(self, root: Path, label: str):
        """A folder with .py files: the whole folder (lib/, web assets...) goes onto the board."""
        name_src = root.parent.name if root.name.lower() in GENERIC_NAMES and root.parent.name else root.name
        if label and label != root.name and root.name.lower() in GENERIC_NAMES:
            name_src = label
        name_src = re.sub(r"-(main|master)$", "", name_src)  # GitHub "Download ZIP" folder names
        size = sum(f.stat().st_size for f in root.rglob("*") if f.is_file() and not _skip_any(f, root))
        if size > MAX_PY_PROJECT:
            return self._skip_result(root.name, f"{size / 1e6:.0f} MB is too big for an ESP32's filesystem")
        dest = _unique_dir(self.lib / MICROPYTHON_DIR, slugify(name_src), self.taken)
        shutil.copytree(root, dest, ignore=shutil.ignore_patterns(*SKIP_NAMES, "*.pyc", "package.json"))
        self._finish_python(dest, pretty(name_src))

    def _python_from_files(self, pys: list[Path], label: str | None):
        names = {p.name.lower() for p in pys}
        parent = pys[0].parent.name
        if label:
            name_src = label
        elif len(pys) == 1:
            name_src = pys[0].stem
        elif parent and parent.lower() not in NOT_A_NAME and parent.lower() not in GENERIC_NAMES:
            name_src = parent
        else:
            name_src = next((p.stem for p in sorted(pys) if p.name.lower() not in ("main.py", "boot.py")), "main")
        if len(pys) == 1 and "main.py" in names and not label:
            name_src = parent if parent and parent.lower() not in NOT_A_NAME else "main"
        dest = _unique_dir(self.lib / MICROPYTHON_DIR, slugify(name_src), self.taken)
        dest.mkdir(parents=True)
        for f in pys:
            shutil.copy2(f, dest / f.name)
        self._finish_python(dest, pretty(name_src))

    def _finish_python(self, dest: Path, name: str):
        files = [f for f in dest.rglob("*") if f.is_file() and f.name != "package.json"]
        pys = sorted((f for f in files if f.suffix.lower() in PY_EXT), key=lambda f: f.relative_to(dest).as_posix())
        top = [f for f in pys if f.parent == dest]
        names = {f.name for f in top}
        entry = "main.py" if "main.py" in names else _guess_entry(top)
        uses = sorted(_micropython_modules(pys))
        size = sum(f.stat().st_size for f in files)
        meta = {"name": name, "type": "micropython", "imported": True, "icon": "🐍",
                "category": "My Python", "entry": entry,
                "tagline": f"MicroPython · {len(files)} file{'s' if len(files) != 1 else ''}",
                "description": ("Your own MicroPython project. Flashing copies its files onto the board "
                                "(and installs MicroPython first if the board doesn't have it). "
                                + (f"Uses {', '.join(uses)}. " if uses else "")
                                + f"Files: {', '.join(f.relative_to(dest).as_posix() for f in files[:12])}"
                                + ("…" if len(files) > 12 else "") + "."),
                "options": []}
        if entry and entry != "main.py":
            meta["options"].append({"key": "run_on_boot", "label": f"Run {entry} at start-up",
                                    "type": "bool", "default": True, "full": True,
                                    "hint": f"copies {entry} as main.py so it starts by itself"})
        (dest / "package.json").write_text(json.dumps(meta, indent=2, ensure_ascii=False), "utf-8")
        detail = f"MicroPython project, {len(files)} file{'s' if len(files) != 1 else ''}, {max(1, round(size / 1024))} KB"
        if entry:
            detail += f", starts {entry}"
        self._ok("python", name, dest, detail, pkg_id=dest.name)

    # ESPHome ----------------------------------------------------------------
    def _esphome(self, yamls: list[Path], root: Path | None):
        """Each ESPHome device config becomes a project; its folder's includes and secrets come along."""
        for y in yamls:
            conf = esphome_config(y)
            name = conf["name"] or pretty(y.stem)
            dest = _unique_dir(self.lib / ESPHOME_DIR, slugify(conf["name"] or y.stem), self.taken)
            dest.mkdir(parents=True)
            shutil.copy2(y, dest / y.name)
            src_dir = y.parent
            for inc in conf["includes"] + ["secrets.yaml"]:
                f = (src_dir / inc).resolve()
                if f.is_file() and src_dir.resolve() in f.parents:  # only files inside the config's folder
                    (dest / inc).parent.mkdir(parents=True, exist_ok=True)
                    shutil.copy2(f, dest / inc)
            for extra in ("fonts", "images", "components", "custom_components", "packages"):
                if root and (src_dir / extra).is_dir():
                    shutil.copytree(src_dir / extra, dest / extra, ignore=shutil.ignore_patterns(*SKIP_NAMES, ".esphome"))
            known = set()
            sf = dest / "secrets.yaml"
            if sf.exists():
                known = set(re.findall(r"(?m)^([\w-]+):", sf.read_text("utf-8", errors="replace")))
            options = []
            for key in conf["secrets"]:
                low = key.lower()
                label = ("Wi-Fi name" if "ssid" in low else "Wi-Fi password" if "wifi" in low and "pass" in low
                         else key.replace("_", " ").capitalize())
                options.append({"key": key, "label": label, "type": "password" if "pass" in low or "key" in low else "text",
                                "required": key not in known and ("ssid" in low or "wifi" not in low and "pass" not in low),
                                "placeholder": "from your secrets.yaml" if key in known else "",
                                "hint": f"!secret {key}"})
            chip = conf["chip"]
            meta = {"name": name, "type": "esphome", "imported": True, "icon": "🏡", "category": "ESPHome",
                    "entry": y.name, "chips": [chip] if chip else [], "board": conf["board"],
                    "tagline": f"ESPHome · {conf['board'] or conf['platform'] or 'device'}",
                    "description": ("Your ESPHome device. Flashing builds it with ESPHome for your chip (the first build "
                                    "downloads the ESPHome tools, about 1 GB, and takes a while; later builds are quick). "
                                    "Values you type below fill in its !secret entries."),
                    "options": options, "improv": conf["improv"]}
            if conf["platform"] and conf["platform"] not in ("esp32", "esp8266"):
                meta["description"] += f" Note: this config is for {conf['platform']}, not an ESP32 or ESP8266."
            (dest / "package.json").write_text(json.dumps(meta, indent=2, ensure_ascii=False), "utf-8")
            detail = f"ESPHome config for {conf['board'] or conf['platform'] or 'an ESP board'}"
            if chip:
                detail += f" ({chip_label(chip)})"
            if conf["secrets"]:
                detail += f", {len(conf['secrets'])} secret{'s' if len(conf['secrets']) > 1 else ''}"
            self._ok("esphome", name, dest, detail, pkg_id=dest.name)

    # PlatformIO -------------------------------------------------------------
    def _platformio(self, root: Path, label: str):
        envs, defaults = platformio_envs(root / "platformio.ini")
        name_src = re.sub(r"-(main|master)$", "", label or root.name)
        if not envs:
            return self._skip_result(root.name, "PlatformIO project, but none of its environments is for an ESP32 or ESP8266")
        dest = _unique_dir(self.lib / PLATFORMIO_DIR, slugify(name_src), self.taken)
        shutil.copytree(root, dest, ignore=shutil.ignore_patterns(*SKIP_NAMES, ".pio", "*.bin", "*.elf"))
        envs.sort(key=lambda e: (e["name"] not in defaults, defaults.index(e["name"]) if e["name"] in defaults else 0))
        chips = list(dict.fromkeys(e["chip"] for e in envs))
        options = []
        if len(envs) > 1:
            options.append({"key": "env", "label": "Build environment", "type": "select", "full": True, "default": "",
                            "choices": [{"value": "", "label": "Automatic (first one for your chip)"}]
                                       + [{"value": e["name"], "label": f"{e['name']} · {e['board']}"} for e in envs]})
        has_fs = (root / "data").is_dir()
        if has_fs:
            options.append({"key": "upload_fs", "label": "Also upload the data/ folder (filesystem)", "type": "bool",
                            "default": True, "full": True})
        meta = {"name": pretty(name_src), "type": "platformio", "imported": True, "icon": "🐜", "category": "PlatformIO",
                "chips": chips, "envs": envs,
                "tagline": f"PlatformIO · {len(envs)} environment{'s' if len(envs) > 1 else ''}",
                "description": ("Your PlatformIO project. Flashing builds it with PlatformIO for your chip (the first build "
                                "downloads the tools, which takes a while). Environments: "
                                + ", ".join(f"{e['name']} ({e['board']})" for e in envs) + "."),
                "options": options}
        (dest / "package.json").write_text(json.dumps(meta, indent=2, ensure_ascii=False), "utf-8")
        detail = f"PlatformIO project, {len(envs)} env{'s' if len(envs) > 1 else ''} for " + ", ".join(chip_label(c) for c in chips)
        if has_fs:
            detail += ", with a data/ folder"
        self._ok("platformio", meta["name"], dest, detail, pkg_id=dest.name)

    # CircuitPython / Espruino / NodeMCU Lua ---------------------------------------
    SCRIPT_INFO = {
        "circuitpython": ("🟣", "CircuitPython", "Your CircuitPython project. Flashing copies its files to the board's CIRCUITPY "
                                                 "drive (or over USB serial), and installs CircuitPython first if needed."),
        "espruino": ("🟨", "Espruino", "Your Espruino JavaScript. Flashing sends it to the board and saves it so it runs "
                                       "at start-up (and installs Espruino first if needed)."),
        "lua": ("🌙", "NodeMCU Lua", "Your NodeMCU Lua scripts. Flashing writes them to the board's filesystem and restarts "
                                     "it. The board must already run NodeMCU firmware (build one at nodemcu-build.com)."),
    }

    def _script(self, root: Path, label: str, kind: str):
        name_src = root.parent.name if root.name.lower() in GENERIC_NAMES | {"circuitpy"} and root.parent.name else root.name
        if label and label != root.name and root.name.lower() in GENERIC_NAMES:
            name_src = label
        name_src = re.sub(r"-(main|master)$", "", name_src)
        size = sum(f.stat().st_size for f in root.rglob("*") if f.is_file() and not _skip_any(f, root))
        limit = MAX_PY_PROJECT if kind == "circuitpython" else MAX_SCRIPT_PROJECT
        if size > limit:
            return self._skip_result(root.name, f"{size / 1e6:.0f} MB is too big for the board")
        dest = _unique_dir(self.lib / SCRIPTS_DIR, slugify(name_src), self.taken)
        shutil.copytree(root, dest, ignore=shutil.ignore_patterns(*SKIP_NAMES, "*.pyc", "package.json",
                                                                  ".fseventsd", ".Trashes", "System Volume Information"))
        self._finish_script(dest, pretty(name_src), kind)

    def _script_from_files(self, files: list[Path], label: str | None, kind: str):
        parent = files[0].parent.name
        if label:
            name_src = label
        elif len(files) == 1:
            name_src = files[0].stem
        elif parent and parent.lower() not in NOT_A_NAME | GENERIC_NAMES | {"circuitpy"}:
            name_src = parent
        else:
            name_src = next((f.stem for f in sorted(files) if f.stem.lower() not in ("main", "code", "init", "boot")), files[0].stem)
        dest = _unique_dir(self.lib / SCRIPTS_DIR, slugify(name_src), self.taken)
        dest.mkdir(parents=True)
        for f in files:
            shutil.copy2(f, dest / f.name)
        self._finish_script(dest, pretty(name_src), kind)

    def _finish_script(self, dest: Path, name: str, kind: str):
        icon, lang, desc = self.SCRIPT_INFO[kind]
        files = [f for f in dest.rglob("*") if f.is_file() and f.name != "package.json"]
        top = sorted(f.name for f in files if f.parent == dest)
        ext = {"circuitpython": (".py", ".mpy"), "espruino": (".js",), "lua": (".lua",)}[kind]
        mains = {"circuitpython": ["code.py", "code.txt", "main.py"], "espruino": ["index.js", "main.js", "app.js"],
                 "lua": ["init.lua"]}[kind]
        entry = next((m for m in mains if m in top), next((t for t in top if t.endswith(ext)), None))
        size = sum(f.stat().st_size for f in files)
        meta = {"name": name, "type": kind, "imported": True, "icon": icon, "category": f"My {lang}", "entry": entry,
                "tagline": f"{lang} · {len(files)} file{'s' if len(files) != 1 else ''}",
                "description": desc + f" Files: {', '.join(f.relative_to(dest).as_posix() for f in files[:12])}"
                               + ("…" if len(files) > 12 else "") + ".",
                "options": []}
        if kind == "lua" and entry and entry != "init.lua":
            meta["options"].append({"key": "run_on_boot", "label": f"Run {entry} at start-up", "type": "bool",
                                    "default": True, "full": True, "hint": "adds an init.lua that runs it"})
        (dest / "package.json").write_text(json.dumps(meta, indent=2, ensure_ascii=False), "utf-8")
        detail = f"{lang} project, {len(files)} file{'s' if len(files) != 1 else ''}, {max(1, round(size / 1024))} KB"
        if entry:
            detail += f", starts {entry}"
        self._ok(kind if kind != "circuitpython" else "python", name, dest, detail, pkg_id=dest.name)

    # libraries --------------------------------------------------------------
    def _library(self, root: Path):
        props = {}
        for line in (root / "library.properties").read_text("utf-8", errors="replace").splitlines():
            k, sep, v = line.partition("=")
            if sep:
                props[k.strip()] = v.strip()
        name = props.get("name") or root.name
        version = props.get("version", "")
        dest = self.lib / ARDUINO_LIB_DIR / re.sub(r"[^A-Za-z0-9_.\-]+", "_", name)
        updated = dest.exists()
        if updated:
            shutil.rmtree(dest)
        shutil.copytree(root, dest, ignore=shutil.ignore_patterns(*SKIP_NAMES))
        detail = "Arduino library" + (f" v{version}" if version else "")
        self._ok("library", name, dest, detail, updated=updated)

    def _library_from_files(self, srcs: list[Path], label: str | None):
        header = next((s for s in sorted(srcs) if s.suffix.lower() in (".h", ".hpp")), sorted(srcs)[0])
        name = label if label and label.lower() not in ("src", "include") else header.stem
        dest = self.lib / ARDUINO_LIB_DIR / re.sub(r"[^A-Za-z0-9_.\-]+", "_", name)
        updated = dest.exists()
        if updated:
            shutil.rmtree(dest)
        dest.mkdir(parents=True)
        for s in srcs:
            shutil.copy2(s, dest / s.name)
        self._ok("library", name, dest, f"Arduino library, {len(srcs)} source files", updated=updated)

    # ready-made packages (e.g. copied from another ESP32 Flasher) -----------
    def _package(self, root: Path) -> bool:
        try:
            meta = json.loads((root / "package.json").read_text("utf-8"))
        except Exception:
            return False
        if not isinstance(meta, dict) or not (meta.get("type") or meta.get("files") or meta.get("builds")):
            return False  # some other tool's package.json (npm etc.) - keep looking
        is_sketch = meta.get("type") == "arduino"
        if is_sketch:
            inos = list(root.glob("*.ino"))
            if not inos:
                return False
            self._sketch(root, inos)
            return True
        dest = _unique_dir(self.lib / FIRMWARE_DIR, slugify(meta.get("name") or root.name), self.taken)
        shutil.copytree(root, dest, ignore=shutil.ignore_patterns(*SKIP_NAMES))
        meta["imported"] = True
        (dest / "package.json").write_text(json.dumps(meta, indent=2, ensure_ascii=False), "utf-8")
        self._ok("firmware", meta.get("name") or root.name, dest, "firmware package", pkg_id=dest.name)
        return True

    # results ----------------------------------------------------------------
    def _ok(self, kind: str, name: str, dest: Path, detail: str, pkg_id: str | None = None,
            updated: bool = False):
        rel = dest.relative_to(self.lib.parent).as_posix()
        self.results.append({"status": "updated" if updated else "added", "kind": kind, "name": name,
                             "where": rel, "detail": detail,
                             "id": f"pkg:{slugify(pkg_id)}" if pkg_id else None})

    def _skip_result(self, name: str, why: str):
        self.results.append({"status": "skipped", "kind": None, "name": name, "where": None,
                             "detail": why, "id": None})
