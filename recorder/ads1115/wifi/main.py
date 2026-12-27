import os
import time
import struct
import socket

try:
    import _thread
except ImportError:
    _thread = None

try:
    import network
except ImportError:
    network = None

try:
    import machine
except ImportError:
    machine = None

try:
    import ubinascii as binascii
except ImportError:
    import binascii

try:
    import uhashlib as hashlib
except ImportError:
    import hashlib

# -----------------------------------------------------------------------------
# ADS1115 over WiFi recorder.
# - Creates its own AP.
# - Serves web app over HTTP.
# - Streams sample packets over raw TCP and WebSocket (both TCP based).
# -----------------------------------------------------------------------------

SAMPLE_RATE_HZ = 860.0
PACKET_SAMPLES = 32
FRAME_SYNC = b"\xAA\x55"

AP_SSID = "vmd-recorder"
AP_PASSWORD = "vmd12345"

HTTP_PORT = 80
TCP_STREAM_PORT = 9000
WEBSOCKET_PATH = "/ws"
WEB_ROOT = "wifi"

ADS1115_ADDR = 0x48
REG_CONVERSION = 0x00
REG_CONFIG = 0x01
REG_LO_THRESH = 0x02
REG_HI_THRESH = 0x03

PGA_256 = 0x05
DR_860 = 0x07
ADS1115_CFG = (1 << 15) | (0x03 << 12) | (PGA_256 << 9) | (DR_860 << 5) | 0x03
ADS1115_CFG_RDY = (ADS1115_CFG & ~0x03) | (1 << 2)
ALERT_RDY_PIN = 6
RDY_WAIT_TIMEOUT_US = int((2_000_000 / SAMPLE_RATE_HZ) + 200)

_GUID = "258EAFA5-E914-47DA-95CA-C5AB0DC85B11"


def _sha1_bytes(payload):
    h = hashlib.sha1(payload)
    return h.digest() if hasattr(h, "digest") else h


def _b64encode(payload):
    if hasattr(binascii, "b2a_base64"):
        return binascii.b2a_base64(payload).strip()
    return binascii.b64encode(payload)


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


def _configure_alert_rdy(i2c):
    if machine is None:
        return None

    try:
        rdy_pin = machine.Pin(ALERT_RDY_PIN, machine.Pin.IN, machine.Pin.PULL_UP)
    except Exception:
        return None

    try:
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


def read_ads1115_raw(i2c):
    raw = i2c.readfrom_mem(ADS1115_ADDR, REG_CONVERSION, 2)
    value = (raw[0] << 8) | raw[1]
    if value & 0x8000:
        value -= 0x10000
    return value


def _quantize_to_u12(sample):
    value = int(sample)
    if value < -2048:
        value = -2048
    elif value > 2047:
        value = 2047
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


def _build_packet(samples, seq):
    packet = bytearray()
    packet.extend(FRAME_SYNC)
    packet.extend(struct.pack("<H", seq & 0xFFFF))
    packet.extend(struct.pack("<H", len(samples)))
    packet.extend(_pack_samples_u12(samples))
    return bytes(packet)


def _ws_frame_binary(payload):
    length = len(payload)
    header = bytearray([0x82])
    if length <= 125:
        header.append(length)
    elif length <= 0xFFFF:
        header.append(126)
        header.extend(struct.pack("!H", length))
    else:
        header.append(127)
        header.extend(struct.pack("!Q", length))
    return bytes(header) + payload


def _guess_content_type(path):
    if path.endswith(".html"):
        return "text/html; charset=utf-8"
    if path.endswith(".js"):
        return "application/javascript; charset=utf-8"
    if path.endswith(".css"):
        return "text/css; charset=utf-8"
    if path.endswith(".json"):
        return "application/json; charset=utf-8"
    if path.endswith(".png"):
        return "image/png"
    if path.endswith(".ico"):
        return "image/x-icon"
    return "application/octet-stream"


def _safe_join_web_path(request_path):
    path = request_path.split("?", 1)[0]
    if path == "/":
        path = "/index.html"
    path = path.replace("\\", "/")
    while "//" in path:
        path = path.replace("//", "/")
    if ".." in path:
        return None
    return WEB_ROOT + path


