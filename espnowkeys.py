"""ESP-NOW link settings in project code: find the channel, project tag and encryption keys (PMK / LMK),
check they're sensible, see which projects share them, and write fresh random keys into a set of projects
so their boards pair with each other and nothing else.

Understands MicroPython / Python and Arduino / C / C++ source:
    WIFI_CHANNEL = 6                    #define WIFI_CHANNEL 6
    PROJECT_TAG = b"R433"               const char *PROJECT_TAG = "R433";
    PROJECT_PMK = b"\\x1f\\xa0..."        uint8_t PMK_KEY[16] = {0x1f, 0xa0, ...};
    PROJECT_LMK = bytes.fromhex("...")   #define LMK "0123456789abcdef"
"""
from __future__ import annotations

import ast
import re
import secrets
from pathlib import Path

SOURCE_EXT = {".py", ".ino", ".c", ".cpp", ".cc", ".h", ".hpp"}
MAX_FILE = 512 * 1024

USES_ESPNOW = re.compile(rb"\bimport\s+(?:a?io)?espnow\b|\bfrom\s+a?espnow\b|\bimport\s+aioespnow\b|esp_now\.h|"
                         rb"esp_now_init\s*\(|\bWifiEspNow|\bESPNow\b|\bespnow\.ESPNow\b|QuickEspNow")

# Names. A key needs PMK / LMK in its name, or KEY in a file that uses ESP-NOW.
KEY_NAME = re.compile(r"(PMK|LMK|KEY)", re.I)
CHANNEL_NAME = re.compile(r"CHANNEL|(^|_)CHAN($|_)", re.I)
TAG_NAME = re.compile(r"TAG|NETWORK_ID|GROUP_ID|MAGIC", re.I)
SKIP_NAME = re.compile(r"KEYLOQ|KEYPAD|KEYBOARD|HOTKEY|_PIN$|^PIN_|BUTTON|MANUFACTURER|SEED", re.I)

PY_ASSIGN = re.compile(r"^(?P<indent>[ \t]*)(?P<name>[A-Za-z_][A-Za-z0-9_]*)\s*(?::[^=]+)?=\s*(?P<value>.+?)\s*(?:#.*)?$", re.M)
C_ARRAY = re.compile(r"(?P<name>[A-Za-z_][A-Za-z0-9_]*)\s*\[\s*(?:\d+|[A-Z_]+)?\s*\]\s*=\s*\{(?P<value>[^{}]*)\}", re.S)
C_DEFINE = re.compile(r"^[ \t]*#[ \t]*define[ \t]+(?P<name>[A-Za-z_][A-Za-z0-9_]*)[ \t]+(?P<value>[^\r\n/]+?)[ \t]*(?://.*)?$", re.M)
C_VAR = re.compile(r"(?P<name>[A-Za-z_][A-Za-z0-9_]*)\s*(?:\[\s*\d*\s*\])?\s*=\s*(?P<value>\"(?:[^\"\\\n]|\\.)*\"|\d+)\s*;")

# Keys from examples and tutorials: anyone could know them.
KNOWN_KEYS = {b"pmk1234567890123", b"lmk1234567890123", b"PMK1234567890123", b"LMK1234567890123",
              b"0123456789abcdef", b"0123456789ABCDEF", b"1234567890123456", b"REPLACE_WITH_PMK", b"REPLACE_WITH_LMK",
              bytes(range(16)), bytes(range(1, 17)), bytes.fromhex("33445566778899aabbccddeeff001122"),
              bytes.fromhex("00112233445566778899aabbccddeeff")}


# --------------------------------------------------------------------------- reading values
def _py_value(text: str):
    """(value, fmt) for a Python literal: bytes / str / int, b"..", bytes.fromhex(".."), bytes([..]), bytearray(..)."""
    text = text.strip().rstrip(";").strip()
    m = re.fullmatch(r"(?:bytes|bytearray)\.fromhex\(\s*(['\"])([0-9A-Fa-f\s:]*)\1\s*\)", text)
    if m:
        try:
            return bytes.fromhex(m.group(2).replace(":", " ")), "fromhex"
        except ValueError:
            return None, None
    m = re.fullmatch(r"(?:bytes|bytearray)\(\s*(\[[^\]]*\])\s*\)", text)
    if m:
        try:
            return bytes(ast.literal_eval(m.group(1))), "list"
        except (ValueError, SyntaxError, TypeError):
            return None, None
    try:
        v = _safe_eval(ast.parse(text, mode="eval").body)
    except (ValueError, SyntaxError, TypeError, MemoryError, RecursionError, OverflowError):
        return None, None
    if isinstance(v, list):
        return None, None
    if isinstance(v, bytes):
        plain = re.fullmatch(r"[bB][rR]?(['\"]).*\1", text, re.S)
        return v, ("bytes" if plain else "list")
    if isinstance(v, str):
        return v.encode("utf-8", "replace"), "str"
    if isinstance(v, int) and not isinstance(v, bool):
        return v, "int"
    return None, None


