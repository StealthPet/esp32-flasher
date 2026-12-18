<p align="center">
  <img src="docs/icon.png" width="110" alt="ESP32 Flasher icon">
</p>

<h1 align="center">ESP32 Flasher</h1>

<p align="center">
  <b>Plug in a board · pick something · hit FLASH IT.</b><br>
  A desktop app that puts firmware, Arduino / PlatformIO / ESPHome projects and Python, JavaScript or Lua scripts on ESP32 boards, over USB or Wi-Fi, with no command line needed.
</p>

<p align="center">
  <img alt="Windows" src="https://img.shields.io/badge/Windows-10%20%7C%2011-0078D6">
  <img alt="macOS" src="https://img.shields.io/badge/macOS-12%2B-999999">
  <img alt="Linux" src="https://img.shields.io/badge/Linux-Ubuntu%20%C2%B7%20Debian%20%C2%B7%20Fedora%20%C2%B7%20Arch-FCC624">
  <img alt="Python" src="https://img.shields.io/badge/Python-3.10%2B-3776AB">
  <img alt="Chips" src="https://img.shields.io/badge/ESP32-classic%20%C2%B7%20S2%20%C2%B7%20S3%20%C2%B7%20C2%20%C2%B7%20C3%20%C2%B7%20C5%20%C2%B7%20C6%20%C2%B7%20H2%20%C2%B7%20P4%20%C2%B7%20ESP8266-E7352C">
  <img alt="esptool" src="https://img.shields.io/badge/esptool-v4%20%26%20v5-555">
  <a href="LICENSE"><img alt="MIT licence" src="https://img.shields.io/badge/licence-MIT-b6ff3b"></a>
</p>

![Flashing Tasmota to an ESP32-S3](docs/screenshots/flash.png)

<p align="center">
  <a href="#quick-start">Quick start</a> ·
  <a href="#features">Features</a> ·
  <a href="#screenshots">Screenshots</a> ·
  <a href="#whats-on-this-board">What's on a board</a> ·
  <a href="#boards-that-talk-to-each-other-esp-now">ESP-NOW pairing</a> ·
  <a href="#adding-a-screen">Screen setup</a> ·
  <a href="#over-wi-fi">Over Wi-Fi</a> ·
  <a href="#uploading-your-own-files">Uploads</a> ·
  <a href="#troubleshooting">Troubleshooting</a>