def _socket_send_all(sock, payload):
    sent = 0
    total = len(payload)
    while sent < total:
        n = sock.send(payload[sent:])
        if n <= 0:
            raise OSError("socket send failed")
        sent += n


class WifiStreamServer:
    def __init__(self):
        self.ap = None
        self.http_sock = None
        self.tcp_sock = None
        self.tcp_clients = []
        self.ws_clients = []

    def start(self):
        self._start_ap()
        self.http_sock = self._make_listen_socket(HTTP_PORT)
        self.tcp_sock = self._make_listen_socket(TCP_STREAM_PORT)

        ip = self.ap.ifconfig()[0] if self.ap else "unknown"
        print("WiFi AP active:", AP_SSID, "IP:", ip)
        print("HTTP: http://{}:{}/".format(ip, HTTP_PORT))
        print("TCP stream port:", TCP_STREAM_PORT)
        print("WebSocket stream: ws://{}:{}/ws".format(ip, HTTP_PORT))

    def _start_ap(self):
        if network is None:
            raise RuntimeError("network module missing")

        ap = network.WLAN(network.AP_IF)
        ap.active(True)

        try:
            auth_wpa2 = getattr(network, "AUTH_WPA2_PSK", None)
            if auth_wpa2 is not None and len(AP_PASSWORD) >= 8:
                ap.config(essid=AP_SSID, password=AP_PASSWORD, authmode=auth_wpa2)
            else:
                ap.config(essid=AP_SSID)
        except Exception:
            ap.config(essid=AP_SSID)

        t0 = time.ticks_ms()
        while not ap.active():
            if time.ticks_diff(time.ticks_ms(), t0) > 3000:
                break
            time.sleep_ms(20)

        self.ap = ap

    def _make_listen_socket(self, port):
        addr = socket.getaddrinfo("0.0.0.0", port)[0][-1]
        sock = socket.socket()
        sock.setsockopt(socket.SOL_SOCKET, socket.SO_REUSEADDR, 1)
        sock.bind(addr)
        sock.listen(4)
        sock.setblocking(False)
        return sock

    def poll(self):
        self._accept_tcp_clients()
        self._accept_http_clients()

    def _accept_tcp_clients(self):
        while True:
            try:
                client, addr = self.tcp_sock.accept()
            except OSError:
                break
            client.setblocking(False)
            self.tcp_clients.append(client)
            print("TCP client connected:", addr)

    def _accept_http_clients(self):
        while True:
            try:
                client, _addr = self.http_sock.accept()
            except OSError:
                break
            self._handle_http_client(client)

    def _handle_http_client(self, client):
        try:
            client.settimeout(1)
            request = client.recv(2048)
            if not request:
                client.close()
                return

            header_end = request.find(b"\r\n\r\n")
            if header_end < 0:
                client.close()
                return

            header_text = request[:header_end].decode("latin-1")
            lines = header_text.split("\r\n")
            request_line = lines[0]
            parts = request_line.split(" ")
            if len(parts) < 2:
                client.close()
                return

            method = parts[0]
            path = parts[1]
            headers = {}
            for line in lines[1:]:
                if ":" not in line:
                    continue
                k, v = line.split(":", 1)
                headers[k.strip().lower()] = v.strip()

            if method == "GET" and path == WEBSOCKET_PATH and headers.get("upgrade", "").lower() == "websocket":
                self._upgrade_websocket(client, headers)
                return

            if method != "GET":
                self._send_http(client, 405, "text/plain; charset=utf-8", b"Method Not Allowed")
                client.close()
                return

            file_path = _safe_join_web_path(path)
            if not file_path:
                self._send_http(client, 400, "text/plain; charset=utf-8", b"Bad Request")
                client.close()
                return

            try:
                with open(file_path, "rb") as f:
                    body = f.read()
            except OSError:
                self._send_http(client, 404, "text/plain; charset=utf-8", b"Not Found")
                client.close()
                return

            self._send_http(client, 200, _guess_content_type(file_path), body)
            client.close()
        except Exception:
            try:
                client.close()
            except Exception:
                pass

    def _send_http(self, client, status_code, content_type, body):
        status_text = {
            200: "OK",
            400: "Bad Request",
            404: "Not Found",
            405: "Method Not Allowed",
            500: "Internal Server Error",
        }.get(status_code, "OK")

        header = (
            "HTTP/1.1 {} {}\r\n"
            "Content-Type: {}\r\n"
            "Content-Length: {}\r\n"
            "Connection: close\r\n"
            "\r\n"
        ).format(status_code, status_text, content_type, len(body)).encode("utf-8")

        _socket_send_all(client, header)
        if body:
            _socket_send_all(client, body)

    def _upgrade_websocket(self, client, headers):
        key = headers.get("sec-websocket-key")
        if not key:
            self._send_http(client, 400, "text/plain; charset=utf-8", b"Missing Sec-WebSocket-Key")
            client.close()
            return

        accept_src = (key + _GUID).encode("utf-8")
        accept = _b64encode(_sha1_bytes(accept_src)).decode("ascii")

        response = (
            "HTTP/1.1 101 Switching Protocols\r\n"
            "Upgrade: websocket\r\n"
            "Connection: Upgrade\r\n"
            "Sec-WebSocket-Accept: {}\r\n"
            "\r\n"
        ).format(accept).encode("utf-8")

        _socket_send_all(client, response)
        client.setblocking(False)
        self.ws_clients.append(client)
        print("WebSocket client connected")

    def broadcast_packet(self, packet):
        if self.tcp_clients:
            dead = []
            for idx, client in enumerate(self.tcp_clients):
                try:
                    _socket_send_all(client, packet)
                except Exception:
                    dead.append(idx)
            for idx in reversed(dead):
                self._close_client(self.tcp_clients.pop(idx))

        if self.ws_clients:
            frame = _ws_frame_binary(packet)
            dead = []
            for idx, client in enumerate(self.ws_clients):
                try:
                    _socket_send_all(client, frame)
                except Exception:
                    dead.append(idx)
            for idx in reversed(dead):
                self._close_client(self.ws_clients.pop(idx))

    def _close_client(self, client):
        try:
            client.close()
        except Exception:
            pass


