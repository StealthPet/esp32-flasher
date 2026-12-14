<p align="center">
  <img src="docs/icon.png" width="110" alt="ESP32 Flasher icon">
</p>

<h1 align="center">ESP32 Flasher</h1>

<p align="center">
  <b>Plug in a board · pick something · hit FLASH IT.</b><br>
  A desktop app that puts firmware, Arduino sketches and libraries on ESP32 boards, with no command line needed.
</p>

<p align="center">
  <img alt="Windows" src="https://img.shields.io/badge/Windows-10%20%7C%2011-0078D6">
  <img alt="macOS" src="https://img.shields.io/badge/macOS-12%2B-999999">
  <img alt="Linux" src="https://img.shields.io/badge/Linux-Ubuntu%20%C2%B7%20Debian%20%C2%B7%20Fedora%20%C2%B7%20Arch-FCC624">
  <img alt="Python" src="https://img.shields.io/badge/Python-3.10%2B-3776AB">
  <img alt="Chips" src="https://img.shields.io/badge/ESP32-classic%20%C2%B7%20S2%20%C2%B7%20S3%20%C2%B7%20C3%20%C2%B7%20C6%20%C2%B7%20H2-E7352C">
  <img alt="esptool" src="https://img.shields.io/badge/esptool-v4%20%26%20v5-555">
  <a href="LICENSE"><img alt="MIT licence" src="https://img.shields.io/badge/licence-MIT-b6ff3b"></a>
</p>

![Flashing Tasmota to an ESP32-S3](docs/screenshots/flash.png)

---

## Why

Flashing an ESP32 usually means finding the right `.bin` for your exact chip, looking up the flash offset, installing esptool and typing a long command. If you'd rather use Arduino, it means installing the IDE, adding the board manager URL, finding libraries, and picking the right board and partition scheme from menus.

**ESP32 Flasher does all of that for you.** Plug the board in. The app identifies the chip and greys out anything that won't run on it. Then flash it with one click.

## Features

| | |
|---|---|
| 🔌 **Detects boards automatically** | Watches USB for CP210x, CH340/CH9102, FTDI, PL2303 and Espressif native-USB boards, then reads the chip type, MAC address, flash size and PSRAM with esptool. |
| 🧠 **Knows which chip it is** | ESP32, S2, S3, C2, C3, C5, C6, C61, H2, P4 and ESP8266. Every card shows the chips it supports. Firmware for the wrong chip is dimmed and can't be flashed. The correct build and flash address are picked for you. |
| ★ **Suggests what to flash** | Reads what's already on the board (e.g. *MicroPython v1.24.1*, Tasmota, ESPHome, WLED, an Arduino sketch, or empty) and recommends the best firmware for that chip, flash size and PSRAM. |
| 📦 **Built-in firmware database** | MicroPython plus 7 flavours of Tasmota, downloaded from the official servers when you need them and kept for offline use. |
| 🧪 **10 ready-to-use Arduino sketches** | Compiled for *your* board when you flash, with settings like Wi-Fi name or LED pin filled in through a form. No IDE needed. |
| 🐍 **MicroPython projects** | Three ready-made Python examples, plus your own `.py` scripts and project folders. Flashing copies the files onto the board, and installs MicroPython first if it isn't there yet. |
| ⤒ **Upload & auto-sort** | Drop in `.bin` files, `.ino` sketches, `.py` scripts, `.zip` archives, Arduino libraries or whole project folders. The app works out what each one is and files it in the right folder. |
| 💻 **Windows, macOS and Linux** | Same app and look everywhere. Download a ready-made app from Releases, or run from source with a one-click launcher. |
| 📚 **Library manager** | 49 popular Arduino libraries to install with one click. When a sketch is missing one, it's installed automatically. |
| 🧰 **Board tools** | **Back up** a board's whole flash so you can put it back exactly as it was, **reset saved settings** (Wi-Fi passwords, preferences) without touching the program, see whether **flash encryption / secure boot** are on, or **wipe** it. |
| ✓ **Verified writes** | Every flash is read back and checked against the file (MD5), and the app tells you it matched. |
| 🖥️ **Serial monitor** | Opens after flashing so you can watch the board boot, and has an input box for the MicroPython REPL or AT commands. |
| 🩺 **Errors explained** | Common failures come with a plain-English fix, such as *"hold the BOOT button"* or *"close Arduino IDE, it's using the port"*. |