def _safe_eval(node, depth=0):
    """Literals plus the few expressions people write keys with: b"A" * 16, bytes([1] * 16), b"ab" + b"cd"."""
    if depth > 20:
        raise ValueError("too deep")
    if isinstance(node, ast.Constant) and isinstance(node.value, (bytes, str, int)) and not isinstance(node.value, bool):
        return node.value
    if isinstance(node, (ast.List, ast.Tuple)):
        return [_safe_eval(x, depth + 1) for x in node.elts]
    if isinstance(node, ast.BinOp) and isinstance(node.op, (ast.Mult, ast.Add)):
        a, b = _safe_eval(node.left, depth + 1), _safe_eval(node.right, depth + 1)
        if isinstance(node.op, ast.Mult) and isinstance(b, int) and not 0 <= b <= 4096:
            raise ValueError("too big")
        return a * b if isinstance(node.op, ast.Mult) else a + b
    if isinstance(node, ast.Call) and isinstance(node.func, ast.Name) and node.func.id in ("bytes", "bytearray") \
            and len(node.args) == 1 and not node.keywords:
        v = _safe_eval(node.args[0], depth + 1)
        if isinstance(v, list):
            return bytes(v)
        if isinstance(v, bytes):
            return v
    raise ValueError("not a simple value")


def _c_bytes(body: str):
    items = [x.strip() for x in body.replace("\n", " ").split(",") if x.strip()]
    try:
        vals = [int(x.rstrip("uUlL"), 0) for x in items]
    except ValueError:
        return None
    return bytes(vals) if all(0 <= v < 256 for v in vals) else None


def _c_string(lit: str):
    if not (lit.startswith('"') and lit.endswith('"')):
        return None
    try:
        return ast.literal_eval("b" + lit)  # C and Python escapes agree for \xNN, \n, \\ and \"
    except (ValueError, SyntaxError):
        return None


def _line_of(text: str, pos: int) -> int:
    return text.count("\n", 0, pos) + 1


def scan_text(text: str, rel: str, espnow_file: bool) -> list[dict]:
    """Every channel / tag / key setting in one source file."""
    found = []
    is_py = rel.endswith(".py")

    def add(kind, name, value, fmt, start, end):
        found.append({"kind": kind, "name": name, "value": value, "fmt": fmt, "file": rel,
                      "line": _line_of(text, start), "start": start, "end": end})

    def classify(name, value, fmt, start, end):
        if SKIP_NAME.search(name):
            return
        if isinstance(value, bytes) and len(value) == 16 and KEY_NAME.search(name) and (
                re.search("PMK|LMK", name, re.I) or espnow_file):
            add("key", name, value, fmt, start, end)
        elif isinstance(value, int) and CHANNEL_NAME.search(name) and 1 <= value <= 14 and espnow_file:
            add("channel", name, value, fmt, start, end)
        elif isinstance(value, bytes) and TAG_NAME.search(name) and 1 <= len(value) <= 16 and espnow_file:
            add("tag", name, value, fmt, start, end)

    if is_py:
        for m in PY_ASSIGN.finditer(text):
            value, fmt = _py_value(m.group("value"))
            if value is not None:
                classify(m.group("name"), value, fmt, m.start("value"), m.end("value"))
        return found
    for m in C_ARRAY.finditer(text):
        value = _c_bytes(m.group("value"))
        if value is not None:
            classify(m.group("name"), value, "carray", m.start("value"), m.end("value"))
    for rx in (C_DEFINE, C_VAR):
        for m in rx.finditer(text):
            raw = m.group("value").strip()
            if raw.startswith('"'):
                value, fmt = _c_string(raw), "cstring"
            elif re.fullmatch(r"\d+", raw):
                value, fmt = int(raw), "int"
            else:
                continue
            if value is not None:
                start = m.start("value") + (len(m.group("value")) - len(m.group("value").lstrip()))
                classify(m.group("name"), value, fmt, start, start + len(raw))
    return found


def _source_files(folder: Path):
    for f in sorted(folder.rglob("*")):
        if f.is_file() and f.suffix.lower() in SOURCE_EXT and f.stat().st_size <= MAX_FILE \
                and not any(part.startswith(".") or part in ("__pycache__", "build") for part in f.relative_to(folder).parts):
            yield f


