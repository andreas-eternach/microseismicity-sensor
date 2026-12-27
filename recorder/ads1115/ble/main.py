import time
import struct

try:
    import _thread
except ImportError:  # pragma: no cover - only used on MicroPython hardware
    _thread = None

try:
    import machine
except ImportError:  # PC/CI fallback when not running on MicroPython
    machine = None

try:
    import bluetooth
except ImportError:  # pragma: no cover - only used on MicroPython hardware
    bluetooth = None

try:
    import aioble
except ImportError:  # pragma: no cover - only used on MicroPython hardware
    aioble = None

# -----------------------------------------------------------------------------
# This is a second version of the recorder script.
# It keeps the original 860 Hz ADC sampling rate, but sends the sampled values
# in small BLE GATT notifications to avoid overloading the Bluetooth stack.
# -----------------------------------------------------------------------------

SAMPLE_RATE_HZ = 860.0
PACKET_SAMPLES = 32
FRAME_SYNC = b"\xAA\x55"
TARGET_SAMPLE_COUNT = int(20 * SAMPLE_RATE_HZ)
BUNDLE_SIZE = PACKET_SAMPLES
MAX_PENDING_CHUNKS = 64

# Bluetooth GATT UUIDs - must match the browser app.
SERVICE_UUID_STR = "4fafc201-1fb5-459e-8fcc-c5c9cfd1bc00"
DATA_UUID_STR = "4fafc202-1fb5-459e-8fcc-c5c9cfd1bc00"
CTRL_UUID_STR = "4fafc203-1fb5-459e-8fcc-c5c9cfd1bc00"
SERVICE_UUID = bluetooth.UUID(SERVICE_UUID_STR) if bluetooth else SERVICE_UUID_STR
DATA_UUID = bluetooth.UUID(DATA_UUID_STR) if bluetooth else DATA_UUID_STR
CTRL_UUID = bluetooth.UUID(CTRL_UUID_STR) if bluetooth else CTRL_UUID_STR

IRQ_CENTRAL_CONNECT = (
    getattr(bluetooth, "IRQ_CENTRAL_CONNECT", None)
    if bluetooth
    else None
)
if IRQ_CENTRAL_CONNECT is None:
    IRQ_CENTRAL_CONNECT = (
        getattr(bluetooth, "_IRQ_CENTRAL_CONNECT", 1)
        if bluetooth
        else 1
    )

IRQ_CENTRAL_DISCONNECT = (
    getattr(bluetooth, "IRQ_CENTRAL_DISCONNECT", None)
    if bluetooth
    else None
)
if IRQ_CENTRAL_DISCONNECT is None:
    IRQ_CENTRAL_DISCONNECT = (
        getattr(bluetooth, "_IRQ_CENTRAL_DISCONNECT", 2)
        if bluetooth
        else 2
    )

IRQ_GATTS_WRITE = (
    getattr(bluetooth, "IRQ_GATTS_WRITE", None)
    if bluetooth
    else None
)
if IRQ_GATTS_WRITE is None:
    IRQ_GATTS_WRITE = (
        getattr(bluetooth, "_IRQ_GATTS_WRITE", 3)
        if bluetooth
        else 3
    )

# ADS1115 register config (same as original script)
ADS1115_ADDR = 0x48
REG_CONVERSION = 0x00
REG_CONFIG = 0x01
REG_LO_THRESH = 0x02
REG_HI_THRESH = 0x03
PGA_256 = 0x05
DR_860 = 0x07
MUX_AIN0_AIN1 = 0x00
MUX_AIN2_AIN3 = 0x03
ADS1115_CFG = (1 << 15) | (MUX_AIN2_AIN3 << 12) | (PGA_256 << 9) | (DR_860 << 5) | 0x03
# Enable comparator queue and latch for ALERT/RDY polling (active low, latched until conversion register read).
ADS1115_CFG_RDY = (ADS1115_CFG & ~0x03) | (1 << 2)
FSR_VOLT = 0.256
LSB_PER_VOLT = 32768 / FSR_VOLT
ALERT_RDY_PIN = 6
RDY_WAIT_TIMEOUT_US = int((2_000_000 / SAMPLE_RATE_HZ) + 200)


def _ads1115_config_for_mux(mux):
    if mux not in (MUX_AIN0_AIN1, MUX_AIN2_AIN3):
        raise ValueError("Unsupported ADS1115 differential input pair")
    return (ADS1115_CFG_RDY & ~0x7000) | (mux << 12)


