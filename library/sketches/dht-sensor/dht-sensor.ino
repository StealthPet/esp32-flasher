// Temperature & Humidity (DHT) - flashed by ESP32 Flasher
#include <DHT.h>
#if __has_include("options.h")
#include "options.h"
#endif
#ifndef DHT_PIN
#define DHT_PIN 4
#endif
#ifndef DHT_MODEL
#define DHT_MODEL 22
#endif

DHT dht(DHT_PIN, DHT_MODEL);

void setup() {
  Serial.begin(115200);
  dht.begin();
  Serial.printf("\nDHT%d on pin %d\n", DHT_MODEL, DHT_PIN);
}

void loop() {
  delay(2000);
  float h = dht.readHumidity();
  float t = dht.readTemperature();
  if (isnan(h) || isnan(t)) {
    Serial.println("No reading - check wiring and the sensor model setting.");
    return;
  }
  Serial.printf("Temp %.1f C (%.1f F)   Humidity %.0f %%   Feels like %.1f C\n",
                t, t * 9 / 5 + 32, h, dht.computeHeatIndex(t, h, false));
}
