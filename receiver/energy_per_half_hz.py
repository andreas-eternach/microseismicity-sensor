import argparse
import gzip
import math
import struct
from pathlib import Path

import numpy as np

FRAME_SYNC = b"\xAA\x55"
INT32_SIZE = 4


class CliArgs(argparse.Namespace):
    input_glob: str
    base_dir: str
    out_dir: str
    fs: float
    nfft: int
    fmax: float | None
    bin_width_hz: float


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


def best_nfft(sample_count: int, requested_nfft: int) -> int:
    if sample_count < 16:
        return 16

    max_pow2 = 2 ** int(math.floor(math.log2(sample_count)))
    nfft = min(requested_nfft, max_pow2)
    return max(16, nfft)


def compute_energy_per_half_hz(
    values: np.ndarray,
    sample_rate_hz: float,
    nfft_requested: int,
    fmax_hz: float | None = None,
    bin_width_hz: float = 0.5,
) -> tuple[np.ndarray, np.ndarray, np.ndarray]:
    signal = np.asarray(values, dtype=np.float64)
    if signal.size < 2:
        raise ValueError("Zu wenige Werte für die Energierechnung.")

    signal = signal - np.mean(signal)
    nfft = best_nfft(signal.size, nfft_requested)
    if signal.size < nfft:
        padded = np.zeros(nfft, dtype=np.float64)
        padded[: signal.size] = signal
        signal = padded
    else:
        signal = signal[:nfft]

    window = np.hanning(signal.size)
    spectrum = np.fft.rfft(signal * window) / signal.size
    power = np.abs(spectrum) ** 2
    freqs = np.fft.rfftfreq(signal.size, d=1.0 / sample_rate_hz)

    if fmax_hz is None:
        fmax_hz = float(freqs[-1])
    if fmax_hz <= 0:
        raise ValueError("fmax muss größer als 0 sein.")

    edges = np.arange(0.0, fmax_hz + bin_width_hz, bin_width_hz, dtype=np.float64)
    if edges[-1] < fmax_hz:
        edges = np.append(edges, float(fmax_hz))

    band_energies = []
    band_starts = []
    band_ends = []

    for start, end in zip(edges[:-1], edges[1:]):
        mask = (freqs >= start) & (freqs < end)
        if not np.any(mask):
            continue
        band_energies.append(float(np.sum(power[mask])))
        band_starts.append(float(start))
        band_ends.append(float(end))

    return np.asarray(band_starts), np.asarray(band_ends), np.asarray(band_energies)


def process_file(
    gz_path: Path,
    output_dir: Path,
    sample_rate_hz: float,
    nfft_requested: int,
    fmax_hz: float | None,
    bin_width_hz: float,
) -> None:
    with gzip.open(gz_path, "rb") as f:
        payload = f.read()

    values, mode = choose_decoder(payload)
    if len(values) < 32:
        print(f"[SKIP] {gz_path.name}: zu wenige Werte ({len(values)})")
        return

    values_mv = np.asarray(values, dtype=np.float64)
    starts, ends, energies = compute_energy_per_half_hz(
        values=values_mv,
        sample_rate_hz=sample_rate_hz,
        nfft_requested=nfft_requested,
        fmax_hz=fmax_hz,
        bin_width_hz=bin_width_hz,
    )

    out_name = gz_path.with_suffix("").with_suffix("").name + "_energy_0.5hz.csv"
    out_path = output_dir / out_name

    with out_path.open("w", encoding="utf-8") as fh:
        fh.write("freq_start_hz,freq_end_hz,energy\n")
        for start, end, energy in zip(starts, ends, energies):
            fh.write(f"{start:.1f},{end:.1f},{energy:.12g}\n")

    print(
        f"[OK] {gz_path.name} -> {out_path.name} | decoder={mode} | samples={len(values_mv)} | bins={len(starts)}"
    )


def parse_args() -> CliArgs:
    parser = argparse.ArgumentParser(
        description="Liest .bin.gz USB-Streams und erzeugt pro Datei eine Energie-Zusammenfassung in 0,5-Hz-Bändern."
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
        default="energy",
        help="Ausgabeverzeichnis fuer CSV-Dateien",
    )
    parser.add_argument(
        "--fs",
        type=float,
        default=860.0,
        help="Abtastrate in Hz (default: 860)",
    )
    parser.add_argument(
        "--nfft",
        type=int,
        default=4096,
        help="FFT-Fenstergroesse (default: 4096)",
    )
    parser.add_argument(
        "--fmax",
        type=float,
        default=None,
        help="Optional: obere Frequenzgrenze in Hz",
    )
    parser.add_argument(
        "--bin-width-hz",
        type=float,
        default=0.5,
        help="Bandbreite pro Energiewert in Hz (default: 0.5)",
    )
    args = CliArgs()
    parser.parse_args(namespace=args)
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
                nfft_requested=args.nfft,
                fmax_hz=args.fmax,
                bin_width_hz=args.bin_width_hz,
            )
        except Exception as exc:
            print(f"[FEHLER] {gz_path.name}: {exc}")


if __name__ == "__main__":
    main()