def main():
    i2c, rdy_pin = setup_ads1115()
    if i2c is None:
        print("ADS1115 not detected; using test mode.")
        i2c = None
        rdy_pin = None
    elif rdy_pin is None:
        print("ADS1115 ALERT/RDY not active; falling back to sleep-based sampling.")
    else:
        print("ADS1115 ALERT/RDY active on GP{}".format(ALERT_RDY_PIN))

    server = WifiStreamServer()
    server.start()

    sample_buffer = []
    seq = 0
    sample_interval_us = int(round(1_000_000 / SAMPLE_RATE_HZ))
    last_sample_time_us = time.ticks_us()
    loop_count = 0
    missed_rdy = 0

    while True:
        server.poll()

        if i2c is not None:
            if rdy_pin is not None:
                if not wait_ads1115_ready(rdy_pin):
                    missed_rdy += 1
                    now_us = time.ticks_us()
                    elapsed = time.ticks_diff(now_us, last_sample_time_us)
                    if elapsed < sample_interval_us:
                        time.sleep_us(sample_interval_us - elapsed)
                last_sample_time_us = time.ticks_us()
            else:
                now_us = time.ticks_us()
                elapsed = time.ticks_diff(now_us, last_sample_time_us)
                if elapsed < sample_interval_us:
                    time.sleep_us(sample_interval_us - elapsed)
                last_sample_time_us = time.ticks_us()

            raw = read_ads1115_raw(i2c)
            sample_buffer.append(raw)
        else:
            sample_buffer.append(loop_count)
            loop_count += 1
            time.sleep_us(sample_interval_us)

        if len(sample_buffer) >= PACKET_SAMPLES:
            chunk = sample_buffer[:PACKET_SAMPLES]
            del sample_buffer[:PACKET_SAMPLES]
            packet = _build_packet(chunk, seq)
            seq = (seq + 1) & 0xFFFF
            server.broadcast_packet(packet)

        if missed_rdy >= 32:
            print("ALERT/RDY wait timeouts:", missed_rdy)
            missed_rdy = 0


if __name__ == "__main__":
    main()
