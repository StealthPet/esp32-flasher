"""What's on the board: partition map, programs, saved settings (NVS) and filesystem files.

Everything is read over ONE esptool connection (esptool used as a library), so the many small reads a full picture
needs take seconds instead of a reconnect each. Nothing is ever written to the board.
"""
from __future__ import annotations

import contextlib
import io
import re
import struct
import subprocess
from pathlib import Path

import boardinfo

# --------------------------------------------------------------------------- reading the board
class BoardReader:
    """with BoardReader(port, baud) as r: r.read(offset, size) -> bytes"""

    def __init__(self, port: str, baud: int = 460800, cancel=None):
        self.port, self.baud, self.cancel = port, baud, cancel
        self.esp = None
        self.out = io.StringIO()  # esptool prints; the packaged app has no console

    def __enter__(self):
        from esptool.cmds import detect_chip
        with contextlib.redirect_stdout(self.out):
            esp = detect_chip(self.port, 115200)
            try:
                esp = esp.run_stub()
            except Exception:
                pass  # the ROM loader can read flash too, just slower
            if self.baud and self.baud != 115200:
                try:
                    esp.change_baud(self.baud)
                except Exception:
                    pass
            self._attach_flash(esp)
        self.esp = esp
        return self

    @staticmethod
    def _attach_flash(esp):
        """Connect the SPI flash chip and tell the loader its size, as esptool itself does before reading."""
        import esptool.cmds as cmds
        if hasattr(cmds, "attach_flash"):          # esptool 5
            cmds.attach_flash(esp)
        else:                                       # esptool 4
            esp.flash_spi_attach(0)
        try:
            size = cmds.detect_flash_size(esp) if hasattr(cmds, "detect_flash_size") else None
            if size:
                esp.flash_set_parameters(cmds.flash_size_bytes(size))
        except Exception:
            pass

    def read(self, offset: int, size: int, progress=None) -> bytes:
        if self.cancel is not None and self.cancel.is_set():
            raise InterruptedError("cancelled")
        with contextlib.redirect_stdout(self.out):
            if progress:
                return self.esp.read_flash(offset, size, progress)
            return self.esp.read_flash(offset, size)

    def __exit__(self, *exc):
        if self.esp is None:
            return False
        with contextlib.redirect_stdout(self.out):
            try:
                self.esp.hard_reset()  # back to the board's own program
            except Exception:
                pass
            try:
                self.esp._port.close()
            except Exception:
                pass
        return False


class CachedRead:
    """Remembers what was read, so overlapping reads don't go back to the board."""

    def __init__(self, reader: BoardReader):
        self.r, self.img = reader, boardinfo.FlashImage()

    def __call__(self, offset: int, size: int) -> bytes:
        if not self.img.covers(offset, size):
            self.img.add(offset, self.r.read(offset, size))
        return self.img.read(offset, size)


# --------------------------------------------------------------------------- partitions
TYPE_NAMES = {
    (1, 0x00): ("ota", "OTA state", "Which program slot starts next"),
    (1, 0x01): ("phy", "Radio calibration", "Wi-Fi / Bluetooth calibration data"),
    (1, 0x02): ("nvs", "Saved settings", "Wi-Fi details and preferences (NVS)"),
    (1, 0x03): ("coredump", "Crash dump", "Space for a crash report"),
    (1, 0x04): ("nvs", "Encryption keys", "Keys for encrypted saved settings"),
    (1, 0x05): ("other", "eFuse emulation", ""),
    (1, 0x06): ("other", "Undefined data", ""),
    (1, 0x80): ("other", "ESPHTTPD data", ""),
    (1, 0x81): ("fs", "Files", "FAT filesystem"),
    (1, 0x82): ("fs", "Files", "SPIFFS filesystem"),
    (1, 0x83): ("fs", "Files", "LittleFS filesystem"),
}


def describe_partition(p: dict) -> dict:
    if p["type"] == 0:
        if p["subtype"] == 0x00:
            return {"group": "app", "title": "Program", "note": "Factory program slot"}
        if 0x10 <= p["subtype"] < 0x20:
            return {"group": "app", "title": "Program", "note": f"Update slot {p['subtype'] - 0x10}"}
        if p["subtype"] == 0x20:
            return {"group": "app", "title": "Test program", "note": ""}
        return {"group": "app", "title": "Program", "note": ""}
    if p["type"] == 1:
        g, t, n = TYPE_NAMES.get((1, p["subtype"]), ("other", "Data", f"subtype 0x{p['subtype']:02x}"))
        return {"group": g, "title": t, "note": n}
    if p["type"] == 2:
        return {"group": "other", "title": "Bootloader copy", "note": ""}
    return {"group": "other", "title": "Custom data", "note": f"type 0x{p['type']:02x} / 0x{p['subtype']:02x}"}


