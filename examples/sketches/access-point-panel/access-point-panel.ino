// Hotspot Control Panel - flashed by ESP32 Flasher
#include <WiFi.h>
#include <WebServer.h>
#if __has_include("options.h")
#include "options.h"
#endif
#ifndef AP_NAME
#define AP_NAME "ESP32-Lab"
#endif
#ifndef AP_PASS
#define AP_PASS "flashlab123"
#endif
#ifndef OUT_PIN
#define OUT_PIN -1
#endif
#if OUT_PIN >= 0
  #define SW_PIN OUT_PIN
#elif defined(LED_BUILTIN)
  #define SW_PIN LED_BUILTIN
#else
  #define SW_PIN 2
#endif

WebServer server(80);
bool on = false;

String page() {
  String s = F("<!doctype html><meta name=viewport content='width=device-width,initial-scale=1'><title>ESP32</title>"
    "<style>body{margin:0;min-height:100vh;display:grid;place-items:center;font-family:system-ui;background:#0c0817;color:#fff}"
    "a{display:block;width:220px;height:220px;border-radius:50%;line-height:220px;text-align:center;font-size:34px;font-weight:800;"
    "text-decoration:none;color:#fff;transition:.2s}.on{background:radial-gradient(#b6ff3b,#3c7d00);box-shadow:0 0 80px #b6ff3b}"
    ".off{background:#ffffff14}</style>");
  s += on ? F("<a class=on href=/toggle>ON</a>") : F("<a class=off href=/toggle>OFF</a>");
  return s;
}

void setup() {
  Serial.begin(115200);
  pinMode(SW_PIN, OUTPUT);
  const char* pass = strlen(AP_PASS) >= 8 ? AP_PASS : nullptr;
  WiFi.softAP(AP_NAME, pass);
  Serial.printf("\nHotspot \"%s\" is up (%s). Join it and open http://%s\n", AP_NAME,
                pass ? "password protected" : "open", WiFi.softAPIP().toString().c_str());
  server.on("/", [] { server.send(200, "text/html", page()); });
  server.on("/toggle", [] {
    on = !on;
    digitalWrite(SW_PIN, on);
    Serial.printf("Pin %d -> %s\n", (int)SW_PIN, on ? "ON" : "OFF");
    server.sendHeader("Location", "/");
    server.send(303);
  });
  server.begin();
}

void loop() { server.handleClient(); }
