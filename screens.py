"""Screen setup: which screen is wired to which pins, and the code that drives it.

- SCREENS / HEADERS describe common hobby screens and the pin rows on their modules.
- CHIPS knows each chip's GPIOs: default I2C / SPI pins (from the Arduino core's
  pins_arduino.h), and the pins to stay away from (flash, input-only, USB, strapping;
  from ESP-IDF's soc headers and the datasheets).
- suggest() picks pins for a screen, check() explains what's wrong with a choice.
- plan() reads a project (Arduino sketch or MicroPython) and works out what to change:
  existing pin lines are rewritten in place; a project with no screen code gets a
  screen.h / screen.py and the lines that start it. apply() does it.
"""
from __future__ import annotations

import json
import re
from pathlib import Path


def _r(a: int, b: int) -> set[int]:
    return set(range(a, b + 1))


# --------------------------------------------------------------------------- chips

CHIPS: dict[str, dict] = {
    "esp32": {
        "gpios": _r(0, 39) - {20, 24, 28, 29, 30, 31}, "input_only": _r(34, 39), "flash": _r(6, 11),
        "strap": {0: "is the BOOT button pin", 2: "is a boot-mode pin (and the on-board LED on many boards)",
                  5: "is a boot-timing pin", 15: "is a boot-log pin",
                  12: "sets the flash voltage at start-up: if the screen pulls it high the board won't boot"},
        "usb": {}, "uart": {1: "TX", 3: "RX"},
        "other": {16: "used by PSRAM on WROVER boards", 17: "used by PSRAM on WROVER boards",
                  20: "only exists on a few ESP32 packages"},
        "i2c": (21, 22), "spi": {"sck": 18, "mosi": 23, "miso": 19, "cs": 5},
        "spare": [27, 26, 25, 33, 32, 14, 13, 4, 16, 17, 34, 35],
    },
    "esp32s2": {
        "gpios": _r(0, 21) | _r(26, 46), "input_only": {46}, "flash": _r(26, 32),
        "strap": {0: "is the BOOT button pin", 45: "sets the flash voltage at start-up", 46: "is a boot-mode pin"},
        "usb": {19: "USB D-", 20: "USB D+"}, "uart": {43: "TX", 44: "RX"},
        "other": {18: "RGB LED on Espressif dev boards"},
        "i2c": (8, 9), "spi": {"sck": 36, "mosi": 35, "miso": 37, "cs": 34},
        "spare": [5, 6, 7, 4, 3, 2, 1, 10, 11, 12, 13, 14, 15, 16, 17, 33, 38, 39, 40],
    },
    "esp32s3": {
        "gpios": _r(0, 21) | _r(26, 48), "input_only": set(), "flash": _r(26, 32),
        "strap": {0: "is the BOOT button pin", 3: "is a JTAG strapping pin", 45: "sets the flash voltage at start-up",
                  46: "is a boot-mode pin"},
        "usb": {19: "USB D-", 20: "USB D+"}, "uart": {43: "TX", 44: "RX"},
        "other": {33: "used by the memory on boards with 8 MB PSRAM (N8R8, N16R8)",
                  34: "used by the memory on boards with 8 MB PSRAM (N8R8, N16R8)",
                  35: "used by the memory on boards with 8 MB PSRAM (N8R8, N16R8)",
                  36: "used by the memory on boards with 8 MB PSRAM (N8R8, N16R8)",
                  37: "used by the memory on boards with 8 MB PSRAM (N8R8, N16R8)",
                  48: "RGB LED on Espressif dev boards"},
        "i2c": (8, 9), "spi": {"sck": 12, "mosi": 11, "miso": 13, "cs": 10},
        "spare": [14, 21, 47, 15, 16, 17, 18, 4, 5, 6, 7, 1, 2, 38, 39, 40, 41, 42],
    },
    "esp32c2": {
        "gpios": _r(0, 20), "input_only": set(), "flash": _r(11, 17),
        "strap": {8: "is a boot-mode pin", 9: "is the BOOT button pin"},
        "usb": {}, "uart": {19: "RX", 20: "TX"}, "other": {},
        "i2c": (8, 9), "spi": {"sck": 4, "mosi": 6, "miso": 5, "cs": 7},
        "spare": [10, 3, 1, 0, 2, 18],
    },
    "esp32c3": {
        "gpios": _r(0, 21), "input_only": set(), "flash": _r(12, 17),
        "strap": {2: "is a boot-mode pin", 8: "is a boot-mode pin (and the RGB LED on dev boards)", 9: "is the BOOT button pin"},
        "usb": {18: "USB D-", 19: "USB D+"}, "uart": {20: "RX", 21: "TX"},
        "other": {11: "powers the flash chip on some modules"},
        "i2c": (8, 9), "spi": {"sck": 4, "mosi": 6, "miso": 5, "cs": 7},
        "spare": [10, 3, 1, 0, 2],
    },
    "esp32c5": {
        "gpios": _r(0, 28), "input_only": set(), "flash": _r(16, 22),
        "strap": {2: "is a strapping pin", 7: "is a strapping pin", 25: "is a strapping pin", 26: "is a strapping pin",
                  27: "is a strapping pin", 28: "is the BOOT button pin"},
        "usb": {13: "USB D-", 14: "USB D+"}, "uart": {11: "TX", 12: "RX"},
        "other": {15: "used by PSRAM on boards that have it", 27: "RGB LED on Espressif dev boards"},
        "i2c": (2, 3), "spi": {"sck": 10, "mosi": 8, "miso": 9, "cs": 6},
        "spare": [4, 5, 0, 1, 23, 24],
    },
    "esp32c6": {
        "gpios": _r(0, 30), "input_only": set(), "flash": _r(24, 30),
        "strap": {4: "is a strapping pin", 5: "is a strapping pin", 8: "is a boot-mode pin (and the RGB LED on dev boards)",
                  9: "is the BOOT button pin", 15: "is a strapping pin"},
        "usb": {12: "USB D-", 13: "USB D+"}, "uart": {16: "TX", 17: "RX"}, "other": {},
        "i2c": (23, 22), "spi": {"sck": 21, "mosi": 19, "miso": 20, "cs": 18},
        "spare": [6, 7, 2, 3, 0, 1, 10, 11, 14],
    },
    "esp32h2": {
        "gpios": _r(0, 27), "input_only": set(), "flash": _r(15, 21),
        "strap": {2: "is a strapping pin", 3: "is a strapping pin", 8: "is a boot-mode pin (and the RGB LED on dev boards)",
                  9: "is the BOOT button pin", 25: "is a strapping pin"},
        "usb": {26: "USB D-", 27: "USB D+"}, "uart": {24: "TX", 23: "RX"}, "other": {},
        "i2c": (12, 22), "spi": {"sck": 10, "mosi": 25, "miso": 11, "cs": 0},
        "spare": [4, 5, 1, 13, 14, 2, 3],
    },
    "esp32p4": {
        "gpios": _r(0, 54), "input_only": set(), "flash": set(),
        "strap": {34: "is a strapping pin", 35: "is the BOOT button pin", 36: "is a strapping pin", 37: "is a strapping pin",
                  38: "is a strapping pin"},
        "usb": {24: "USB D-", 25: "USB D+", 26: "USB D-", 27: "USB D+"}, "uart": {37: "TX", 38: "RX"},
        "other": {},
        "i2c": (7, 8), "spi": {"sck": 36, "mosi": 32, "miso": 33, "cs": 26},
        "spare": [20, 21, 22, 23, 45, 46, 47, 48, 53, 54, 4, 5],
    },
    "esp8266": {
        "gpios": _r(0, 16), "input_only": set(), "flash": _r(6, 11),
        "strap": {0: "is a boot-mode pin (FLASH button)", 2: "is a boot-mode pin (on-board LED)",
                  15: "is a boot-mode pin: it must be low at start-up"},
        "usb": {}, "uart": {1: "TX", 3: "RX"},
        "other": {16: "can't do I2C or interrupts"},
        "i2c": (4, 5), "spi": {"sck": 14, "mosi": 13, "miso": 12, "cs": 15},
        "spare": [5, 4, 0, 2, 16, 12],
        "fixed_spi": True,
        "names": {16: "D0", 5: "D1", 4: "D2", 0: "D3", 2: "D4", 14: "D5", 12: "D6", 13: "D7", 15: "D8",
                  3: "RX", 1: "TX"},
    },
}
CHIPS["esp32c61"] = dict(CHIPS["esp32c6"])


def pin_name(chip: str, gpio: int) -> str:
    n = CHIPS.get(chip, {}).get("names", {}).get(gpio)
    return f"GPIO{gpio}" + (f" ({n})" if n else "")


# --------------------------------------------------------------------------- screens

ROLES = {
    "vcc": {"title": "Power", "power": True},
    "gnd": {"title": "Ground", "power": True},
    "sda": {"title": "I2C data"},
    "scl": {"title": "I2C clock"},
    "sck": {"title": "SPI clock"},
    "mosi": {"title": "SPI data to the screen"},
    "miso": {"title": "SPI data from the screen", "input": True},
    "cs": {"title": "Chip select"},
    "dc": {"title": "Data / command"},
    "rst": {"title": "Reset", "optional": "not connected (wire RES to 3V3)"},
    "bl": {"title": "Backlight", "optional": "not connected (wire it to 3V3 to keep it on)"},
    "t_cs": {"title": "Touch chip select"},
    "t_irq": {"title": "Touch interrupt", "input": True, "optional": "not connected"},
    "t_clk": {"title": "Touch clock", "same": "sck"},
    "t_din": {"title": "Touch data in", "same": "mosi"},
    "t_do": {"title": "Touch data out", "same": "miso"},
    "busy": {"title": "Busy signal", "input": True},
}
OUTPUT_ROLES = {"sck", "mosi", "cs", "dc", "rst", "bl", "t_cs", "sda", "scl"}

_P = lambda label, role, **kw: {"label": label, "role": role, **kw}
HEADERS = {
    "i2c4": {"label": "4 pins (I2C)", "bus": "i2c",
             "pins": [_P("GND", "gnd"), _P("VCC", "vcc"), _P("SCL", "scl"), _P("SDA", "sda")]},
    "i2c5_res": {"label": "5 pins (I2C + RES)", "bus": "i2c",
                 "pins": [_P("GND", "gnd"), _P("VCC", "vcc"), _P("SCL", "scl"), _P("SDA", "sda"), _P("RES", "rst")]},
    "spi6": {"label": "6 pins (SPI, no CS)", "bus": "spi",
             "pins": [_P("GND", "gnd"), _P("VCC", "vcc"), _P("D0", "sck"), _P("D1", "mosi"), _P("RES", "rst"),
                      _P("DC", "dc")]},
    "spi7": {"label": "7 pins (SPI)", "bus": "spi",
             "pins": [_P("GND", "gnd"), _P("VCC", "vcc"), _P("D0", "sck"), _P("D1", "mosi"), _P("RES", "rst"),
                      _P("DC", "dc"), _P("CS", "cs")]},
    "spi7_blk": {"label": "7 pins (SPI, no CS)", "bus": "spi",
                 "pins": [_P("GND", "gnd"), _P("VCC", "vcc"), _P("SCL", "sck"), _P("SDA", "mosi"), _P("RES", "rst"),
                          _P("DC", "dc"), _P("BLK", "bl")]},
    "spi7_round": {"label": "7 pins (SPI)", "bus": "spi",
                   "pins": [_P("VCC", "vcc"), _P("GND", "gnd"), _P("SCL", "sck"), _P("SDA", "mosi"), _P("DC", "dc"),
                            _P("CS", "cs"), _P("RST", "rst")]},
    "spi7_din": {"label": "7 pins (DIN / CLK)", "bus": "spi",
                 "pins": [_P("VCC", "vcc"), _P("GND", "gnd"), _P("DIN", "mosi"), _P("CLK", "sck"), _P("CS", "cs"),
                          _P("DC", "dc"), _P("RST", "rst")]},
    "spi8_nokia": {"label": "8 pins", "bus": "spi",
                   "pins": [_P("RST", "rst"), _P("CE", "cs"), _P("DC", "dc"), _P("DIN", "mosi"), _P("CLK", "sck"),
                            _P("VCC", "vcc"), _P("LIGHT / BL", "bl"), _P("GND", "gnd")]},
    "spi8_epd": {"label": "8 pins (with BUSY)", "bus": "spi",
                 "pins": [_P("VCC", "vcc"), _P("GND", "gnd"), _P("DIN / SDA", "mosi"), _P("CLK / SCL", "sck"),
                          _P("CS", "cs"), _P("DC", "dc"), _P("RST / RES", "rst"), _P("BUSY", "busy")]},
    "spi8": {"label": "8 pins (SPI)", "bus": "spi",
             "pins": [_P("GND", "gnd"), _P("VCC", "vcc"), _P("SCL", "sck"), _P("SDA", "mosi"), _P("RES", "rst"),
                      _P("DC", "dc"), _P("CS", "cs"), _P("BLK", "bl")]},
    "spi8_led": {"label": "8 pins (SPI, LED pin)", "bus": "spi",
                 "pins": [_P("VCC", "vcc"), _P("GND", "gnd"), _P("CS", "cs"), _P("RESET", "rst"), _P("A0 / DC", "dc"),
                          _P("SDA", "mosi"), _P("SCK", "sck"), _P("LED", "bl")]},
    "spi9": {"label": "9 pins (SPI)", "bus": "spi",
             "pins": [_P("VCC", "vcc"), _P("GND", "gnd"), _P("CS", "cs"), _P("RESET", "rst"), _P("DC", "dc"),
                      _P("SDI (MOSI)", "mosi"), _P("SCK", "sck"), _P("LED", "bl"),
                      _P("SDO (MISO)", "miso", optional="not connected (only needed to read the screen back)")]},
    "spi14": {"label": "14 pins (SPI + touch)", "bus": "spi", "touch": True,
              "pins": [_P("VCC", "vcc"), _P("GND", "gnd"), _P("CS", "cs"), _P("RESET", "rst"), _P("DC", "dc"),
                       _P("SDI (MOSI)", "mosi"), _P("SCK", "sck"), _P("LED", "bl"), _P("SDO (MISO)", "miso"),
                       _P("T_CLK", "t_clk"), _P("T_CS", "t_cs"), _P("T_DIN", "t_din"), _P("T_DO", "t_do"),
                       _P("T_IRQ", "t_irq")]},
}

