"""
ESP32 Flasher - pick firmware, plug in a board, hit FLASH.

Run:  python app.py            (Windows, macOS, Linux)
      python app.py --self-test  checks everything that doesn't need a window, prints JSON
      python app.py --smoke      opens the window, checks the UI rendered, closes again
"""
import os
import sys
import tempfile

# When packaged as an .exe, the app re-launches itself to run esptool.
if len(sys.argv) > 1 and sys.argv[1] == "--run-esptool":
    import esptool
    sys.argv = ["esptool", *sys.argv[2:]]
    esptool._main()
    sys.exit(0)
if len(sys.argv) > 1 and sys.argv[1] == "--run-mpremote":
    from mpremote.main import main as _mpremote_main
    sys.argv = ["mpremote", *sys.argv[2:]]
    sys.exit(_mpremote_main())

import json
import platform
import subprocess
import threading
import time
import webbrowser
from pathlib import Path

# Self-tests run against a throwaway data folder so they never touch your library.
if ("--self-test" in sys.argv or "--smoke" in sys.argv) and not os.environ.get("ESP32_FLASHER_HOME"):
    os.environ["ESP32_FLASHER_HOME"] = tempfile.mkdtemp(prefix="esp32-flasher-test-")

import webview

import core

# pywebview only accepts letters, digits and spaces before the brackets.
UPLOAD_FILTERS = ("Firmware projects scripts and libraries (*.bin;*.ino;*.py;*.mpy;*.zip;*.yaml;*.yml;*.json;*.js;*.lua;*.h;*.hpp;*.c;*.cpp)",
                  "All files (*.*)")