</p>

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
| 📦 **Built-in firmware database** | MicroPython, CircuitPython, Espruino, WLED, ESPHome, OpenMQTTGateway, ESP-AT and 7 flavours of Tasmota, downloaded from the official servers when you need them and kept for offline use. Newer releases are picked up automatically. |
| 🔗 **Install from a link** | Paste a GitHub repo or release, an ESP Web Tools install page, a `manifest.json` or a direct `.bin` link, and the app fetches the right files for your chip. |
| 📶 **Wi-Fi setup over USB** | After flashing WLED, ESPHome or other firmware that supports [Improv](https://www.improv-wifi.com/), the app lists nearby networks and sends your Wi-Fi details to the board. No hotspot dance. |
| 📡 **Flash over Wi-Fi** | Finds boards on your network and updates them without a cable: ArduinoOTA, the web updater in WLED / Tasmota / many sketches, and ESPHome's own OTA. |
| 🧪 **10 ready-to-use Arduino sketches** | Compiled for *your* board when you flash, with settings like Wi-Fi name or LED pin filled in through a form. No IDE needed. |
| 🐍 **Scripts in four languages** | MicroPython and CircuitPython (`code.py`), Espruino JavaScript and NodeMCU Lua. Flashing copies the files onto the board, and installs the right firmware first if it isn't there yet. |
| 🏡 **ESPHome and PlatformIO projects** | Drop in an ESPHome `.yaml` or a `platformio.ini` project. `!secret` values become form fields, PlatformIO environments become a menu, and the app builds and flashes it for your chip. |
| 🗂️ **Data folders** | A sketch's `data/` folder (web pages, config files) is packed into a LittleFS image and flashed with the program. |
| ⤒ **Upload & auto-sort** | Drop in `.bin` files, `.ino` sketches, `.py` scripts, `.zip` archives, Arduino libraries or whole project folders. The app works out what each one is and files it in the right folder. |
| 💻 **Windows, macOS and Linux** | Same app and look everywhere. Download a ready-made app from Releases, or run from source with a one-click launcher. |
| 📚 **Library manager** | 49 popular Arduino libraries to install with one click. When a sketch is missing one, it's installed automatically. |
| 🧰 **Board tools** | A row of buttons under the port: see **what's on it**, **back up** the whole flash so you can put it back exactly as it was, **set up Wi-Fi**, and under **More…**: **reset saved settings** without touching the program, check **flash encryption / secure boot**, **run a program from RAM**, or **wipe** it. |
| ✓ **Verified writes** | Every flash is read back and checked against the file (MD5), and the app tells you it matched. |
| 🖥️ **Serial monitor and plotter** | Opens after flashing so you can watch the board boot, and has an input box for the REPL or AT commands. The **PLOT** tab graphs numbers the board prints (`temp:21.5,hum:40` or plain columns), like Arduino's Serial Plotter. |
| 🔍 **See what's on a board** | **🔍 What's on it** (in the Board tools row under the port) shows a map of the board's flash: each program with its name, version, build date and how full its slot is, which one is running, the saved settings (passwords and keys hidden), and the files in LittleFS or SPIFFS, which you can preview or copy off. Read-only, over one connection, in a few seconds. |
| 🔗 **ESP-NOW pairing** | Projects that talk board-to-board over ESP-NOW are scanned for their channel, tag and keys (PMK / LMK). The app shows which projects pair with each other and warns about example or guessable keys. **Pair boards** flashes every plugged-in board with its own project (a transmitter and a receiver, say) after writing the same new random keys into each one, and **Regenerate keys** swaps in new keys with one click. |
| 🖥️ **Screen setup** | Pick your screen (16 types: OLEDs, character and Nokia LCDs, colour TFTs from 0.96" to 4", round TFTs and e-paper), its size and how many pins it has, then choose a board pin for each wire. The app suggests pins that suit your chip and warns about ones that clash with flash, USB, boot or strapping. It then writes the pins into your project: it changes the screen pin lines it finds in your code, or adds a small `screen.h` / `screen.py` that starts the screen if the project has none. It can also copy the scripts off a MicroPython board first. |
| 🔁 **Many boards at once** | With several boards plugged in, tick *Flash all connected boards* to put the same thing on every one. |
| 🩺 **Errors explained** | Common failures come with a plain-English fix, such as *"hold the BOOT button"* or *"close Arduino IDE, it's using the port"*. On Windows, a board whose USB chip has no driver is spotted and you get a link to the right driver. |

## Screenshots

<table>
  <tr>
    <td width="50%"><img src="docs/screenshots/main.png" alt="Firmware tab with an ESP32-S3 detected"><br><sub><b>Detected.</b> The board is identified, MicroPython is spotted on it, and the app suggests what to flash next. Board tools sit right under the port.</sub></td>
    <td width="50%"><img src="docs/screenshots/viewer.png" alt="What's on this board: flash map, programs and files"><br><sub><b>What's on it.</b> A map of the flash, the running program with its version and build date, saved settings, and the files on the board with a preview.</sub></td>
  </tr>
  <tr>
    <td width="50%"><img src="docs/screenshots/sketch.png" alt="Sketch with Wi-Fi settings form"><br><sub><b>Sketches.</b> Fill in the settings and it's compiled for your chip.</sub></td>
    <td width="50%"><img src="docs/screenshots/python.png" alt="MicroPython project copied to the board"><br><sub><b>Scripts.</b> Fill in your Wi-Fi and the project is copied onto the board, with MicroPython installed first if needed.</sub></td>
  </tr>
  <tr>
    <td width="50%"><img src="docs/screenshots/espnow.png" alt="ESP-NOW link box on a project"><br><sub><b>ESP-NOW link.</b> Channel, tag and key fingerprints found in your code, which project it pairs with, and warnings about weak keys.</sub></td>
    <td width="50%"><img src="docs/screenshots/pair.png" alt="Pair boards window with two boards"><br><sub><b>Pair boards.</b> Both boards plugged in, a different project on each, new shared keys written and flashed in one go.</sub></td>
  </tr>
  <tr>
    <td width="50%"><img src="docs/screenshots/ota.png" alt="Flash over Wi-Fi window"><br><sub><b>Flash over Wi-Fi.</b> Boards on your network are found automatically and updated without a cable.</sub></td>
    <td width="50%"><img src="docs/screenshots/plot.png" alt="Serial plotter with three live series"><br><sub><b>Serial plotter.</b> Numbers your board prints are graphed live, one colour per value.</sub></td>
  </tr>
  <tr>
    <td width="50%"><img src="docs/screenshots/upload.png" alt="Upload panel with auto-sorted results"><br><sub><b>Upload.</b> Files, folders, zips and links are identified and sorted into the right place.</sub></td>
    <td width="50%"><img src="docs/screenshots/tools.png" alt="Board tools window"><br><sub><b>More board tools.</b> Security status, back up, reset settings, Wi-Fi setup, run from RAM, wipe.</sub></td>
  </tr>
  <tr>
    <td width="50%"><img src="docs/screenshots/libraries.png" alt="Arduino library manager"><br><sub><b>Libraries.</b> One-click install, plus anything you've uploaded.</sub></td>
    <td width="50%"><img src="docs/screenshots/screen.png" alt="Screen setup window"><br><sub><b>Screen setup.</b> Match each screen pin to a board pin, with suggestions for your chip, and see the code lines that will change.</sub></td>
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
3. Use the **Board tools** row under the port to look inside the board (**🔍 What's on it**), back it up, or set up its Wi-Fi.

Add `--debug` to open the web inspector, or `--self-test` to check that everything works on your computer.

> **Linux:** to use serial ports your user must be in the `dialout` group (`uucp` on Arch). Run `sudo usermod -aG dialout $USER` once, then log out and back in. The app tells you if this is missing.

> **Sketches and libraries** need the Arduino toolchain. Click **Set up now** in the Projects tab. This is a one-time download of about 1.5–2 GB (needs about 4 GB of free space), after which everything works offline. If you already have Arduino IDE 2, its built-in `arduino-cli` is used.

## What's in the box

### Firmware (downloaded on demand)

| Firmware | Chips | Notes |
|---|---|---|
| **MicroPython** | ESP32, S2, S3, C2, C3, C5, C6, H2, P4, ESP8266 | The latest release, found by reading micropython.org. Correct offset for each chip (0x1000, 0x2000 or 0x0). |
| **Tasmota** | ESP32, S2, S3, C2, C3, C5, C6, C61, P4, ESP8266 | Smart-home firmware: Home Assistant, MQTT, Alexa. |
| Tasmota Bluetooth · Webcam · Display · LVGL · IR · Solo1 | ESP32 (classic) | Variants with extra drivers. |
| **WLED** | ESP32, S2, S3, C3, ESP8266 | LED strip controller with effects and a phone app. Latest GitHub release; the bootloader is matched to your board's flash size. Wi-Fi setup over USB afterwards. |
| **ESPHome** | ESP32, S2, S3, C2, C3, C5, C6, C61, ESP8266 | The ESPHome starter firmware, ready to be adopted by Home Assistant. Wi-Fi setup over USB afterwards. |
| **OpenMQTTGateway** | ESP32, S3, C3 | Bluetooth sensors to MQTT. Wi-Fi setup over USB afterwards. |
| **CircuitPython** | ESP32, S2, S3, C3, C6, H2, P4 | Adafruit's Python. Latest stable release for an Espressif dev board of each chip. |
| **Espruino** | ESP32, S3, C3, ESP8266 | JavaScript on the chip. |
| **ESP-AT** | ESP32, S2, C2, C3, C6 | Espressif's AT-command firmware, for using the board as a Wi-Fi modem. AT commands use the UART pins, not USB. About 30 MB download. |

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

### Projects and scripts you can upload

| Type | Recognised by | What happens when you flash |
|---|---|---|
| **ESPHome** | a `.yaml` with an `esphome:` block | Copies the yaml, its `!include` files and `secrets.yaml`. Every `!secret` becomes a form field (passwords hidden). Built with ESPHome, then flashed. Wi-Fi setup is offered if `improv_serial` is on. |
| **PlatformIO** | `platformio.ini` | ESP environments become a menu (non-ESP ones are left out). Built with PlatformIO using its own flash layout; the `data/` folder can be uploaded too. |
| **CircuitPython** | `code.py` | Copied to the CIRCUITPY drive if the board shows one, otherwise over serial. CircuitPython is installed first if needed. |
| **Espruino** | `.js` files (not a website) | Saved to the board's storage so it runs at power-up. |
| **NodeMCU Lua** | `.lua` files | Copied over the Lua prompt; an `init.lua` can be added to start your script at power-up. |

ESPHome and PlatformIO need one extra download the first time you build one (the app sets up its own copy of both in `tools/pyenv`, about 200 MB, plus the chip toolchains). On Windows the toolchains and build folders go in `%USERPROFILE%\.esp32flasher`, because the compilers fail on long paths.

## Over Wi-Fi

**📶 Set up Wi-Fi** (in Board tools, and offered after flashing firmware that supports it) talks [Improv Serial](https://www.improv-wifi.com/serial/) over USB: it lists the networks the board can see, sends the one you pick with its password, and shows the board's web address once it's connected. The password is sent to the board only; the app never saves it.

**📡 Flash over Wi-Fi…** (under the selected card) looks for boards with mDNS (`_arduino._tcp`, `_esphomelib._tcp`, `_wled._tcp`, `_http._tcp`), or takes an IP address. It sends only the program part, so settings and files on the board stay:

| Method | For |
|---|---|
| ArduinoOTA | sketches that call `ArduinoOTA.begin()`, PlatformIO `espota`. Passwords work with both MD5 and the newer SHA-256 cores. |
| Web updater (`/update`) | WLED, ESPHome's `web_server`, Arduino `HTTPUpdateServer`, ElegantOTA and similar |
| Tasmota (`/u2`) | Tasmota |
| ESPHome OTA | ESPHome projects in your library: built, then sent with ESPHome's own uploader |

Your firewall may ask to allow the app the first time, because ArduinoOTA boards connect back to your computer.

<p align="center"><img src="docs/screenshots/ota.png" width="720" alt="Flash over Wi-Fi window listing three boards found on the network"></p>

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

The **Board tools** row sits in the board panel, right under the port: **🔍 What's on it**, **💾 Back up**, **📶 Wi-Fi**, and **🧰 More…** for everything else. Ideas borrowed from Espressif's [esp-serial-flasher](https://github.com/espressif/esp-serial-flasher):

| Tool | What it does |
|---|---|
| 🛡 **Security status** | Shows whether **flash encryption** and **secure boot** are on (`esptool get-security-info`, S2 and newer). If encryption is on, the app refuses to flash ordinary firmware, because the board wouldn't start it. |
| 💾 **Back up this board** | Reads the entire flash (`read-flash`, about 6 min for 16 MB at 460k) into **My Uploads → Backups**, labelled with the chip, the date and the firmware that was on it, plus its MD5. Flash the backup to restore the board exactly. |
| ♻️ **Reset saved settings** | Erases only the **NVS** partition found in the board's partition table: saved Wi-Fi, preferences, pairing. The program stays. |
| 📶 **Set up Wi-Fi** | Sends Wi-Fi details to firmware that supports Improv (see *Over Wi-Fi*). |
| 🧪 **Run a program from RAM** | Loads a RAM-linked `.bin` (made with `esptool elf2image` from a RAM-linked ELF, like test stubs) with `esptool load-ram` and starts it. Nothing on the flash changes; reset the board to get its usual program back. Normal firmware is recognised and refused. |
| 🔍 **See what's on this board** | Partition map, programs, saved settings and files (see below). Only reads. |
| 🧽 **Wipe board** | Erases the whole flash. |

After every flash, esptool reads each written region back and compares MD5 hashes. The log shows **✓ Verified** and the result says *verified ✓*.

## What's on this board

Press **🔍 What's on it** in the Board tools row under the port. The app connects once with esptool, loads its fast flasher stub, and reads only what it needs:

- **Flash map**: bootloader, partition table and every partition, coloured by type, with the used part of each program slot shaded.
- **Programs**: firmware name and version (MicroPython, Tasmota, ESPHome, WLED, ESP-AT, Arduino and so on), the project name, build date and ESP-IDF version from the app's description block, its size, and which slot is running (from `otadata`).
- **Saved settings**: the NVS partition decoded (namespaces, keys, numbers, text, data), including the stored Wi-Fi name. Anything that looks like a password or key is shown only as *hidden (N characters)*.
- **Files**: LittleFS and SPIFFS partitions, including MicroPython's filesystem that sits after the partition table, are read and unpacked with the Arduino core's `mklittlefs` / `mkspiffs`. Click a file to see what's in it, or open a copy of them all. FAT can't be listed yet.

Nothing is written to the board. It restarts into its own program when the app is done.

<p align="center"><img src="docs/screenshots/viewer.png" width="720" alt="What's on this board: flash map, running MicroPython, and the files on the board"></p>

## Boards that talk to each other (ESP-NOW)

When a project uses ESP-NOW (`import espnow`, `esp_now.h`, …), the app looks through its source for the link settings:

```python
WIFI_CHANNEL = 6                                    # or  #define WIFI_CHANNEL 6
PROJECT_TAG = b"R433"
PROJECT_PMK = b"\x1f\xa0..."                        # or  uint8_t PMK[16] = {0x1f, 0xa0, ...};
PROJECT_LMK = bytes.fromhex("5c3e0b77...")          # or  #define LMK "...16 chars..."
```

The selected project shows a **📶 ESP-NOW link** box with the channel, the tag, a short fingerprint of each key (never the key itself), which projects in your library share the same settings, and warnings about example keys like `pmk1234567890123`, keys that are typed text or one repeated byte, a PMK equal to the LMK, or a missing PMK / LMK. Flashing an ESP-NOW project prints the same summary in the log.

**🔗 Pair boards…** lists every board that's plugged in and lets you choose a project for each: different ones (transmitter and receiver) or the same one everywhere. The app checks that every board answers, writes the same keys into each project, then flashes the boards one after another. The keys are new random ones from the operating system's secure random generator, or copied from a project you pick, and you can move the link to a different Wi-Fi channel at the same time. Only the existing key lines change and they keep their format, so `settings.py` stays your code. Only the app's copy in `library/` changes; the files you uploaded from are left alone, and **Show the lines** gives you the new lines to paste back into your own copy.

**🔄 Regenerate keys** does the same without flashing: one click gives the project, and every project it pairs with, the same new random keys (same channel and tag). Flash those boards afterwards, together or one at a time.

<table>
  <tr>
    <td width="50%"><img src="docs/screenshots/espnow.png" alt="ESP-NOW link box"><br><sub>The link box on a selected project, and the summary in the log when ESP-NOW projects are uploaded.</sub></td>
    <td width="50%"><img src="docs/screenshots/pair.png" alt="Pair boards window"><br><sub>Pairing two plugged-in boards, each with its own project.</sub></td>
  </tr>
</table>

Keys are secrets: the app never shows them on screen or writes them to its log, only a short fingerprint so you can see which projects match. If your project's files were ever shared publicly, regenerate the keys.

## Adding a screen

**🖥️ Screen setup…** (under **FLASH IT**, or in **More…** board tools) sets a project up for the screen you've wired to your board.

1. **Pick the screen:** type, size, and how many pins its header has (4 or 5-pin I2C, 6, 7, 8 or 9-pin SPI, or the 14-pin boards with touch). For I2C screens you also pick the address.
2. **Wire it:** each screen pin gets a row with its wire colour and a list of the board's pins. ★ marks the suggested pin, ⚠ a risky one. The suggestions use the chip's own I2C / SPI pins where those are safe, and otherwise spare GPIOs. If you choose a pin that's used for flash, doesn't exist, is input-only, or is already taken, the app says why and won't continue. Boot, strapping, USB and serial pins get a warning instead (on a classic ESP32, GPIO12 at boot can stop the board starting, so that one is flagged strongly). If no board is plugged in, you pick the chip.
3. **Pick the project** and press **✍️ Write into project**. A preview shows each line that will change before anything is written.

Screens it knows:

| Screen | Sizes | Arduino library | MicroPython driver |
|---|---|---|---|
| SSD1306 OLED | 0.96" 128×64, 0.91" 128×32 | Adafruit SSD1306 | ✅ `ssd1306.py` |
| SH1106 OLED | 1.3" 128×64 | Adafruit SH110X | ✅ `sh1106.py` |
| SSD1309 OLED | 2.42" / 1.54" 128×64 | Adafruit SSD1306 | ✅ `ssd1306.py` |
| SH1107 OLED | 1.5" 128×128, 64×128 FeatherWing | Adafruit SH110X | ✅ `sh1107.py` |
| SSD1327 grey OLED | 1.5" 128×128 | Adafruit SSD1327 | pins only |
| SSD1351 colour OLED | 1.5" 128×128, 1.27" 128×96 | Adafruit SSD1351 | pins only |
| SSD1331 colour OLED | 0.95" 96×64 | Adafruit SSD1331 | pins only |
| Character LCD with I2C backpack | 16×2, 20×4 | LiquidCrystal I2C | ✅ `lcd_api.py` + `machine_i2c_lcd.py` |
| Nokia 5110 LCD (PCD8544) | 84×48 | Adafruit PCD8544 | ✅ `pcd8544_fb.py` (RST must be wired) |
| ST7735 colour TFT | 1.8" 128×160, 1.44" 128×128, 0.96" 80×160 | Adafruit ST7735 and ST7789 | pins only |
| ST7789 colour TFT | 1.14", 1.3" / 1.54", 1.47", 1.69", 1.9", 2.0" | Adafruit ST7735 and ST7789 | ✅ `st7789py.py` (240×320, 240×240, 135×240) |
| ILI9341 colour TFT | 2.2" to 3.2" 240×320, with or without touch | Adafruit ILI9341 (+ XPT2046 touch) | pins only |
| ILI9488 colour TFT | 3.5" 320×480 | TFT_eSPI | pins only |
| ST7796 colour TFT | 3.5" / 4.0" 320×480 | TFT_eSPI | pins only |
| GC9A01 round TFT | 1.28" 240×240 | Adafruit GC9A01A | pins only |
| E-paper (black and white) | 1.54", 2.13", 2.9" (WeAct and Waveshare V2), 4.2" | GxEPD2 | pins only |

What happens to the project depends on what's in it:

| The project… | What the app does |
|---|---|
| has settings fields for its pins (like the bundled **OLED Hello**) | fills in those fields; the code isn't touched |
| already has screen code: the Adafruit libraries above, LiquidCrystal I2C / PCF8574, GxEPD2, U8g2, ThingPulse, or MicroPython `ssd1306` / `sh1106` / `sh1107` / `st7789` / `pcd8544` / `I2cLcd` | changes the pin numbers in its `#define`s, constants, `Pin(...)` calls and constructors, and the size where the code sets one. If the sketch never tells `Wire` / `SPI` which pins to use, it adds `Wire.begin(sda, scl)` or `SPI.begin(...)` at the top of `setup()`, and a line that switches the backlight on if there's a BLK pin |
| uses TFT_eSPI | passes the pins to the compiler for this sketch only, so TFT_eSPI's shared `User_Setup.h` and your other sketches are left alone |
| has no screen code yet | adds `screen.h` (Arduino) or `screen.py` plus the driver (MicroPython) and a line in `setup()` / `main.py` that starts the screen, and adds the library it needs to the project so it's installed when you flash |

**✨ New screen test** makes a small project in your library that starts the screen, shows colour bars and "Screen ready". It's a quick way to check your wiring before you change your own code.

Only the app's copy in `library/` changes; the files you uploaded from are left alone. The app remembers the setup for each project, so the window opens with your pins next time.

**Reading the code off a board:** **📥 Read scripts off the board** copies the scripts from a board running MicroPython (or another firmware with a LittleFS / SPIFFS filesystem) into your library as a new project, ready for the screen pins to be added. Arduino programs can't be read back this way, because only the compiled program is on the board, not the sketch. For those, upload the sketch (or pick it from your library).

MicroPython drivers (MIT licence) are downloaded when needed: `ssd1306.py` from micropython-lib, `sh1106.py` by Robert Hammelrath, `sh1107.py` by Peter Lumb, `st7789py.py` by Russ Hughes, `pcd8544_fb.py` by Mike Causer, and `lcd_api.py` / `machine_i2c_lcd.py` by Dave Hylands. For screens marked "pins only" the app writes the pin constants into `screen.py` and leaves the driver to you.

A few screens need extra care, and the window says so when you pick them:
- **Character LCDs** run on 5V, and their backpack pulls the I2C lines up to 5V. Most ESP32s cope with that in practice; to be safe, remove the backpack's pull-up resistors or use a level shifter. If you see only blocks or nothing, turn the contrast screw on the back.
- **Nokia 5110:** on most boards the backlight comes on when LIGHT is low, so the generated code drives it low.
- **ILI9488 and ST7796** are driven with TFT_eSPI. The app passes the pins to the compiler, so TFT_eSPI's shared `User_Setup.h` isn't touched. On many ILI9488 boards the screen's SDO (MISO) pin can't be shared, so with touch, wire only T_DO to the board's MISO pin.
- **E-paper:** the picture stays when the power is off, and a full refresh takes a couple of seconds. The test sketch updates every 30 seconds instead of twice a second. E-paper panels with the same size can need different drivers: if a 2.9" shows nothing, pick the other 2.9" type.

<p align="center"><img src="docs/screenshots/screen.png" alt="Screen setup window" width="80%"></p>

## Serial monitor and plotter

The **SERIAL** tab opens after flashing (switch that off in the sidebar) and has an input box for the MicroPython REPL or AT commands. The **PLOT** tab graphs any numbers the board prints, up to 8 series:

```
temp:21.5,humidity:48.2,light:30     ← named values
21.5 48.2 30                         ← or plain columns
```

<p align="center"><img src="docs/screenshots/plot.png" width="720" alt="Serial plotter graphing temperature, humidity and light"></p>

## Uploading your own files

Click **⤒ Upload to library**, or just **drag files onto the window**. You can drop many things at once, including folders and `.zip` archives. Each item is identified and copied into an organised folder:

```
library/
├── firmware/            💾 ready-to-flash images, with chip & flash address detected
├── sketches/            🧪 Arduino sketches (with their tabs and headers)
├── micropython/         🐍 MicroPython projects (.py files, lib/ folders, web files)
├── scripts/             🟣 CircuitPython, Espruino and Lua projects
├── esphome/             🏡 ESPHome configurations
├── platformio/          🐜 PlatformIO projects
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
| An **ESPHome `.yaml`**, a **PlatformIO project**, or **CircuitPython / Espruino / Lua** scripts | Filed as a project of that type (see *Projects and scripts you can upload*). |
| An **ESP Web Tools `manifest.json`** with its `.bin` files | Every build in the manifest becomes one package with the right files per chip. |
| A sketch with a **`data/` folder** | The folder is kept, and flashing packs it into a LittleFS image for the sketch's filesystem partition (you can turn this off). |
| A **link** (paste it in the upload window) | GitHub repos, folders, files and releases (the release file for your chip is picked), ESP Web Tools pages and manifests, and direct `.bin` / `.zip` links. Pages built with JavaScript can't be read; paste the `.bin` link instead. |
| Anything else | Listed as *skipped*, with the reason. |

Uploads appear under **My Uploads**. Uploaded sketches, ESPHome and PlatformIO projects also appear under **Projects**, and Python, Espruino and Lua scripts under **Scripts**. Anything you uploaded can be removed again from inside the app. Archives are unpacked safely: paths that try to escape the folder are refused, and so are archives that would unpack to more than 1 GB.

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
importer.py   the upload sorter: reads .bin headers, unpacks zips, classifies sketches/libraries/projects
boardinfo.py  reads what's on a board (partition table, otadata, firmware fingerprints) + suggestions
firmware_sources.py  finds the newest firmware: GitHub releases, ESP Web Tools manifests, download pages
projects.py   ESPHome / PlatformIO builds, CircuitPython / Espruino / Lua uploads
improv.py     Improv Serial (Wi-Fi setup over USB)
ota.py        flashing over Wi-Fi: mDNS discovery, ArduinoOTA, web updaters
usbdrivers.py Windows: spots ESP USB chips that are plugged in but have no driver
flashview.py  "what's on this board": one esptool connection, NVS decoder, LittleFS / SPIFFS file listing
espnowkeys.py ESP-NOW link settings: finds channel / tag / PMK / LMK in Python and C code, checks and rewrites them
screens.py    screen setup: screens and pin headers, per-chip pin data and suggestions, finds and rewrites screen pins in code
catalog.json  firmware + library database
ui/           the interface (HTML/CSS/JS)
examples/     bundled Arduino sketches and MicroPython projects
library/      your uploads: firmware/, sketches/, micropython/, scripts/, esphome/, platformio/, arduino-libraries/ (git-ignored)
downloads/    cached firmware (created on first download)
tools/        arduino-cli (downloaded when needed)
```

- **Flashing** runs `esptool write-flash` with the detected chip, checks the MD5 of what was written, then hard-resets the board. Both esptool v4 and v5 command styles are supported.
- **Compiling** runs `arduino-cli compile` with the right board ID for your chip. USB-CDC is switched on for boards using native USB, and the merged image is written at `0x0`. Build folders are cached, so recompiling is quick, and only the 8 most recent are kept.
- **Downloads** resume where they stopped and retry if the connection drops.
- **Reading a board** (the viewer) uses esptool as a library over one connection: it loads the flasher stub, switches to the fast baud rate, reads the partition table, app headers, `otadata`, NVS and filesystem regions, then resets the board.
- To preview the UI in a normal browser with a simulated ESP32-S3, serve the folder (e.g. `python -m http.server`) and open `ui/index.html?demo`. Add `&scene=viewer` (or `main`, `flash`, `sketch`, `python`, `espnow`, `pair`, `ota`, `plot`, `upload`, `libraries`, `tools`) to get the screens used for the screenshots here.

## Build the standalone apps

Run **`python build.py`** (or `build_exe.bat` on Windows) after `pip install -r requirements.txt pyinstaller`. It builds the app for the system you run it on: a Windows `.exe` folder, a macOS `.app`, or a Linux folder (with `pywebview[qt]` installed, so it brings its own web engine). PyInstaller can't cross-compile, so **GitHub Actions** builds all three. Every push runs the self-test and opens the real window on Windows, macOS and Linux, and pushing a tag like `v1.1.0` publishes the three downloads as a release.

The Windows `.exe` is portable: `library/`, `downloads/` and `tools/` are created next to it (or in `%LOCALAPPDATA%\ESP32 Flasher` if that folder is read-only).

## Troubleshooting

| Problem | Fix |
|---|---|
| "Driver needed" | The board is plugged in, but Windows has no driver for its USB chip, so there's no COM port. The app names the chip (CP210x, CH340, CH9102, FTDI or PL2303) and links its driver: install it, then unplug and replug the board. |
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
| Flash over Wi-Fi: "didn't connect back" | Allow the app through your firewall (ArduinoOTA boards open a connection to your computer). The board and computer must be on the same network. |
| Wi-Fi setup: "couldn't join" | ESP32 boards only see 2.4 GHz networks. Check the password, and move the board closer. |

## Status

| | Windows 11 | macOS | Linux |
|---|---|---|---|
| App opens, UI renders | ✅ | ✅ (CI, Apple Silicon) | ✅ (Ubuntu, WebKitGTK and CI) |
| Self-test (esptool, mpremote, catalog, upload sorter) and the packaged app builds | ✅ | ✅ source and packaged `.app` (CI) | ✅ source and packaged (CI) |
| Firmware recognition, suggestions, downloads, compiling | ✅ | not yet | not yet |
| New firmware sources (all 33 builds resolve and download as valid images) | ✅ | not yet | not yet |
| **On a real ESP32** (ESP32-D0WD-V3, WROOM-32, CP2102): spotting the missing USB driver, identifying the chip and reading what's on it (factory ESP-AT), full backup, compiling and flashing a sketch (MD5 verified, runs), a sketch with a `data/` folder (the board reads the file from LittleFS), run from RAM, restoring the backup | ✅ | not yet | not yet |
| ESPHome build | ✅ real compile (ESP32-C3) | not yet | not yet |
| PlatformIO build | ⚠️ not confirmed: the project is set up and PlatformIO installs, but the test machine's toolchain download kept stalling | not yet | not yet |
| Board viewer: partitions, programs, NVS settings, LittleFS / SPIFFS files | ✅ real ESP32 (MicroPython, then a blank board) and real images (ESP-AT backup, LittleFS sketch, MicroPython filesystem) | not yet | not yet |
| ESP-NOW key scanning, re-keying and pairing two boards | ✅ against real project code and simulated boards | not yet | not yet |
| Screen setup: pin suggestions, reading and rewriting screen code, generated screen code | ✅ every chip, screen and header combination checked; rewritten and generated sketches compile; no real screen tried yet | not yet | not yet |
| Install from link, Improv Wi-Fi setup, Wi-Fi flashing, multi-board | ✅ against simulated boards and real links | not yet | not yet |
| Espruino, Lua and CircuitPython (drive) uploads | ✅ against simulated boards | not yet | not yet |

Firmware recognition was tested against real images for every chip. The core USB features were tested on a real classic ESP32 (above). Wi-Fi setup, Wi-Fi flashing, multi-board flashing and script uploads were tested against simulated boards only, and the newer chips (S2, S3, C-series, H2, P4) and ESP8266 haven't been tried on hardware. If you try it, please open an issue with your board and whether it worked.

## Credits

Built on [esptool](https://github.com/espressif/esptool), [mpremote](https://docs.micropython.org/en/latest/reference/mpremote.html), [arduino-cli](https://github.com/arduino/arduino-cli), the [ESP32 Arduino core](https://github.com/espressif/arduino-esp32) and [pywebview](https://pywebview.flowrl.com/).
Projects are built with [ESPHome](https://esphome.io) and [PlatformIO](https://platformio.org). Filesystem images use `mklittlefs` from the ESP32 Arduino core.
Firmware is downloaded from the official [MicroPython](https://micropython.org), [CircuitPython](https://circuitpython.org), [Espruino](https://www.espruino.com), [Tasmota](https://tasmota.github.io), [WLED](https://kno.wled.ge), [ESPHome](https://esphome.io), [OpenMQTTGateway](https://docs.openmqttgateway.com) and [Espressif ESP-AT](https://docs.espressif.com/projects/esp-at/) servers. It isn't bundled here, and each project's own licence applies.
Screen setup uses the Arduino screen libraries by Adafruit, [GxEPD2](https://github.com/ZinggJM/GxEPD2), [TFT_eSPI](https://github.com/Bodmer/TFT_eSPI) and [LiquidCrystal I2C](https://github.com/marcoschwartz/LiquidCrystal_I2C), installed through arduino-cli. Its MicroPython drivers come from [micropython-lib](https://github.com/micropython/micropython-lib), [robert-hh/SH1106](https://github.com/robert-hh/SH1106), [peter-l5/SH1107](https://github.com/peter-l5/SH1107), [russhughes/st7789py_mpy](https://github.com/russhughes/st7789py_mpy), [mcauser/micropython-pcd8544](https://github.com/mcauser/micropython-pcd8544) and [dhylands/python_lcd](https://github.com/dhylands/python_lcd); they're downloaded when needed, not bundled.

## Licence

[MIT](LICENSE). You're free to use, change and share this app, including in your own projects. The firmware it downloads (MicroPython, Tasmota) and the tools it uses keep their own licences.