SCREENS = [
    {"id": "ssd1306", "name": "SSD1306 OLED", "colour": False, "headers": ["i2c4", "spi7", "spi6"],
     "sizes": [{"id": "128x64", "label": '0.96" 128×64', "w": 128, "h": 64},
               {"id": "128x32", "label": '0.91" 128×32', "w": 128, "h": 32}],
     "addrs": [0x3C, 0x3D], "group": "OLED",
     "note": "The common little blue / white / yellow-blue OLED."},
    {"id": "sh1106", "name": "SH1106 OLED", "colour": False, "headers": ["i2c4", "spi7"],
     "sizes": [{"id": "128x64", "label": '1.3" 128×64', "w": 128, "h": 64}],
     "addrs": [0x3C, 0x3D], "group": "OLED",
     "note": "The 1.3\" OLED. Looks like an SSD1306 but needs its own driver."},
    {"id": "ssd1309", "name": "SSD1309 OLED", "colour": False, "headers": ["spi7", "i2c5_res", "i2c4"],
     "sizes": [{"id": "128x64", "label": '2.42" 128×64', "w": 128, "h": 64},
               {"id": "128x64s", "label": '1.54" 128×64', "w": 128, "h": 64}],
     "addrs": [0x3C, 0x3D], "group": "OLED",
     "note": "The bigger 2.42\" / 1.54\" OLED. It works with the SSD1306 driver. Most come set up for SPI; "
             "in I2C mode wire RES to a pin too, or it may stay blank."},
    {"id": "sh1107", "name": "SH1107 OLED", "colour": False, "headers": ["i2c4"],
     "sizes": [{"id": "128x128", "label": '1.5" 128×128', "w": 128, "h": 128},
               {"id": "64x128", "label": '1.3" 64×128 (FeatherWing)', "w": 64, "h": 128}],
     "addrs": [0x3C, 0x3D], "group": "OLED", "note": "Square 128×128 OLEDs and the Adafruit 128×64 FeatherWing."},
    {"id": "ssd1327", "name": "SSD1327 grey OLED", "colour": False, "headers": ["i2c4", "spi7"],
     "sizes": [{"id": "128x128", "label": '1.5" 128×128 (16 greys)', "w": 128, "h": 128}],
     "addrs": [0x3D, 0x3C], "group": "OLED"},
    {"id": "ssd1351", "name": "SSD1351 colour OLED", "colour": True, "headers": ["spi7_din", "spi7"],
     "sizes": [{"id": "128x128", "label": '1.5" 128×128', "w": 128, "h": 128},
               {"id": "128x96", "label": '1.27" 128×96', "w": 128, "h": 96}], "group": "OLED"},
    {"id": "ssd1331", "name": "SSD1331 colour OLED", "colour": True, "headers": ["spi7", "spi7_din"],
     "sizes": [{"id": "96x64", "label": '0.95" 96×64', "w": 96, "h": 64}], "group": "OLED"},
    {"id": "lcd_i2c", "name": "Character LCD (I2C)", "colour": False, "text": True, "headers": ["i2c4"],
     "sizes": [{"id": "16x2", "label": "16×2 (1602)", "w": 16, "h": 2},
               {"id": "20x4", "label": "20×4 (2004)", "w": 20, "h": 4}],
     "addrs": [0x27, 0x3F], "vcc": "5V (VIN / 5V pin)", "group": "LCD",
     "note": "The blue / green text LCDs with a black I2C board (PCF8574) on the back. They need 5V. Their I2C "
             "lines are pulled up to 5V, which most ESP32s cope with in practice; to be safe, remove the "
             "backpack's pull-up resistors or use a level shifter. Turn the blue screw if you see only blocks "
             "or nothing."},
    {"id": "pcd8544", "name": "Nokia 5110 LCD", "colour": False, "headers": ["spi8_nokia"],
     "sizes": [{"id": "84x48", "label": '1.6" 84×48', "w": 84, "h": 48}], "bl_low": True, "group": "LCD",
     "note": "The red or blue Nokia 5110 board. On most of them the backlight comes on when LIGHT is low."},
    {"id": "st7735", "name": "ST7735 colour TFT", "colour": True, "headers": ["spi8_led", "spi8"],
     "sizes": [{"id": "128x160", "label": '1.8" 128×160', "w": 128, "h": 160, "tab": "INITR_BLACKTAB"},
               {"id": "128x128", "label": '1.44" 128×128', "w": 128, "h": 128, "tab": "INITR_144GREENTAB"},
               {"id": "80x160", "label": '0.96" 80×160', "w": 80, "h": 160, "tab": "INITR_MINI160x80"}]},
    {"id": "st7789", "name": "ST7789 colour TFT", "colour": True, "headers": ["spi7_blk", "spi8"],
     "sizes": [{"id": "240x240", "label": '1.3" / 1.54" 240×240', "w": 240, "h": 240},
               {"id": "240x280", "label": '1.69" 240×280', "w": 240, "h": 280},
               {"id": "170x320", "label": '1.9" 170×320', "w": 170, "h": 320},
               {"id": "172x320", "label": '1.47" 172×320', "w": 172, "h": 320},
               {"id": "240x320", "label": '2.0" 240×320', "w": 240, "h": 320},
               {"id": "135x240", "label": '1.14" 135×240', "w": 135, "h": 240}]},
    {"id": "ili9341", "name": "ILI9341 colour TFT", "colour": True, "headers": ["spi9", "spi14", "spi8_led"],
     "sizes": [{"id": "240x320", "label": '2.2" – 3.2" 240×320', "w": 240, "h": 320}],
     "note": "The red 2.4\" / 2.8\" boards, with or without touch."},
    {"id": "ili9488", "name": "ILI9488 colour TFT", "colour": True, "headers": ["spi14", "spi9"], "tft_espi": True,
     "sizes": [{"id": "320x480", "label": '3.5" 320×480', "w": 320, "h": 480}],
     "note": "Driven with TFT_eSPI. Many of these boards don't let go of SDO (MISO), so with touch, "
             "leave the screen's SDO unconnected and wire only T_DO to the board's MISO pin."},
    {"id": "st7796", "name": "ST7796 colour TFT", "colour": True, "headers": ["spi14", "spi9"], "tft_espi": True,
     "sizes": [{"id": "320x480", "label": '3.5" / 4.0" 320×480', "w": 320, "h": 480}],
     "note": "Driven with TFT_eSPI."},
    {"id": "gc9a01", "name": "GC9A01 round TFT", "colour": True, "headers": ["spi7_round", "spi8"],
     "sizes": [{"id": "240x240", "label": '1.28" round 240×240', "w": 240, "h": 240}]},
    {"id": "epaper", "name": "E-paper (B&W)", "colour": False, "headers": ["spi8_epd"], "epaper": True,
     "sizes": [{"id": "154", "label": '1.54" 200×200', "w": 200, "h": 200, "panel": "GxEPD2_154_D67"},
               {"id": "213", "label": '2.13" 250×122', "w": 250, "h": 122, "panel": "GxEPD2_213_B74"},
               {"id": "290", "label": '2.9" 296×128 (WeAct)', "w": 296, "h": 128, "panel": "GxEPD2_290_GDEY029T94"},
               {"id": "290v2", "label": '2.9" 296×128 (Waveshare V2)', "w": 296, "h": 128,
                "panel": "GxEPD2_290_T94_V2"},
               {"id": "420", "label": '4.2" 400×300', "w": 400, "h": 300, "panel": "GxEPD2_420_GDEY042T81"}],
     "note": "Waveshare and WeAct e-paper modules, driven with GxEPD2. The picture stays when the power goes off, "
             "and a full refresh takes a couple of seconds and flashes. If nothing shows, try the other 2.9\" type."},
]
for _s in SCREENS:
    _s.setdefault("group", "OLED" if _s["id"].startswith(("ssd", "sh")) else "TFT")
SCREEN_BY_ID = {s["id"]: s for s in SCREENS}
TFT_ESPI_DRIVERS = {"st7735": "ST7735_DRIVER", "st7789": "ST7789_DRIVER", "ili9341": "ILI9341_DRIVER",
                    "gc9a01": "GC9A01_DRIVER", "ili9488": "ILI9488_DRIVER", "st7796": "ST7796_DRIVER"}

# Arduino: one Adafruit library per screen (all share Adafruit GFX, so drawing code is the same).
ARDUINO = {
    "ssd1306": {"header": "Adafruit_SSD1306.h", "cls": "Adafruit_SSD1306", "libs": ["Adafruit SSD1306"],
                "white": "SSD1306_WHITE", "black": "SSD1306_BLACK", "show": "screen.display()"},
    "sh1106": {"header": "Adafruit_SH110X.h", "cls": "Adafruit_SH1106G", "libs": ["Adafruit SH110X"],
               "white": "SH110X_WHITE", "black": "SH110X_BLACK", "show": "screen.display()"},
    "st7735": {"header": "Adafruit_ST7735.h", "cls": "Adafruit_ST7735", "libs": ["Adafruit ST7735 and ST7789 Library"],
               "white": "ST77XX_WHITE", "black": "ST77XX_BLACK", "show": ""},
    "st7789": {"header": "Adafruit_ST7789.h", "cls": "Adafruit_ST7789", "libs": ["Adafruit ST7735 and ST7789 Library"],
               "white": "ST77XX_WHITE", "black": "ST77XX_BLACK", "show": ""},
    "ili9341": {"header": "Adafruit_ILI9341.h", "cls": "Adafruit_ILI9341", "libs": ["Adafruit ILI9341"],
                "white": "ILI9341_WHITE", "black": "ILI9341_BLACK", "show": ""},
    "gc9a01": {"header": "Adafruit_GC9A01A.h", "cls": "Adafruit_GC9A01A", "libs": ["Adafruit GC9A01A"],
               "white": "GC9A01A_WHITE", "black": "GC9A01A_BLACK", "show": ""},
    "ssd1309": {"header": "Adafruit_SSD1306.h", "cls": "Adafruit_SSD1306", "libs": ["Adafruit SSD1306"],
                "white": "SSD1306_WHITE", "black": "SSD1306_BLACK", "show": "screen.display()"},
    "sh1107": {"header": "Adafruit_SH110X.h", "cls": "Adafruit_SH1107", "libs": ["Adafruit SH110X"],
               "white": "SH110X_WHITE", "black": "SH110X_BLACK", "show": "screen.display()"},
    "ssd1327": {"header": "Adafruit_SSD1327.h", "cls": "Adafruit_SSD1327", "libs": ["Adafruit SSD1327"],
                "white": "SSD1327_WHITE", "black": "SSD1327_BLACK", "show": "screen.display()"},
    "ssd1351": {"header": "Adafruit_SSD1351.h", "cls": "Adafruit_SSD1351", "libs": ["Adafruit SSD1351 library"],
                "white": "0xFFFF", "black": "0x0000", "show": ""},
    "ssd1331": {"header": "Adafruit_SSD1331.h", "cls": "Adafruit_SSD1331",
                "libs": ["Adafruit SSD1331 OLED Driver Library for Arduino"], "white": "0xFFFF", "black": "0x0000",
                "show": ""},
    # mono LCD and e-paper: "white" is the ink and "black" the paper, so the same drawing code works
    "pcd8544": {"header": "Adafruit_PCD8544.h", "cls": "Adafruit_PCD8544",
                "libs": ["Adafruit PCD8544 Nokia 5110 LCD library"], "white": "BLACK", "black": "WHITE",
                "show": "screen.display()"},
    "epaper": {"header": "GxEPD2_BW.h", "cls": "GxEPD2_BW", "libs": ["GxEPD2"], "white": "GxEPD_BLACK",
               "black": "GxEPD_WHITE", "show": "screen.display(true)"},
    "ili9488": {"header": "TFT_eSPI.h", "cls": "TFT_eSPI", "libs": ["TFT_eSPI"], "base": [],
                "white": "TFT_WHITE", "black": "TFT_BLACK", "show": ""},
    "st7796": {"header": "TFT_eSPI.h", "cls": "TFT_eSPI", "libs": ["TFT_eSPI"], "base": [],
               "white": "TFT_WHITE", "black": "TFT_BLACK", "show": ""},
    "lcd_i2c": {"header": "LiquidCrystal_I2C.h", "cls": "LiquidCrystal_I2C", "libs": ["LiquidCrystal I2C"], "base": []},
}
BASE_LIBS = ["Adafruit GFX Library", "Adafruit BusIO"]
TOUCH_LIB = "XPT2046_Touchscreen"

