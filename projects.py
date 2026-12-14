"""Project types beyond Arduino sketches and MicroPython.

Built, then flashed:   ESPHome YAML, PlatformIO projects   (ESPHome + PlatformIO in tools/pyenv, installed on first use)
Copied to the board:   CircuitPython (CIRCUITPY drive or USB serial), Espruino JavaScript, NodeMCU Lua

Everything here works through the Controller `c` (logging, progress, cancel, flashing).
"""
from __future__ import annotations

import base64
import json
import os
import re
import shutil
import string
import subprocess
import sys
import time
from pathlib import Path

import serial

import core
import importer
from core import JobError, run_process

PYENV_DIR = core.TOOLS_DIR / "pyenv"
# The ESP toolchains break on Windows paths longer than 260 characters (gcc: "cannot execute 'cc1plus'"), and the
# build trees are deep, so on Windows the toolchains and builds go in a short folder in the user's home.
BUILD_HOME = (Path.home() / ".esp32flasher") if core.IS_WIN else (core.APP_DIR / "cache")
PIO_CORE_DIR = (BUILD_HOME / "pio") if core.IS_WIN else (core.TOOLS_DIR / "platformio")
TOOL_ENV = {
    "PLATFORMIO_CORE_DIR": str(PIO_CORE_DIR),
    "ESPHOME_DATA_DIR": str(BUILD_HOME / "esphome-data"),
    "MSYSTEM": None, "MSYSTEM_PREFIX": None, "MINGW_PREFIX": None,  # ESP-IDF refuses to install under MSYS/Git Bash
    "PLATFORMIO_SETTING_ENABLE_TELEMETRY": "No",
    "PLATFORMIO_SETTING_CHECK_PLATFORMIO_INTERVAL": "9999",
    "PLATFORMIO_DISABLE_COLOR": "true",
    "ESPHOME_NOGITEXTENSION": "1",
}


# --------------------------------------------------------------------------- build tools
def pyenv_python() -> Path:
    return PYENV_DIR / ("Scripts/python.exe" if core.IS_WIN else "bin/python")


def _base_python() -> list[str] | None:
    """A Python 3.10+ to create the tools venv with (the frozen app has no pip of its own)."""
    if not core.FROZEN:
        return [sys.executable]
    cands = [["py", "-3"], ["python"]] if core.IS_WIN else [["python3"], ["python"]]
    for c in cands:
        if not shutil.which(c[0]):
            continue
        try:
            out = subprocess.run([*c, "-c", "import sys;print(sys.version_info[:2]>=(3,10))"], capture_output=True,
                                 text=True, timeout=20, creationflags=core._NO_WINDOW)
            if out.stdout.strip() == "True":
                return c
        except (OSError, subprocess.SubprocessError):
            pass
    return None


def tools_ready() -> bool:
    py = pyenv_python()
    if not py.exists():
        return False
    try:
        return subprocess.run([str(py), "-c", "import esphome, platformio"], capture_output=True, timeout=60,
                              creationflags=core._NO_WINDOW).returncode == 0
    except (OSError, subprocess.SubprocessError):
        return False


def ensure_build_tools(c) -> Path:
    py = pyenv_python()
    if tools_ready():
        return py
    base = _base_python()
    if not base:
        raise JobError("Building ESPHome and PlatformIO projects needs Python 3.10 or newer on this computer.",
                       "Install it from python.org (tick 'Add to PATH'), then try again.")
    c.log("First time only: installing the ESPHome + PlatformIO build tools into tools/pyenv (a few minutes)...", "accent")
    c.stage("compile", "Installing build tools (first time only)...", None)
    if not py.exists():
        lines: list[str] = []
        if run_process([*base, "-m", "venv", str(PYENV_DIR)], lines.append, c._cancel) != 0:
            raise JobError("Couldn't create the build tools folder.", "\n".join(lines[-3:]))
    lines = []

    def on_line(l):
        lines.append(l)
        if l.startswith(("Collecting", "Installing", "Successfully")):
            c.log(l, "dim")
    rc = run_process([str(py), "-m", "pip", "install", "--disable-pip-version-check", "esphome"], on_line, c._cancel)
    if rc != 0 or not tools_ready():
        raise JobError("Installing ESPHome / PlatformIO failed.", "\n".join(lines[-4:]))
    c.log("✓ Build tools installed", "success")
    return py


