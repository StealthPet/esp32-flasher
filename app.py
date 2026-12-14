"""
ESP32 Flasher - pick firmware, plug in a board, hit FLASH.

Run:  python app.py
"""
import sys

# When packaged as an .exe, the app re-launches itself to run esptool.
if len(sys.argv) > 1 and sys.argv[1] == "--run-esptool":
    import esptool
    sys.argv = ["esptool", *sys.argv[2:]]
    esptool._main()
    sys.exit(0)

import os
import subprocess
import webbrowser
from pathlib import Path

import webview

import core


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

    def upload(self, item_id, port, opts):
        return self._c.upload(item_id, port, opts)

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
            result = self._window.create_file_dialog(kind, allow_multiple=True, file_types=(
                "Firmware, sketches & libraries (*.bin;*.ino;*.zip;*.h;*.hpp;*.c;*.cpp)", "All files (*.*)"))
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


def main():
    api = Api()
    window = webview.create_window(
        "ESP32 Flasher",
        url=str(core.RES_DIR / "ui" / "index.html"),
        js_api=api,
        width=1320, height=860, min_size=(1040, 700),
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
    webview.start(debug="--debug" in sys.argv)


if __name__ == "__main__":
    main()