# MicroPython drivers (MIT licensed; downloaded into the project when the screen is set up).
_SSD1306_PY = ("ssd1306.py", "https://raw.githubusercontent.com/micropython/micropython-lib/master/"
                              "micropython/drivers/display/ssd1306/ssd1306.py")
MP_DRIVERS = {
    "ssd1306": [_SSD1306_PY],
    "ssd1309": [_SSD1306_PY],
    "sh1106": [("sh1106.py", "https://raw.githubusercontent.com/robert-hh/SH1106/master/sh1106.py")],
    "sh1107": [("sh1107.py", "https://raw.githubusercontent.com/peter-l5/SH1107/main/sh1107.py")],
    "st7789": [("st7789py.py", "https://raw.githubusercontent.com/russhughes/st7789py_mpy/master/lib/st7789py.py")],
    "pcd8544": [("pcd8544_fb.py", "https://raw.githubusercontent.com/mcauser/micropython-pcd8544/master/pcd8544_fb.py")],
    "lcd_i2c": [("lcd_api.py", "https://raw.githubusercontent.com/dhylands/python_lcd/master/lcd/lcd_api.py"),
                ("machine_i2c_lcd.py",
                 "https://raw.githubusercontent.com/dhylands/python_lcd/master/lcd/machine_i2c_lcd.py")],
}
MP_ST7789_SIZES = {(240, 320), (240, 240), (135, 240), (128, 128)}


def catalog() -> dict:
    """Everything the Screen setup window needs to draw its menus."""
    return {"screens": SCREENS, "headers": HEADERS,
            "roles": {k: {"title": v["title"], "optional": v.get("optional"), "same": v.get("same"),
                          "power": v.get("power", False)} for k, v in ROLES.items()},
            "chips": {c: {"gpios": sorted(d["gpios"]), "names": d.get("names", {})} for c, d in CHIPS.items()}}


def _setup(setup: dict) -> tuple[dict, dict, dict]:
    screen = SCREEN_BY_ID.get(setup.get("screen"))
    if not screen:
        raise ValueError("Pick a screen first.")
    size = next((s for s in screen["sizes"] if s["id"] == setup.get("size")), screen["sizes"][0])
    hid = setup.get("header") if setup.get("header") in screen["headers"] else screen["headers"][0]
    return screen, size, HEADERS[hid]


def header_roles(header: dict) -> list[dict]:
    """The pins of a module that need a GPIO (power pins and shared touch pins left out)."""
    out = []
    for p in header["pins"]:
        role = ROLES[p["role"]]
        if role.get("power") or role.get("same"):
            continue
        out.append({"role": p["role"], "label": p["label"],
                    "optional": p.get("optional", role.get("optional"))})
    return out


# --------------------------------------------------------------------------- pin advice

def _problems(chip: str, gpio: int, role: str) -> list[dict]:
    c = CHIPS[chip]
    name = pin_name(chip, gpio)
    out = []
    if gpio not in c["gpios"]:
        return [{"level": "error", "text": f"{name} doesn't exist on this chip"}]
    if gpio in c["flash"]:
        return [{"level": "error", "text": f"{name} is wired to the flash memory chip: using it crashes the board"}]
    if role in OUTPUT_ROLES and gpio in c["input_only"]:
        return [{"level": "error", "text": f"{name} can only read signals, it can't drive the screen"}]
    if c.get("fixed_spi") and role in ("sck", "mosi", "miso") and gpio != c["spi"][role]:
        want = pin_name(chip, c["spi"][role])
        return [{"level": "error", "text": f"the ESP8266's SPI {role.upper()} is always {want}"}]
    if chip == "esp8266" and gpio == 16 and role in ("sda", "scl", "t_irq"):
        return [{"level": "error", "text": f"{name} can't do I2C or interrupts on the ESP8266"}]
    if gpio in c["strap"]:
        severe = (chip == "esp32" and gpio == 12) or (chip == "esp8266" and gpio == 15 and role != "cs")
        out.append({"level": "warn" if severe else "info",
                    "text": f"{name} {c['strap'][gpio]}"
                            + ("" if severe else ". Usually fine; if the board won't start with the screen "
                                                 "plugged in, move it")})
    if gpio in c["usb"]:
        out.append({"level": "warn", "text": f"{name} is the chip's own USB ({c['usb'][gpio]}). On boards whose "
                                             "USB socket goes straight to the chip, this stops USB uploads"})
    if gpio in c["uart"]:
        out.append({"level": "warn", "text": f"{name} is the serial {c['uart'][gpio]} that uploads and the "
                                             "serial monitor use"})
    if gpio in c.get("other", {}):
        out.append({"level": "info", "text": f"{name} is {c['other'][gpio]}"})
    return out


def check(chip: str, setup: dict) -> dict:
    """{"pins": {role: [problems]}, "ok": no errors}. Problems are {"level": error|warn|info, "text"}."""
    if chip not in CHIPS:
        return {"pins": {}, "ok": False, "error": f"Screen setup doesn't know the {chip} yet."}
    screen, size, header = _setup(setup)
    pins = setup.get("pins") or {}
    out: dict[str, list] = {}
    seen: dict[int, str] = {}
    for p in header_roles(header):
        role = p["role"]
        raw = pins.get(role)
        probs: list[dict] = []
        if raw in (None, "", -1, "-1"):
            if not p["optional"]:
                probs.append({"level": "error", "text": "pick a pin"})
            out[role] = probs
            continue
        try:
            gpio = int(raw)
        except (TypeError, ValueError):
            out[role] = [{"level": "error", "text": "not a pin number"}]
            continue
        probs += _problems(chip, gpio, role)
        if gpio in seen:
            probs.insert(0, {"level": "error",
                             "text": f"{pin_name(chip, gpio)} is already the {ROLES[seen[gpio]]['title'].lower()} pin"})
        seen.setdefault(gpio, role)
        out[role] = probs
    ok = not any(pr["level"] == "error" for v in out.values() for pr in v)
    return {"pins": out, "ok": ok}


def suggest(chip: str, setup: dict, keep: dict | None = None) -> dict:
    """Good pins for each of the screen's signals on this chip. keep: pins the user already chose."""
    c = CHIPS[chip]
    screen, size, header = _setup(setup)
    keep = {k: int(v) for k, v in (keep or {}).items() if v not in (None, "", -1, "-1")}
    used = set(keep.values())
    out = dict(keep)

    def fine(g, role):
        return g not in used and not any(p["level"] in ("error", "warn") for p in _problems(chip, g, role))

    for p in header_roles(header):
        role = p["role"]
        if role in out:
            continue
        pref = None
        if role in ("sda", "scl"):
            pref = c["i2c"][0 if role == "sda" else 1]
        elif role in c["spi"]:
            pref = c["spi"][role]
        must = c.get("fixed_spi") and role in ("sck", "mosi", "miso")
        if pref is not None and (fine(pref, role) or (must and pref not in used)):
            pick = pref
        else:
            pick = next((g for g in c["spare"] if fine(g, role)), None)
            if pick is None and p["optional"]:
                continue  # leave it not connected rather than use a risky pin
            if pick is None:
                pick = next((g for g in sorted(c["gpios"]) if g not in used
                             and not any(x["level"] == "error" for x in _problems(chip, g, role))), None)
        if pick is not None:
            out[role] = pick
            used.add(pick)
    return {k: v for k, v in out.items() if k in {p["role"] for p in header_roles(header)}}


def pin_menu(chip: str, role: str) -> list[dict]:
    """Every GPIO with a verdict, for the drop-down of one signal."""
    c = CHIPS[chip]
    out = []
    for g in sorted(c["gpios"]):
        probs = _problems(chip, g, role)
        worst = "error" if any(p["level"] == "error" for p in probs) else (
            "warn" if any(p["level"] == "warn" for p in probs) else ("info" if probs else "ok"))
        out.append({"gpio": g, "name": pin_name(chip, g), "level": worst,
                    "note": probs[0]["text"] if probs else ""})
    return out


# --------------------------------------------------------------------------- reading code

C_EXT = {".ino", ".h", ".hpp", ".cpp", ".c"}
DRIVER_FILES = {"ssd1306.py", "sh1106.py", "st7789py.py", "st7789.py", "ili9341.py", "st7735.py", "gc9a01.py",
                "gc9a01py.py", "sh1107.py", "xglcd_font.py", "lcd_api.py", "machine_i2c_lcd.py", "i2c_lcd.py",
                "esp8266_i2c_lcd.py", "pcd8544.py", "pcd8544_fb.py", "ssd1351.py", "ssd1331.py", "ili9488.py"}
NOT_SCREEN = re.compile(r"(^|_)(SD|SDCARD|LORA|RFM|NRF|RFID|RC522|MFRC|CAN|ETH|CAM|CAMERA|PCLK|XCLK|SIOD|SIOC|"
                        r"VSYNC|HREF|MPU|BME|BMP|SHT|AHT|RTC|ADS|INA|GPS|IMU|ACCEL|SENSOR|MIC|I2S|DAC)($|_)", re.I)
ROLE_NAMES = [
    ("t_cs", r"(TOUCH|TS|T|XPT\w*)_?CS(_PIN)?"),
    ("t_irq", r"(TOUCH|TS|T|XPT\w*)_?(IRQ|INT|PEN)(_PIN)?"),
    ("width", r"(SCREEN|OLED|TFT|LCD|DISPLAY)_?WIDTH"),
    ("height", r"(SCREEN|OLED|TFT|LCD|DISPLAY)_?HEIGHT"),
    ("addr", r"(SCREEN|OLED|DISPLAY|LCD|I2C)_?ADDR(ESS)?"),
    ("sda", r"(\w+_)?SDA(_PIN|_GPIO|_IO)?|PIN_(\w+_)?SDA"),
    ("scl", r"(\w+_)?SCL(_PIN|_GPIO|_IO)?|PIN_(\w+_)?SCL"),
    ("sck", r"(\w+_)?(SCLK|SCK|CLK)(_PIN)?|PIN_(\w+_)?(SCLK|SCK|CLK)"),
    ("mosi", r"(\w+_)?(MOSI|SDI|DIN)(_PIN)?|PIN_(\w+_)?MOSI"),
    ("miso", r"(\w+_)?(MISO|SDO)(_PIN)?|PIN_(\w+_)?MISO"),
    ("busy", r"(EPD|EINK|EPAPER|DISPLAY|SCREEN)?_?BUSY(_PIN)?|PIN_BUSY"),
    ("cs", r"(TFT|OLED|LCD|DISPLAY|SCREEN|SPI|EPD|EINK|EPAPER)_?(CS|CE)(_PIN)?|CS_PIN|PIN_CS|CS"),
    ("dc", r"(TFT|OLED|LCD|DISPLAY|SCREEN|EPD|EINK|EPAPER)_?(DC|RS|A0)(_PIN)?|DC_PIN|PIN_DC|DC"),
    ("rst", r"(TFT|OLED|LCD|DISPLAY|SCREEN|EPD|EINK|EPAPER)_?(RST|RESET|RES)(_PIN)?|RST_PIN|RESET_PIN|PIN_RST|"
            r"RST|RES|RESET"),
    ("bl", r"(TFT|OLED|LCD|DISPLAY|SCREEN)_?(BL|BLK|LED|BACKLIGHT|BACKLITE|LITE)(_PIN)?|BL_PIN|BLK_PIN|"
           r"BACKLIGHT(_PIN)?|PIN_BL"),
]
ROLE_NAMES = [(r, re.compile(rf"^(?:{p})$", re.I)) for r, p in ROLE_NAMES]
DISPLAYISH = re.compile(r"TFT|LCD|OLED|DISPLAY|SCREEN|ST77|ILI|SSD|SH11|GC9|EPD|EINK|EPAPER|NOKIA|PCD", re.I)