class Api:
    """Everything the UI can call (window.pywebview.api.<name>). Names starting with _ are hidden."""

    def __init__(self):
        self._c = core.Controller()
        self._window = None

    # state ---------------------------------------------------------------------
    def bootstrap(self):
        c = self._c
        return {
            "items": c.catalog.items(),
            "libraries": c.catalog.libraries,
            "ports": c.ports,
            "driver_issues": c.driver_issues,
            "devices": c.devices,
            "settings": c.settings,
            "chips": core.CHIP_LABELS,
            "esptool_v5": core.ESPTOOL_V5,
            "busy": c._job_name,
            "paths": {"library": str(core.LIB_DIR), "downloads": str(core.DOWNLOAD_DIR)},
        }

    def poll(self):
        return self._c.events.drain()

    def items(self):
        self._c.catalog.reload()
        return self._c.catalog.items()

    def library_state(self):
        return self._c.library_state()

    def save_settings(self, patch):
        self._c.settings.update(patch or {})
        core.save_settings(self._c.settings)
        return self._c.settings

    # actions -------------------------------------------------------------------
    def identify(self, port):
        return self._c.identify(port)

    def upload_many(self, item_id, ports, opts):
        return self._c.upload_many(item_id, ports, opts or {})

    def upload(self, item_id, port, opts):
        return self._c.upload(item_id, port, opts)

    def ota_scan(self):
        return self._c.ota_scan()

    def ota_flash(self, item_id, target, opts):
        return self._c.ota_flash(item_id, target, opts or {})

    def wifi_scan(self, port):
        return self._c.wifi_scan(port)

    def wifi_setup(self, port, ssid, password):
        return self._c.wifi_setup(port, ssid, password)

    def import_link(self, url):
        return self._c.import_link(url)

    def backup(self, port):
        return self._c.backup(port)

    def espnow_new_keys(self, item_ids, channel=None, source=None):
        return self._c.espnow_new_keys(item_ids, channel, source)

    def espnow_pair(self, pairs, channel=None, opts=None, source=None):
        return self._c.espnow_pair(pairs, channel, opts, source)

    def espnow_lines(self, item_id):
        return self._c.espnow_lines(item_id)

    def screen_catalog(self):
        return self._c.screen_catalog()

    def screen_pins(self, chip, setup):
        return self._c.screen_pins(chip, setup)

    def screen_check(self, chip, setup):
        return self._c.screen_check(chip, setup)

    def screen_plan(self, item_id, setup, chip):
        return self._c.screen_plan(item_id, setup, chip)

    def screen_apply(self, item_id, setup, chip):
        return self._c.screen_apply(item_id, setup, chip)

    def screen_new(self, kind, setup, chip):
        return self._c.screen_new(kind, setup, chip)

    def screen_from_board(self, port):
        return self._c.screen_from_board(port)

    def board_contents(self, port):
        return self._c.board_contents(port)

    def board_files(self, port, region):
        return self._c.board_files(port, region or {})

    def open_board_files(self, folder):
        return self._c.open_board_files(folder)

    def run_from_ram(self, port):
        fd = getattr(webview, "FileDialog", None)
        kind = getattr(fd, "OPEN", None) or webview.OPEN_DIALOG
        result = self._window.create_file_dialog(kind, file_types=("Program images (*.bin)", "All files (*.*)"))
        if not result:
            return {"ok": False, "cancelled": True}
        return self._c.run_from_ram(port, (list(result) if isinstance(result, (list, tuple)) else [result])[0])

    def reset_settings(self, port):
        return self._c.reset_settings(port)

    def erase(self, port):
        return self._c.erase(port)

    def cancel(self):
        self._c.cancel()
        return True

    def download_all(self):
        return self._c.download_all()

    def setup_toolchain(self):
        return self._c.setup_toolchain()

    def install_library(self, name):
        return self._c.install_library(name)

    def uninstall_library(self, name):
        return self._c.uninstall_library(name)

    # serial monitor ------------------------------------------------------------
    def monitor_start(self, port, baud):
        if self._c.busy:
            return {"ok": False, "error": "Wait for the current job to finish."}
        self._c.monitor.start(port, int(baud))
        return {"ok": True}

    def monitor_stop(self):
        self._c.monitor.stop()
        return {"ok": True}

    def monitor_send(self, text):
        self._c.monitor.send(text)
        return {"ok": True}

    # files ---------------------------------------------------------------------
    def pick_upload(self, folder=False):
        """Open a file (or folder) picker and upload whatever is chosen."""
        fd = getattr(webview, "FileDialog", None)
        if folder:
            kind = getattr(fd, "FOLDER", None) or webview.FOLDER_DIALOG
            result = self._window.create_file_dialog(kind)
        else:
            kind = getattr(fd, "OPEN", None) or webview.OPEN_DIALOG
            result = self._window.create_file_dialog(kind, allow_multiple=True, file_types=UPLOAD_FILTERS)
        if not result:
            return {"ok": False, "cancelled": True}
        paths = list(result) if isinstance(result, (list, tuple)) else [result]
        return self._c.upload_files(paths)

    def upload_files(self, paths):
        return self._c.upload_files(paths)

    def remove_package(self, item_id):
        return self._c.remove_package(item_id)

    def remove_user_library(self, folder):
        return self._c.remove_user_library(folder)

    def _on_drop(self, event):
        """Files dragged onto the window (pywebview adds the real path to each file)."""
        files = (event.get("dataTransfer") or {}).get("files") or []
        paths = [f.get("pywebviewFullPath") for f in files if f.get("pywebviewFullPath")]
        if paths:
            self._c.upload_files(paths)
        elif files:
            self._c.log("Couldn't read the dropped files' location - use the Upload button instead.", "warn")

    def open_folder(self, which):
        path = {"library": core.LIB_DIR, "downloads": core.DOWNLOAD_DIR}.get(which, core.APP_DIR)
        path.mkdir(parents=True, exist_ok=True)
        if os.name == "nt":
            os.startfile(path)
        elif sys.platform == "darwin":
            subprocess.Popen(["open", str(path)])
        else:
            subprocess.Popen(["xdg-open", str(path)])
        return True

    def open_url(self, url):
        if url.startswith(("https://", "http://")):
            webbrowser.open(url)
        return True