def scan(folder: Path) -> dict | None:
    """ESP-NOW settings of one project folder, or None if it doesn't use ESP-NOW."""
    folder = Path(folder)
    texts, uses = {}, False
    for f in _source_files(folder):
        data = f.read_bytes()
        rel = f.relative_to(folder).as_posix()
        texts[rel] = (data, bool(USES_ESPNOW.search(data)))
        uses = uses or texts[rel][1]
    if not uses:
        return None
    settings = []
    for rel, (data, here) in texts.items():
        try:
            text = data.decode("utf-8")
        except UnicodeDecodeError:
            continue
        # settings files (settings.py, config.h, secrets.h) are read as part of an ESP-NOW project
        settings += scan_text(text, rel, espnow_file=True if here else _looks_like_config(rel))
    keys = [s for s in settings if s["kind"] == "key"]
    chans = [s for s in settings if s["kind"] == "channel"]
    tags = [s for s in settings if s["kind"] == "tag"]
    pmk = next((k for k in keys if re.search("PMK|PRIMARY|MASTER", k["name"], re.I)), None)
    lmk = next((k for k in keys if re.search("LMK|LOCAL|PEER", k["name"], re.I) and k is not pmk), None)
    if keys and not pmk and not lmk:
        lmk = keys[0]
    return {"pmk": pmk, "lmk": lmk, "keys": keys, "channel": chans[0] if chans else None,
            "tag": tags[0] if tags else None, "warnings": check(pmk, lmk)}


def _looks_like_config(rel: str) -> bool:
    return bool(re.search(r"(settings|config|secrets?|credentials|keys?)\.(py|h|hpp)$", rel, re.I))


def check(pmk: dict | None, lmk: dict | None) -> list[str]:
    """Plain-English problems with a project's keys."""
    out = []
    if not pmk and not lmk:
        return ["No encryption keys found: anyone nearby on the same channel can read and send these messages."]
    for k in (pmk, lmk):
        if not k:
            continue
        v, label = k["value"], k["name"]
        if v in KNOWN_KEYS:
            out.append(f"{label} is a well-known example key. Anyone could use it - make new keys.")
        elif len(set(v)) <= 2:
            out.append(f"{label} is mostly one repeated byte, which is easy to guess - make new keys.")
        elif all(32 <= b < 127 for b in v):
            out.append(f"{label} is typed text. Random keys are much harder to guess.")
    if pmk and not lmk:
        out.append("Only a PMK was found. ESP-NOW only encrypts messages to peers added with an LMK.")
    if lmk and not pmk:
        out.append("No PMK was found, so the board uses ESP-IDF's built-in default PMK, which is public. "
                   "Set one with set_pmk / esp_now_set_pmk.")
    if pmk and lmk and pmk["value"] == lmk["value"]:
        out.append("The PMK and LMK are the same. They should be different.")
    return out


# --------------------------------------------------------------------------- comparing projects
def fingerprint(value: bytes) -> str:
    """Short, safe label for a key: shows it's the same key without showing the key."""
    import hashlib
    return hashlib.sha256(b"esp32flasher-espnow" + value).hexdigest()[:6].upper()


def summary(info: dict | None) -> dict | None:
    """What the UI shows (no key bytes, just fingerprints)."""
    if info is None:
        return None
    s = lambda k: k and {"name": k["name"], "file": k["file"], "line": k["line"], "fp": fingerprint(k["value"])}
    tag = info["tag"]
    return {"channel": info["channel"] and info["channel"]["value"],
            "channel_at": info["channel"] and f"{info['channel']['file']}:{info['channel']['line']}",
            "tag": tag and tag["value"].decode("utf-8", "replace"), "pmk": s(info["pmk"]), "lmk": s(info["lmk"]),
            "warnings": info["warnings"], "link": link_id(info)}


def link_id(info: dict) -> str | None:
    """Projects with the same link id can talk to each other."""
    if not (info["pmk"] or info["lmk"]):
        return None
    parts = [info["pmk"] and info["pmk"]["value"], info["lmk"] and info["lmk"]["value"],
             info["channel"] and str(info["channel"]["value"]).encode(), info["tag"] and info["tag"]["value"]]
    return fingerprint(b"|".join(p or b"-" for p in parts))


def partners(infos: dict[str, dict | None]) -> dict[str, dict]:
    """{item_id: {"paired": [ids sharing all link settings], "near": [(id, what differs)]}}"""
    out = {}
    for a, ia in infos.items():
        if not ia:
            continue
        paired, near = [], []
        for b, ib in infos.items():
            if b == a or not ib:
                continue
            if link_id(ia) and link_id(ia) == link_id(ib):
                paired.append(b)
                continue
            same_key = any(x and y and x["value"] == y["value"] for x, y in ((ia["pmk"], ib["pmk"]), (ia["lmk"], ib["lmk"])))
            same_tag = ia["tag"] and ib["tag"] and ia["tag"]["value"] == ib["tag"]["value"]
            if same_key or same_tag:
                diff = []
                for what, x, y in (("PMK", ia["pmk"], ib["pmk"]), ("LMK", ia["lmk"], ib["lmk"]),
                                   ("channel", ia["channel"], ib["channel"]), ("tag", ia["tag"], ib["tag"])):
                    if (x and x["value"]) != (y and y["value"]):
                        diff.append(what)
                near.append({"id": b, "differs": diff})
        out[a] = {"paired": paired, "near": near}
    return out