C_LIBS = [  # (header regex, name shown, screen ids it can drive)
    (r"Adafruit_SSD1306\.h", "Adafruit SSD1306", {"ssd1306", "ssd1309"}),
    (r"Adafruit_SH110X\.h", "Adafruit SH110X", {"sh1106", "sh1107"}),
    (r"Adafruit_SSD1327\.h", "Adafruit SSD1327", {"ssd1327"}),
    (r"Adafruit_SSD1351\.h", "Adafruit SSD1351", {"ssd1351"}),
    (r"Adafruit_SSD1331\.h", "Adafruit SSD1331", {"ssd1331"}),
    (r"Adafruit_PCD8544\.h", "Adafruit PCD8544", {"pcd8544"}),
    (r"LiquidCrystal_I2C\.h", "LiquidCrystal I2C", {"lcd_i2c"}),
    (r"LiquidCrystal_PCF8574\.h", "LiquidCrystal_PCF8574", {"lcd_i2c"}),
    (r"GxEPD2_BW\.h|GxEPD2_3C\.h", "GxEPD2", {"epaper"}),
    (r"Adafruit_ST7735\.h", "Adafruit ST7735", {"st7735"}),
    (r"Adafruit_ST7789\.h", "Adafruit ST7789", {"st7789"}),
    (r"Adafruit_ILI9341\.h", "Adafruit ILI9341", {"ili9341"}),
    (r"Adafruit_GC9A01A\.h", "Adafruit GC9A01A", {"gc9a01"}),
    (r"U8g2lib\.h|U8x8lib\.h", "U8g2", {"ssd1306", "sh1106", "ssd1309", "sh1107", "ssd1327", "pcd8544", "st7735",
                                         "st7789", "ili9341"}),
    (r"SSD1306Wire\.h|SH1106Wire\.h|SSD1306Spi\.h", "ThingPulse OLED", {"ssd1306", "sh1106", "ssd1309"}),
    (r"TFT_eSPI\.h", "TFT_eSPI", {"st7735", "st7789", "ili9341", "gc9a01", "ili9488", "st7796"}),
    (r"LovyanGFX\.hpp|LGFX_\w+\.hpp", "LovyanGFX", {"st7735", "st7789", "ili9341", "gc9a01", "ssd1306", "sh1106",
                                                    "ili9488", "st7796", "ssd1351", "ssd1331"}),
    (r"Arduino_GFX_Library\.h", "Arduino_GFX", {"st7735", "st7789", "ili9341", "gc9a01", "ili9488", "st7796",
                                                "ssd1351", "ssd1331"}),
]
PY_LIBS = [
    (r"ssd1306", "ssd1306", {"ssd1306", "ssd1309"}), (r"sh1106", "sh1106", {"sh1106"}),
    (r"sh1107", "sh1107", {"sh1107"}), (r"pcd8544\w*", "pcd8544", {"pcd8544"}),
    (r"(?:machine_|esp8266_|esp32_)?i2c_lcd", "i2c_lcd", {"lcd_i2c"}),
    (r"st7789\w*", "st7789", {"st7789"}), (r"st7735\w*", "st7735", {"st7735"}),
    (r"ili9341\w*", "ili9341", {"ili9341"}), (r"gc9a01\w*", "gc9a01", {"gc9a01"}),
]

NUM = r"(?:-\s*)?(?:0[xX][0-9A-Fa-f]+|\d+)|GPIO_NUM_\d+|D\d\b"
NODEMCU = {"D0": 16, "D1": 5, "D2": 4, "D3": 0, "D4": 2, "D5": 14, "D6": 12, "D7": 13, "D8": 15}


def _num(text: str) -> int | None:
    t = re.sub(r"\s+", "", text)
    if t.upper() in NODEMCU:
        return NODEMCU[t.upper()]
    if t.startswith("GPIO_NUM_"):
        return int(t[9:])
    try:
        return int(t, 0)
    except ValueError:
        return None


def _role_for_name(name: str) -> str | None:
    if NOT_SCREEN.search(name):
        return None
    for role, rx in ROLE_NAMES:
        if rx.match(name):
            return role
    return None


def _source_files(folder: Path, kind: str) -> list[Path]:
    exts = C_EXT if kind == "sketch" else {".py"}
    out = []
    for f in sorted(folder.rglob("*")):
        if not f.is_file() or f.suffix.lower() not in exts or f.stat().st_size > 512_000:
            continue
        rel = f.relative_to(folder).parts
        if any(p.startswith(".") or p in ("build", "__pycache__") for p in rel[:-1]):
            continue
        if kind != "sketch" and f.name.lower() in DRIVER_FILES:
            continue
        out.append(f)
    return out


def _line_of(text: str, pos: int) -> tuple[int, str]:
    start = text.rfind("\n", 0, pos) + 1
    end = text.find("\n", pos)
    return text.count("\n", 0, pos) + 1, text[start:end if end >= 0 else len(text)].rstrip("\r")


def _split_args(s: str, base: int) -> list[tuple[str, int, int]]:
    """Top-level comma-separated arguments with their absolute spans (comments already blanked)."""
    out, depth, start = [], 0, 0
    for i, ch in enumerate(s + ","):
        if ch in "([{":
            depth += 1
        elif ch in ")]}":
            depth -= 1
        elif ch == "," and depth == 0:
            raw = s[start:i]
            lead = len(raw) - len(raw.lstrip())
            out.append((raw.strip(), base + start + lead, base + start + lead + len(raw.strip())))
            start = i + 1
    return out


def _blank_comments(text: str, kind: str) -> str:
    """Same length as text, with comments replaced by spaces (so spans still line up)."""
    if kind == "sketch":
        rx = re.compile(r"//[^\n]*|/\*.*?\*/|\"(?:\\.|[^\"\\\n])*\"", re.S)
    else:
        rx = re.compile(r"#[^\n]*|\"\"\".*?\"\"\"|'''.*?'''", re.S)
    return rx.sub(lambda m: m.group(0) if m.group(0).startswith('"') and not m.group(0).startswith('"""')
                  else re.sub(r"[^\n]", " ", m.group(0)), text)


# Constructor arguments: class regex -> {arg count: roles} (None = not a pin, "w"/"h" = size).
C_CTORS = [
    (r"Adafruit_SSD1306|Adafruit_SH1106G|Adafruit_SH1107|Adafruit_SSD1327",
     {3: ["width", "height", None], 4: ["width", "height", None, "rst"], 6: ["width", "height", None, "dc", "rst", "cs"],
      7: ["width", "height", "mosi", "sck", "dc", "rst", "cs"]}),
    (r"Adafruit_ST7735|Adafruit_ST7789",
     {3: ["cs", "dc", "rst"], 4: [None, "cs", "dc", "rst"], 5: ["cs", "dc", "mosi", "sck", "rst"]}),
    (r"Adafruit_ILI9341|Adafruit_GC9A01A",
     {2: ["cs", "dc"], 3: ["cs", "dc", "rst"], 4: [None, "dc", "cs", "rst"],
      5: ["cs", "dc", "mosi", "sck", "rst"], 6: ["cs", "dc", "mosi", "sck", "rst", "miso"]}),
    (r"U8G2_\w+_HW_I2C|U8X8_\w+_HW_I2C", {4: [None, "rst", "scl", "sda"], 2: [None, "rst"]}),
    (r"U8G2_\w+_SW_I2C|U8X8_\w+_SW_I2C", {4: [None, "scl", "sda", "rst"]}),
    (r"U8G2_\w+_4W_SW_SPI|U8X8_\w+_4W_SW_SPI", {6: [None, "sck", "mosi", "cs", "dc", "rst"]}),
    (r"U8G2_\w+_4W_HW_SPI|U8X8_\w+_4W_HW_SPI", {4: [None, "cs", "dc", "rst"]}),
    (r"XPT2046_Touchscreen", {1: ["t_cs"], 2: ["t_cs", "t_irq"]}),
    (r"Adafruit_SSD1351",  # (w, h, &SPI, cs, dc[, rst]) or (w, h, cs, dc, mosi, sclk[, rst]) or (cs, dc[, rst])
     {6: ["width", "height", None, "cs", "dc", "rst"], 7: ["width", "height", "cs", "dc", "mosi", "sck", "rst"],
      3: ["cs", "dc", "rst"]}),
    (r"Adafruit_SSD1331",  # (&SPI, cs, dc[, rst]) or (cs, dc, rst) or (cs, dc, mosi, sclk[, rst])
     {4: [None, "cs", "dc", "rst"], 3: ["cs", "dc", "rst"], 5: ["cs", "dc", "mosi", "sck", "rst"]}),
    (r"Adafruit_PCD8544",  # (dc, cs, rst[, &SPI]) or (sclk, din, dc, cs, rst) or (sclk, din, dc, rst)
     {3: ["dc", "cs", "rst"], 5: ["sck", "mosi", "dc", "cs", "rst"], 4: ["sck", "mosi", "dc", "rst"]}),
    (r"LiquidCrystal_I2C", {3: ["addr", "width", "height"], 1: ["addr"]}),
    (r"LiquidCrystal_PCF8574", {1: ["addr"]}),
]
C_CTOR_RX = re.compile(r"\b(?P<cls>Adafruit_(?:SSD1306|SH1106G|SH1107|SSD1327|SSD1351|SSD1331|PCD8544|ST7735|ST7789|"
                       r"ILI9341|GC9A01A)|LiquidCrystal_I2C|LiquidCrystal_PCF8574|"
                       r"U8G2_\w+|U8X8_\w+|XPT2046_Touchscreen)\b\s*(?:\*\s*)?(?:\w+\s*)?"
                       r"(?:=\s*new\s+\w+\s*)?\((?P<args>[^;{}]*?)\)\s*;")
# GxEPD2: the panel class inside the display's constructor, e.g. display(GxEPD2_213_B74(CS, DC, RST, BUSY));
GXEPD_RX = re.compile(r"\b(?P<cls>GxEPD2_(?!BW\b|3C\b|4C\b|7C\b|DISPLAY_CLASS|DRIVER_CLASS)\w+)\s*"
                      r"\((?P<args>[^;{}()]*)\)\s*\)")


