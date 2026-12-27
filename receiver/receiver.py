import serial
from serial.tools import list_ports
import struct
import time
import gzip
import threading
import sys
import argparse
import re
from datetime import datetime
from pathlib import Path

SERIAL_PORT = 'COM3'
BAUDRATE = 115200
BYTES_PER_VALUE = 4  # int32 = 4 Bytes
FRAME_SYNC = b"\xAA\x55"
FRAME_SIZE = len(FRAME_SYNC) + BYTES_PER_VALUE
HEX_DUMP_INCOMING = False
AUTO_PROBE_PORTS = True
PROBE_SECONDS = 1.5
DATA_ROOT = Path("data")


def list_usb_cdc_ports():
    ports = list(list_ports.comports())
    if not ports:
        print("Keine seriellen Ports gefunden.")
        return []

    usb_candidates = []
    print("Verfuegbare serielle Ports:")
    for port in ports:
        description = port.description or ""
        hwid = port.hwid or ""
        manufacturer = port.manufacturer or ""
        is_usb = "USB" in description.upper() or "USB" in hwid.upper() or bool(port.vid)
        marker = "[USB-CDC?]" if is_usb else "         "
        print(f"  {marker} {port.device}: {description} | Hersteller: {manufacturer} | HWID: {hwid}")
        if is_usb:
            usb_candidates.append(port.device)

    print("\nPySerial-kompatible Portnamen (direkt fuer SERIAL_PORT):")
    if usb_candidates:
        for device in usb_candidates:
            print(f"  {device}")
        print("\nBeispiel fuer diese Datei:")
        print(f"  SERIAL_PORT = '{usb_candidates[0]}'")
    else:
        print("  Keine USB-CDC-Kandidaten erkannt.")

    return usb_candidates


def open_serial_with_fallback(configured_port, baudrate, timeout, usb_candidates):
    # Prioritaet: explizit konfigurierter Port zuerst, danach automatisch erkannte USB-Kandidaten.
    ports_to_try = []
    if configured_port:
        ports_to_try.append(configured_port)
    for candidate in usb_candidates:
        if candidate not in ports_to_try:
            ports_to_try.append(candidate)

    last_error = None
    for port in ports_to_try:
        try:
            ser = serial.Serial(port, baudrate, timeout=timeout)
            print(f"Verwende Port: {port}")
            return ser, port
        except Exception as e:
            last_error = e
            print(f"Port nicht nutzbar ({port}): {e}")

    raise RuntimeError(f"Kein passender serieller Port verfuegbar. Letzter Fehler: {last_error}")


def find_port_with_incoming_data(ports_to_try, baudrate, timeout, probe_seconds):
    for port in ports_to_try:
        try:
            with serial.Serial(port, baudrate, timeout=timeout) as probe_ser:
                start_time = time.time()
                while time.time() - start_time < probe_seconds:
                    waiting = probe_ser.in_waiting
                    if waiting > 0:
                        sample = probe_ser.read(waiting)
                        print(f"Probe: Port {port} liefert Daten ({len(sample)} Bytes).")
                        return port
                    time.sleep(0.02)
                print(f"Probe: Port {port} bleibt leer.")
        except Exception as e:
            print(f"Probe: Port {port} nicht nutzbar ({e}).")
    return None

def sanitize_filename_fragment(value):
    """Bereinigt freie Texteingaben fuer sichere Dateinamenbestandteile."""
    if not value:
        return ""
    cleaned = re.sub(r"\s+", "_", value.strip())
    cleaned = re.sub(r"[^A-Za-z0-9_.-]", "", cleaned)
    return cleaned


def save_compressed(data, cycle_num, sample_count, elapsed_seconds, measurement_description=None):
    """Hilfsfunktion, die im Hintergrund die Datei komprimiert und speichert."""
    now = datetime.now()
    target_dir = DATA_ROOT / now.strftime("%Y-%m-%d") / now.strftime("%H")
    target_dir.mkdir(parents=True, exist_ok=True)

    safe_elapsed = f"{elapsed_seconds:.3f}s".replace('.', '_')
    timestamp_str = now.strftime("%y%m%d%H%M%S")
    filename = f"usb_data_cycle_{cycle_num}_{timestamp_str}_samples_{sample_count}_time_{safe_elapsed}"

    safe_description = sanitize_filename_fragment(measurement_description)
    if safe_description:
        filename = f"{filename}_{safe_description}"

    filename = f"{filename}.bin.gz"
    file_path = target_dir / filename
    print(
        f"[Zyklus {cycle_num}] Speichere {len(data)} Bytes komprimiert "
        f"mit {sample_count} Samples und {elapsed_seconds:.3f}s in {file_path}..."
    )
    try:
        with gzip.open(file_path, 'wb', compresslevel=6) as f:
            f.write(data)
        print(f"[Zyklus {cycle_num}] Erfolgreich gespeichert: samples={sample_count}, elapsed={elapsed_seconds:.3f}s")
    except Exception as e:
        print(f"Fehler beim Speichern von Zyklus {cycle_num}: {e}")