# --------------------------------------------------------------------------- writing new keys
def format_value(value, fmt: str, old: str) -> str:
    """value written the same way the project already writes it."""
    if fmt == "int":
        return str(value)
    if fmt == "carray":
        lead = re.match(r"\s*", old).group(0)
        trail = re.search(r"\s*$", old).group(0)
        upper = bool(re.search(r"0X|[A-F]", old.replace("0x", "")))
        body = ", ".join((f"0x{b:02X}" if upper else f"0x{b:02x}") for b in value)
        return f"{lead}{body}{trail}" if "\n" not in old else _wrap_c(value, old, upper)
    if fmt == "fromhex":
        q = '"' if '"' in old else "'"
        name = "bytearray" if old.lstrip().startswith("bytearray") else "bytes"
        spaced = bool(re.search(r"[0-9A-Fa-f]{2}[ :][0-9A-Fa-f]{2}", old))
        hx = (" " if spaced else "").join(f"{b:02x}" for b in value)
        return f"{name}.fromhex({q}{hx}{q})"
    if fmt == "list":
        name = "bytearray" if old.lstrip().startswith("bytearray") else "bytes"
        return f"{name}([" + ", ".join(f"0x{b:02x}" for b in value) + "])"
    if fmt in ("bytes", "cstring", "str"):
        q = "'" if old.lstrip("bB").startswith("'") else '"'
        esc = "".join(f"\\x{b:02x}" for b in value) if fmt != "str" else value.decode()
        return (("b" if fmt == "bytes" else "") + q + esc + q)
    raise ValueError(fmt)


def _wrap_c(value: bytes, old: str, upper: bool) -> str:
    lines = [ln for ln in old.split("\n")]
    indent = re.match(r"[ \t]*", next((ln for ln in lines if ln.strip()), "    ")).group(0)
    per = max(1, max((ln.count(",") + (0 if ln.rstrip().endswith(",") else 1)) for ln in lines if ln.strip()))
    vals = [(f"0x{b:02X}" if upper else f"0x{b:02x}") for b in value]
    rows = [", ".join(vals[i:i + per]) for i in range(0, len(vals), per)]
    tail = "\n" + re.match(r"[ \t]*", lines[-1]).group(0) if not lines[-1].strip() else ""
    return "\n" + ",\n".join(indent + r for r in rows) + tail


def _reread(old: str, fmt: str, rel: str):
    if rel.endswith(".py"):
        return _py_value(old)[0]
    if fmt == "carray":
        return _c_bytes(old)
    if fmt == "cstring":
        return _c_string(old)
    return int(old) if old.strip().isdigit() else None


def new_link(channel: int | None = None, tag: bytes | None = None) -> dict:
    """Fresh random keys (from the operating system's secure random source)."""
    pmk = secrets.token_bytes(16)
    lmk = secrets.token_bytes(16)
    while lmk == pmk:
        lmk = secrets.token_bytes(16)
    return {"pmk": pmk, "lmk": lmk, "channel": channel, "tag": tag}


def apply(folder: Path, info: dict, link: dict, write_text=lambda p, t: p.write_text(t, "utf-8", newline="")) -> list[str]:
    """Write the new link settings over the existing ones in this project's files. Returns what changed."""
    changes: dict[str, list] = {}
    for what in ("pmk", "lmk", "channel", "tag"):
        cur, new = info.get(what), link.get(what)
        if cur is None or new is None:
            continue
        if what == "tag" and len(new) != len(cur["value"]):
            continue  # the code may rely on its length (e.g. a 4-byte header); leave it
        if what in ("pmk", "lmk") and len(new) != 16:
            raise ValueError("ESP-NOW keys must be 16 bytes.")
        changes.setdefault(cur["file"], []).append((cur, new, what))
    done = []
    for rel, items in changes.items():
        path = Path(folder) / rel
        text = path.read_bytes().decode("utf-8")
        for cur, new, what in sorted(items, key=lambda x: -x[0]["start"]):
            old = text[cur["start"]:cur["end"]]
            if _reread(old, cur["fmt"], rel) != cur["value"]:
                raise ValueError(f"{rel} changed since it was read. Look again and retry.")
            text = text[:cur["start"]] + format_value(new, cur["fmt"], old) + text[cur["end"]:]
            done.append(f"{rel}:{cur['line']} {cur['name']}")
        write_text(path, text)
    return done