def scan(folder: Path, kind: str) -> dict:
    """What screen code a project has: libraries, and every place a screen pin / size / address is set.

    hits: {"role", "file", "line", "text", "start", "end", "value", "name", "how"}; start/end are
    character offsets of the value in the file, so apply() can replace exactly that.
    """
    folder = Path(folder)
    hits: list[dict] = []
    libs: dict[str, set] = {}
    named: dict[str, list[dict]] = {}   # every numeric constant, by name (role may come from how it's used)
    uses: list[tuple[str, str, Path]] = []  # (name, role) seen in Wire.begin / Pin(NAME) / constructors
    wire_default, spi_default, setup_fn, includes = [], [], [], []
    for f in _source_files(folder, kind):
        try:
            text = f.read_text("utf-8")
        except (OSError, UnicodeDecodeError):
            continue
        code = _blank_comments(text, kind)
        rel = f.relative_to(folder).as_posix()

        def hit(role, start, end, how, name=None):
            line, ltxt = _line_of(text, start)
            value = _num(text[start:end])
            h = {"role": role, "file": rel, "line": line, "text": ltxt.strip(), "start": start, "end": end,
                 "value": value, "name": name, "how": how}
            hits.append(h)
            return h

        if kind == "sketch":
            for rx, name, ids in C_LIBS:
                if re.search(rf"#\s*include\s*[<\"](?:{rx})[>\"]", code):
                    libs[name] = ids
            for m in re.finditer(r"^[ \t]*#[ \t]*include[^\n]*", code, re.M):
                includes.append((rel, m.end()))
            for m in re.finditer(rf"^[ \t]*#[ \t]*define[ \t]+(?P<name>\w+)[ \t]+\(?[ \t]*(?P<val>{NUM})[ \t]*\)?[ \t]*$",
                                 code, re.M):
                named.setdefault(m.group("name"), []).append(
                    {"file": f, "rel": rel, "start": m.start("val"), "end": m.end("val"), "text": text, "how": "define"})
            for m in re.finditer(r"^[ \t]*(?:(?:static|const|constexpr|volatile)\s+)*(?:unsigned\s+)?"
                                 r"(?:int|uint8_t|int8_t|uint16_t|int16_t|uint32_t|int32_t|byte|gpio_num_t|short|long)"
                                 rf"\s+(?:const\s+)?(?P<name>\w+)\s*=\s*\(?\s*(?P<val>{NUM})\s*\)?\s*;", code, re.M):
                named.setdefault(m.group("name"), []).append(
                    {"file": f, "rel": rel, "start": m.start("val"), "end": m.end("val"), "text": text, "how": "variable"})
            for m in re.finditer(r"\bWire1?\s*\.\s*begin\s*\((?P<args>[^;]*?)\)\s*;", code):
                args = _split_args(m.group("args"), m.start("args"))
                if not args or args == [("", m.start("args"), m.start("args"))]:
                    wire_default.append((rel, m.start("args"), m.end("args"), f))
                    continue
                for (a, s, e), role in zip(args[:2], ("sda", "scl")):
                    if _num(a) is not None:
                        hit(role, s, e, "Wire.begin")
                    elif re.fullmatch(r"\w+", a):
                        uses.append((a, role, f))
            for m in re.finditer(r"\b(?:SPI|\w*[sS]pi\w*)\s*\.\s*begin\s*\((?P<args>[^;]*?)\)\s*;", code):
                args = _split_args(m.group("args"), m.start("args"))
                if not m.group("args").strip():
                    spi_default.append((rel, m.start("args"), f))
                    continue
                for (a, s, e), role in zip(args, ("sck", "miso", "mosi", "cs")):
                    if _num(a) is not None:
                        hit(role, s, e, "SPI.begin")
                    elif re.fullmatch(r"\w+", a):
                        uses.append((a, role, f))
            for m in C_CTOR_RX.finditer(code):
                cls = m.group("cls")
                args = _split_args(m.group("args"), m.start("args")) if m.group("args").strip() else []
                for crx, table in C_CTORS:
                    if not re.fullmatch(crx, cls):
                        continue
                    roles = table.get(len(args))
                    if roles and len(args) in (3, 4) and crx.startswith("Adafruit_ILI") and len(args) == 3 \
                            and args[0][0].lstrip("&").startswith("SPI"):
                        roles = [None, "dc", "cs"]
                    first = args[0][0].lstrip("&") if args else ""
                    is_bus = lambda a: a.lstrip("&").startswith(("SPI", "spi", "hspi", "vspi", "fspi", "Wire"))
                    if crx.startswith("Adafruit_SSD1351") and len(args) == 5:
                        roles = (["width", "height", None, "cs", "dc"] if is_bus(args[2][0])
                                 else ["cs", "dc", "mosi", "sck", "rst"])
                    if crx.startswith("Adafruit_SSD1331") and len(args) == 3 and is_bus(first):
                        roles = [None, "cs", "dc"]
                    if crx.startswith("Adafruit_PCD8544") and len(args) == 4 and is_bus(args[3][0]):
                        roles = ["dc", "cs", "rst", None]
                    if roles and crx.startswith("Adafruit_ST77") and len(args) == 4 \
                            and not args[0][0].lstrip("&").startswith(("SPI", "spi", "hspi", "vspi", "fspi")):
                        roles = None
                    for (a, s, e), role in zip(args, roles or []):
                        if not role:
                            continue
                        if _num(a) is not None:
                            hit(role, s, e, cls)
                        elif re.fullmatch(r"\w+", a):
                            uses.append((a, role, f))
                    break
            for m in GXEPD_RX.finditer(code):
                args = _split_args(m.group("args"), m.start("args"))
                if len(args) == 4:
                    for (a, s_, e), role in zip(args, ("cs", "dc", "rst", "busy")):
                        if _num(a) is not None:
                            hit(role, s_, e, m.group("cls"))
                        elif re.fullmatch(r"\w+", a):
                            uses.append((a, role, f))
            for m in re.finditer(r"\.\s*begin\s*\(\s*SSD1306_SWITCHCAPVCC\s*,\s*(?P<val>0[xX][0-9A-Fa-f]+|\d+)", code):
                hit("addr", m.start("val"), m.end("val"), "begin")
            for m in re.finditer(r"\.\s*begin\s*\(\s*(?P<val>0[xX]3[CDcd])\s*[,)]", code):
                hit("addr", m.start("val"), m.end("val"), "begin")
            for m in re.finditer(r"\.\s*init\s*\(\s*(?P<w>\d+)\s*,\s*(?P<h>\d+)", code):
                if "Adafruit ST7789" in libs:
                    hit("width", m.start("w"), m.end("w"), "init")
                    hit("height", m.start("h"), m.end("h"), "init")
            sm = re.search(r"\bvoid\s+setup\s*\(\s*(?:void)?\s*\)\s*\{", code)
            if sm:
                setup_fn.append((rel, sm.end(), f))
        else:
            for rx, name, ids in PY_LIBS:
                if re.search(rf"^\s*(?:import\s+(?:\w+\s*,\s*)*{rx}\b|from\s+{rx}\s+import)", code, re.M):
                    libs[name] = ids
            for m in re.finditer(r"^[ \t]*(?:from[ \t]+\S+[ \t]+)?import[^\n]*", code, re.M):
                includes.append((rel, m.end()))
            for m in re.finditer(r"^[ \t]*(?P<name>[A-Za-z_]\w*)[ \t]*=[ \t]*(?:machine\.)?(?:Pin\([ \t]*)?"
                                 r"(?P<val>-?\d+|0[xX][0-9A-Fa-f]+)\b", code, re.M):
                named.setdefault(m.group("name"), []).append(
                    {"file": f, "rel": rel, "start": m.start("val"), "end": m.end("val"), "text": text, "how": "variable"})
            kw_roles = {"sda": "sda", "scl": "scl", "sck": "sck", "mosi": "mosi", "miso": "miso", "cs": "cs",
                        "dc": "dc", "res": "rst", "rst": "rst", "reset": "rst", "backlight": "bl", "bl": "bl",
                        "blk": "bl", "busy": "busy"}
            for m in re.finditer(r"(?<![\w.])(?P<kw>sda|scl|sck|mosi|miso|cs|dc|res|rst|reset|backlight|bl|blk|busy)"
                                 r"\s*=\s*(?:machine\.)?Pin\(\s*(?P<val>\d+|[A-Za-z_]\w*)", code):
                ls = code.rfind("\n", 0, m.start()) + 1
                if re.match(r"\s*def\s", code[ls:m.start()]):
                    continue
                role = kw_roles[m.group("kw")]
                if m.group("val").isdigit():
                    hit(role, m.start("val"), m.end("val"), "Pin()")
                else:
                    uses.append((m.group("val"), role, f))
            for m in re.finditer(r"(?<![\w.])addr\s*=\s*(?P<val>0[xX][0-9A-Fa-f]+|\d+)", code):
                ls = code.rfind("\n", 0, m.start()) + 1
                if not re.match(r"\s*def\s", code[ls:m.start()]):
                    hit("addr", m.start("val"), m.end("val"), "addr=")
            for m in re.finditer(r"\bI2cLcd\s*\(\s*\w+\s*,\s*(?P<a>0[xX][0-9A-Fa-f]+|\d+)\s*,\s*(?P<r>\d+)\s*,"
                                 r"\s*(?P<c>\d+)", code):
                hit("addr", m.start("a"), m.end("a"), "I2cLcd")
                hit("height", m.start("r"), m.end("r"), "I2cLcd")
                hit("width", m.start("c"), m.end("c"), "I2cLcd")
            for m in re.finditer(r"(?<![\w.])address\s*=\s*(?P<val>0[xX][0-9A-Fa-f]+)", code):
                hit("addr", m.start("val"), m.end("val"), "address=")
            for m in re.finditer(r"\b(?:SSD1306|SH1106|SH1107)_(?:I2C|SPI)\s*\(\s*(?P<w>\d+)\s*,\s*(?P<h>\d+)", code):
                hit("width", m.start("w"), m.end("w"), "driver")
                hit("height", m.start("h"), m.end("h"), "driver")
            for m in re.finditer(r"\bST7789\s*\(\s*\w+\s*,\s*(?P<w>\d+)\s*,\s*(?P<h>\d+)", code):
                hit("width", m.start("w"), m.end("w"), "driver")
                hit("height", m.start("h"), m.end("h"), "driver")

    # constants: by their name, or by how the code uses them
    used_as = {}
    for name, role, _f in uses:
        used_as.setdefault(name, role)
    for name, defs in named.items():
        role = used_as.get(name) or _role_for_name(name)
        if not role:
            continue
        for d in defs:
            line, ltxt = _line_of(d["text"], d["start"])
            hits.append({"role": role, "file": d["rel"], "line": line, "text": ltxt.strip(), "start": d["start"],
                         "end": d["end"], "value": _num(d["text"][d["start"]:d["end"]]), "name": name,
                         "how": d["how"]})
    seen, out = set(), []
    for h in sorted(hits, key=lambda h: (h["file"], h["start"])):
        k = (h["file"], h["start"])
        if k not in seen:
            seen.add(k)
            out.append(h)
    return {"libs": sorted(libs), "screens": sorted(set().union(*libs.values())) if libs else [],
            "hits": out, "has_code": bool(libs),
            "wire_default": [(r, s, e) for r, s, e, _ in wire_default],
            "spi_default": [(r, s) for r, s, _ in spi_default],
            "setup": [(r, p) for r, p, _ in setup_fn], "includes": includes}


# --------------------------------------------------------------------------- making changes

def _wanted(setup: dict, chip: str) -> dict:
    """role -> value this setup asks for (pins, plus width / height / addr)."""
    screen, size, header = _setup(setup)
    pins = setup.get("pins") or {}
    want = {}
    for p in header_roles(header):
        v = pins.get(p["role"])
        want[p["role"]] = -1 if v in (None, "", "-1") else int(v)
    want["width"], want["height"] = size["w"], size["h"]
    if header["bus"] == "i2c":
        want["addr"] = int(str(setup.get("addr") or f"0x{screen.get('addrs', [0x3C])[0]:02X}"), 0)
    return want


def _fmt(role: str, value: int, old: str) -> str:
    if role == "addr" or old.lower().startswith("0x"):
        return f"0x{value:02X}"
    if old.startswith("GPIO_NUM_") and value >= 0:
        return f"GPIO_NUM_{value}"
    return str(value)


