import time
import machine
import struct
import sys

# Pinbelegung (anpassen falls deine Verdrahtung abweicht):
#   ADS1256 SCLK  -> GP2   (PIN_SCK)
#   ADS1256 DIN   -> GP3   (PIN_MOSI)
#   ADS1256 DOUT  -> GP4   (PIN_MISO)
#   ADS1256 CS    -> GP5   (PIN_CS)
#   ADS1256 DRDY  -> GP6   (PIN_DRDY)
#   ADS1256 RESET -> GP7   (PIN_RST, am Modul als PDWN beschriftet)
#
# Spannungsversorgung / Stabilisierung (Modul mit AMS1117 fuer DVDD 3,3 V):
#
#   Pico VBUS (5 V, verrauscht)
#       |
#       +--[ Ferritperle oder 10 Ohm ]--+------------+------------+---> Modul 5V
#                                       |            |            |
#                                    100 uF        10 uF       100 nF
#                                       |            |            |
#   Pico GND ---------------------------+------------+------------+---> Modul GND
#
#   - Kondensatoren moeglichst nah am 5V/GND-Anschluss des Moduls.
#   - Optional statt RC-Filter: rauscharmer LDO (z. B. LP5907) zwischen VBUS und Modul.
#   - Pico-GND und Modul-GND muessen verbunden sein (gemeinsame Masse).
#   - DOUT/DRDY sind 3,3-V-Pegel (AMS1117 auf dem Modul), direkt an den Pico.
#
# Zusätzlich:
#   AIN0 wird gegen AINCOM gemessen (Single-Ended).
#   Datenausgabe erfolgt als Int32-Frames mit 20-Bit-Nutzwert.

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
    # MicroPython fallback: writes binary frames to active REPL/USB-CDC stream.
    try:
        serial_write = sys.stdout.buffer.write
    except Exception:
        serial_write = None

# -------- ADS1256 SPI setup (adjust pins if needed) --------
SPI_ID = 0
PIN_SCK = 2
PIN_MOSI = 3
PIN_MISO = 4
PIN_CS = 5
PIN_DRDY = 6
PIN_RST = 7

spi = machine.SPI(
    SPI_ID,
    baudrate=1_000_000,
    polarity=0,
    phase=1,
    bits=8,
    firstbit=machine.SPI.MSB,
    sck=machine.Pin(PIN_SCK),
    mosi=machine.Pin(PIN_MOSI),
    miso=machine.Pin(PIN_MISO),
)
cs = machine.Pin(PIN_CS, machine.Pin.OUT, value=1)
drdy = machine.Pin(PIN_DRDY, machine.Pin.IN)
rst = machine.Pin(PIN_RST, machine.Pin.OUT, value=1)

FRAME_SYNC = b"\xAA\x55"

# ADS1256 commands
CMD_WAKEUP = 0x00
CMD_RDATA = 0x01
CMD_RDATAC = 0x03
CMD_SDATAC = 0x0F
CMD_RREG = 0x10
CMD_WREG = 0x50
CMD_SELFCAL = 0xF0
CMD_SYNC = 0xFC
CMD_STANDBY = 0xFD
CMD_RESET = 0xFE

# ADS1256 registers
REG_STATUS = 0x00
REG_MUX = 0x01
REG_ADCON = 0x02
REG_DRATE = 0x03

# 2000 SPS data rate value from ADS1256 table
DRATE_2000_SPS = 0xA1

# Single-ended: AIN0 vs AINCOM
MUX_AIN0_AINCOM = 0x08

# Gain = 1 (PGA bits = 000). Keep remaining bits at common default.
ADCON_GAIN_1 = 0x20

# STATUS: MSB first, auto-cal on, input buffer off for speed/stability.
STATUS_CFG = 0x04


def cs_low():
    cs.value(0)


def cs_high():
    cs.value(1)


def spi_write(data):
    cs_low()
    spi.write(data)
    cs_high()


def wait_drdy(timeout_ms=1000):
    start = time.ticks_ms()
    while drdy.value() == 1:
        if time.ticks_diff(time.ticks_ms(), start) > timeout_ms:
            return False
    return True


def ads1256_reset():
    rst.value(0)
    time.sleep_ms(2)
    rst.value(1)
    time.sleep_ms(2)


def ads1256_send_cmd(cmd):
    cs_low()
    spi.write(bytearray([cmd]))
    cs_high()


def ads1256_write_reg(reg, value):
    cs_low()
    spi.write(bytearray([CMD_WREG | reg, 0x00, value & 0xFF]))
    cs_high()
    time.sleep_us(10)


def ads1256_read_reg(reg):
    cs_low()
    spi.write(bytearray([CMD_RREG | reg, 0x00]))
    time.sleep_us(10)
    val = spi.read(1)[0]
    cs_high()
    return val


def ads1256_init():
    ads1256_reset()

    ads1256_send_cmd(CMD_RESET)
    time.sleep_ms(5)

    ads1256_send_cmd(CMD_SDATAC)
    time.sleep_us(10)

    if not wait_drdy(1000):
        return False

    ads1256_write_reg(REG_STATUS, STATUS_CFG)
    ads1256_write_reg(REG_MUX, MUX_AIN0_AINCOM)
    ads1256_write_reg(REG_ADCON, ADCON_GAIN_1)
    ads1256_write_reg(REG_DRATE, DRATE_2000_SPS)

    ads1256_send_cmd(CMD_SELFCAL)
    if not wait_drdy(1000):
        return False

    return True


def ads1256_read_raw24():
    if not wait_drdy(1000):
        raise OSError("ADS1256 DRDY timeout")

    cs_low()
    spi.write(bytearray([CMD_RDATA]))
    time.sleep_us(10)
    raw = spi.read(3)
    cs_high()

    value = (raw[0] << 16) | (raw[1] << 8) | raw[2]
    if value & 0x800000:
        value -= 0x1000000
    return value


def raw24_to_signed20(value24):
    # Convert signed 24-bit sample to signed 20-bit by dropping 4 LSB.
    return value24 >> 4


def write_int32_value(value):
    if serial_write is None:
        return
    serial_write(FRAME_SYNC + struct.pack("<i", value))


sensor_ok = ads1256_init()

test_counter = 0

while True:
    if sensor_ok:
        try:
            raw24 = ads1256_read_raw24()
            raw20 = raw24_to_signed20(raw24)
            write_int32_value(raw20)
        except Exception:
            sensor_ok = False
    else:
        # Fallback: keep output stream alive with int32 test ramp.
        write_int32_value(test_counter)
        test_counter += 1
        time.sleep_ms(1)
