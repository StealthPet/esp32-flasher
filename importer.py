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
from pathlib import Path

FIRMWARE_DIR = "firmware"
SKETCH_DIR = "sketches"
ARDUINO_LIB_DIR = "arduino-libraries"
MICROPYTHON_DIR = "micropython"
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

class Sorter:
    def __init__(self, lib_dir: Path, taken_ids: set[str]):
        self.lib = lib_dir
        self.taken = set(taken_ids)
        self.results: list[dict] = []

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
        if "flasher_args.json" in names:
            return self._idf_build(root, label)
        if "library.properties" in names:
            return self._library(root)
        inos = [f for f in files if f.suffix.lower() == ".ino"]
        if inos:
            return self._sketch(root, inos)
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
        others = [f for f in files if f not in bins and f not in inos and f not in srcs and f not in pys]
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
        meta_file.write_text(json.dumps(meta, indent=2, ensure_ascii=False), "utf-8")
        extra = f", {tabs} tabs" if tabs > 1 else ""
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