def _configure_alert_rdy(i2c):
    if machine is None:
        return None

    try:
        rdy_pin = machine.Pin(ALERT_RDY_PIN, machine.Pin.IN, machine.Pin.PULL_UP)
    except Exception:
        return None

    try:
        # ADS1115 conversion-ready mode per datasheet: Lo MSB=0, Hi MSB=1.
        i2c.writeto_mem(ADS1115_ADDR, REG_LO_THRESH, b"\x00\x00")
        i2c.writeto_mem(ADS1115_ADDR, REG_HI_THRESH, b"\x80\x00")
        i2c.writeto_mem(
            ADS1115_ADDR,
            REG_CONFIG,
            bytes([(ADS1115_CFG_RDY >> 8) & 0xFF, ADS1115_CFG_RDY & 0xFF]),
        )
        return rdy_pin
    except Exception:
        return None


def wait_ads1115_ready(rdy_pin, timeout_us=RDY_WAIT_TIMEOUT_US):
    if rdy_pin is None:
        return True

    start_us = time.ticks_us()
    while rdy_pin.value() == 1:
        if time.ticks_diff(time.ticks_us(), start_us) >= timeout_us:
            return False
    return True


def setup_ads1115():
    if machine is None:
        return True, None
    i2c = machine.I2C(0, sda=machine.Pin(0), scl=machine.Pin(1), freq=400000)
    try:
        i2c.writeto_mem(ADS1115_ADDR, REG_CONFIG, bytes([(ADS1115_CFG >> 8) & 0xFF, ADS1115_CFG & 0xFF]))
        rdy_pin = _configure_alert_rdy(i2c)
        time.sleep_ms(10)
        return i2c, rdy_pin
    except Exception:
        return None, None


def read_ads1115_raw(i2c):
    raw = i2c.readfrom_mem(ADS1115_ADDR, REG_CONVERSION, 2)
    value = (raw[0] << 8) | raw[1]
    if value & 0x8000:
        value -= 0x10000
    return value


def _ad_structure(ad_type, payload):
    return bytes((len(payload) + 1, ad_type)) + payload


def _uuid128_le_bytes(uuid_obj):
    uuid_text = str(uuid_obj)
    cleaned = ""
    for ch in uuid_text:
        if ("0" <= ch <= "9") or ("a" <= ch <= "f") or ("A" <= ch <= "F"):
            cleaned += ch
    if len(cleaned) < 32:
        raise ValueError("Invalid UUID format for advertising payload")
    cleaned = cleaned[-32:]
    raw = bytes.fromhex(cleaned)
    out = bytearray(len(raw))
    for i in range(len(raw)):
        out[i] = raw[len(raw) - 1 - i]
    return bytes(out)


def _advertising_payload(service_uuid):
    # Flags + 128-bit service UUID in little-endian order for compatibility.
    flags = _ad_structure(0x01, b"\x06")
    service = _ad_structure(0x07, _uuid128_le_bytes(service_uuid))
    return flags + service


def _scan_response_payload(name):
    return _ad_structure(0x09, name.encode())


def _quantize_to_u12(sample):
    # Convert the existing signed 12-bit range directly to its 12-bit two's-complement representation.
    value = int(sample)
    if value < -2048:
        raise ValueError("Sample below -2048")
    if value > 2047:
        raise ValueError("Sample above 2047")
    return value & 0x0FFF