def _gui_backend() -> str:
    """Which web engine pywebview can use here (without opening a window)."""
    if os.name == "nt":
        import webview.platforms.winforms  # noqa: F401  (Edge WebView2)
        return "edgechromium"
    if core.IS_MAC:
        import webview.platforms.cocoa  # noqa: F401
        return "cocoa (WKWebView)"
    errors = []
    try:
        import gi
        gi.require_version("Gtk", "3.0")
        try:
            gi.require_version("WebKit2", "4.1")
        except ValueError:
            gi.require_version("WebKit2", "4.0")
        return "gtk (WebKitGTK)"
    except Exception as e:
        errors.append(f"gtk: {e}")
    try:
        import qtpy  # noqa: F401
        from qtpy import QtWebEngineWidgets  # noqa: F401
        return "qt (QtWebEngine)"
    except Exception as e:
        errors.append(f"qt: {e}")
    raise RuntimeError("no web engine: " + "; ".join(errors))


def self_test() -> int:
    """Headless checks for CI and for 'does it work on my machine?'. Exit code 0 = all good."""
    from webview.util import parse_file_type
    import boardinfo
    import importer

    results: dict[str, dict] = {}

    def check(name, fn):
        try:
            results[name] = {"ok": True, "value": fn()}
        except Exception as e:
            results[name] = {"ok": False, "error": f"{type(e).__name__}: {e}"}

    check("platform", lambda: f"{platform.system()} {platform.release()} {platform.machine()}, "
                              f"Python {platform.python_version()}, frozen={core.FROZEN}")
    check("data folder writable", lambda: str(core.APP_DIR) if core._writable(core.APP_DIR) else 1 / 0)

    def ui_files():
        missing = [f for f in ("index.html", "app.js", "style.css") if not (core.RES_DIR / "ui" / f).exists()]
        if missing:
            raise FileNotFoundError(", ".join(missing))
        return "index.html, app.js, style.css"
    check("ui files", ui_files)

    def catalog():
        c = core.Catalog()
        items = c.items()
        sketches = [i for i in items if i["source"] == "sketch"]
        python = [i for i in items if i["source"] == "python"]
        assert len(c.firmware) >= 8 and len(sketches) >= 10 and len(python) >= 3, (len(c.firmware), len(sketches), len(python))
        return (f"{len(c.firmware)} firmware, {len(sketches)} sketches, {len(python)} MicroPython projects, "
                f"{len(c.libraries)} libraries")
    check("catalog", catalog)

    def esptool_runs():
        lines = []
        rc = core.run_process(core.esptool_cmd(["version"]), lines.append)
        assert rc == 0, "\n".join(lines[-5:])
        return next((l for l in lines if l.strip()), "?").strip()
    check("esptool", esptool_runs)

    def mpremote_ok():
        lines = []
        rc = core.run_process(core.mpremote_cmd(["version"]), lines.append, timeout=60)
        assert rc == 0, "\n".join(lines[-5:]) or "mpremote not installed"
        return next((l for l in lines if l.strip()), "?").strip()
    check("mpremote", mpremote_ok)

    check("serial ports", lambda: [p["device"] for p in core.Controller._scan(None)])
    check("file dialog filters", lambda: [parse_file_type(f)[0] for f in UPLOAD_FILTERS])

    def recognise_firmware():
        head = bytearray(0x10000)
        head[0] = 0xE9
        banner = b"MicroPython v1.24.1 on 2024-11-29; Generic ESP32S3 module"
        head[0x6000:0x6000 + len(banner)] = banner
        fw = boardinfo.identify_firmware(bytes(head))
        assert fw.get("id") == "micropython", fw
        return fw["label"]
    check("firmware recognition", recognise_firmware)

    def sort_upload():
        tmp = Path(tempfile.mkdtemp(prefix="esp32-flasher-upload-"))
        sk = tmp / "My Sketch"
        sk.mkdir()
        (sk / "My Sketch.ino").write_text("void setup(){}\nvoid loop(){}\n")
        lib = tmp / "libroot"
        res = importer.Sorter(lib, set()).add_paths([str(sk)])
        assert res and res[0]["status"] == "added" and res[0]["kind"] == "sketch", res
        return f"sketch filed under {Path(res[0]['where']).as_posix()}"
    check("upload sorting", sort_upload)

    try:
        results["web engine"] = {"ok": True, "value": _gui_backend()}
    except Exception as e:
        results["web engine"] = {"ok": False, "error": str(e)}

    ok = all(r["ok"] for r in results.values())
    report = json.dumps({"ok": ok, "checks": results}, indent=2)
    if "--out" in sys.argv:  # packaged Windows app has no console: write the report to a file
        Path(sys.argv[sys.argv.index("--out") + 1]).write_text(report, "utf-8")
    if sys.stdout:
        print(report)
    return 0 if ok else 1


