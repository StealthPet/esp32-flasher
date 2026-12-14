# Python Blink - flashed by ESP32 Flasher. Edit me with Thonny!
import time
from machine import Pin

try:
    from config import LED_PIN, DELAY_MS  # written by ESP32 Flasher from the options you chose
except ImportError:
    LED_PIN, DELAY_MS = 2, 500

led = Pin(LED_PIN, Pin.OUT)
print("Python Blink: GPIO", LED_PIN, "every", DELAY_MS, "ms. Press Ctrl+C in the serial monitor to stop.")
n = 0
while True:
    led.value(not led.value())
    n += 1
    if n % 10 == 0:
        print("blinked", n // 2, "times")
    time.sleep_ms(DELAY_MS)
