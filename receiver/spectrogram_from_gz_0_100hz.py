import argparse
import gzip
import math
import struct
from pathlib import Path

import matplotlib.colors as mcolors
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
    nfft: int
    overlap: float
    dpi: int
    fmax: float | None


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


def remove_drift(signal: np.ndarray, moving_window: int = 257) -> np.ndarray:
    """Remove slow drift and DC offset without distorting the actual signal content."""
    signal = np.asarray(signal, dtype=np.float64)
    if signal.size < 3:
        return signal - np.mean(signal)

    window = max(3, min(moving_window, signal.size))
    if window % 2 == 0:
        window += 1
    trend = np.convolve(signal, np.ones(window, dtype=np.float64) / window, mode="same")
    return signal - trend


def create_low_band_spectrogram(
    values_display: np.ndarray,
    sample_rate_hz: float,
    output_path: Path,
    nfft_requested: int,
    overlap_ratio: float,
    dpi: int,
    fmax_hz: float | None,
) -> None:
    signal = values_display.astype(np.float64)
    signal = remove_drift(signal, moving_window=257)

    nfft = best_nfft(len(signal), nfft_requested)
    noverlap = int(nfft * overlap_ratio)
    if noverlap >= nfft:
        noverlap = nfft - 1

    fig, ax = plt.subplots(figsize=(16, 9), dpi=dpi)
    pxx, freqs, _, im = ax.specgram(
        signal.tolist(),
        NFFT=nfft,
        Fs=sample_rate_hz,
        noverlap=noverlap,
        scale="linear",
        mode="magnitude",
    )

    if fmax_hz is not None:
        ax.set_ylim(0, min(float(fmax_hz), float(np.max(freqs)) if len(freqs) else float(fmax_hz)))
    else:
        ax.set_ylim(0, float(np.max(freqs)) if len(freqs) else sample_rate_hz / 2.0)

    ax.set_yscale("linear")
    ax.set_title("Low-Frequency Spectrogram (0-68 Hz, linear axes, log magnitude)")
    ax.set_xlabel("Time [s]")
    ax.set_ylabel("Frequency [Hz]")

    if np.size(pxx) > 0:
        positive = pxx[pxx > 0]
        if positive.size > 0:
            vmin = float(np.percentile(positive, 1))
            vmax = float(np.percentile(positive, 99.5))
            if vmax <= vmin:
                vmax = float(np.max(positive))
                vmin = max(vmax / 1000.0, 1e-12)
            im.set_norm(mcolors.LogNorm(vmin=max(vmin, 1e-12), vmax=max(vmax, 1e-11)))

    cbar = fig.colorbar(im, ax=ax)
    cbar.set_label("Magnitude [0.1 mV] (log scale)")

    fig.tight_layout()
    fig.savefig(output_path)
    plt.close(fig)


def process_file(
    gz_path: Path,
    output_dir: Path,
    sample_rate_hz: float,
    nfft_requested: int,
    overlap_ratio: float,
    dpi: int,
    fmax_hz: float | None,
) -> None:
    with gzip.open(gz_path, "rb") as f:
        payload = f.read()

    values, mode = choose_decoder(payload)
    if len(values) < 32:
        print(f"[SKIP] {gz_path.name}: zu wenige Werte ({len(values)})")
        return

    values_mv = np.asarray(values, dtype=np.float64)
    values_display = values_mv * DISPLAY_SCALE
    out_name = gz_path.with_suffix("").with_suffix("").name + "_spectrogram_0_68hz.png"
    out_path = output_dir / out_name

    create_low_band_spectrogram(
        values_display=values_display,
        sample_rate_hz=sample_rate_hz,
        output_path=out_path,
        nfft_requested=nfft_requested,
        overlap_ratio=overlap_ratio,
        dpi=dpi,
        fmax_hz=fmax_hz,
    )

    print(
        f"[OK] {gz_path.name} -> {out_path.name} | decoder={mode} | samples={len(values_mv)} | display_scale=x{DISPLAY_SCALE:g}"
    )


def parse_args() -> CliArgs:
    parser = argparse.ArgumentParser(
        description="Liest .bin.gz USB-Streams und erzeugt ein Spektrogramm nur im Bereich 0-68 Hz mit linearer Skalierung."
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
        default="spectrograms_low_0_68hz",
        help="Ausgabeverzeichnis fuer PNG-Dateien",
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
        "--overlap",
        type=float,
        default=0.95,
        help="Fensterueberlappung 0..0.99 (default: 0.95)",
    )
    parser.add_argument(
        "--dpi",
        type=int,
        default=300,
        help="Bildaufloesung in DPI (default: 300)",
    )
    parser.add_argument(
        "--fmax",
        type=float,
        default=68.0,
        help="Obere Frequenzgrenze in Hz (default: 68)",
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
                overlap_ratio=args.overlap,
                dpi=args.dpi,
                fmax_hz=args.fmax,
            )
        except Exception as exc:
            print(f"[FEHLER] {gz_path.name}: {exc}")


if __name__ == "__main__":
    main()