def parse_args():
    parser = argparse.ArgumentParser(description="Binaere USB-CDC-Daten erfassen und komprimiert speichern")
    parser.add_argument(
        "--measurement-description",
        default="",
        help="Optionale Messbeschreibung als letzter Dateinamen-Bestandteil vor .bin.gz",
    )
    return parser.parse_args()


def main():
    args = parse_args()
    print("Starte binären USB-CDC Reader (10 Zyklen à 1 Minute)...")
    usb_candidates = list_usb_cdc_ports()
    print(f"Konfigurierter Port: {SERIAL_PORT}")
    value_count = 0
    decode_buffer = bytearray()

    ports_to_try = []
    if SERIAL_PORT:
        ports_to_try.append(SERIAL_PORT)
    for candidate in usb_candidates:
        if candidate not in ports_to_try:
            ports_to_try.append(candidate)

    selected_port = None
    if AUTO_PROBE_PORTS and ports_to_try:
        print(f"Starte Auto-Probe ({PROBE_SECONDS:.1f}s je Port)...")
        selected_port = find_port_with_incoming_data(ports_to_try, BAUDRATE, 0.05, PROBE_SECONDS)
        if selected_port:
            print(f"Auto-Probe hat Daten auf {selected_port} gefunden.")
        else:
            print("Auto-Probe hat auf keinem getesteten Port Daten gefunden.")
    
    try:
        preferred_port = selected_port if selected_port else SERIAL_PORT
        ser, active_port = open_serial_with_fallback(preferred_port, BAUDRATE, 0.1, usb_candidates)
        print(f"Aktiver Port: {active_port}")
    except Exception as e:
        print(f"Fehler beim Öffnen des Ports: {e}")
        sys.exit(1)

    with ser:
        for cycle in range(1, 2):  # 10 Zyklen (von 1 bis 10)
            print(f"\n--- Starte Zyklus {cycle} von 10 ---")
            
            # RAM-Puffer für diesen Zyklus initialisieren
            buffer = bytearray()
            cycle_sample_count = 0
            cycle_min_value = None
            cycle_max_value = None
            
            start_time = time.time()
            end_time = start_time + 20  # Genau 60 Sekunden Laufzeit
            
            while time.time() < end_time:
                # Versuche, verfügbare Bytes zu lesen (vermeidet Blockieren am Ende der Minute)
                if ser.in_waiting > 0:
                    # Lese maximal die im OS-Puffer wartenden Bytes
                    raw_bytes = ser.read(ser.in_waiting)
                    if HEX_DUMP_INCOMING and raw_bytes:
                        print(f"[HEX {len(raw_bytes)}B] {raw_bytes.hex(' ')}")
                    buffer.extend(raw_bytes)
                    decode_buffer.extend(raw_bytes)

                    while len(decode_buffer) >= FRAME_SIZE:
                        sync_index = decode_buffer.find(FRAME_SYNC)
                        if sync_index < 0:
                            # Keine Sync-Sequenz im Puffer: nur die letzten 1 Byte behalten,
                            # damit eine moegliche ueberlappende Sync-Sequenz erhalten bleibt.
                            del decode_buffer[:-1]
                            break

                        if sync_index > 0:
                            del decode_buffer[:sync_index]

                        if len(decode_buffer) < FRAME_SIZE:
                            break

                        value = struct.unpack('<i', decode_buffer[len(FRAME_SYNC):FRAME_SIZE])[0]
                        del decode_buffer[:FRAME_SIZE]
                        value_count += 1
                        cycle_sample_count += 1
                        if cycle_min_value is None or value < cycle_min_value:
                            cycle_min_value = value
                        if cycle_max_value is None or value > cycle_max_value:
                            cycle_max_value = value
                        if value_count % 1000 == 0:
                            print(f"[Wert {value_count}] volts_mv={value}")
                else:
                    # Kleines Schläfchen, um die CPU nicht auf 100% zu jagen, 
                    # wenn keine Daten da sind (Latenz bleibt minimal)
                    time.sleep(0.001)
            
            # Minute ist vorbei -> Daten im Hintergrund-Thread komprimieren und speichern
            # Dadurch liest die Hauptschleife sofort nahtlos den nächsten Zyklus
            elapsed_seconds = time.time() - start_time
            if cycle_sample_count > 0:
                print(
                    f"[Zyklus {cycle}] Statistik: samples={cycle_sample_count}, "
                    f"min={cycle_min_value}, max={cycle_max_value}"
                )
            else:
                print(f"[Zyklus {cycle}] Statistik: keine Samples empfangen.")

            save_thread = threading.Thread(
                target=save_compressed,
                args=(bytes(buffer), cycle, cycle_sample_count, elapsed_seconds, args.measurement_description)
            )
            save_thread.start()

    print("\nAlle 10 Zyklen erfolgreich beendet. Programm schließt sich.")

if __name__ == '__main__':
    main()
