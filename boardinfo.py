"""
What's on the board, and what should go on it.

* read_current_firmware() reads the partition table, works out which app is the
  one that boots, and recognises the firmware from text inside it
  (e.g. "MicroPython v1.29.0", Tasmota's web UI strings).
* suggest() picks the best firmware/sketches for a detected board.

Both work on plain bytes / dicts so they can be tested without hardware.
"""
from __future__ import annotations

import re
import struct
from typing import Callable

PART_TABLE_OFFSET = 0x8000
PART_TABLE_SIZE = 0xC00
APP_SCAN_BYTES = 0x10000          # how much of the running app to read for fingerprints
APP_DESC_MAGIC = b"\x32\x54\xcd\xab"
OTA_SUBTYPES = range(0x10, 0x20)  # ota_0 .. ota_15

# (label, firmware id in catalog.json or None, regex over the start of the app image)
FINGERPRINTS = [
    # CircuitPython is built from MicroPython and contains its name too, so it's checked first
    ("CircuitPython", "circuitpython", re.compile(rb"CircuitPython (\d+\.\d+\.\d+)")),
    ("MicroPython", "micropython", re.compile(rb"MicroPython (v\d+\.\d+(?:\.\d+)?)")),
    ("Tasmota", "tasmota", re.compile(rb"Tasmota")),
    ("ESPHome", "esphome", re.compile(rb"ESPHome")),
    ("WLED", "wled", re.compile(rb"WLED")),
    ("OpenMQTTGateway", "openmqttgateway", re.compile(rb"OpenMQTTGateway")),
    ("Espruino", "espruino", re.compile(rb"Espruino")),
    ("ESP-AT", "esp-at", re.compile(rb"AT version:(\d+(?:\.\d+){2,3})?")),
    ("an Arduino sketch", None, re.compile(rb"loopTask")),
]

CHIP_HAS_WIFI = {"esp32", "esp32s2", "esp32s3", "esp32c2", "esp32c3", "esp32c5", "esp32c6", "esp32c61", "esp8266"}
CHIP_HAS_BLE = {"esp32", "esp32s3", "esp32c2", "esp32c3", "esp32c5", "esp32c6", "esp32c61", "esp32h2"}
# Espressif's dev boards for these chips have an addressable RGB LED instead of a plain one
CHIP_RGB_LED = {"esp32s3", "esp32c3", "esp32c6", "esp32h2", "esp32c5"}


# --------------------------------------------------------------------------- reading the board

def parse_partitions(table: bytes) -> list[dict]:
    parts = []
    for i in range(0, min(len(table), PART_TABLE_SIZE), 32):
        e = table[i:i + 32]
        if len(e) < 32 or e[:2] != b"\xaa\x50":
            break
        ptype, subtype = e[2], e[3]
        offset, size = struct.unpack("<II", e[4:12])
        label = e[12:28].split(b"\0")[0].decode("ascii", "replace")
        parts.append({"type": ptype, "subtype": subtype, "offset": offset, "size": size, "label": label})
    return parts


def active_app(parts: list[dict], read: Callable[[int, int], bytes]) -> dict | None:
    """The app partition the bootloader will start (follows otadata like the real bootloader)."""
    apps = [p for p in parts if p["type"] == 0]
    if not apps:
        return None
    otas = sorted((p for p in apps if p["subtype"] in OTA_SUBTYPES), key=lambda p: p["subtype"])
    factory = next((p for p in apps if p["subtype"] == 0), None)
    otadata = next((p for p in parts if p["type"] == 1 and p["subtype"] == 0), None)
    if otas and otadata:
        best = None
        for sector in (0, 0x1000):
            raw = read(otadata["offset"] + sector, 32)
            if len(raw) < 32:
                continue
            seq = struct.unpack("<I", raw[:4])[0]
            if seq in (0, 0xFFFFFFFF):
                continue
            state = struct.unpack("<I", raw[24:28])[0]
            if state in (3, 4):  # ESP_OTA_IMG_INVALID / ABORTED
                continue
            best = max(best or 0, seq)
        if best:
            return otas[(best - 1) % len(otas)]
    return factory or (otas[0] if otas else None)