def plan(folder: Path, kind: str, setup: dict, chip: str, options: list[dict] | None = None) -> dict:
    """What apply() would change, without changing anything.

    mode: "options" (the project has settings fields for its pins), "rewrite" (screen code found:
    its pin lines are changed), "tft_espi" (TFT_eSPI: pins become build settings) or "generate"
    (no screen code: screen.h / screen.py and the lines that start it are added).
    """
    screen, size, header = _setup(setup)
    want = _wanted(setup, chip)
    bus = header["bus"]
    info = scan(folder, kind) if folder and Path(folder).is_dir() else {"hits": [], "libs": [], "screens": [],
                                                                         "has_code": False}
    notes: list[str] = []
    changes: list[dict] = []
    adds: list[dict] = []

    # 1. settings fields (e.g. the bundled OLED Hello sketch: SDA_PIN / SCL_PIN / OLED_ADDR)
    opt_sets = {}
    for o in options or []:
        role = _role_for_name(o.get("key", ""))
        if role in want and o.get("type") in ("int", "hex"):
            opt_sets[o["key"]] = {"role": role, "value": want[role], "label": o.get("label", o["key"])}
    if opt_sets:
        return {"mode": "options", "options": opt_sets, "changes": [], "adds": [], "notes": notes,
                "libs": info["libs"], "missing": [], "ok": True}

    if "TFT_eSPI" in info["libs"] and kind == "sketch":
        if screen["id"] not in TFT_ESPI_DRIVERS:
            return {"mode": "tft_espi", "ok": False, "changes": [], "adds": [], "libs": info["libs"], "missing": [],
                    "notes": [f"This sketch uses TFT_eSPI, which can't drive an {screen['name']}."]}
        flags = tft_espi_flags(screen, size, header, want)
        return {"mode": "tft_espi", "ok": True, "changes": [], "libs": info["libs"], "missing": [],
                "build_flags": flags, "adds": [{"file": "package.json", "what": "TFT_eSPI pin settings "
                                                "(used when the app compiles this sketch)"}],
                "notes": ["TFT_eSPI normally keeps its pins in its own User_Setup.h. The app passes them "
                          "to the compiler instead, so this sketch gets its own pins and other sketches "
                          "aren't affected."]}

    if info["has_code"]:
        if screen["id"] not in info["screens"]:
            notes.append(f"The code uses {', '.join(info['libs'])}, which drives "
                         f"{', '.join(SCREEN_BY_ID[s]['name'] for s in info['screens'])}, not an {screen['name']}. "
                         "Only the pin numbers are changed.")
        found_roles = set()
        for h in info["hits"]:
            role = h["role"]
            if bus == "spi" and role in ("sda", "scl") and h["name"] and DISPLAYISH.search(h["name"]):
                role = "mosi" if role == "sda" else "sck"
            if role not in want:
                continue
            found_roles.add(role)
            new = want[role]
            text = (Path(folder) / h["file"]).read_text("utf-8")
            old = text[h["start"]:h["end"]]
            if h["value"] == new:
                continue
            new_txt = _fmt(role, new, old)
            ls = text.rfind("\n", 0, h["start"]) + 1
            le = text.find("\n", h["end"])
            line = text[ls:le if le >= 0 else len(text)].rstrip("\r")
            after = line[:h["start"] - ls] + new_txt + line[h["end"] - ls:]
            changes.append({"file": h["file"], "line": h["line"], "role": role, "before": line.strip(),
                            "after": after.strip(), "start": h["start"], "end": h["end"], "old": old,
                            "new": new_txt})
        if bus == "i2c" and kind == "sketch" and not ({"sda", "scl"} & found_roles) and info.get("wire_default"):
            rel, s, e = info["wire_default"][0]
            changes.append({"file": rel, "line": _line_of((Path(folder) / rel).read_text("utf-8"), s)[0],
                            "role": "sda", "before": "Wire.begin()", "after": f"Wire.begin({want['sda']}, {want['scl']})",
                            "start": s, "end": e, "old": "", "new": f"{want['sda']}, {want['scl']}"})
            found_roles |= {"sda", "scl"}
        if bus == "spi" and kind == "sketch" and not ({"sck", "mosi"} & found_roles) and info.get("spi_default") \
                and chip != "esp8266":
            rel, s = info["spi_default"][0]
            args = f"{want['sck']}, {want.get('miso', -1)}, {want['mosi']}, {want.get('cs', -1)}"
            changes.append({"file": rel, "line": _line_of((Path(folder) / rel).read_text("utf-8"), s)[0],
                            "role": "sck", "before": "SPI.begin()", "after": f"SPI.begin({args})",
                            "start": s, "end": s, "old": "", "new": args})
            found_roles |= {"sck", "mosi", "miso", "cs"}
        # Most examples never start the bus themselves, so the library uses the board's default
        # pins. Starting it first with the chosen pins makes the library keep them (ESP32 core).
        if kind == "sketch" and info.get("setup") and chip != "esp8266":
            rel, pos = info["setup"][0]
            text = (Path(folder) / rel).read_text("utf-8")
            nl = text.find("\n", pos)
            at = nl + 1 if nl >= 0 else pos
            add = ""
            if bus == "i2c" and not ({"sda", "scl"} & found_roles):
                add = f"  Wire.begin({want['sda']}, {want['scl']});  // screen pins, added by ESP32 Flasher\n"
                found_roles |= {"sda", "scl"}
            elif bus == "spi" and not ({"sck", "mosi"} & found_roles):
                add = (f"  SPI.begin({want['sck']}, {want.get('miso', -1)}, {want['mosi']}, {want.get('cs', -1)});"
                       "  // screen pins, added by ESP32 Flasher\n")
                found_roles |= {"sck", "mosi", "miso"}
            if want.get("bl", -1) >= 0 and "bl" not in found_roles:
                on = "LOW" if screen.get("bl_low") else "HIGH"
                add += (f"  pinMode({want['bl']}, OUTPUT); digitalWrite({want['bl']}, {on});"
                        "  // screen backlight on, added by ESP32 Flasher\n")
                found_roles.add("bl")
            if add:
                changes.append({"file": rel, "line": _line_of(text, at)[0], "role": "bus", "before": "",
                                "after": add.strip(), "start": at, "end": at, "old": "", "new": add})
        missing =[r for r in want if r not in found_roles and r not in ("width", "height", "addr")
                   and want[r] != -1 and not (chip == "esp8266" and r in ("sck", "mosi", "miso"))]
        bus_missing = [r for r in missing if r in ("sda", "scl", "sck", "mosi", "miso")]
        other = [r for r in missing if r not in bus_missing]
        if bus_missing:
            notes.append("The code doesn't set the " + ", ".join(ROLES[r]["title"].lower() for r in bus_missing)
                         + " pin, so the board's default is used: wire it there, or set it in the code.")
        if "bl" in other:
            notes.append(f"The code doesn't switch the backlight on: wire BLK to 3V3, or set GPIO{want['bl']} "
                         "high in your code.")
        rest = [r for r in other if r != "bl"]
        if rest:
            notes.append("Couldn't find where the code sets: " + ", ".join(ROLES[r]["title"].lower() for r in rest)
                         + ". Set those pins in the code yourself.")
        return {"mode": "rewrite", "changes": changes, "adds": adds, "notes": notes, "libs": info["libs"],
                "missing": missing, "ok": True}

    # 3. no screen code yet: add it
    files, libs, extra = generate(screen, size, header, want, kind, chip, info)
    for name in files:
        adds.append({"file": name, "what": "new file" if not (Path(folder) / name).exists() else "replaced"})
    for e in extra:
        changes.append(e)
    if kind == "sketch" and libs:
        adds.append({"file": "package.json", "what": "libraries: " + ", ".join(libs)})
    if kind == "sketch" and screen.get("tft_espi"):
        notes.append("This screen is driven with TFT_eSPI. Its pins are passed to the compiler when the app builds "
                     "the sketch, so TFT_eSPI's own User_Setup.h isn't used or changed.")
    if kind != "sketch" and not any(isinstance(v, tuple) for v in files.values()):
        notes.append(f"The app doesn't have a MicroPython driver for this {screen['name']} setup, "
                     "so screen.py only holds the pin numbers for your own code.")
    flags = tft_espi_flags(screen, size, header, want) if kind == "sketch" and screen.get("tft_espi") else []
    if flags:
        adds.append({"file": "package.json", "what": "TFT_eSPI pin settings (used when the app compiles it)"})
    return {"mode": "generate", "changes": changes, "adds": adds, "notes": notes, "libs": info["libs"],
            "missing": [], "ok": True, "files": files, "arduino_libs": libs, "build_flags": flags}


def tft_espi_flags(screen: dict, size: dict, header: dict, want: dict) -> list[str]:
    drv = TFT_ESPI_DRIVERS[screen["id"]]
    f = ["USER_SETUP_LOADED=1", f"{drv}=1", f"TFT_WIDTH={size['w']}", f"TFT_HEIGHT={size['h']}",
         f"TFT_MOSI={want['mosi']}", f"TFT_SCLK={want['sck']}", f"TFT_CS={want.get('cs', -1)}",
         f"TFT_DC={want['dc']}", f"TFT_RST={want.get('rst', -1)}", f"TFT_MISO={want.get('miso', -1)}",
         "LOAD_GLCD=1", "LOAD_FONT2=1", "LOAD_FONT4=1", "LOAD_FONT6=1", "LOAD_FONT7=1", "LOAD_FONT8=1",
         "LOAD_GFXFF=1", "SMOOTH_FONT=1", "SPI_FREQUENCY=27000000", "SPI_READ_FREQUENCY=20000000",
         "SPI_TOUCH_FREQUENCY=2500000",
         # TFT_eSPI 2.5 still uses the old SPI host names, which the ESP32 Arduino core 3+ dropped
         "VSPI_HOST=SPI3_HOST", "HSPI_HOST=SPI2_HOST"]
    if screen["id"] == "st7735":
        f.append({"INITR_BLACKTAB": "ST7735_BLACKTAB", "INITR_144GREENTAB": "ST7735_GREENTAB128",
                  "INITR_MINI160x80": "ST7735_GREENTAB160x80"}[size["tab"]] + "=1")
    if want.get("bl", -1) >= 0:
        f += [f"TFT_BL={want['bl']}", "TFT_BACKLIGHT_ON=HIGH"]
    if want.get("t_cs", -1) >= 0:
        f.append(f"TOUCH_CS={want['t_cs']}")
    return ["-D" + x for x in f]


# --------------------------------------------------------------------------- generated code