def _run_tool(c, args: list[str], cwd: Path, what: str) -> list[str]:
    """Run esphome / platformio, streaming useful lines to the log; raises JobError on failure."""
    lines: list[str] = []
    noisy = re.compile(r"^(Compiling|Archiving|Indexing|Linking|Building|Retrieving|Checking size|Generating|Creating|"
                       r"Unpacking|Downloading|Tool Manager|Platform Manager|Library Manager|INFO|RAM:|Flash:|\s*\|)")
    count = {"n": 0}

    def on_line(l):
        lines.append(l)
        if l.startswith("Compiling"):
            count["n"] += 1
            c.stage("compile", f"{what} · {count['n']} files compiled", None)
            return
        if noisy.match(l) or "error" in l.lower() or "warning" in l.lower():
            c.log(l, "err" if "error" in l.lower() else "dim")
    rc = run_process([str(pyenv_python()), "-m", *args], on_line, c._cancel, cwd=str(cwd), env_extra=TOOL_ENV)
    if rc != 0:
        errs = [l for l in lines if re.search(r"error|Error|ERROR|failed|not found", l)]
        raise JobError(f"{what} failed.", (errs[0] if errs else (lines[-1] if lines else ""))[:300])
    return lines


def _stage_copy(src: Path, stage: Path):
    """Copy the project into its build folder, keeping earlier build caches (.esphome, .pio)."""
    stage.mkdir(parents=True, exist_ok=True)
    for item in src.iterdir():
        if item.name == "package.json":
            continue
        dest = stage / item.name
        if item.is_dir():
            shutil.copytree(item, dest, dirs_exist_ok=True)
        else:
            shutil.copy2(item, dest)


def _check_built_chip(path: Path, chip: str, name: str):
    info = importer.inspect_bin(path)
    got = info.get("chip")
    if got and got != chip:
        raise JobError(f"{name} was built for {core.CHIP_LABELS.get(got, got)}, but this board is "
                       f"{core.CHIP_LABELS.get(chip, chip)}.", "Pick a build environment / board for this chip.")


# --------------------------------------------------------------------------- ESPHome
def _yaml_str(v: str) -> str:
    return json.dumps(str(v), ensure_ascii=False)  # a JSON string is a valid YAML double-quoted scalar


def build_esphome(c, pkg: dict, chip: str, values: dict) -> list[tuple[int, Path]]:
    m, src = pkg["meta"], Path(pkg["dir"])
    if m.get("chips"):
        c._check_chip(m["chips"], chip, m["name"])
    ensure_build_tools(c)
    stage = BUILD_HOME / "esphome-builds" / pkg["id"]
    _stage_copy(src, stage)
    # secrets: the uploaded secrets.yaml, overridden by anything typed into the form
    secrets = {}
    sf = src / "secrets.yaml"
    if sf.exists():
        for line in sf.read_text("utf-8", errors="replace").splitlines():
            k, sep, v = line.partition(":")
            if sep and re.fullmatch(r"[\w-]+", k.strip()):
                secrets[k.strip()] = v.strip()
    for o in m.get("options", []):
        v = str(values.get(o["key"], "")).strip()
        if v:
            secrets[o["key"]] = _yaml_str(v)
        elif o["key"] not in secrets:
            if o.get("required"):
                raise JobError(f"Please fill in “{o['label']}”.")
            secrets[o["key"]] = '""'
    (stage / "secrets.yaml").write_text("".join(f"{k}: {v}\n" for k, v in secrets.items()), "utf-8")
    c.log(f"Building {m['name']} with ESPHome...", "accent")
    c.stage("compile", f"Building {m['name']} (ESPHome)...", None)
    _run_tool(c, ["esphome", "compile", m["entry"]], stage, "ESPHome build")
    built = _esphome_output(stage, m["entry"])
    if not built:
        raise JobError("ESPHome finished but no firmware file was found.")
    fw = built[-1]
    _check_built_chip(fw, chip, m["name"])
    c.log(f"Built {fw.name} ({fw.stat().st_size // 1024} KB)", "info")
    return [(0, fw)]


