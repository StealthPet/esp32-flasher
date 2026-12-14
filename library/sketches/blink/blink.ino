// Blink - flashed by ESP32 Flasher
#if __has_include("options.h")
#include "options.h"
#endif
#ifndef LED_PIN
#define LED_PIN -1
#endif
#ifndef BLINK_MS
#define BLINK_MS 500
#endif

#if LED_PIN >= 0
  #define BLINK_PIN LED_PIN
#elif defined(LED_BUILTIN)
  #define BLINK_PIN LED_BUILTIN
#else
  #define BLINK_PIN 2
#endif

void setup() {
  Serial.begin(115200);
  pinMode(BLINK_PIN, OUTPUT);
  Serial.printf("\nBlink running on pin %d every %d ms\n", (int)BLINK_PIN, BLINK_MS);
}

void loop() {
  static uint32_t beats = 0;
  digitalWrite(BLINK_PIN, HIGH);
  delay(BLINK_MS);
  digitalWrite(BLINK_PIN, LOW);
  delay(BLINK_MS);
  Serial.printf("blink #%lu\n", (unsigned long)++beats);
}