def _arduino_header(screen: dict, size: dict, header: dict, want: dict, chip: str) -> str:
    if screen.get("text"):
        return _arduino_text_header(screen, size, header, want, chip)
    if screen.get("tft_espi"):
        return _arduino_tft_espi_header(screen, size, header, want, chip)
    a = ARDUINO[screen["id"]]
    spi = header["bus"] == "spi"
    w, h = size["w"], size["h"]
    g = lambda r: want.get(r, -1)
    sid = screen["id"]
    L = [f"// Screen set up by ESP32 Flasher: {screen['name']} {size['label']}, {header['label']}.",
         "// Change the pins here (or in the app's Screen setup window) if you rewire it.",
         "#pragma once", "#include <Arduino.h>", "#include <SPI.h>" if spi else "#include <Wire.h>",
         "#include <Adafruit_GFX.h>", f"#include <{a['header']}>"]
    if header.get("touch"):
        L.append("#include <XPT2046_Touchscreen.h>")
    L += ["", f"#define SCREEN_WIDTH  {w}", f"#define SCREEN_HEIGHT {h}"]
    if spi:
        L += [f"#define SCREEN_SCK    {g('sck')}", f"#define SCREEN_MOSI   {g('mosi')}",
              f"#define SCREEN_MISO   {g('miso')}", f"#define SCREEN_CS     {g('cs')}",
              f"#define SCREEN_DC     {g('dc')}"]
    else:
        L += [f"#define SCREEN_SDA    {g('sda')}", f"#define SCREEN_SCL    {g('scl')}",
              f"#define SCREEN_ADDRESS 0x{want.get('addr', 0x3C):02X}"]
    L += [f"#define SCREEN_RST    {g('rst')}   // -1 = not connected", f"#define SCREEN_BL     {g('bl')}   // -1 = not connected"]
    if screen.get("bl_low"):
        L += ["#define SCREEN_BL_ON  LOW   // this backlight is on when the pin is low; try HIGH if it stays dark"]
    else:
        L += ["#define SCREEN_BL_ON  HIGH"]
    if "busy" in want:
        L += [f"#define SCREEN_BUSY   {g('busy')}"]
    if header.get("touch"):
        L += [f"#define SCREEN_TOUCH_CS  {g('t_cs')}", f"#define SCREEN_TOUCH_IRQ {g('t_irq')}"]
    ink = "" if screen["colour"] or sid in ("ssd1306", "ssd1309", "sh1106", "sh1107", "ssd1327") else \
        "  // the ink colour (SCREEN_BLACK is the paper)"
    L += ["", f"#define SCREEN_WHITE {a['white']}{ink}", f"#define SCREEN_BLACK {a['black']}",
          f"#define SCREEN_SHOW() {a['show']}".rstrip(),
          f"#define SCREEN_REFRESH_MS {30000 if screen.get('epaper') else 500}"
          + ("   // e-paper: update every 30 s, not twice a second" if screen.get("epaper") else ""), ""]
    if sid in ("ssd1306", "ssd1309", "sh1106"):
        ctor = (f"{a['cls']} screen(SCREEN_WIDTH, SCREEN_HEIGHT, &SPI, SCREEN_DC, SCREEN_RST, SCREEN_CS);" if spi else
                f"{a['cls']} screen(SCREEN_WIDTH, SCREEN_HEIGHT, &Wire, SCREEN_RST);")
    elif sid == "sh1107":
        ctor = f"{a['cls']} screen(SCREEN_WIDTH, SCREEN_HEIGHT, &Wire, SCREEN_RST);"
    elif sid == "ssd1327":
        ctor = (f"{a['cls']} screen(SCREEN_WIDTH, SCREEN_HEIGHT, &SPI, SCREEN_DC, SCREEN_RST, SCREEN_CS);" if spi else
                f"{a['cls']} screen(SCREEN_WIDTH, SCREEN_HEIGHT, &Wire, SCREEN_RST);")
    elif sid == "ssd1351":
        ctor = f"{a['cls']} screen(SCREEN_WIDTH, SCREEN_HEIGHT, &SPI, SCREEN_CS, SCREEN_DC, SCREEN_RST);"
    elif sid in ("st7735", "st7789", "ssd1331"):
        ctor = f"{a['cls']} screen(&SPI, SCREEN_CS, SCREEN_DC, SCREEN_RST);"
    elif sid == "pcd8544":
        ctor = f"{a['cls']} screen(SCREEN_DC, SCREEN_CS, SCREEN_RST);"
    elif sid == "epaper":
        panel = size["panel"]
        ctor = (f"GxEPD2_BW<{panel}, {panel}::HEIGHT> screen({panel}(SCREEN_CS, SCREEN_DC, SCREEN_RST, SCREEN_BUSY));")
    else:
        ctor = f"{a['cls']} screen(&SPI, SCREEN_DC, SCREEN_CS, SCREEN_RST);"
    L += [ctor]
    if header.get("touch"):
        L += ["XPT2046_Touchscreen touch(SCREEN_TOUCH_CS" + (", SCREEN_TOUCH_IRQ" if g("t_irq") >= 0 else "") + ");"]
    L += ["", "// Call screenBegin() once, near the start of setup(). Returns false if the screen didn't answer.",
          "bool screenBegin() {",
          "  if (SCREEN_BL >= 0) { pinMode(SCREEN_BL, OUTPUT); digitalWrite(SCREEN_BL, SCREEN_BL_ON); }"]
    if spi:
        L += ["  SPI.begin();" if chip == "esp8266" else "  SPI.begin(SCREEN_SCK, SCREEN_MISO, SCREEN_MOSI, SCREEN_CS);"]
    else:
        L += ["  Wire.begin(SCREEN_SDA, SCREEN_SCL);"]
    if sid in ("ssd1306", "ssd1309"):
        L += [f"  if (!screen.begin(SSD1306_SWITCHCAPVCC{'' if spi else ', SCREEN_ADDRESS'})) {{",
              '    Serial.println("Screen not found: check the wiring' + ("" if spi else " and the I2C address") + '.");',
              "    return false;", "  }"]
    elif sid == "sh1106":
        L += [f"  if (!screen.begin({'0' if spi else 'SCREEN_ADDRESS'}, true)) {{",
              '    Serial.println("Screen not found: check the wiring' + ("" if spi else " and the I2C address") + '.");',
              "    return false;", "  }"]
    elif sid in ("sh1107", "ssd1327"):
        L += [f"  if (!screen.begin({'SCREEN_ADDRESS' if not spi else ''})) {{",
              '    Serial.println("Screen not found: check the wiring' + ("" if spi else " and the I2C address") + '.");',
              "    return false;", "  }"]
    elif sid == "pcd8544":
        L += ["  if (!screen.begin()) return false;", "  screen.setContrast(50);  // raise or lower if it's too faint or dark"]
    elif sid in ("ssd1351", "ssd1331"):
        L += ["  screen.begin();"]
    elif sid == "epaper":
        L += ["  screen.init(0);  // 115200 instead of 0 prints the panel's progress to Serial",
              "  screen.setRotation(1);  // landscape", "  screen.setFullWindow();"]
    elif sid == "st7735":
        L += [f"  screen.initR({size['tab']});"]
    elif sid == "st7789":
        mode = ", SPI_MODE2" if g("cs") < 0 else ""
        L += [f"  screen.init(SCREEN_WIDTH, SCREEN_HEIGHT{mode});"]
    else:
        L += ["  screen.begin();"]
    if header.get("touch"):
        L += ["  touch.begin();"]
    L += ["  screen.fillScreen(SCREEN_BLACK);"]
    if screen["colour"]:
        L += ["  // colour bars, so you can see the colours are right",
              "  const uint16_t bars[] = {0xF800, 0x07E0, 0x001F, 0xFFE0, 0x07FF, 0xF81F};",
              "  for (int i = 0; i < 6; i++)",
              "    screen.fillRect(i * SCREEN_WIDTH / 6, SCREEN_HEIGHT - 20, SCREEN_WIDTH / 6 + 1, 20, bars[i]);"]
    L += ["  screen.setTextColor(SCREEN_WHITE" + ("" if screen.get("epaper") else ", SCREEN_BLACK") + ");",
          "  screen.setTextSize(1);", "  screen.setCursor(0, 0);", '  screen.println("Screen ready");']
    L += ["  screen.display(false);  // a full refresh the first time" if screen.get("epaper") else "  SCREEN_SHOW();",
          "  return true;", "}", ""]
    return "\n".join(L)


def _arduino_text_header(screen: dict, size: dict, header: dict, want: dict, chip: str) -> str:
    """screen.h for a character LCD on an I2C backpack (LiquidCrystal_I2C)."""
    g = lambda r: want.get(r, -1)
    return "\n".join([
        f"// Screen set up by ESP32 Flasher: {screen['name']} {size['label']}, {header['label']}.",
        "// Change the pins here (or in the app's Screen setup window) if you rewire it.",
        "#pragma once", "#include <Arduino.h>", "#include <Wire.h>", "#include <LiquidCrystal_I2C.h>", "",
        f"#define SCREEN_COLUMNS {size['w']}", f"#define SCREEN_ROWS    {size['h']}",
        f"#define SCREEN_SDA     {g('sda')}", f"#define SCREEN_SCL     {g('scl')}",
        f"#define SCREEN_ADDRESS 0x{want.get('addr', 0x27):02X}   // 0x27 or 0x3F on most backpacks", "",
        "LiquidCrystal_I2C screen(SCREEN_ADDRESS, SCREEN_COLUMNS, SCREEN_ROWS);", "",
        "// Call screenBegin() once, near the start of setup(). Returns false if the screen didn't answer.",
        "bool screenBegin() {",
        "  Wire.begin(SCREEN_SDA, SCREEN_SCL);",
        "  Wire.beginTransmission(SCREEN_ADDRESS);",
        "  if (Wire.endTransmission() != 0) {",
        '    Serial.println("Screen not found: check the wiring and the I2C address (0x27 or 0x3F).");',
        "    return false;", "  }",
        "  screen.init();", "  screen.backlight();", "  screen.clear();",
        '  screen.print("Screen ready");', "  return true;", "}", ""])


def _arduino_tft_espi_header(screen: dict, size: dict, header: dict, want: dict, chip: str) -> str:
    """screen.h for screens driven with TFT_eSPI (its pins come from the build flags in package.json)."""
    g = lambda r: want.get(r, -1)
    L = [f"// Screen set up by ESP32 Flasher: {screen['name']} {size['label']}, {header['label']}.",
         "// The pins are passed to TFT_eSPI by the app when it compiles this sketch (package.json build_flags),",
         "// so TFT_eSPI's own User_Setup.h isn't used. Change them in the app's Screen setup window.",
         "#pragma once", "#include <Arduino.h>", "#include <SPI.h>", "#include <TFT_eSPI.h>", "",
         f"#define SCREEN_WIDTH  {size['w']}", f"#define SCREEN_HEIGHT {size['h']}",
         f"#define SCREEN_SCK    {g('sck')}", f"#define SCREEN_MOSI   {g('mosi')}", f"#define SCREEN_MISO   {g('miso')}",
         f"#define SCREEN_CS     {g('cs')}", f"#define SCREEN_DC     {g('dc')}",
         f"#define SCREEN_RST    {g('rst')}   // -1 = not connected", f"#define SCREEN_BL     {g('bl')}   // -1 = not connected"]
    if header.get("touch"):
        L += [f"#define SCREEN_TOUCH_CS  {g('t_cs')}   // TFT_eSPI's own touch: screen.getTouch(&x, &y)"]
    L += ["", "#define SCREEN_WHITE TFT_WHITE", "#define SCREEN_BLACK TFT_BLACK", "#define SCREEN_SHOW()",
          "#define SCREEN_REFRESH_MS 500", "", "TFT_eSPI screen = TFT_eSPI();", "",
          "// Call screenBegin() once, near the start of setup().",
          "bool screenBegin() {",
          "  screen.init();", "  screen.setRotation(0);", "  screen.fillScreen(SCREEN_BLACK);",
          "  // colour bars, so you can see the colours are right",
          "  const uint16_t bars[] = {0xF800, 0x07E0, 0x001F, 0xFFE0, 0x07FF, 0xF81F};",
          "  for (int i = 0; i < 6; i++)",
          "    screen.fillRect(i * SCREEN_WIDTH / 6, SCREEN_HEIGHT - 20, SCREEN_WIDTH / 6 + 1, 20, bars[i]);",
          "  screen.setTextColor(SCREEN_WHITE, SCREEN_BLACK);", "  screen.setTextSize(1);",
          "  screen.setCursor(0, 0);", '  screen.println("Screen ready");', "  return true;", "}", ""]
    return "\n".join(L)


def _mp_module(screen: dict, size: dict, header: dict, want: dict, chip: str) -> tuple[str, str | None]:
    """screen.py for MicroPython, and the driver file it needs (None if the app has none for it)."""
    spi = header["bus"] == "spi"
    g = lambda r: want.get(r, -1)
    sid = screen["id"]
    driver = MP_DRIVERS.get(sid)
    if sid == "st7789" and (size["w"], size["h"]) not in MP_ST7789_SIZES:
        driver = None
    if sid in ("ssd1306", "ssd1309", "sh1106") and spi and (g("cs") < 0 or g("rst") < 0):
        driver = driver if sid == "sh1106" else None
    if sid == "pcd8544" and g("rst") < 0:
        driver = None  # the driver needs the reset pin
    L = [f"# Screen set up by ESP32 Flasher: {screen['name']} {size['label']}, {header['label']}.",
         "# Change the pins here (or in the app's Screen setup window) if you rewire it."]
    if chip == "esp8266":
        L.append("from machine import Pin, SPI" if spi else "from machine import Pin, SoftI2C as I2C")
    else:
        L.append("from machine import Pin, SPI" if spi else "from machine import Pin, I2C")
    L += ["", f"SCREEN_WIDTH = {size['w']}", f"SCREEN_HEIGHT = {size['h']}"]
    for role in [r["role"] for r in header_roles(header)]:
        L.append(f"SCREEN_{role.upper()} = {g(role) if g(role) >= 0 else None}")
    if not spi:
        L.append(f"SCREEN_ADDRESS = 0x{want.get('addr', 0x3C):02X}")
    if screen.get("text"):
        L += [f"SCREEN_COLUMNS = {size['w']}", f"SCREEN_ROWS = {size['h']}"]
    if not driver:
        L += ["", f"# The app has no MicroPython driver for this {screen['name']}: use these pin numbers in your code."]
        return "\n".join(L) + "\n", None

    def pin(role, out=True):
        return f"Pin(SCREEN_{role.upper()}{', Pin.OUT' if out else ''})" if g(role) >= 0 else "None"
    if spi:
        if chip == "esp8266":
            bus = "SPI(1, baudrate={b}{pol})"
        else:
            bus = ("SPI(1, baudrate={b}{pol}, sck=Pin(SCREEN_SCK), mosi=Pin(SCREEN_MOSI)"
                   + (", miso=Pin(SCREEN_MISO)" if g("miso") >= 0 else "") + ")")
        pol = ", polarity=1, phase=1" if sid == "st7789" else ""
        baud = {"st7789": "40_000_000", "pcd8544": "2_000_000"}.get(sid, "10_000_000")
        bus = bus.format(b=baud, pol=pol)
    else:
        bus = ("I2C(scl=Pin(SCREEN_SCL), sda=Pin(SCREEN_SDA), freq=400_000)" if chip == "esp8266" else
               "I2C(0, scl=Pin(SCREEN_SCL), sda=Pin(SCREEN_SDA), freq=400_000)")
    L += ["", "", "def get_screen():", '    """The screen, ready to draw on."""']
    if sid in ("ssd1306", "ssd1309"):
        L += ["    import ssd1306"]
        L += [f"    spi = {bus}",
              f"    return ssd1306.SSD1306_SPI(SCREEN_WIDTH, SCREEN_HEIGHT, spi, {pin('dc')}, {pin('rst')}, {pin('cs')})"
              ] if spi else [f"    i2c = {bus}",
                             "    return ssd1306.SSD1306_I2C(SCREEN_WIDTH, SCREEN_HEIGHT, i2c, addr=SCREEN_ADDRESS)"]
    elif sid == "sh1106":
        L += ["    import sh1106"]
        L += [f"    spi = {bus}",
              f"    s = sh1106.SH1106_SPI(SCREEN_WIDTH, SCREEN_HEIGHT, spi, {pin('dc')}, res={pin('rst')}, cs={pin('cs')})"
              ] if spi else [f"    i2c = {bus}",
                             f"    s = sh1106.SH1106_I2C(SCREEN_WIDTH, SCREEN_HEIGHT, i2c, res={pin('rst')}, addr=SCREEN_ADDRESS)"]
        L += ["    s.sleep(False)", "    return s"]
    elif sid == "st7789":
        L += ["    import st7789py as st7789", f"    spi = {bus}",
              f"    return st7789.ST7789(spi, SCREEN_WIDTH, SCREEN_HEIGHT, reset={pin('rst')}, dc={pin('dc')},",
              f"                         cs={pin('cs')}, backlight={pin('bl')}, rotation=0)"]
    elif sid == "sh1107":
        L += ["    import sh1107", f"    i2c = {bus}",
              f"    s = sh1107.SH1107_I2C(SCREEN_WIDTH, SCREEN_HEIGHT, i2c, res={pin('rst')}, address=SCREEN_ADDRESS)",
              "    s.sleep(False)", "    return s"]
    elif sid == "pcd8544":
        L += ["    import pcd8544_fb", f"    spi = {bus}"]
        if g("bl") >= 0:
            L += ["    Pin(SCREEN_BL, Pin.OUT, value=0)  # the backlight is on when LIGHT is low on most boards"]
        L += ["    return pcd8544_fb.PCD8544_FB(spi, Pin(SCREEN_CS), Pin(SCREEN_DC), Pin(SCREEN_RST))"]
    elif sid == "lcd_i2c":
        L += ["    from machine_i2c_lcd import I2cLcd", f"    i2c = {bus.replace('400_000', '100_000')}",
              "    lcd = I2cLcd(i2c, SCREEN_ADDRESS, SCREEN_ROWS, SCREEN_COLUMNS)", "    lcd.backlight_on()",
              "    return lcd"]
    return "\n".join(L) + "\n", driver[0][0]


