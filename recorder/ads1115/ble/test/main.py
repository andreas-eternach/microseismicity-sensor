import time

try:
    import bluetooth
except ImportError:
    bluetooth = None

SERVICE_UUID_STR = "4fafc201-1fb5-459e-8fcc-c5c9cfd1bc00"
SERVICE_UUID = bluetooth.UUID(SERVICE_UUID_STR) if bluetooth else SERVICE_UUID_STR
DATA_UUID = bluetooth.UUID("4fafc202-1fb5-459e-8fcc-c5c9cfd1bc00") if bluetooth else "4fafc202-1fb5-459e-8fcc-c5c9cfd1bc00"
DEVICE_NAME = "vmd-bt-test"

# Some MicroPython builds expose IRQ constants with leading underscores
# (or not at all), so we keep numeric fallbacks for compatibility.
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

RETRY_SECONDS = 10


def _ad_structure(ad_type, payload):
    return bytes((len(payload) + 1, ad_type)) + payload


def uuid128_le_bytes(uuid_text):
    raw = bytes.fromhex(uuid_text.replace("-", ""))
    # MicroPython on Pico does not support extended slice steps like [::-1].
    out = bytearray(len(raw))
    for i in range(len(raw)):
        out[i] = raw[len(raw) - 1 - i]
    return bytes(out)


def advertising_payload(service_uuid_text):
    # Flags + 128-bit service UUID in little-endian byte order.
    flags = _ad_structure(0x01, b"\x06")
    service = _ad_structure(0x07, uuid128_le_bytes(service_uuid_text))
    return flags + service


def scan_response_payload(name):
    return _ad_structure(0x09, name.encode())


class BleInitTest:
    """Minimal low-level BLE init/advertise test."""

    def __init__(self):
        self.ble = None
        self.conn_handle = None

    def start(self):
        if bluetooth is None:
            raise RuntimeError("Bluetooth not available on this runtime.")

        self.ble = bluetooth.BLE()
        self.ble.active(True)
        self.ble.config(gap_name=DEVICE_NAME)
        self.ble.irq(self._irq)

        services = ((
            SERVICE_UUID,
            ((DATA_UUID, bluetooth.FLAG_READ | bluetooth.FLAG_NOTIFY),),
        ),)
        registered = self.ble.gatts_register_services(services)
        self.value_handle = registered[0][0]
        self.advertise()

    def stop(self):
        if self.ble is not None:
            try:
                self.ble.gap_advertise(0)
                self.ble.active(False)
            except Exception:
                pass
        self.ble = None
        self.conn_handle = None

    def advertise(self):
        self.ble.gap_advertise(
            100000,
            adv_data=advertising_payload(SERVICE_UUID_STR),
            resp_data=scan_response_payload(DEVICE_NAME),
            connectable=True,
        )

    def _irq(self, event, data):
        if event == IRQ_CENTRAL_CONNECT:
            self.conn_handle = data[0]
            print("BLE client connected")
        elif event == IRQ_CENTRAL_DISCONNECT:
            self.conn_handle = None
            print("BLE client disconnected; restart advertising")
            self.advertise()


def main():
    if bluetooth is None:
        print("Bluetooth support missing. Run this on MicroPython with BLE enabled.")
        return

    while True:
        stack = BleInitTest()
        try:
            print("Trying BLE initialization...")
            stack.start()
            print("BLE initialized. Advertising started.")

            while True:
                time.sleep_ms(500)

        except Exception as exc:
            print("BLE init/runtime error:", exc)
            stack.stop()
            print("Retrying BLE initialization in {} seconds...".format(RETRY_SECONDS))
            time.sleep(RETRY_SECONDS)


if __name__ == "__main__":
    main()
