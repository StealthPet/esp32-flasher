# Python Web Switch - flashed by ESP32 Flasher.
import socket
import time

import network
from machine import Pin

from config import WIFI_SSID, WIFI_PASSWORD, SWITCH_PIN  # written by ESP32 Flasher

pin = Pin(SWITCH_PIN, Pin.OUT, value=0)

wlan = network.WLAN(network.STA_IF)
wlan.active(True)
if not wlan.isconnected():
    print("Connecting to", WIFI_SSID, "...")
    wlan.connect(WIFI_SSID, WIFI_PASSWORD)
    for _ in range(40):
        if wlan.isconnected():
            break
        time.sleep(0.5)
if not wlan.isconnected():
    raise SystemExit("Couldn't join Wi-Fi - check the name and password, then flash again.")
ip = wlan.ifconfig()[0]
print("Open http://%s/ on your phone (same Wi-Fi)" % ip)

PAGE = """<!doctype html><meta name=viewport content="width=device-width">
<title>ESP32 switch</title><body style="font-family:sans-serif;background:#120b24;color:#fff;text-align:center">
<h1>GPIO %d is %s</h1>
<a href="/on"><button style="font-size:2em;margin:8px;padding:12px 30px">ON</button></a>
<a href="/off"><button style="font-size:2em;margin:8px;padding:12px 30px">OFF</button></a>"""

server = socket.socket()
server.setsockopt(socket.SOL_SOCKET, socket.SO_REUSEADDR, 1)
server.bind(("0.0.0.0", 80))
server.listen(2)
while True:
    conn, addr = server.accept()
    try:
        request = conn.recv(512).decode()
        path = request.split(" ")[1] if " " in request else "/"
        if path == "/on":
            pin.value(1)
        elif path == "/off":
            pin.value(0)
        print(addr[0], path)
        body = PAGE % (SWITCH_PIN, "ON" if pin.value() else "OFF")
        conn.send("HTTP/1.0 200 OK\r\nContent-Type: text/html\r\n\r\n" + body)
    except Exception as e:
        print("request failed:", e)
    finally:
        conn.close()