## Screenshots

<table>
  <tr>
    <td width="50%"><img src="docs/screenshots/main.png" alt="Firmware tab with an ESP32-S3 detected"><br><sub><b>Detected.</b> The app sees MicroPython already on the board and suggests what to flash next.</sub></td>
    <td width="50%"><img src="docs/screenshots/sketch.png" alt="Sketch with Wi-Fi settings form"><br><sub><b>Sketches.</b> Fill in the settings and it's compiled for your chip.</sub></td>
  </tr>
  <tr>
    <td width="50%"><img src="docs/screenshots/upload.png" alt="Upload panel with auto-sorted results"><br><sub><b>Upload.</b> Each file is detected and sorted into the right folder.</sub></td>
    <td width="50%"><img src="docs/screenshots/libraries.png" alt="Arduino library manager"><br><sub><b>Libraries.</b> One-click install, plus anything you've uploaded.</sub></td>
  </tr>
  <tr>
    <td width="50%"><img src="docs/screenshots/python.png" alt="MicroPython project copied to the board"><br><sub><b>Python.</b> Fill in your Wi-Fi and the project is copied onto the board.</sub></td>
    <td width="50%"><img src="docs/screenshots/tools.png" alt="Board tools window"><br><sub><b>Board tools.</b> Back up, reset settings, check security, wipe.</sub></td>
  </tr>
</table>

## Quick start

**Easiest:** download the app for your system from **[Releases](../../releases)** (no Python needed):

| System | Download | Then |
|---|---|---|
| Windows 10/11 | `ESP32-Flasher-Windows.zip` | Unzip and run `ESP32 Flasher.exe`. |
| macOS 12+ (Apple Silicon) | `ESP32-Flasher-macOS.zip` | Unzip and drag **ESP32 Flasher** into Applications. The app isn't signed by Apple, so the first time **right-click it → Open → Open**. |
| Linux (x86-64) | `ESP32-Flasher-Linux.tar.gz` | `tar xzf ESP32-Flasher-Linux.tar.gz && ./ESP32-Flasher/ESP32\ Flasher`. Run `./ESP32-Flasher/install-shortcut.sh` to add it to your app menu. |

