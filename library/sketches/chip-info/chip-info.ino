// Chip Inspector - flashed by ESP32 Flasher
void setup() {
  Serial.begin(115200);
  delay(500);
}

void loop() {
  uint64_t mac = ESP.getEfuseMac();
  Serial.println();
  Serial.println("=========== CHIP INSPECTOR ===========");
  Serial.printf(" Model      : %s rev %d\n", ESP.getChipModel(), ESP.getChipRevision());
  Serial.printf(" Cores      : %d @ %lu MHz\n", ESP.getChipCores(), (unsigned long)ESP.getCpuFreqMHz());
  Serial.printf(" Flash      : %lu KB @ %lu MHz\n", (unsigned long)(ESP.getFlashChipSize() / 1024), (unsigned long)(ESP.getFlashChipSpeed() / 1000000));
  Serial.printf(" PSRAM      : %lu KB (free %lu KB)\n", (unsigned long)(ESP.getPsramSize() / 1024), (unsigned long)(ESP.getFreePsram() / 1024));
  Serial.printf(" Heap       : %lu KB free of %lu KB\n", (unsigned long)(ESP.getFreeHeap() / 1024), (unsigned long)(ESP.getHeapSize() / 1024));
  Serial.printf(" Sketch     : %lu KB used, %lu KB free\n", (unsigned long)(ESP.getSketchSize() / 1024), (unsigned long)(ESP.getFreeSketchSpace() / 1024));
  Serial.printf(" MAC        : %02X:%02X:%02X:%02X:%02X:%02X\n",
                (uint8_t)(mac), (uint8_t)(mac >> 8), (uint8_t)(mac >> 16),
                (uint8_t)(mac >> 24), (uint8_t)(mac >> 32), (uint8_t)(mac >> 40));
#if SOC_TEMP_SENSOR_SUPPORTED
  Serial.printf(" Temp       : %.1f C (internal)\n", temperatureRead());
#endif
  Serial.printf(" SDK        : %s\n", ESP.getSdkVersion());
  Serial.printf(" Uptime     : %lu s\n", (unsigned long)(millis() / 1000));
  Serial.println("======================================");
  delay(5000);
}
