# Python Climate Logger - flashed by ESP32 Flasher.
import time

import dht
from machine import Pin

try:
    from config import DHT_PIN, DHT_MODEL, EVERY_S  # written by ESP32 Flasher
except ImportError:
    DHT_PIN, DHT_MODEL, EVERY_S = 4, 22, 3

sensor = (dht.DHT11 if DHT_MODEL == 11 else dht.DHT22)(Pin(DHT_PIN))
print("DHT%d on GPIO %d, reading every %d s" % (DHT_MODEL, DHT_PIN, EVERY_S))
while True:
    try:
        sensor.measure()
        print("temperature: %.1f C   humidity: %.1f %%" % (sensor.temperature(), sensor.humidity()))
    except OSError:
        print("no reading - check the wiring and the data pin")
    time.sleep(EVERY_S)