**From source** (any system, including Intel Macs and ARM Linux): install **[Python 3.10+](https://www.python.org/downloads/)**, download this repository (**Code → Download ZIP**, or `git clone`), then:

| System | Start it with |
|---|---|
| Windows | Double-click **`Start ESP32 Flasher.bat`**. Tick *"Add Python to PATH"* when installing Python. |
| macOS | Double-click **`Start ESP32 Flasher.command`** (or run `./start.sh`). |
| Linux | `./start.sh`, and once: `./start.sh --install-shortcut` for the app menu. |

The first run sets everything up in a private `.venv` folder (`esptool`, `pyserial`, `pywebview`, `mpremote`), so nothing is installed system-wide. On Linux the window uses your system's WebKitGTK when it's available (`sudo apt install python3-gi gir1.2-webkit2-4.1` on Ubuntu/Debian), otherwise Qt.

Then:

1. Plug in an ESP32. The chip graphic turns green when the board has been identified.
2. Click a card, then **⚡ FLASH IT**. You can also double-click a card to flash it straight away. Click the card again, the **✕**, or press **Esc** to deselect it.

Add `--debug` to open the web inspector, or `--self-test` to check that everything works on your computer.

> **Linux:** to use serial ports your user must be in the `dialout` group (`uucp` on Arch). Run `sudo usermod -aG dialout $USER` once, then log out and back in. The app tells you if this is missing.

> **Sketches and libraries** need the Arduino toolchain. Click **Set up now** in the Sketches tab. This is a one-time download of about 1.5–2 GB (needs about 4 GB of free space), after which everything works offline. If you already have Arduino IDE 2, its built-in `arduino-cli` is used.

## What's in the box

### Firmware (downloaded on demand)

| Firmware | Chips | Notes |
|---|---|---|
| **MicroPython** | ESP32, S2, S3, C2, C3, C5, C6, H2, P4, ESP8266 | The latest release, found by reading micropython.org. Correct offset for each chip (0x1000, 0x2000 or 0x0). |
| **Tasmota** | ESP32, S2, S3, C2, C3, C5, C6, C61, P4, ESP8266 | Smart-home firmware: Home Assistant, MQTT, Alexa. |
| Tasmota Bluetooth · Webcam · Display · LVGL · IR · Solo1 | ESP32 (classic) | Variants with extra drivers. |

### Arduino sketches (compiled for your chip)

| Sketch | What it does | Settings |
|---|---|---|
| 💡 Blink | Blinks the on-board LED, which proves the board works | LED pin, speed |
| 🔍 Chip Inspector | Prints chip model, cores, flash, PSRAM, MAC and internal temperature | — |
| 📡 Wi-Fi Scanner | Lists every network in range with signal bars | — |
| 📶 Wi-Fi Dashboard | Joins your Wi-Fi and serves a live control page (`http://esp32.local`) | Wi-Fi name and password, device name, LED pin |
| 🛜 Hotspot Control Panel | The board makes its own Wi-Fi network with a control page, so no router is needed | Hotspot name and password, switched pin |
| 🔵 Bluetooth Scanner | Finds nearby Bluetooth LE devices and their signal strength | — |
| 🌈 NeoPixel Rainbow | Rainbow on a WS2812 strip or the on-board RGB LED | Data pin, LED count, brightness, speed |
| 🌡️ Temperature & Humidity | Reads a DHT11 / DHT22 sensor every 2 seconds | Data pin, sensor model |
| 🔗 I2C Scanner | Finds the address of every I2C device you wired up | SDA and SCL pins |
| 🖼️ OLED Hello | Bouncing-ball demo plus uptime on a 128×64 SSD1306 OLED | SDA, SCL, I2C address |

### MicroPython projects (copied to the board)

| Project | What it does | Settings |
|---|---|---|
| 🐍 Python Blink | Blinks an LED and prints to the serial monitor. A starting point for your own code | LED pin, speed |
| 🌐 Python Web Switch | Joins your Wi-Fi and serves a page with ON / OFF buttons for a pin | Wi-Fi name and password, pin |
| 🌡️ Python Climate Logger | DHT11 / DHT22 readings using MicroPython's built-in `dht` module | Data pin, sensor model, interval |

Flashing a Python project checks whether the board is running MicroPython, installs it first if not, then copies the files with [`mpremote`](https://docs.micropython.org/en/latest/reference/mpremote.html) and restarts the board. The settings form becomes a `config.py` file on the board.

Every Arduino sketch has been compile-tested against **ESP32 Arduino core 4.0.0** for ESP32, S2, S3, C3, C6 and H2: 56 builds, 0 failures. Chips without the radio a sketch needs are skipped (Wi-Fi on H2, Bluetooth on S2). The Bluetooth scanner supports both the new core 4.x BLE API and the older 3.x one.

## Suggestions for your board

When you plug a board in, the app identifies it and then reads the partition table and the start of the app that's currently running. This is a read-only check of about 100 KB that takes a few seconds. From that it works out:

- **What's on it now.** MicroPython (with its version), Tasmota, ESPHome, WLED, ESP-AT, an Arduino sketch, or an empty flash. It follows `otadata` to the app that actually boots, the same way the bootloader does.
- **What to flash next**, shown as a **★ For your board** strip and **★ FOR YOU** badges on the cards:

| Board | Suggested |
|---|---|
| Already running firmware the app knows | **↻ Update** to the latest version, first in the list |
| Empty or unknown | **Chip Inspector**, a safe first test |
| ESP32 with PSRAM | **Tasmota Webcam** (ESP32-CAM style boards) |
| Wi-Fi chips with at least 4 MB of flash | **Tasmota**, **MicroPython**, **Wi-Fi Dashboard** |
| S3 / C3 / C6 / H2 | **NeoPixel Rainbow** for the RGB LED on Espressif dev boards (others get **Blink**) |
| ESP32-H2 (no Wi-Fi) | **Bluetooth Scanner**, with no Wi-Fi firmware offered |
| ESP8266, P4 and others the sketches don't cover | **Python Blink**, a first MicroPython program |

Click a suggestion to jump straight to it. After you flash or wipe the board, the suggestions update.

## Board tools

Click **🧰 Board tools** in the sidebar. Ideas borrowed from Espressif's [esp-serial-flasher](https://github.com/espressif/esp-serial-flasher):

| Tool | What it does |
|---|---|
| 🛡 **Security status** | Shows whether **flash encryption** and **secure boot** are on (`esptool get-security-info`, S2 and newer). If encryption is on, the app refuses to flash ordinary firmware, because the board wouldn't start it. |
| 💾 **Back up this board** | Reads the entire flash (`read-flash`, about 6 min for 16 MB at 460k) into **My Uploads → Backups**, labelled with the chip, the date and the firmware that was on it, plus its MD5. Flash the backup to restore the board exactly. |
| ♻️ **Reset saved settings** | Erases only the **NVS** partition found in the board's partition table: saved Wi-Fi, preferences, pairing. The program stays. |
| 🧽 **Wipe board** | Erases the whole flash. |

After every flash, esptool reads each written region back and compares MD5 hashes. The log shows **✓ Verified** and the result says *verified ✓*.

## Uploading your own files

Click **⤒ Upload to library**, or just **drag files onto the window**. You can drop many things at once, including folders and `.zip` archives. Each item is identified and copied into an organised folder:

```
library/
├── firmware/            💾 ready-to-flash images, with chip & flash address detected
├── sketches/            🧪 Arduino sketches (with their tabs and headers)
├── micropython/         🐍 MicroPython projects (.py files, lib/ folders, web files)
└── arduino-libraries/   📚 libraries, used automatically when sketches compile
```

`library/` is yours: it's listed in `.gitignore`, so nothing you upload is ever committed or pushed. The examples that ship with the app live separately in `examples/`. The packaged apps keep your library in your user folder instead (`%LOCALAPPDATA%`, `~/Library/Application Support` or `~/.local/share`).

| You upload | The app does |
|---|---|
| A **`.bin`** firmware image | Reads the image header to find the **chip** and **flash address**: a merged/factory image at `0x0`, an image that starts at the bootloader (e.g. MicroPython for ESP32 at `0x1000`), or an app-only image at `0x10000`. Files that aren't ESP32 images are rejected. |
| Bootloader + partitions + app `.bin` files together | Combines them into one package at the correct addresses. |
| An **ESP-IDF build folder** | Uses `flasher_args.json` for the exact files, addresses and chip. |
| An **Arduino build folder** | Picks the merged image and ignores the `.elf` and `.map` files. |
| An **`.ino` sketch** (file, folder or zip) | Copies it with its tabs and headers and renames the main file to match its folder, as Arduino requires. It is compiled for your chip when you flash it, and **any missing libraries are found and installed automatically**. |
| **`.py` / `.mpy` files** or a folder containing them | Filed as a **MicroPython project**, keeping subfolders such as `lib/` and web files, and leaving out `__pycache__`, `.git` and virtual environments. If there's no `main.py`, you get a *"Run … at start-up"* option, which copies your script as `main.py` so it starts by itself. |
| An **Arduino library** (`.zip` from GitHub, a folder, or loose `.h`/`.cpp` files) | Recognised by `library.properties`, so the bundled examples aren't mistaken for sketches. Uploading a library again replaces it with the new version. |
| Anything else | Listed as *skipped*, with the reason. |

Uploads appear under **My Uploads**. Uploaded sketches also appear under Sketches, and Python projects under Python. Anything you uploaded can be removed again from inside the app. Archives are unpacked safely: paths that try to escape the folder are refused, and so are archives that would unpack to more than 1 GB.

## Adding to the built-in database

<details>
<summary><b>Add downloadable firmware</b> (<code>catalog.json</code>)</summary>

```json
{
  "id": "my-firmware",
  "name": "My Firmware",
  "category": "Smart Home",
  "icon": "🚀",
  "tagline": "One-liner shown on the card",
  "description": "Longer text shown when selected",
  "homepage": "https://example.com",
  "erase": true,
  "builds": {
    "esp32":   { "url": "https://example.com/fw-esp32.bin", "offset": "0x0" },
    "esp32s3": { "page": "https://example.com/downloads/", "pattern": "/files/fw-s3-v[\\d.]+\\.bin",
                 "base": "https://example.com", "offset": "0x0" }
  }
}
```

A build uses either a fixed `url`, or a `page` plus a regex `pattern`. With a pattern, the page is read and the first match is taken as the newest version. Fixed URLs are re-downloaded at most once a week.
</details>

<details>
<summary><b>Add a sketch with a settings form</b> (<code>examples/sketches/&lt;name&gt;/package.json</code>)</summary>

```json
{
  "type": "arduino",
  "name": "My Sketch",
  "icon": "🤖",
  "category": "Robots",
  "tagline": "...",
  "description": "...",
  "chips": ["esp32", "esp32s3"],
  "libraries": ["ESP32Servo"],
  "partition": "huge_app",
  "options": [
    { "key": "SERVO_PIN", "label": "Servo pin", "type": "int", "default": 13 },
    { "key": "WIFI_SSID", "label": "Wi-Fi name", "type": "text", "required": true },
    { "key": "WIFI_PASS", "label": "Password", "type": "password" }
  ]
}
```

The values entered in the form are written to `options.h` as `#define`s. Load them in the sketch with `#if __has_include("options.h")` / `#include "options.h"`. The option types are `int`, `hex`, `text`, `password` and `bool`. Passwords are never saved to disk.
</details>

<details>
<summary><b>Add a MicroPython project</b> (<code>examples/micropython/&lt;name&gt;/</code>)</summary>

Put the project's files (`main.py`, `lib/`...) in the folder, plus a `package.json` with `"type": "micropython"` and the same `options` format as sketches. The form values are written to `config.py` on the board, so `from config import WIFI_SSID` works in your code.
</details>

## How it works

```
app.py        window (pywebview: Edge WebView2 / WKWebView / WebKitGTK or Qt) + UI bridge, --self-test, --smoke
core.py       board detection, downloads, arduino-cli compiling, esptool flashing, mpremote copying
importer.py   the upload sorter: reads .bin headers, unpacks zips, classifies sketches/libraries
boardinfo.py  reads what's on a board (partition table, otadata, firmware fingerprints) + suggestions
catalog.json  firmware + library database
ui/           the interface (HTML/CSS/JS)
examples/     bundled Arduino sketches and MicroPython projects
library/      your uploads: firmware/, sketches/, micropython/, arduino-libraries/ (git-ignored)
downloads/    cached firmware (created on first download)
tools/        arduino-cli (downloaded when needed)
```

- **Flashing** runs `esptool write-flash` with the detected chip, checks the MD5 of what was written, then hard-resets the board. Both esptool v4 and v5 command styles are supported.
- **Compiling** runs `arduino-cli compile` with the right board ID for your chip. USB-CDC is switched on for boards using native USB, and the merged image is written at `0x0`. Build folders are cached, so recompiling is quick, and only the 8 most recent are kept.
- **Downloads** resume where they stopped and retry if the connection drops.
- To preview the UI in a normal browser with a simulated ESP32-S3, serve the folder (e.g. `python -m http.server`) and open `ui/index.html?demo`.

## Build the standalone apps

Run **`python build.py`** (or `build_exe.bat` on Windows) after `pip install -r requirements.txt pyinstaller`. It builds the app for the system you run it on: a Windows `.exe` folder, a macOS `.app`, or a Linux folder (with `pywebview[qt]` installed, so it brings its own web engine). PyInstaller can't cross-compile, so **GitHub Actions** builds all three. Every push runs the self-test and opens the real window on Windows, macOS and Linux, and pushing a tag like `v1.1.0` publishes the three downloads as a release.

The Windows `.exe` is portable: `library/`, `downloads/` and `tools/` are created next to it (or in `%LOCALAPPDATA%\ESP32 Flasher` if that folder is read-only).

## Troubleshooting

| Problem | Fix |
|---|---|
| No port appears | Try another cable, because many only charge. Windows: install the [CP210x](https://www.silabs.com/developers/usb-to-uart-bridge-vcp-drivers) or [CH340/CH9102](https://www.wch-ic.com/downloads/CH341SER_EXE.html) driver. macOS 11+ has these drivers built in. Linux: if a CH340 board shows up and vanishes again, `sudo apt remove brltty` (it grabs those chips on Ubuntu). |
| Linux: "No permission to open /dev/ttyUSB0" | `sudo usermod -aG dialout $USER` (Arch: `uucp`), then log out and back in. |
| "Failed to connect" | Hold **BOOT**, click FLASH IT, and let go when the log shows `Connecting...`. |
| "Couldn't open the port" | Close Arduino IDE, Thonny, PuTTY/screen or any other serial monitor, or unplug the board and plug it back in. On Linux, ModemManager can hold new boards for a few seconds, so wait a moment and try again. |
| Python project: "board didn't answer" | Close Thonny if it's open, unplug the board and plug it back in. The app installs MicroPython itself if the board doesn't have it. |
| macOS: "app can't be opened" | It isn't signed by Apple. Right-click it → **Open** → **Open**, or allow it in System Settings → Privacy & Security. |
| Upload stops halfway | Choose the **115k** upload speed. |
| "This board has flash encryption turned on" | The board only runs encrypted firmware. Use your project's own tools (e.g. `idf.py encrypted-flash`). |
| Want the old firmware back | If you made a backup, it's under **My Uploads → Backups**. Flash it. |
| Board boot-loops after flashing | Turn on **Wipe flash before writing** and flash again. |
| Sketch won't compile | Read the first error in the log. Missing libraries are installed automatically. For a library that isn't in the Arduino index, upload its `.zip`. |

## Status

| | Windows 11 | macOS | Linux |
|---|---|---|---|
| App opens, UI renders | ✅ | ✅ (CI, Apple Silicon) | ✅ (Ubuntu, WebKitGTK and CI) |
| Self-test (esptool, mpremote, catalog, upload sorter) | ✅ | ✅ source and packaged `.app` | ✅ source and packaged |
| Firmware recognition, suggestions, downloads, compiling | ✅ | not yet | not yet |

Firmware recognition was tested against real MicroPython and Tasmota images for every chip. Board tools and Python uploads were tested against a simulated board. **Flashing and copying to real hardware haven't been tested yet.** If you try it, please open an issue with your board and whether it worked.

## Credits

Built on [esptool](https://github.com/espressif/esptool), [mpremote](https://docs.micropython.org/en/latest/reference/mpremote.html), [arduino-cli](https://github.com/arduino/arduino-cli), the [ESP32 Arduino core](https://github.com/espressif/arduino-esp32) and [pywebview](https://pywebview.flowrl.com/).
Firmware is downloaded from the official [MicroPython](https://micropython.org) and [Tasmota](https://tasmota.github.io) servers. It isn't bundled here, and each project's own licence applies.

## Licence

[MIT](LICENSE). You're free to use, change and share this app, including in your own projects. The firmware it downloads (MicroPython, Tasmota) and the tools it uses keep their own licences.
