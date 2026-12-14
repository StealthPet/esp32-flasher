// OLED Hello (SSD1306) - flashed by ESP32 Flasher
#include <Wire.h>
#include <Adafruit_GFX.h>
#include <Adafruit_SSD1306.h>
#if __has_include("options.h")
#include "options.h"
#endif
#ifndef SDA_PIN
#define SDA_PIN -1
#endif
#ifndef SCL_PIN
#define SCL_PIN -1
#endif
#ifndef OLED_ADDR
#define OLED_ADDR 0x3C
#endif

Adafruit_SSD1306 oled(128, 64, &Wire, -1);
int x = 20, y = 30, dx = 2, dy = 1;

void setup() {
  Serial.begin(115200);
  if (SDA_PIN >= 0 && SCL_PIN >= 0) Wire.begin(SDA_PIN, SCL_PIN);
  else Wire.begin();
  if (!oled.begin(SSD1306_SWITCHCAPVCC, OLED_ADDR)) {
    Serial.println("\nOLED not found - check wiring / address (try the I2C Scanner sketch).");
    while (true) delay(1000);
  }
  Serial.println("\nOLED ready!");
}

void loop() {
  oled.clearDisplay();
  oled.setTextColor(SSD1306_WHITE);
  oled.setTextSize(1);
  oled.setCursor(0, 0);
  oled.print("ESP32 FLASHER  ");
  oled.print(millis() / 1000);
  oled.print("s");
  oled.drawLine(0, 10, 127, 10, SSD1306_WHITE);
  x += dx; y += dy;
  if (x < 4 || x > 123) dx = -dx;
  if (y < 15 || y > 59) dy = -dy;
  oled.fillCircle(x, y, 4, SSD1306_WHITE);
  oled.display();
  delay(16);
}
