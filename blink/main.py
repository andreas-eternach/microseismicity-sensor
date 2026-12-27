import time
from machine import Pin

# Onboard-LED initialisieren (GPIO 25 beim Standard-Pico, 'LED' funktioniert bei Pico & Pico W)
led = Pin("LED", Pin.OUT)

print("--- Skript gestartet. Drücke Strg+C im Terminal, um zu stoppen. ---")

while True:
    # LED einschalten
    led.value(1)
    # Text über USB-CDC senden (erscheint im VS Code Terminal)
    print("LED ist AN  | Teststring vom Pico")
    time.sleep(0.5)
    
    # LED ausschalten
    led.value(0)
    print("LED ist AUS | Teststring vom Pico")
    time.sleep(0.5)
