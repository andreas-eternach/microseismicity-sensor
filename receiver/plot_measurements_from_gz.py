import argparse
import gzip
import struct
from pathlib import Path

import matplotlib.pyplot as plt
import numpy as np

FRAME_SYNC = b"\xAA\x55"
INT32_SIZE = 4
DISPLAY_SCALE = 10.0


class CliArgs(argparse.Namespace):
    input_glob: str
    base_dir: str
    out_dir: str
    fs: float
    dpi: int
    max_points: int
    remove_drift: bool


def decode_framed_int32(payload: bytes, sync: bytes = FRAME_SYNC) -> list[int]:
    """Decode stream with sync+int32 frames: [0xAA,0x55,<4-byte little-endian int32>]."""
    values: list[int] = []
    i = 0
    frame_size = len(sync) + INT32_SIZE
    end = len(payload)

    while i + frame_size <= end:
        pos = payload.find(sync, i)
        if pos < 0:
            break
        if pos + frame_size > end:
            break
        value = struct.unpack_from("<i", payload, pos + len(sync))[0]
        values.append(value)
        i = pos + frame_size

    return values


def decode_plain_int32(payload: bytes) -> list[int]:
    """Decode raw payload as contiguous little-endian int32 values."""
    n = len(payload) // INT32_SIZE
    if n <= 0:
        return []
    return list(struct.unpack("<" + "i" * n, payload[: n * INT32_SIZE]))


def choose_decoder(payload: bytes) -> tuple[list[int], str]:
    framed = decode_framed_int32(payload)
    if framed:
        return framed, "framed"

    plain = decode_plain_int32(payload)
    if plain:
        return plain, "plain-int32"

    return [], "none"


def remove_drift_moving_average(signal: np.ndarray, moving_window: int = 257) -> np.ndarray:
    signal = np.asarray(signal, dtype=np.float64)
    if signal.size < 3:
        return signal - np.mean(signal)

    window = max(3, min(moving_window, signal.size))
    if window % 2 == 0:
        window += 1

    trend = np.convolve(signal, np.ones(window, dtype=np.float64) / window, mode="same")
    return signal - trend


def downsample_for_plot(x: np.ndarray, y: np.ndarray, max_points: int) -> tuple[np.ndarray, np.ndarray]:
    if max_points <= 0 or len(x) <= max_points:
        return x, y

    idx = np.linspace(0, len(x) - 1, max_points, dtype=np.int64)
    return x[idx], y[idx]


def create_measurement_plot(
    values_display: np.ndarray,
    sample_rate_hz: float,
    output_path: Path,
    dpi: int,
    max_points: int,
    do_remove_drift: bool,
) -> None:
    signal = values_display.astype(np.float64)
    if do_remove_drift:
        signal = remove_drift_moving_average(signal)

    time_s = np.arange(len(signal), dtype=np.float64) / sample_rate_hz
    time_plot, signal_plot = downsample_for_plot(time_s, signal, max_points=max_points)

    fig, ax = plt.subplots(figsize=(16, 6), dpi=dpi)
    ax.plot(time_plot, signal_plot, linewidth=0.8)
    ax.set_title("Messwerte ueber Zeit")
    ax.set_xlabel("Zeit [s]")
    ax.set_ylabel("Amplitude [0.1 mV]")
    ax.grid(True, alpha=0.3)

    fig.tight_layout()
    fig.savefig(output_path)
    plt.close(fig)


def process_file(
    gz_path: Path,
    output_dir: Path,
    sample_rate_hz: float,
    dpi: int,
    max_points: int,
    do_remove_drift: bool,
) -> None:
    with gzip.open(gz_path, "rb") as f:
        payload = f.read()

    values, mode = choose_decoder(payload)
    if len(values) < 8:
        print(f"[SKIP] {gz_path.name}: zu wenige Werte ({len(values)})")
        return

    values_mv = np.asarray(values, dtype=np.float64)
    values_display = values_mv * DISPLAY_SCALE

    out_name = gz_path.with_suffix("").with_suffix("").name + "_measurement_plot.png"
    out_path = output_dir / out_name

    create_measurement_plot(
        values_display=values_display,
        sample_rate_hz=sample_rate_hz,
        output_path=out_path,
        dpi=dpi,
        max_points=max_points,
        do_remove_drift=do_remove_drift,
    )

    print(
        f"[OK] {gz_path.name} -> {out_path.name} | decoder={mode} | samples={len(values_mv)} | display_scale=x{DISPLAY_SCALE:g}"
    )


def parse_args() -> CliArgs:
    parser = argparse.ArgumentParser(
        description="Liest .bin.gz USB-Streams und erzeugt ein Zeitreihen-Diagramm der Messwerte."
    )
    parser.add_argument(
        "--input-glob",
        default="usb_data_cycle_*.bin.gz",
        help="Glob fuer Eingabedateien (default: usb_data_cycle_*.bin.gz)",
    )
    parser.add_argument(
        "--base-dir",
        default=".",
        help="Basisverzeichnis fuer Suche (default: aktuelles Verzeichnis)",
    )
    parser.add_argument(
        "--out-dir",
        default="measurement_plots",
        help="Ausgabeverzeichnis fuer PNG-Dateien",
    )
    parser.add_argument(
        "--fs",
        type=float,
        default=860.0,
        help="Abtastrate in Hz (default: 860)",
    )
    parser.add_argument(
        "--dpi",
        type=int,
        default=200,
        help="Bildaufloesung in DPI (default: 200)",
    )
    parser.add_argument(
        "--max-points",
        type=int,
        default=50000,
        help="Maximale Anzahl gezeichneter Punkte pro Datei (default: 50000)",
    )
    parser.add_argument(
        "--remove-drift",
        action="store_true",
        help="Langsame Drift/DC vor dem Plotten entfernen",
    )

    args = CliArgs()
    parser.parse_args(namespace=args)

    if args.fs <= 0:
        parser.error("--fs muss > 0 sein.")
    if args.max_points < 0:
        parser.error("--max-points darf nicht negativ sein.")

    return args


def main() -> None:
    args = parse_args()

    base_dir = Path(args.base_dir).resolve()
    out_dir = (base_dir / args.out_dir).resolve()
    out_dir.mkdir(parents=True, exist_ok=True)

    files = sorted(base_dir.glob(args.input_glob))
    if not files:
        print(f"Keine Dateien gefunden: {base_dir / args.input_glob}")
        return

    print(f"Gefundene Dateien: {len(files)}")
    print(f"Ausgabeordner: {out_dir}")

    for gz_path in files:
        try:
            process_file(
                gz_path=gz_path,
                output_dir=out_dir,
                sample_rate_hz=args.fs,
                dpi=args.dpi,
                max_points=args.max_points,
                do_remove_drift=args.remove_drift,
            )
        except Exception as exc:
            print(f"[FEHLER] {gz_path.name}: {exc}")


if __name__ == "__main__":
    main()