MP_DEMO = {
    "mono": ["screen.fill(0)", 'screen.text("Screen ready", 0, 0, 1)', "screen.show()"],
    "text": ["screen.clear()", 'screen.putstr("Screen ready")'],
    "st7789": ["screen.fill(0)", "for i, c in enumerate((0xF800, 0x07E0, 0x001F, 0xFFE0, 0x07FF, 0xF81F)):",
               "    screen.fill_rect(i * screen.width // 6, screen.height - 20, screen.width // 6 + 1, 20, c)"],
}


def generate(screen: dict, size: dict, header: dict, want: dict, kind: str, chip: str, info: dict):
    """New files ({name: text or ("download", url)}), Arduino libraries, and edits to existing files."""
    files: dict = {}
    extra: list[dict] = []
    if kind == "sketch":
        files["screen.h"] = _arduino_header(screen, size, header, want, chip)
        a = ARDUINO[screen["id"]]
        touch = [TOUCH_LIB] if header.get("touch") and not screen.get("tft_espi") else []
        libs = a.get("base", BASE_LIBS) + a["libs"] + touch
        return files, libs, extra
    text, driver = _mp_module(screen, size, header, want, chip)
    files["screen.py"] = text
    if driver:
        for name, url in MP_DRIVERS[screen["id"]]:
            files[name] = ("download", url)
    return files, [], extra


def _insert_after_includes(text: str, line: str, kind: str) -> str:
    code = _blank_comments(text, kind)
    rx = r"^[ \t]*#[ \t]*include[^\n]*" if kind == "sketch" else r"^(?:from[ \t]+\S+[ \t]+)?import[^\n]*"
    last = None
    for m in re.finditer(rx, code, re.M):
        last = m
    pos = last.end() if last else 0
    if pos:
        return text[:pos] + "\n" + line + text[pos:]
    return line + "\n" + text


def apply(folder: Path, kind: str, setup: dict, chip: str, fetch=None, entry: str | None = None) -> dict:
    """Make the planned changes. fetch(url) -> bytes downloads MicroPython drivers."""
    folder = Path(folder)
    p = plan(folder, kind, setup, chip)
    if p["mode"] == "options" or not p["ok"]:
        return p
    done: list[str] = []
    if p["mode"] == "tft_espi":
        meta_file = folder / "package.json"
        meta = json.loads(meta_file.read_text("utf-8")) if meta_file.exists() else {}
        meta["build_flags"] = p["build_flags"]
        meta_file.write_text(json.dumps(meta, indent=2, ensure_ascii=False), "utf-8")
        done.append("package.json: TFT_eSPI pins")
        p["done"] = done
        return p
    by_file: dict[str, list[dict]] = {}
    for c in p["changes"]:
        by_file.setdefault(c["file"], []).append(c)
    for rel, cs in by_file.items():
        f = folder / rel
        text = f.read_text("utf-8")
        for c in sorted(cs, key=lambda c: c["start"], reverse=True):
            if text[c["start"]:c["end"]] != c["old"]:
                raise ValueError(f"{rel} changed while the screen setup was open. Check it again.")
            text = text[:c["start"]] + c["new"] + text[c["end"]:]
        f.write_text(text, "utf-8")
        done.append(f"{rel}: {len(cs)} line{'s' if len(cs) != 1 else ''}")
    if p["mode"] == "generate":
        for name, content in p["files"].items():
            if isinstance(content, tuple):
                if fetch is None:
                    raise ValueError("Downloading the screen driver needs the internet.")
                data = fetch(content[1])
                if not data or b"class " not in data:
                    raise ValueError(f"Couldn't download the screen driver {name}.")
                (folder / name).write_bytes(data)
            else:
                (folder / name).write_text(content, "utf-8")
            done.append(name)
        if kind == "sketch":
            ino = folder / f"{folder.name}.ino"
            if not ino.exists():
                ino = next(iter(sorted(folder.glob("*.ino"))), None)
            if ino:
                text = ino.read_text("utf-8")
                if not re.search(r'#\s*include\s*"screen\.h"', text):
                    text = _insert_after_includes(text, '#include "screen.h"  // added by ESP32 Flasher', "sketch")
                if "screenBegin()" not in text:
                    m = re.search(r"\bvoid\s+setup\s*\(\s*(?:void)?\s*\)\s*\{[^\n]*\n", text)
                    if m:
                        ser = re.search(r"Serial\.begin\([^)]*\)\s*;[^\n]*\n", text[m.end():m.end() + 2000])
                        at = m.end() + (ser.end() if ser else 0)
                        text = text[:at] + "  screenBegin();  // added by ESP32 Flasher\n" + text[at:]
                ino.write_text(text, "utf-8")
                done.append(f"{ino.name}: starts the screen")
            meta_file = folder / "package.json"
            meta = json.loads(meta_file.read_text("utf-8")) if meta_file.exists() else {}
            libs = list(meta.get("libraries", []))
            for lib in p["arduino_libs"]:
                if lib not in libs:
                    libs.append(lib)
            meta["libraries"] = libs
            if p.get("build_flags"):
                meta["build_flags"] = p["build_flags"]
            else:
                meta.pop("build_flags", None)
            meta_file.write_text(json.dumps(meta, indent=2, ensure_ascii=False), "utf-8")
        elif any(isinstance(v, tuple) for v in p["files"].values()):
            main = folder / (entry or "main.py")
            if main.exists():
                text = main.read_text("utf-8")
                if not re.search(r"^\s*from\s+screen\s+import", text, re.M):
                    sid = setup["screen"]
                    demo = MP_DEMO[_demo_kind(sid)]
                    block = "\n".join(["from screen import get_screen  # added by ESP32 Flasher",
                                       "screen = get_screen()", *demo])
                    text = _insert_after_includes(text, block, "python")
                    main.write_text(text, "utf-8")
                    done.append(f"{main.name}: starts the screen")
    p["done"] = done
    return p


TEST_SKETCH = """// Screen test - made by ESP32 Flasher. screen.h has the pins; edit there if you rewire.
#include "screen.h"

void setup() {
  Serial.begin(115200);
  screenBegin();
}

void loop() {
  screen.fillRect(0, 16, SCREEN_WIDTH, 10, SCREEN_BLACK);
  screen.setCursor(0, 16);
  screen.print("Uptime ");
  screen.print(millis() / 1000);
  screen.print(" s");
  SCREEN_SHOW();
  delay(SCREEN_REFRESH_MS);
}
"""

def _demo_kind(sid: str) -> str:
    return "st7789" if sid == "st7789" else "text" if SCREEN_BY_ID[sid].get("text") else "mono"


TEST_SKETCH_TEXT = """// Screen test - made by ESP32 Flasher. screen.h has the pins; edit there if you rewire.
#include "screen.h"

void setup() {
  Serial.begin(115200);
  screenBegin();
}

void loop() {
  screen.setCursor(0, 1);
  screen.print("Uptime ");
  screen.print(millis() / 1000);
  screen.print(" s   ");
  delay(500);
}
"""

TEST_PY = {
    "text": """# Screen test - made by ESP32 Flasher. screen.py has the pins; edit there if you rewire.
import time
from screen import get_screen

screen = get_screen()
start = time.ticks_ms()
screen.clear()
screen.putstr("Screen ready")
while True:
    screen.move_to(0, 1)
    screen.putstr("Uptime %d s   " % (time.ticks_diff(time.ticks_ms(), start) // 1000))
    time.sleep(0.5)
""",
    "mono": """# Screen test - made by ESP32 Flasher. screen.py has the pins; edit there if you rewire.
import time
from screen import get_screen

screen = get_screen()
start = time.ticks_ms()
while True:
    screen.fill(0)
    screen.text("Screen ready", 0, 0, 1)
    screen.text("Uptime %d s" % (time.ticks_diff(time.ticks_ms(), start) // 1000), 0, 16, 1)
    screen.show()
    time.sleep(0.5)
""",
    "st7789": """# Screen test - made by ESP32 Flasher. screen.py has the pins; edit there if you rewire.
import time
from screen import get_screen

screen = get_screen()
colours = (0xF800, 0x07E0, 0x001F, 0xFFE0, 0x07FF, 0xF81F)
while True:
    for c in colours:
        screen.fill(c)
        time.sleep(0.5)
""",
}


def new_project(dest: Path, kind: str, setup: dict, chip: str, fetch=None) -> dict:
    """A small test project for the screen in an empty folder dest (named like the sketch)."""
    screen, size, header = _setup(setup)
    if kind != "sketch" and not mp_driver_for(setup):
        raise ValueError(f"The app has no MicroPython driver for this {screen['name']} setup, so it can't "
                         "make a test script. Use an Arduino screen test instead.")
    dest.mkdir(parents=True, exist_ok=False)
    name = f"Screen test ({screen['name']})"
    if kind == "sketch":
        (dest / f"{dest.name}.ino").write_text(TEST_SKETCH_TEXT if screen.get("text") else TEST_SKETCH, "utf-8")
        meta = {"type": "arduino", "name": name, "imported": True, "icon": "🖥️", "category": "Displays",
                "tagline": f"Shows uptime on a {screen['name']} {size['label']}"[:80],
                "description": f"Made by Screen setup for a {screen['name']} {size['label']} ({header['label']}). "
                               "screen.h holds the pins and starts the screen; copy it into your own sketches.",
                "libraries": [], "options": []}
    else:
        sid = screen["id"]
        demo = TEST_PY[_demo_kind(sid)]
        (dest / "main.py").write_text(demo, "utf-8")
        meta = {"type": "micropython", "name": name, "imported": True, "icon": "🖥️", "category": "My Python",
                "entry": "main.py", "tagline": f"Shows it's working on a {screen['name']} {size['label']}",
                "description": f"Made by Screen setup for a {screen['name']} {size['label']} ({header['label']}). "
                               "screen.py holds the pins; import get_screen from it in your own code.",
                "options": []}
    (dest / "package.json").write_text(json.dumps(meta, indent=2, ensure_ascii=False), "utf-8")
    return apply(dest, kind, setup, chip, fetch=fetch, entry="main.py")


def mp_driver_for(setup: dict, chip: str = "esp32") -> str | None:
    """The MicroPython driver file the app would add for this setup, or None."""
    screen, size, header = _setup(setup)
    return _mp_module(screen, size, header, _wanted(setup, chip), chip)[1]