def _pack_samples_u12(samples):
    out = bytearray((len(samples) * 12 + 7) // 8)
    out_index = 0
    bit_buffer = 0
    bit_count = 0

    for sample in samples:
        bit_buffer |= (_quantize_to_u12(sample) & 0x0FFF) << bit_count
        bit_count += 12
        while bit_count >= 8:
            out[out_index] = bit_buffer & 0xFF
            out_index += 1
            bit_buffer >>= 8
            bit_count -= 8

    if bit_count > 0:
        out[out_index] = bit_buffer & 0xFF

    return bytes(out)


class BleChunkedStream:
    """Simple BLE GATT sender with chunked packets to avoid oversized notifications."""

    def __init__(self):
        self.ble = None
        self.service = None
        self.characteristic = None
        self.value_handle = None
        self.conn_handle = None
        self.connected = False
        self.seq = 0
        self.packet_count = 0
        self.sample_count = 0
        self.ctrl_handle = None
        self.requested_mux = None
        self.last_connect_time = 0
        self.last_disconnect_time = 0
        self.connection_lost_time = None
        self.dirty_disconnect = False

    def start(self):
        if bluetooth is None or aioble is None:
            raise RuntimeError("This script requires MicroPython with bluetooth + aioble support.")

        self.ble = bluetooth.BLE()
        self.ble.active(True)
        self.ble.irq(self._irq)

        # Create GATT service + characteristic
        self.service = aioble.Service(SERVICE_UUID)
        self.characteristic = self._create_characteristic(
            self.service,
            DATA_UUID,
            notify=True,
            read=True,
            max_len=512,
        )
        self.ctrl = self._create_characteristic(
            self.service,
            CTRL_UUID,
            read=True,
            write=True,
            max_len=64,
        )
        aioble.register_services(self.service)
        self.value_handle = self._resolve_value_handle(self.characteristic)
        self.ctrl_handle = self._resolve_value_handle(self.ctrl)
        self.advertise()

    def _create_characteristic(self, service, uuid, **kwargs):
        """Create characteristic with compatibility fallback for older aioble builds."""
        if aioble is None:
            raise RuntimeError("aioble not available")
        try:
            return aioble.Characteristic(service, uuid, **kwargs)
        except TypeError:
            kwargs.pop("max_len", None)
            return aioble.Characteristic(service, uuid, **kwargs)

    def advertise(self):
        start_adv = getattr(aioble, "start_advertising", None) if aioble is not None else None
        stop_adv = getattr(aioble, "stop_advertising", None) if aioble is not None else None

        if callable(start_adv):
            try:
                if callable(stop_adv):
                    stop_adv()
            except Exception:
                pass
            start_adv(
                name="vmd-recorder",
                services=[SERVICE_UUID],
                appearance=0x0000,
            )
            return

        # Fallback for older aioble/runtime variants without start_advertising helper.
        if self.ble is None:
            raise RuntimeError("BLE stack not initialized")
        gap_adv = getattr(self.ble, "gap_advertise", None)
        if not callable(gap_adv):
            raise RuntimeError("BLE runtime does not expose gap_advertise")

        adv_data = _advertising_payload(SERVICE_UUID_STR)
        resp_data = _scan_response_payload("vmd-recorder")

        # Try common MicroPython BLE signatures across firmware versions.
        try:
            gap_adv(100000, adv_data=adv_data, resp_data=resp_data, connectable=True)
        except TypeError:
            try:
                gap_adv(100000, adv_data=adv_data, resp_data=resp_data)
            except TypeError:
                gap_adv(100000, adv_data)

    def _resolve_value_handle(self, characteristic):
        for name in ("_value_handle", "value_handle", "_attr_handle", "handle"):
            value = getattr(characteristic, name, None)
            if isinstance(value, int):
                return value
        return None

    def _reset_ble_state(self):
        """Clean up BLE stack state after dirty disconnect."""
        # Clear cached handles and connections
        self.conn_handle = None
        self.value_handle = None
        # Try to trigger garbage collection to free BLE internal structures
        try:
            import gc
            gc.collect()
        except Exception:
            pass

    def _irq(self, event, data):
        if event == IRQ_CENTRAL_CONNECT:
            self.connected = True
            self.last_connect_time = time.ticks_ms()
            self.connection_lost_time = None
            self.dirty_disconnect = False
            if isinstance(data, tuple) and len(data) >= 1:
                self.conn_handle = data[0]
            elif isinstance(data, list) and len(data) >= 1:
                self.conn_handle = data[0]
            print("BLE: Client connected (handle={})".format(self.conn_handle))
        elif event == IRQ_CENTRAL_DISCONNECT:
            self.connected = False
            self.last_disconnect_time = time.ticks_ms()
            self.connection_lost_time = time.ticks_ms()
            old_handle = self.conn_handle
            self.conn_handle = None
            self.dirty_disconnect = True
            print("BLE: Client disconnected (was handle={})".format(old_handle))
            # Clean up BLE stack state more aggressively
            self._reset_ble_state()
            # Re-advertise immediately so a client can reconnect later without a reboot.
            try:
                self.advertise()
            except Exception as exc:
                print("BLE: Re-advertise failed:", exc)
        elif event == IRQ_GATTS_WRITE and self.ctrl_handle is not None:
            if not isinstance(data, (tuple, list)) or len(data) < 2:
                print("Invalid BLE input-pair write event:", data)
                return
            if data[1] != self.ctrl_handle:
                return

            try:
                command = bytes(self.ble.gatts_read(self.ctrl_handle))
            except Exception as exc:
                print("BLE input-pair command read failed:", exc)
                return

            if command == b"\x00":
                self.requested_mux = MUX_AIN2_AIN3
            elif command == b"\x01":
                self.requested_mux = MUX_AIN0_AIN1
            else:
                print("Invalid BLE input-pair command:", command)

    def take_requested_mux(self):
        mux = self.requested_mux
        self.requested_mux = None
        return mux

    def _build_packet(self, samples):
        packet = bytearray()
        packet.extend(FRAME_SYNC)
        packet.extend(struct.pack("<H", self.seq))
        packet.extend(struct.pack("<H", len(samples)))
        packet.extend(_pack_samples_u12(samples))
        self.seq += 1
        return bytes(packet)

    def send_samples(self, sample_list):
        if not self.connected or self.characteristic is None:
            return 0

        sent = 0
        for index in range(0, len(sample_list), PACKET_SAMPLES):
            batch = sample_list[index:index + PACKET_SAMPLES]
            packet = self._build_packet(batch)
            if not self._notify_packet(packet):
                break
            sent += 1
            self.packet_count += 1
            time.sleep_ms(2)  # short pacing so the GATT stack is not flooded

        self.sample_count += len(sample_list)
        return sent

    def _notify_packet(self, packet):
        if self.characteristic is None or self.conn_handle is None:
            return False

        # Check if connection was recently lost (dirty disconnect)
        if self.connection_lost_time is not None:
            time_since_lost = time.ticks_diff(time.ticks_ms(), self.connection_lost_time)
            if time_since_lost < 100:  # Still in recovery window
                return False

        try:
            # Newer aioble variants accept payload directly.
            self.characteristic.notify(packet)
            return True
        except Exception:
            pass

        try:
            # Some variants require (conn, payload).
            if self.conn_handle is not None:
                self.characteristic.notify(self.conn_handle, packet)
                return True
        except Exception as exc:
            # If notify fails on a "connected" handle, it might be a stale connection
            if self.dirty_disconnect:
                print("BLE: Notify failed on dirty disconnect, clearing handle")
                self.conn_handle = None
            pass

        # Final fallback to low-level BLE notification.
        if self.ble is None or self.conn_handle is None:
            return False
        gatts_notify = getattr(self.ble, "gatts_notify", None)
        if not callable(gatts_notify):
            return False

        if self.value_handle is None:
            self.value_handle = self._resolve_value_handle(self.characteristic)
        if self.value_handle is None:
            return False

        try:
            gatts_notify(self.conn_handle, self.value_handle, packet)
            return True
        except Exception as exc:
            if self.dirty_disconnect:
                print("BLE: Low-level notify failed, clearing state")
                self.conn_handle = None
                self.value_handle = None
            return False


def _sender_worker(stream, pending_chunks, queue_lock):
    """Runs on the second core and sends queued BLE chunks."""
    consecutive_failures = 0
    while True:
        chunk = None
        queue_lock.acquire()
        try:
            if pending_chunks:
                chunk = pending_chunks.pop(0)
        finally:
            queue_lock.release()

        if chunk is None:
            time.sleep_ms(1)
            # Reset failure counter during idle periods
            consecutive_failures = 0
            continue

        try:
            sent = stream.send_samples(chunk)
            if sent > 0:
                consecutive_failures = 0
            else:
                # Failed to send (likely not connected)
                consecutive_failures += 1
                time.sleep_ms(10)
        except Exception as exc:
            # Keep sender thread alive even if one notify path fails.
            consecutive_failures += 1
            if consecutive_failures <= 5:  # Only print first few errors
                print("BLE sender error:", exc)
            # Back off slightly on repeated failures
            if consecutive_failures > 10:
                time.sleep_ms(50)
            else:
                time.sleep_ms(20)


def main():
    if bluetooth is None or aioble is None:
        print("Bluetooth support missing; this script must run on a MicroPython board with BLE enabled.")
        return

    i2c, rdy_pin = setup_ads1115()
    if i2c is None:
        print("ADS1115 not detected; using test mode.")
        i2c = None
        rdy_pin = None
    elif rdy_pin is None:
        print("ADS1115 ALERT/RDY not active; falling back to sleep-based sampling.")
    else:
        print("ADS1115 ALERT/RDY active on GP{}".format(ALERT_RDY_PIN))

    stream = BleChunkedStream()
    stream.start()

    pending_chunks = []
    queue_lock = _thread.allocate_lock() if _thread else None
    dropped_chunks = 0

    if _thread and queue_lock is not None:
        _thread.start_new_thread(_sender_worker, (stream, pending_chunks, queue_lock))
        print("BLE sender worker started on second core.")
    else:
        print("No _thread support detected; BLE sending stays on foreground core.")

    print("Waiting for browser connection...")
    sample_buffer = []
    sample_interval_us = int(round(1_000_000 / SAMPLE_RATE_HZ))
    next_sample_us = time.ticks_us()
    missed_rdy = 0
    consecutive_missed = 0
    loop_count = 0
    input_mux = MUX_AIN2_AIN3
    last_ble_check_ms = time.ticks_ms()

    while True:
        # Periodically check BLE connection health
        now_ms = time.ticks_ms()
        if time.ticks_diff(now_ms, last_ble_check_ms) >= 5000:  # Every 5 seconds
            last_ble_check_ms = now_ms
            # Clear dirty disconnect flag after recovery window
            if stream.dirty_disconnect and stream.connection_lost_time is not None:
                time_since_lost = time.ticks_diff(now_ms, stream.connection_lost_time)
                if time_since_lost >= 500:  # 500ms recovery window
                    stream.dirty_disconnect = False
                    stream.connection_lost_time = None
                    if not stream.connected:
                        print("BLE: Recovery complete, ready for new connection")
        
        requested_mux = stream.take_requested_mux()
        if requested_mux is not None:
            if i2c is None:
                print("Input-pair command ignored: ADS1115 unavailable.")
            elif requested_mux != input_mux:
                config = _ads1115_config_for_mux(requested_mux)
                i2c.writeto_mem(
                    ADS1115_ADDR,
                    REG_CONFIG,
                    bytes([(config >> 8) & 0xFF, config & 0xFF]),
                )
                input_mux = requested_mux
                print(
                    "Switched ADS1115 to AIN{}-AIN{}.".format(
                        0 if input_mux == MUX_AIN0_AIN1 else 2,
                        1 if input_mux == MUX_AIN0_AIN1 else 3,
                    )
                )

        if i2c is not None:
            if rdy_pin is not None:
                if wait_ads1115_ready(rdy_pin, sample_interval_us + 200):
                    consecutive_missed = 0
                else:
                    missed_rdy += 1
                    consecutive_missed += 1
                    if consecutive_missed >= 10:
                        print("ALERT/RDY never asserts; switching to timed sampling.")
                        rdy_pin = None
            else:
                # Absolute deadlines: loop/BLE overhead doesn't accumulate into a lower rate.
                next_sample_us = time.ticks_add(next_sample_us, sample_interval_us)
                wait_us = time.ticks_diff(next_sample_us, time.ticks_us())
                if wait_us > 0:
                    time.sleep_us(wait_us)
                elif wait_us < -5 * sample_interval_us:
                    next_sample_us = time.ticks_us()

            raw = read_ads1115_raw(i2c)
            sample_buffer.append(raw)
        else:
            sample_buffer.append(loop_count)
            loop_count += 1

        if len(sample_buffer) >= PACKET_SAMPLES:
            chunk = sample_buffer[:PACKET_SAMPLES]
            del sample_buffer[:PACKET_SAMPLES]
            if queue_lock is not None:
                queue_lock.acquire()
                try:
                    if len(pending_chunks) >= MAX_PENDING_CHUNKS:
                        dropped_chunks += 1
                    else:
                        pending_chunks.append(chunk)
                finally:
                    queue_lock.release()
            else:
                # Fallback for environments without _thread support.
                stream.send_samples(chunk)

        # Optional: after 20 seconds, send a final chunk and reset to start a new cycle.
        if stream.sample_count >= TARGET_SAMPLE_COUNT:
            if sample_buffer:
                if queue_lock is not None:
                    queue_lock.acquire()
                    try:
                        if len(pending_chunks) >= MAX_PENDING_CHUNKS:
                            dropped_chunks += 1
                        else:
                            pending_chunks.append(sample_buffer[:])
                    finally:
                        queue_lock.release()
                else:
                    stream.send_samples(sample_buffer)
                sample_buffer.clear()
            if dropped_chunks:
                print("Dropped chunks due to full send queue:", dropped_chunks)
                dropped_chunks = 0
            if missed_rdy:
                print("ALERT/RDY wait timeouts:", missed_rdy)
                missed_rdy = 0
            print("20 second sample complete. Restarting collection cycle.")
            stream.sample_count = 0
            stream.packet_count = 0
            time.sleep_ms(50)


if __name__ == "__main__":
    main()
