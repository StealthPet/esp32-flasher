// Wi-Fi Scanner - flashed by ESP32 Flasher
#include <WiFi.h>

const char* bars(int rssi) {
  if (rssi > -55) return "[####]";
  if (rssi > -67) return "[### ]";
  if (rssi > -78) return "[##  ]";
  return "[#   ]";
}

const char* security(wifi_auth_mode_t m) {
  switch (m) {
    case WIFI_AUTH_OPEN: return "open";
    case WIFI_AUTH_WEP: return "WEP";
    case WIFI_AUTH_WPA_PSK: return "WPA";
    case WIFI_AUTH_WPA2_PSK: return "WPA2";
    case WIFI_AUTH_WPA_WPA2_PSK: return "WPA/WPA2";
    case WIFI_AUTH_WPA2_ENTERPRISE: return "WPA2-ENT";
    case WIFI_AUTH_WPA3_PSK: return "WPA3";
    case WIFI_AUTH_WPA2_WPA3_PSK: return "WPA2/WPA3";
    default: return "?";
  }
}

void setup() {
  Serial.begin(115200);
  WiFi.mode(WIFI_STA);
  WiFi.disconnect();
  delay(200);
}

void loop() {
  Serial.println("\nScanning...");
  int n = WiFi.scanNetworks();
  if (n <= 0) {
    Serial.println("No networks found.");
  } else {
    Serial.printf("%d networks:\n", n);
    Serial.println(" #  SIGNAL      RSSI  CH  SECURITY    NAME");
    for (int i = 0; i < n; i++) {
      Serial.printf("%2d  %s  %4d  %2d  %-10s  %s\n", i + 1, bars(WiFi.RSSI(i)), (int)WiFi.RSSI(i),
                    (int)WiFi.channel(i), security(WiFi.encryptionType(i)),
                    WiFi.SSID(i).length() ? WiFi.SSID(i).c_str() : "(hidden)");
    }
  }
  WiFi.scanDelete();
  delay(10000);
}
