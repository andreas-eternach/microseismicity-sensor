import time
import machine
import struct
import sys

serial_write = None
try:
    import usb_cdc  # pyright: ignore[reportMissingImports]
    try:
        usb_cdc.enable(console=True, data=True)
    except TypeError:
        usb_cdc.enable()
    except Exception:
        pass

    serial_out = usb_cdc.data if usb_cdc.data is not None else usb_cdc.console
    if serial_out is not None:
        serial_write = serial_out.write
except Exception:
    serial_write = None

if serial_write is None:
    # MicroPython-Fallback: schreibt binaer auf den aktiven REPL/USB-CDC Stream.
    try:
        serial_write = sys.stdout.buffer.write
    except Exception:
        serial_write = None

# ADS1115 auf I2C0: SDA=GP0, SCL=GP1
# Die Messspannung wird als Differenz zwischen A2 und A3 gemessen.
i2c = machine.I2C(0, sda=machine.Pin(0), scl=machine.Pin(1), freq=400000)

ADS1115_ADDR = 0x48
REG_CONVERSION = 0x00
REG_CONFIG = 0x01

# PGA/Gain: höchster Gain = ±0.256V (gain=16)
PGA_256 = 0x05
# Data rate: höchst mögliche Rate = 860 SPS
DR_860 = 0x07

# Differentialmessung A2-A3, +/-0.256V, continuous conversion mode, comparator disabled.
# Die eigentliche ADC-Rate wird hier explizit im Config-Register gesetzt; sie wird nicht
# durch das Python-sleep bestimmt.
# Bitmuster: OS=1, MUX=A2-A3 (011), PGA=5 (101), MODE=0 (continuous), DR=7 (860 SPS),
# COMP_MODE=0, COMP_QUE=11 (disabled).
ADS1115_CFG = (1 << 15) | (0x03 << 12) | (PGA_256 << 9) | (DR_860 << 5) | 0x03
FSR_VOLT = 0.256
LSB_PER_VOLT = 32768 / FSR_VOLT
FRAME_SYNC = b"\xAA\x55"


def ads1115_write_config(cfg):
    i2c.writeto_mem(ADS1115_ADDR, REG_CONFIG, bytes([(cfg >> 8) & 0xFF, cfg & 0xFF]))


def ads1115_read_raw_signed():
    raw = i2c.readfrom_mem(ADS1115_ADDR, REG_CONVERSION, 2)
    value = (raw[0] << 8) | raw[1]
    if value & 0x8000:
        value -= 0x10000
    return value


def ads1115_read_voltage():
    raw = ads1115_read_raw_signed()
    volts = raw / LSB_PER_VOLT
    return raw, volts


def write_int32_value(value):
    if serial_write is None:
        return
    serial_write(FRAME_SYNC + struct.pack("<i", value))


sensor_ok = True
try:
    ads1115_write_config(ADS1115_CFG)
    time.sleep_ms(10)
except Exception:
    sensor_ok = False

test_counter = 0
sample_interval_us = int(round(1_000_000 / 860.0))
last_sample_time_us = time.ticks_us()

while True:
    if sensor_ok:
        try:
            # Der ADS1115 arbeitet in Continuous-Mode mit ~860 SPS. Wir halten den Loop
            # auf das Intervall fest, damit der Host nicht mehr Werte als die ADC liefert
            # ausliest und die Zeitbasis nicht verfälscht.
            now_us = time.ticks_us()
            elapsed_us = time.ticks_diff(now_us, last_sample_time_us)
            if elapsed_us < sample_interval_us:
                time.sleep_us(sample_interval_us - elapsed_us)
            last_sample_time_us = time.ticks_us()

            raw, volts = ads1115_read_voltage()
            volts_mv = int(round(volts * 1000))
            #write_int32_value(volts_mv)
            write_int32_value(raw)
        except Exception:
            sensor_ok = False
    else:
        # Diagnose-Fallback: garantiert Int32-Datenstrom auch ohne ADS1115.
        write_int32_value(test_counter)
        test_counter += 1
        time.sleep_ms(5)