def _esphome_output(stage: Path, entry: str) -> list[Path]:
    """Where ESPHome put the firmware: <data dir>/build/<device name>/ (or .esphome/ next to the yaml)."""
    cfg = importer.esphome_config(stage / entry) or {}
    device = (cfg.get("device") or "").strip("'\"")
    roots = [Path(TOOL_ENV["ESPHOME_DATA_DIR"]) / "build", stage / ".esphome" / "build"]
    # ESPHome builds with ESP-IDF directly (<device>/build/) or through PlatformIO (<device>/.pioenvs/<env>/)
    for pattern in ("firmware.factory.bin", "firmware.bin"):
        for build in ([device] if device and "${" not in device else []) + ["*"]:
            found = [p for r in roots for sub in ("build", ".pioenvs/*") for p in r.glob(f"{build}/{sub}/{pattern}")]
            if found:
                return sorted(found, key=lambda p: p.stat().st_mtime)
    return []


# --------------------------------------------------------------------------- PlatformIO
def _fs_offset(partitions_bin: Path) -> tuple[int, int] | None:
    """(offset, size) of the SPIFFS/LittleFS data partition in a compiled partition table."""
    import boardinfo
    if not partitions_bin.exists():
        return None
    for p in boardinfo.parse_partitions(partitions_bin.read_bytes()):
        if p["type"] == 1 and p["subtype"] in (0x82, 0x83):
            return p["offset"], p["size"]
    return None


def build_platformio(c, pkg: dict, chip: str, values: dict) -> list[tuple[int, Path]]:
    m, src = pkg["meta"], Path(pkg["dir"])
    envs = [e for e in m.get("envs", []) if e["chip"] == chip]
    env = values.get("env") or (envs[0]["name"] if envs else "")
    if not env:
        have = ", ".join(f"{e['name']} ({core.CHIP_LABELS.get(e['chip'], e['chip'])})" for e in m.get("envs", []))
        raise JobError(f"{m['name']} has no build environment for {core.CHIP_LABELS.get(chip, chip)}.", f"It has: {have}.")
    ensure_build_tools(c)
    stage = BUILD_HOME / "pio-builds" / pkg["id"]
    _stage_copy(src, stage)
    c.log(f"Building {m['name']} [env:{env}] with PlatformIO...", "accent")
    c.stage("compile", f"Building {m['name']} (PlatformIO)...", None)
    _run_tool(c, ["platformio", "run", "-d", str(stage), "-e", env], stage, "PlatformIO build")
    lines = _run_tool(c, ["platformio", "project", "metadata", "-d", str(stage), "-e", env, "--json-output"], stage,
                      "Reading the build layout")
    meta_json = next((l for l in reversed(lines) if l.lstrip().startswith("{")), "{}")
    try:
        data = json.loads(meta_json)[env]
    except (ValueError, KeyError):
        raise JobError("Couldn't read PlatformIO's build layout.", meta_json[:200])
    build_dir = stage / ".pio" / "build" / env
    app = Path(data.get("prog_path", str(build_dir / "firmware.elf"))).with_suffix(".bin")
    if not app.exists():
        app = build_dir / "firmware.bin"
    extra = data.get("extra", {})
    files = [(int(str(i["offset"]), 0), Path(i["path"])) for i in extra.get("flash_images", [])]
    files.append((int(str(extra.get("application_offset", "0x10000" if chip != "esp8266" else "0x0")), 0), app))
    missing = [p.name for _, p in files if not p.exists()]
    if missing:
        raise JobError(f"The build is missing {', '.join(missing)}.")
    _check_built_chip(app, chip, m["name"])
    if values.get("upload_fs", True) and (stage / "data").is_dir():
        c.stage("compile", "Building the filesystem image (data/)...", None)
        _run_tool(c, ["platformio", "run", "-d", str(stage), "-e", env, "-t", "buildfs"], stage, "Filesystem build")
        image = next((build_dir / n for n in ("littlefs.bin", "spiffs.bin", "fatfs.bin") if (build_dir / n).exists()), None)
        where = _fs_offset(build_dir / "partitions.bin")
        if image and where:
            files.append((where[0], image))
            c.log(f"Filesystem image {image.name} goes to {hex(where[0])}", "info")
        else:
            c.log("Couldn't place the data/ filesystem image for this board; flashing the program only.", "warn")
    return sorted(files, key=lambda t: t[0])