# --------------------------------------------------------------------------- programs
IMAGE_HEADER = 24  # ESP32-family; ESP8266 images have an 8-byte header


def image_length(read, offset: int, limit: int, esp8266: bool = False) -> int | None:
    """Length of the app image at offset (walks its segment headers), or None if there's no valid image."""
    head = read(offset, IMAGE_HEADER)
    if len(head) < 8 or head[0] != 0xE9 or not 1 <= head[1] <= 16:
        return None
    pos = 8 if esp8266 else IMAGE_HEADER
    for _ in range(head[1]):
        seg = read(offset + pos, 8)
        size = struct.unpack("<I", seg[4:8])[0]
        if size > limit:
            return None
        pos += 8 + size
        if pos > limit:
            return None
    pos += 1                       # checksum byte, then padding to 16
    pos = (pos + 15) & ~15
    if not esp8266 and head[23] == 1:
        pos += 32                  # SHA-256 appended
    return pos


def app_details(head: bytes) -> dict:
    """Name / version / build date / ESP-IDF version from the app's description block."""
    info = boardinfo.identify_firmware(head)
    out = {"label": info["label"], "name": info.get("name"), "id": info.get("id"), "empty": info.get("empty", False)}
    desc = head[0x20:0x20 + 256]
    if desc[:4] == boardinfo.APP_DESC_MAGIC:
        s = lambda a, b: desc[a:b].split(b"\0")[0].decode("ascii", "replace").strip()
        out.update(project=s(48, 80), version=s(16, 48), built=f"{s(96, 112)} {s(80, 96)}".strip(), idf=s(112, 144))
    return out


# --------------------------------------------------------------------------- saved settings (NVS)
NVS_TYPES = {0x01: ("u8", "B"), 0x11: ("i8", "b"), 0x02: ("u16", "<H"), 0x12: ("i16", "<h"), 0x04: ("u32", "<I"),
             0x14: ("i32", "<i"), 0x08: ("u64", "<Q"), 0x18: ("i64", "<q")}
SECRET_KEY = re.compile(r"pass|pswd|psk|pwd|secret|token|key|pin|auth|cred|cert", re.I)


