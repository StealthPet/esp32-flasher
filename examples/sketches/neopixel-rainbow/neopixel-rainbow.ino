// NeoPixel Rainbow - flashed by ESP32 Flasher
#include <Adafruit_NeoPixel.h>
#if __has_include("options.h")
#include "options.h"
#endif
#ifndef LED_PIN
#define LED_PIN -1
#endif
#ifndef NUM_LEDS
#define NUM_LEDS 30
#endif
#ifndef BRIGHTNESS
#define BRIGHTNESS 60
#endif
#ifndef SPEED_MS
#define SPEED_MS 15
#endif

#if LED_PIN >= 0
  #define PIXEL_PIN LED_PIN
  #define PIXELS NUM_LEDS
#elif defined(PIN_RGB_LED)
  #define PIXEL_PIN PIN_RGB_LED
  #define PIXELS 1
#else
  #define PIXEL_PIN 5
  #define PIXELS NUM_LEDS
#endif

Adafruit_NeoPixel strip(PIXELS, PIXEL_PIN, NEO_GRB + NEO_KHZ800);

void setup() {
  Serial.begin(115200);
  strip.begin();
  strip.setBrightness(BRIGHTNESS);
  strip.show();
  Serial.printf("\nRainbow on pin %d with %d LED(s)\n", (int)PIXEL_PIN, (int)PIXELS);
}

void loop() {
  static uint16_t hue = 0;
  for (int i = 0; i < strip.numPixels(); i++) {
    strip.setPixelColor(i, strip.gamma32(strip.ColorHSV(hue + i * 65536L / strip.numPixels())));
  }
  strip.show();
  hue += 256;
  delay(SPEED_MS);
}