# --------------------------------------------------------------------------- CircuitPython
def circuitpy_drives() -> list[Path]:
    out = []
    if core.IS_WIN:
        import ctypes
        for letter in string.ascii_uppercase[3:]:
            root = f"{letter}:\\"
            if not os.path.exists(root):
                continue
            buf = ctypes.create_unicode_buffer(64)
            if ctypes.windll.kernel32.GetVolumeInformationW(root, buf, 64, None, None, None, None, 0) and \
                    buf.value.upper().startswith("CIRCUITPY"):
                out.append(Path(root))
    else:
        user = os.environ.get("USER", "")
        for base in ("/Volumes", f"/media/{user}", f"/run/media/{user}", "/media"):
            if os.path.isdir(base):
                out += [Path(base) / d for d in os.listdir(base) if d.upper().startswith("CIRCUITPY")]
    return [d for d in out if (d / "boot_out.txt").exists() or (d / "code.py").exists() or d.exists()]


def _project_files(pkg: dict) -> list[Path]:
    root = Path(pkg["dir"])
    return [f for f in sorted(root.rglob("*")) if f.is_file() and f.name != "package.json"
            and not importer._skip_any(f, root)]


def _cp_ping(c, port: str) -> bool:
    out: list[str] = []
    run_process(core.mpremote_cmd(["connect", port, "exec", "import sys; print('CP-OK', sys.implementation.name)"]),
                out.append, c._cancel, timeout=15)
    return any("CP-OK circuitpython" in l for l in out)


def upload_circuitpython(c, pkg: dict, port: str, dev: dict, opts: dict) -> str:
    m, root = pkg["meta"], Path(pkg["dir"])
    files = _project_files(pkg)
    c.monitor.stop() if c.monitor.running else None
    drives = circuitpy_drives()
    on_board = bool(drives)
    if not on_board:
        c.stage("connect", "Is CircuitPython on the board?", None)
        on_board = core.mpremote_available() and _cp_ping(c, port)
    if not on_board:
        cp = c.catalog.firmware.get("circuitpython")
        if not cp or dev["chip"] not in cp.get("builds", {}):
            raise JobError(f"CircuitPython isn't available for {dev['chip_label']}.")
        c.log(f"CircuitPython isn't on this {dev['chip_label']} yet, so it's being installed first.", "accent")
        c._flash(port, dev["chip"], c._fetch_firmware(cp, dev["chip"]),
                 int(opts.get("baud") or c.settings.get("baud", 460800)), True)
        c._set_current(port, {"name": "CircuitPython", "id": "circuitpython", "version": "", "label": "CircuitPython",
                              "empty": False})
        c.stage("connect", "Waiting for CircuitPython to start...", None)
        for _ in range(30):
            c._cancel_check()
            time.sleep(1)
            drives = circuitpy_drives()
            if drives:
                break
        if not drives and not (core.mpremote_available() and _cp_ping(c, port)):
            raise JobError("CircuitPython was installed but didn't answer.", "Unplug the board, plug it back in, then flash again.")
    # CircuitPython restarts code.py whenever a file changes: copy it last, so it restarts once with everything in place
    files = sorted(files, key=lambda f: f.name in ("code.py", "main.py", "code.txt", "main.txt"))
    total = len(files)
    if drives:
        drive = drives[0]
        c.log(f"Copying {m['name']} to the {drive} drive ({total} files)", "accent")
        for i, f in enumerate(files, 1):
            rel = f.relative_to(root)
            (drive / rel).parent.mkdir(parents=True, exist_ok=True)
            shutil.copy2(f, drive / rel)
            c.stage("flash", f"Copying {rel.as_posix()}", i * 100 / total)
        try:
            os.sync()  # make sure the board sees complete files before it auto-reloads
        except AttributeError:
            pass
    else:
        c.log(f"Copying {m['name']} over USB serial ({total} files)", "accent")
        out: list[str] = []
        run_process(core.mpremote_cmd(["connect", port, "exec", "import storage\ntry:\n storage.remount('/', False)\nexcept Exception as e:\n print('RO', e)"]),
                    out.append, c._cancel, timeout=20)
        items = [p.name for p in sorted(root.iterdir()) if p.name != "package.json" and not importer._skip(p)]
        done = {"n": 0}

        def on_line(l):
            if l.startswith("cp "):
                done["n"] += 1
                c.stage("flash", f"Copying {l[3:].split(' ')[0]}", min(99, done["n"] * 100 / total))
            elif "Read-only" in l or "EROFS" in l or "Errno 30" in l:
                out.append("RO")
            out.append(l)
        rc = run_process(core.mpremote_cmd(["connect", port, "fs", "cp", "-r", *items, ":", "+", "reset"]),
                         on_line, c._cancel, cwd=str(root), timeout=600)
        if rc != 0 or "RO" in out:
            raise JobError("The board's CircuitPython drive is read-only over serial.",
                           "Copy the files with CircuitPython's Web Workflow (settings.toml with CIRCUITPY_WIFI_SSID) or "
                           "a CIRCUITPY drive instead.")
    c.log(f"✔ {m['name']} copied to {dev['chip_label']}. CircuitPython restarts it by itself.", "success")
    if c.settings.get("auto_monitor", True):
        time.sleep(0.6)
        c.monitor.start(port, int(c.settings.get("monitor_baud", 115200)))
    return f"{m['name']} is on your {dev['chip_label']}"