def parse_nvs(data: bytes) -> list[dict]:
    """ESP-IDF NVS: [{namespace, key, type, value, secret}] (newest value of each key)."""
    pages = []
    for po in range(0, len(data) - 4095, 4096):
        page = data[po:po + 4096]
        state, seq = struct.unpack("<II", page[:8])
        if state not in (0xFFFFFFFE, 0xFFFFFFFC, 0xFFFFFFF8):  # active, full, freeing
            continue
        pages.append((seq, page))
    pages.sort(key=lambda p: p[0])
    namespaces = {0: ""}
    items: dict[tuple, dict] = {}
    blobs: dict[tuple, dict] = {}
    for seq, page in pages:
        bitmap = page[32:64]
        i = 0
        while i < 126:
            st = (bitmap[i // 4] >> ((i % 4) * 2)) & 3
            if st != 2:            # 2 = written; 3 empty; 0 erased
                i += 1
                continue
            e = page[64 + i * 32:64 + i * 32 + 32]
            ns, typ, span, chunk = e[0], e[1], max(1, e[2]), e[3]
            key = e[8:24].split(b"\0")[0].decode("utf-8", "replace")
            raw = e[24:32]
            if ns == 0 and typ == 0x01:  # namespace definition
                namespaces[raw[0]] = key
            elif typ in NVS_TYPES:
                name, fmt = NVS_TYPES[typ]
                items[(ns, key)] = {"ns": ns, "key": key, "type": name,
                                    "value": struct.unpack(fmt, raw[:struct.calcsize(fmt)])[0]}
            elif typ in (0x21, 0x41, 0x42):  # string, legacy blob, blob chunk
                size = struct.unpack("<H", raw[:2])[0]
                body = page[64 + (i + 1) * 32:64 + (i + 1) * 32 + size]
                if typ == 0x21:
                    items[(ns, key)] = {"ns": ns, "key": key, "type": "text",
                                        "value": body.rstrip(b"\0").decode("utf-8", "replace")}
                elif typ == 0x41:
                    items[(ns, key)] = {"ns": ns, "key": key, "type": "data", "value": body}
                else:
                    blobs.setdefault((ns, key), {})[chunk] = body
            elif typ == 0x48:            # blob index: total size + chunks
                total = struct.unpack("<I", raw[:4])[0]
                items[(ns, key)] = {"ns": ns, "key": key, "type": "data", "value": None, "size": total,
                                    "chunks": (raw[5], raw[4])}
            i += span
    out = []
    for (ns, key), it in items.items():
        if it["type"] == "data" and it.get("value") is None:
            start, count = it.pop("chunks")
            parts = blobs.get((ns, key), {})
            it["value"] = b"".join(parts.get(start + c, b"") for c in range(count))[:it.pop("size")]
        it["namespace"] = namespaces.get(ns, f"#{ns}")
        out.append(_present(it))
    return sorted(out, key=lambda x: (x["namespace"], x["key"]))


def _present(it: dict) -> dict:
    """Make a value readable, and hide anything that looks like a password or key."""
    ns, key, typ, v = it["namespace"], it["key"], it["type"], it["value"]
    secret = bool(SECRET_KEY.search(key)) and not key.endswith(("_len", "_size", ".ssid"))
    shown, size = v, None
    if ns == "nvs.net80211" and key.endswith(".ssid") and isinstance(v, bytes) and len(v) >= 4:
        n = struct.unpack("<I", v[:4])[0]
        shown, typ = v[4:4 + min(n, 32)].rstrip(b"\0").decode("utf-8", "replace"), "Wi-Fi name"
    elif ns == "nvs.net80211" and key.endswith((".pswd", ".pmk")):
        secret = True
        if isinstance(v, bytes):
            shown = v.rstrip(b"\0").decode("utf-8", "replace")
    elif isinstance(v, bytes):
        size = len(v)
        text = v.rstrip(b"\0")
        if text and all(32 <= b < 127 or b in (9, 10, 13) for b in text):
            shown = text.decode()
        else:
            shown = " ".join(f"{b:02x}" for b in v[:24]) + (" …" if len(v) > 24 else "")
    if secret:
        n = len(shown) if isinstance(shown, (str, bytes)) else None
        shown = "hidden" + (f" ({n} characters)" if n else "")
    elif isinstance(shown, str) and len(shown) > 200:
        shown = shown[:200] + " …"
    return {"namespace": ns, "key": key, "type": typ, "value": shown if not isinstance(shown, bytes) else "",
            "secret": secret, "size": size}


# --------------------------------------------------------------------------- filesystems
def fs_format(head: bytes, subtype: int) -> str:
    """'littlefs' | 'spiffs' | 'fat' | 'empty' | 'unknown' from the first 8 KB of a data partition."""
    if not head or head.count(0xFF) == len(head):
        return "empty"
    if b"littlefs" in head[:0x2000]:
        return "littlefs"
    if head[510:512] == b"\x55\xaa" or b"FAT12" in head[:0x2000] or b"FAT16" in head[:0x2000] or b"FAT32" in head[:0x2000]:
        return "fat"
    if subtype == 0x81:
        return "fat"   # ESP-IDF FAT with wear levelling: the FAT header isn't at the very start
    return "spiffs" if subtype in (0x82, 0x83) else "unknown"


def find_fs_tool(name: str) -> Path | None:
    import os
    for base in (Path(os.environ.get("LOCALAPPDATA", "")) / "Arduino15", Path.home() / ".arduino15",
                 Path.home() / "Library" / "Arduino15"):
        found = sorted(p for p in base.glob(f"packages/*/tools/{name}/*/{name}*") if p.suffix in ("", ".exe"))
        if found:
            return found[-1]
    return None


def unpack_fs(image: Path, fmt: str, size: int, dest: Path) -> list[dict]:
    """Unpack a LittleFS / SPIFFS image into dest with the ESP32 Arduino core's own tools."""
    tool = find_fs_tool("mklittlefs" if fmt == "littlefs" else "mkspiffs")
    if not tool:
        raise FileNotFoundError("The tool for reading this filesystem comes with the Arduino tools. "
                                "Press 'Set up Arduino tools' in the Projects tab first.")
    import shutil
    shutil.rmtree(dest, ignore_errors=True)   # the tools create the folder themselves and refuse an existing one
    dest.parent.mkdir(parents=True, exist_ok=True)
    # The tools put "./" in front of the folder name, so it must be relative: run them from its parent folder.
    args = [str(tool), "-u", dest.name, "-b", "4096", "-p", "256", "-s", str(size), str(Path(image).resolve())]
    flags = 0x08000000 if hasattr(subprocess, "CREATE_NO_WINDOW") else 0
    r = subprocess.run(args, capture_output=True, text=True, timeout=120, creationflags=flags, cwd=str(dest.parent))
    files = list_files(dest) if dest.is_dir() else []
    if r.returncode != 0 and not files:
        msg = (r.stderr or r.stdout or "").strip().splitlines()
        raise OSError("Couldn't read the files" + (f": {msg[-1]}" if msg else "."))
    return files


TEXT_EXT = {".txt", ".json", ".html", ".htm", ".css", ".js", ".py", ".csv", ".xml", ".ini", ".cfg", ".conf", ".md",
            ".yaml", ".yml", ".svg", ".lua", ".log", ".h", ".c", ".cpp", ".ino"}


def list_files(root: Path) -> list[dict]:
    out = []
    for f in sorted(root.rglob("*")):
        if f.is_file():
            item = {"path": f.relative_to(root).as_posix(), "size": f.stat().st_size}
            if f.suffix.lower() in TEXT_EXT or f.stat().st_size < 4096:
                data = f.read_bytes()[:32768]
                try:
                    item["text"] = data.decode("utf-8")
                    item["truncated"] = f.stat().st_size > 32768
                except UnicodeDecodeError:
                    pass
            out.append(item)
    return out


# --------------------------------------------------------------------------- the whole picture
def scan(reader: BoardReader, chip: str, flash_size: int | None, log=lambda *a: None) -> dict:
    read = CachedRead(reader)
    esp8266 = chip == "esp8266"
    out = {"flash_size": flash_size, "partitions": [], "bootloader": None, "notes": []}
    boot_at = {"esp32": 0x1000, "esp32s2": 0x1000, "esp32c5": 0x2000, "esp32p4": 0x2000}.get(chip, 0x0)
    if esp8266:
        head = read(0, 0x10000)
        info = app_details(head)
        length = image_length(read, 0, flash_size or 0x400000, esp8266=True)
        out["partitions"] = [{"label": "program", "offset": 0, "size": flash_size or len(head), "group": "app",
                              "title": "Program", "note": "ESP8266 boards have no partition table", "used": length,
                              "app": info, "running": True}]
        return out
    table = read(boardinfo.PART_TABLE_OFFSET, boardinfo.PART_TABLE_SIZE)
    parts = boardinfo.parse_partitions(table)
    boot_len = image_length(read, boot_at, boardinfo.PART_TABLE_OFFSET - boot_at)
    out["bootloader"] = {"offset": boot_at, "size": boardinfo.PART_TABLE_OFFSET - boot_at, "used": boot_len}
    if not parts:
        out["notes"].append("No partition table: the board is empty, or it runs firmware without one.")
        return out
    flags = {e[12:28].split(b"\0")[0].decode("ascii", "replace"): struct.unpack("<I", e[28:32])[0]
             for e in (table[i:i + 32] for i in range(0, len(table), 32)) if e[:2] == b"\xaa\x50"}
    running = boardinfo.active_app(parts, read)
    for p in parts:
        d = dict(p, **describe_partition(p))
        d["encrypted"] = bool(flags.get(p["label"], 0) & 1)
        log(f"Reading {p['label']}...")
        if d["group"] == "app":
            head = read(p["offset"], min(boardinfo.APP_SCAN_BYTES, p["size"]))
            d["app"] = app_details(head)
            d["used"] = image_length(read, p["offset"], p["size"]) if not d["app"]["empty"] else 0
            d["running"] = running is not None and running["offset"] == p["offset"]
        elif d["group"] == "nvs" and p["subtype"] == 0x02 and not d["encrypted"]:
            data = read(p["offset"], min(p["size"], 0x40000))
            d["settings"] = parse_nvs(data)
            d["used"] = sum(4096 for i in range(0, len(data), 4096) if data[i:i + 4] != b"\xff\xff\xff\xff")
        elif d["group"] == "fs":
            head = read(p["offset"], min(0x2000, p["size"]))
            d["format"] = fs_format(head, p["subtype"])
            if d["format"] != "empty":
                d["note"] = {"littlefs": "LittleFS filesystem", "spiffs": "SPIFFS filesystem",
                             "fat": "FAT filesystem"}.get(d["format"], d["note"])
        elif d["group"] == "ota":
            d["used"] = None
        out["partitions"].append(d)
    # Newer MicroPython keeps its filesystem in the free flash after the last partition, outside the table
    end = max(p["offset"] + p["size"] for p in parts)
    if flash_size and end + 0x10000 <= flash_size:
        head = read(end, 0x2000)
        fmt = fs_format(head, 0)
        if fmt in ("littlefs", "fat"):
            out["partitions"].append({"label": "(after partitions)", "type": 1, "subtype": 0, "offset": end,
                                      "size": flash_size - end, "group": "fs", "title": "Files",
                                      "note": "MicroPython filesystem in the space after the partitions",
                                      "format": fmt, "virtual": True, "encrypted": False})
    return out