SMOKE_JS = """(() => {
  const cards = document.querySelectorAll('.card').length;
  const tabs = document.querySelector('#tabs');
  const side = document.querySelector('.side');
  return { cards, tabs: tabs ? tabs.innerText.replace(/\\s+/g, ' ').trim() : null,
           ready: !!(window.pywebview && window.pywebview.api) && cards > 0,
           window: innerWidth + 'x' + innerHeight,
           sidebarOverflow: side ? side.scrollHeight - side.clientHeight : null,
           ua: navigator.userAgent };
})()"""


def smoke(window) -> None:
    """Runs in a thread once the window exists: wait for the UI, report, close."""
    result = {"ok": False}
    try:
        deadline = time.time() + 45
        while time.time() < deadline:
            time.sleep(1)
            try:
                r = window.evaluate_js(SMOKE_JS)
            except Exception as e:
                r = {"error": str(e)}
            if isinstance(r, dict) and r.get("ready"):
                result = {"ok": True, **r}
                break
            result = {"ok": False, "last": r}
        result["renderer"] = getattr(webview, "renderer", "?")
    finally:
        print(json.dumps(result, indent=2), flush=True)
        window.destroy()
        time.sleep(1)
        os._exit(0 if result.get("ok") else 1)


def main():
    if "--self-test" in sys.argv:
        sys.exit(self_test())
    if "--smoke" in sys.argv:  # never hang CI: hard stop after 2 minutes
        threading.Timer(120, lambda: (print('{"ok": false, "error": "timeout"}', flush=True), os._exit(3))).start()

    api = Api()
    width, height = 1320, 860
    try:  # fit smaller screens (e.g. a 13" laptop with the Dock or a taskbar)
        screen = webview.screens[0]
        width, height = min(width, screen.width - 40), min(height, screen.height - 90)
    except Exception:
        pass
    window = webview.create_window(
        "ESP32 Flasher",
        url=str(core.RES_DIR / "ui" / "index.html"),
        js_api=api,
        width=max(width, 1040), height=max(height, 680), min_size=(1040, 680),
        background_color="#0c0817",
    )
    api._window = window

    def hook_drop():
        try:
            from webview.dom import DOMEventHandler
            window.dom.document.events.drop += DOMEventHandler(api._on_drop, True, True)
        except Exception as e:  # older pywebview: the Upload button still works
            api._c.log(f"Drag-and-drop unavailable ({e}); use the Upload button.", "dim")
    window.events.loaded += hook_drop
    # Window icon: .ico on Windows, .png on Linux. macOS takes the icon from the .app bundle.
    icon = None if core.IS_MAC else core.RES_DIR / "ui" / ("app.ico" if os.name == "nt" else "app.png")
    if icon and not icon.exists():
        icon = None
    webview.start(smoke if "--smoke" in sys.argv else None, window if "--smoke" in sys.argv else None,
                  debug="--debug" in sys.argv, icon=str(icon) if icon else None)


if __name__ == "__main__":
    main()