# --------------------------------------------------------------------------- serial helpers
class Repl:
    """A small line-based REPL session (Espruino, NodeMCU)."""

    def __init__(self, c, port: str, baud: int = 115200):
        self.c = c
        self.ser = serial.Serial()
        self.ser.port, self.ser.baudrate, self.ser.timeout = port, baud, 0.05
        self.ser.dtr = False
        self.ser.rts = False
        self.ser.open()
        self.buf = ""

    def close(self):
        try:
            self.ser.close()
        except Exception:
            pass

    def send(self, text: str):
        self.ser.write(text.encode("utf-8"))

    def wait_for(self, token: str, timeout: float) -> str | None:
        end = time.time() + timeout
        while time.time() < end:
            self.c._cancel_check()
            chunk = self.ser.read(512)
            if chunk:
                self.buf += chunk.decode("utf-8", "replace")
                i = self.buf.find(token)
                if i >= 0:
                    out, self.buf = self.buf[:i], self.buf[i + len(token):]
                    return out
            self.buf = self.buf[-8192:]
        return None


# --------------------------------------------------------------------------- Espruino
def _espruino_hello(r: Repl) -> str | None:
    for _ in range(3):
        r.send("\x03\n")
        time.sleep(0.2)
        r.send('\x10print("ESPR"+"-OK "+process.env.VERSION)\n')
        out = r.wait_for("ESPR-OK ", 2.5)
        if out is not None:
            ver = r.wait_for("\n", 1) or ""
            return ver.strip() or "?"
    return None


def upload_espruino(c, pkg: dict, port: str, dev: dict, opts: dict) -> str:
    m, root = pkg["meta"], Path(pkg["dir"])
    scripts = [f for f in _project_files(pkg) if f.suffix.lower() == ".js"]
    if not scripts:
        raise JobError(f"{m['name']} has no .js files.")
    if c.monitor.running:
        c.monitor.stop()
    c._check_port(port)
    c.stage("connect", "Is Espruino on the board?", None)
    r = Repl(c, port)
    try:
        ver = _espruino_hello(r)
    finally:
        r.close()
    if not ver:
        fw = c.catalog.firmware.get("espruino")
        if not fw or dev["chip"] not in fw.get("builds", {}):
            raise JobError(f"Espruino isn't available for {dev['chip_label']}.")
        c.log(f"Espruino isn't on this {dev['chip_label']} yet, so it's being installed first.", "accent")
        c._flash(port, dev["chip"], c._fetch_firmware(fw, dev["chip"]),
                 int(opts.get("baud") or c.settings.get("baud", 460800)), True)
        c._set_current(port, {"name": "Espruino", "id": "espruino", "version": "", "label": "Espruino", "empty": False})
        c.stage("connect", "Waiting for Espruino to start...", None)
        time.sleep(3)
        r = Repl(c, port)
        try:
            ver = _espruino_hello(r)
        finally:
            r.close()
        if not ver:
            raise JobError("Espruino was installed but didn't answer.", "Unplug the board, plug it back in, then flash again.")
    c.log(f"Espruino {ver} is answering on {port}", "info")
    entry = m.get("entry") or scripts[0].name
    plan = [(".bootcde", root / entry)] + [(f.stem, f) for f in scripts if f.name != entry]
    total = sum(f.stat().st_size for _, f in plan) or 1
    sent, ack = 0, 0
    r = Repl(c, port)
    try:
        r.send("\x03\n")
        time.sleep(0.2)
        for name, f in plan:
            data = f.read_bytes()
            c.log(f"Saving {f.name} as {name} on the board", "dim")
            if not data:
                continue
            for off in range(0, len(data), 384):
                chunk = base64.b64encode(data[off:off + 384]).decode()
                size_arg = f",0,{len(data)}" if off == 0 else f",{off}"
                ack += 1
                r.send(f'\x10require("Storage").write({json.dumps(name)},atob("{chunk}"){size_arg});print("AK"+"{ack}.")\n')
                if r.wait_for(f"AK{ack}.", 5) is None:
                    raise JobError("The board stopped answering while saving the script.", "Is the storage full? Try Wipe board first.")
                sent += len(data[off:off + 384])
                c.stage("flash", f"Saving {f.name}", sent * 100 / total)
        r.send('\x10load()\n')  # restart the interpreter: runs .bootcde
        time.sleep(0.5)
    finally:
        r.close()
    c.log(f"✔ {m['name']} saved to {dev['chip_label']} and started. It also runs at every start-up.", "success")
    if c.settings.get("auto_monitor", True):
        c.monitor.start(port, int(c.settings.get("monitor_baud", 115200)))
    return f"{m['name']} is running on your {dev['chip_label']}"


