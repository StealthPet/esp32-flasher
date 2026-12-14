// I2C Scanner - flashed by ESP32 Flasher
#include <Wire.h>
#if __has_include("options.h")
#include "options.h"
#endif
#ifndef SDA_PIN
#define SDA_PIN -1
#endif
#ifndef SCL_PIN
#define SCL_PIN -1
#endif

const char* guess(uint8_t a) {
  switch (a) {
    case 0x3C: case 0x3D: return "SSD1306/SH1106 OLED";
    case 0x27: case 0x3F: return "LCD I2C backpack";
    case 0x76: case 0x77: return "BME280/BMP280/BME680";
    case 0x68: return "MPU6050 or DS3231 RTC";
    case 0x69: return "MPU6050 (alt)";
    case 0x38: return "AHT10/AHT20";
    case 0x23: case 0x5C: return "BH1750 light sensor";
    case 0x40: return "INA219 / PCA9685 / HTU21D";
    case 0x29: return "VL53L0X / TCS34725";
    case 0x48: return "ADS1115 / TMP102";
    case 0x57: return "DS3231 EEPROM";
    case 0x20: case 0x21: case 0x22: case 0x24: case 0x25: case 0x26: return "PCF8574 / MCP23017";
    default: return "";
  }
}

void setup() {
  Serial.begin(115200);
  if (SDA_PIN >= 0 && SCL_PIN >= 0) Wire.begin(SDA_PIN, SCL_PIN);
  else Wire.begin();
}

void loop() {
  Serial.println("\nScanning I2C bus...");
  int n = 0;
  for (uint8_t a = 1; a < 127; a++) {
    Wire.beginTransmission(a);
    if (Wire.endTransmission() == 0) {
      Serial.printf("  found 0x%02X  %s\n", a, guess(a));
      n++;
    }
  }
  Serial.printf(n ? "%d device(s).\n" : "Nothing found - check SDA/SCL wiring and power.\n", n);
  delay(5000);
}
