// Bluetooth LE Scanner - flashed by ESP32 Flasher
// Works with ESP32 Arduino core 4.x (new BLE API) and 3.x (old BLEDevice API).
#include <Arduino.h>

#if defined(ESP_ARDUINO_VERSION_MAJOR) && ESP_ARDUINO_VERSION_MAJOR >= 4
// ---------- core 4.x ----------
#include <BLE.h>

void setup() {
  Serial.begin(115200);
  BTStatus status = BLE.begin("");
  if (!status) {
    Serial.printf("Bluetooth failed to start (%s)\n", status.toString());
    while (true) delay(1000);
  }
  BLEScan scan = BLE.getScan();
  scan.setActiveScan(true);
  scan.setInterval(100);
  scan.setWindow(99);
  scan.setFilterDuplicates(true);
}

void loop() {
  Serial.println("\nScanning for Bluetooth LE devices...");
  BLEScan scan = BLE.getScan();
  BLEScan::Results results = scan.startBlocking(5000);
  for (const BLEAdvertisedDevice &d : results) {
    Serial.printf("  %4d dBm  %s  %s\n", d.getRSSI(), d.getAddress().toString().c_str(),
                  d.haveName() ? d.getName().c_str() : "(no name)");
  }
  Serial.printf("Found %d device(s).\n", (int)results.size());
  delay(2000);
}

#else
// ---------- core 3.x and older ----------
#include <BLEDevice.h>
#include <BLEScan.h>
#include <BLEAdvertisedDevice.h>

int found = 0;

class Printer : public BLEAdvertisedDeviceCallbacks {
  void onResult(BLEAdvertisedDevice d) override {
    found++;
    Serial.printf("  %4d dBm  %s  %s\n", d.getRSSI(), d.getAddress().toString().c_str(),
                  d.haveName() ? d.getName().c_str() : "(no name)");
  }
};

BLEScan* scan;

void setup() {
  Serial.begin(115200);
  BLEDevice::init("");
  scan = BLEDevice::getScan();
  scan->setAdvertisedDeviceCallbacks(new Printer(), false);
  scan->setActiveScan(true);
  scan->setInterval(100);
  scan->setWindow(99);
}

void loop() {
  found = 0;
  Serial.println("\nScanning for Bluetooth LE devices...");
  scan->start(5, false);
  Serial.printf("Found %d device(s).\n", found);
  scan->clearResults();
  delay(2000);
}
#endif