# --------------------------------------------------------------------------- NodeMCU Lua
def _lua_literal(data: bytes) -> str:
    out = []
    for b in data:
        ch = chr(b)
        if ch == "\\" or ch == '"':
            out.append("\\" + ch)
        elif 32 <= b < 127:
            out.append(ch)
        else:
            out.append(f"\\{b:03d}")
    return '"' + "".join(out) + '"'


def upload_lua(c, pkg: dict, port: str, dev: dict, opts: dict) -> str:
    m, root = pkg["meta"], Path(pkg["dir"])
    files = [f for f in _project_files(pkg) if f.parent == root]
    if c.monitor.running:
        c.monitor.stop()
    c._check_port(port)
    c.stage("connect", "Is NodeMCU on the board?", None)
    r = Repl(c, port)
    try:
        ok = False
        for _ in range(3):
            r.send("\r\n")
            r.send('print("LUA".."-OK")\r\n')
            if r.wait_for("LUA-OK", 2.5) is not None:
                ok = True
                break
        if not ok:
            raise JobError("This board isn't running NodeMCU (Lua) firmware.",
                           "Build NodeMCU for your chip at nodemcu-build.com, upload the .bin here and flash it, "
                           "then flash these scripts again.")
        values = opts.get("options", {})
        plan = [(f.name, f.read_bytes()) for f in files]
        entry = m.get("entry")
        if entry and entry != "init.lua" and values.get("run_on_boot", True) and not (root / "init.lua").exists():
            plan.append(("init.lua", f'dofile("{entry}")\n'.encode()))
        total = sum(len(d) for _, d in plan) or 1
        sent, ack = 0, 0

        def cmd(line: str, what: str):
            nonlocal ack
            ack += 1
            r.send(f'{line} print("A".."K{ack}.")\r\n')
            if r.wait_for(f"AK{ack}.", 6) is None:
                raise JobError(f"The board stopped answering while {what}.", "Is the filesystem full or not formatted? "
                               "Run file.format() in the serial monitor and try again.")
        for name, data in plan:
            c.log(f"Writing {name}", "dim")
            cmd(f'file.remove("{name}") fd=file.open("{name}","w+")', f"opening {name}")
            for off in range(0, len(data), 48):
                cmd(f"fd:write({_lua_literal(data[off:off + 48])})", f"writing {name}")
                sent += len(data[off:off + 48])
                c.stage("flash", f"Writing {name}", sent * 100 / total)
            cmd("fd:close() fd=nil", f"closing {name}")
        r.send("node.restart()\r\n")
        time.sleep(0.3)
    finally:
        r.close()
    c.log(f"✔ {m['name']} written to {dev['chip_label']} and restarted.", "success")
    if c.settings.get("auto_monitor", True):
        time.sleep(0.6)
        c.monitor.start(port, int(c.settings.get("monitor_baud", 115200)))
    return f"{m['name']} is on your {dev['chip_label']}"


def esphome_ota(c, pkg: dict, chip: str, values: dict, ip: str) -> str:
    """Build an ESPHome project, then send it with ESPHome's own OTA protocol."""
    m = pkg["meta"]
    build_esphome(c, pkg, chip, values)
    stage = BUILD_HOME / "esphome-builds" / pkg["id"]
    c.stage("flash", f"Sending {m['name']} to {ip} (ESPHome OTA)...", None)
    _run_tool(c, ["esphome", "upload", m["entry"], "--device", ip], stage, "ESPHome over-the-air update")
    c.log(f"✔ {m['name']} sent to {ip}. It restarts with the new version.", "success")
    return f"{m['name']} is on {ip}"
