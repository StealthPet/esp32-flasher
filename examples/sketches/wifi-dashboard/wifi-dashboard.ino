// Wi-Fi Dashboard - flashed by ESP32 Flasher
#include <WiFi.h>
#include <WebServer.h>
#include <ESPmDNS.h>
#if __has_include("options.h")
#include "options.h"
#endif
#ifndef WIFI_SSID
#define WIFI_SSID ""
#endif
#ifndef WIFI_PASS
#define WIFI_PASS ""
#endif
#ifndef HOSTNAME
#define HOSTNAME "esp32"
#endif
#ifndef LED_PIN
#define LED_PIN -1
#endif
#if LED_PIN >= 0
  #define DASH_LED LED_PIN
#elif defined(LED_BUILTIN)
  #define DASH_LED LED_BUILTIN
#else
  #define DASH_LED 2
#endif

WebServer server(80);
bool ledOn = false;

const char PAGE[] PROGMEM = R"HTML(<!doctype html><html><head><meta name=viewport content="width=device-width,initial-scale=1">
<title>ESP32 Dashboard</title><style>
body{margin:0;font-family:system-ui;background:#0c0817;color:#efeaff;display:grid;place-items:center;min-height:100vh}
.c{width:min(420px,92vw);padding:24px;border-radius:20px;background:#181130;box-shadow:0 0 40px #ff3df244}
h1{margin:0 0 16px;font-size:22px;background:linear-gradient(90deg,#ff3df2,#29f6ff);-webkit-background-clip:text;color:transparent}
.g{display:grid;grid-template-columns:1fr 1fr;gap:10px}.s{background:#0006;border-radius:12px;padding:10px}
.s b{display:block;font-size:20px;color:#29f6ff}.s span{font-size:11px;color:#9d93c4;text-transform:uppercase;letter-spacing:1px}
button{margin-top:16px;width:100%;padding:14px;border:0;border-radius:14px;font-size:18px;font-weight:700;color:#fff;
background:linear-gradient(120deg,#ff3df2,#ffb13b);cursor:pointer}button.off{background:#ffffff14}
</style></head><body><div class=c><h1>&#9889; ESP32 Dashboard</h1><div class=g>
<div class=s><span>Uptime</span><b id=up>-</b></div><div class=s><span>Signal</span><b id=rssi>-</b></div>
<div class=s><span>Free heap</span><b id=heap>-</b></div><div class=s><span>Chip temp</span><b id=temp>-</b></div></div>
<button id=led onclick="fetch('/led',{method:'POST'}).then(tick)">LED</button></div><script>
function tick(){fetch('/api').then(r=>r.json()).then(d=>{up.textContent=d.up+'s';rssi.textContent=d.rssi+' dBm';
heap.textContent=Math.round(d.heap/1024)+' KB';temp.textContent=d.temp===null?'n/a':d.temp.toFixed(1)+' C';
led.textContent=d.led?'LED is ON':'LED is OFF';led.className=d.led?'':'off'})}tick();setInterval(tick,2000)
</script></body></html>)HTML";

void handleApi() {
  String j = "{\"up\":" + String(millis() / 1000) + ",\"rssi\":" + String(WiFi.RSSI()) +
             ",\"heap\":" + String(ESP.getFreeHeap()) + ",\"led\":" + String(ledOn ? "true" : "false") + ",\"temp\":";
#if SOC_TEMP_SENSOR_SUPPORTED
  j += String(temperatureRead(), 1);
#else
  j += "null";
#endif
  j += "}";
  server.send(200, "application/json", j);
}

void setup() {
  Serial.begin(115200);
  pinMode(DASH_LED, OUTPUT);
  WiFi.mode(WIFI_STA);
  WiFi.setHostname(HOSTNAME);
  WiFi.begin(WIFI_SSID, WIFI_PASS);
  Serial.printf("\nConnecting to \"%s\"", WIFI_SSID);
  uint32_t start = millis();
  while (WiFi.status() != WL_CONNECTED) {
    delay(400);
    Serial.print(".");
    if (millis() - start > 30000) {
      Serial.println("\nCould not connect - check the Wi-Fi name/password and re-flash. Retrying...");
      WiFi.disconnect();
      WiFi.begin(WIFI_SSID, WIFI_PASS);
      start = millis();
    }
  }
  Serial.printf("\nConnected! Open http://%s  or  http://%s.local\n", WiFi.localIP().toString().c_str(), HOSTNAME);
  if (MDNS.begin(HOSTNAME)) MDNS.addService("http", "tcp", 80);
  server.on("/", [] { server.send_P(200, "text/html", PAGE); });
  server.on("/api", handleApi);
  server.on("/led", HTTP_POST, [] { ledOn = !ledOn; digitalWrite(DASH_LED, ledOn); server.send(200, "text/plain", "ok"); });
  server.begin();
}

void loop() {
  server.handleClient();
  static uint32_t last = 0;
  if (millis() - last > 15000) {
    last = millis();
    Serial.printf("[dashboard] http://%s  rssi %d dBm\n", WiFi.localIP().toString().c_str(), WiFi.RSSI());
  }
}