def identify_firmware(app_head: bytes) -> dict:
    """Recognise firmware from the first bytes of its app image."""
    if not app_head or app_head[0] != 0xE9:
        return {"name": None, "id": None, "version": "", "label": "No firmware (flash is empty)", "empty": True}
    for name, fw_id, rx in FINGERPRINTS:
        m = rx.search(app_head)
        if m:
            version = (m.group(1) or b"").decode() if m.groups() else ""
            return {"name": name, "id": fw_id, "version": version,
                    "label": f"{name} {version}".strip(), "empty": False}
    # fall back to the app descriptor's project name, if the build filled it in
    desc = app_head[0x20:0x20 + 256]
    if desc[:4] == APP_DESC_MAGIC:
        project = desc[48:80].split(b"\0")[0].decode("ascii", "replace")
        version = desc[16:48].split(b"\0")[0].decode("ascii", "replace")
        if project and project != "arduino-lib-builder":
            return {"name": project, "id": None, "version": version,
                    "label": f"{project} {version}".strip(), "empty": False}
    return {"name": "Unknown", "id": None, "version": "", "label": "Unrecognised firmware", "empty": False}


def read_current_firmware(read: Callable[[int, int], bytes]) -> dict:
    """read(offset, size) -> bytes from the board's flash."""
    parts = parse_partitions(read(PART_TABLE_OFFSET, PART_TABLE_SIZE))
    if not parts:
        head = read(0x10000, 4)  # no partition table: blank board?
        if not head or head == b"\xff" * len(head):
            return identify_firmware(b"")
        return {"name": "Unknown", "id": None, "version": "", "label": "Unrecognised firmware", "empty": False}
    app = active_app(parts, read)
    if not app:
        return {"name": "Unknown", "id": None, "version": "", "label": "No app partition", "empty": False}
    info = identify_firmware(read(app["offset"], min(APP_SCAN_BYTES, app["size"])))
    info["partition"] = app["label"]
    return info


class FlashImage:
    """Serves read(offset, size) from one esptool dump of a flash region (plus extra dumps)."""

    def __init__(self):
        self.chunks: list[tuple[int, bytes]] = []

    def add(self, offset: int, data: bytes):
        self.chunks.append((offset, data))

    def covers(self, offset: int, size: int) -> bool:
        return any(o <= offset and offset + size <= o + len(d) for o, d in self.chunks)

    def read(self, offset: int, size: int) -> bytes:
        for o, d in self.chunks:
            if o <= offset < o + len(d):
                return d[offset - o: offset - o + size]
        raise KeyError(hex(offset))


# --------------------------------------------------------------------------- suggestions

def _flash_mb(text: str) -> float | None:
    m = re.match(r"([\d.]+)\s*([MK])B", text or "", re.I)
    if not m:
        return None
    n = float(m.group(1))
    return n if m.group(2).upper() == "M" else n / 1024


def suggest(dev: dict, items: list[dict], current: dict | None = None, limit: int = 4) -> list[dict]:
    """Pick the best things to flash on this board, each with a short reason."""
    chip, label = dev.get("chip"), dev.get("chip_label", "board")
    by_id = {i["id"]: i for i in items}
    out: list[dict] = []

    def add(item_id: str, reason: str, kind: str = "pick"):
        it = by_id.get(item_id)
        if not it or any(s["id"] == item_id for s in out):
            return
        if it.get("chips") and chip not in it["chips"]:
            return
        out.append({"id": item_id, "reason": reason, "kind": kind, "name": it["name"], "icon": it.get("icon", "📦")})

    flash = _flash_mb(dev.get("flash", ""))
    big_enough = flash is None or flash >= 4

    if current and current.get("id"):
        if current["id"] != "tasmota" or big_enough:
            add(f"fw:{current['id']}", f"{current['label']} is on it now. Flash the latest version", "update")
    if current is None or current.get("empty") or not current.get("id"):
        add("pkg:chip-info", "A good first test: prints everything about this board")
    if chip == "esp32" and dev.get("psram"):
        add("fw:tasmota-webcam", "Has PSRAM, like ESP32-CAM camera boards")
    if chip in CHIP_HAS_WIFI and big_enough:
        add("fw:tasmota", "Smart-home control from your phone, no coding")
    add("fw:micropython", "Write programs in Python, straight over USB")
    if chip in CHIP_RGB_LED:
        add("pkg:neopixel-rainbow", f"Lights up the RGB LED most {label} dev boards have")
    else:
        add("pkg:blink", "Blinks the on-board LED, which proves the board works")
    if chip in CHIP_HAS_WIFI:
        add("pkg:wifi-dashboard", "Control the board from a web page over Wi-Fi")
    elif chip in CHIP_HAS_BLE:
        add("pkg:ble-scanner", f"The {label} has Bluetooth but no Wi-Fi")
    # Boards the Arduino sketches don't cover yet (ESP8266, P4, C61...) still get a hands-on first program
    add("pkg:python-blink", "Your first MicroPython program: blinks an LED")
    if current and current.get("id") == "micropython":
        add("pkg:python-web-switch", "Already runs MicroPython: switch a pin from your phone")
    return out[:limit]
