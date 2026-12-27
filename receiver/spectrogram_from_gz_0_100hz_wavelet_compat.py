import argparse
import gzip
import struct
from pathlib import Path

import matplotlib.colors as mcolors
import matplotlib.pyplot as plt
import numpy as np

try:
    import pywt
except ImportError:  # pragma: no cover
    pywt = None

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
    wavelet: str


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


def derive_num_freqs_from_nfft(nfft: int) -> int:
    """Compatibility mapping from FFT size to a practical CWT frequency grid size."""
    mapped = max(64, nfft // 16)
    return min(mapped, 1024)


def build_scales(wavelet_name: str, fs_hz: float, fmin_hz: float, fmax_hz: float, num_freqs: int) -> np.ndarray:
    wavelet = pywt.ContinuousWavelet(wavelet_name)
    freqs = np.linspace(fmin_hz, fmax_hz, num_freqs, dtype=np.float64)
    central_freq = pywt.central_frequency(wavelet)
    return central_freq * fs_hz / freqs


def create_wavelet_scalogram(
    values_display: np.ndarray,
    sample_rate_hz: float,
    output_path: Path,
    dpi: int,
    fmax_hz: float | None,
    wavelet_name: str,
    nfft_requested: int,
) -> None:
    signal = values_display.astype(np.float64)
    signal = remove_drift(signal, moving_window=257)

    nyquist = sample_rate_hz / 2.0
    effective_fmax = min(fmax_hz if fmax_hz is not None else 100.0, nyquist)
    fmin_hz = 0.5
    if effective_fmax <= fmin_hz:
        effective_fmax = min(max(fmin_hz + 0.5, 1.0), nyquist)

    num_freqs = derive_num_freqs_from_nfft(nfft_requested)
    scales = build_scales(
        wavelet_name=wavelet_name,
        fs_hz=sample_rate_hz,
        fmin_hz=fmin_hz,
        fmax_hz=effective_fmax,
        num_freqs=num_freqs,
    )

    coeffs, _ = pywt.cwt(signal, scales, wavelet_name, sampling_period=1.0 / sample_rate_hz)
    magnitude = np.abs(coeffs)

    duration_s = len(signal) / sample_rate_hz
    extent = [0.0, duration_s, fmin_hz, effective_fmax]

    fig, ax = plt.subplots(figsize=(16, 9), dpi=dpi)
    im = ax.imshow(
        magnitude,
        extent=extent,
        origin="lower",
        aspect="auto",
        interpolation="nearest",
        norm=mcolors.LogNorm(),
    )

    positive = magnitude[magnitude > 0]
    if positive.size > 0:
        vmin = float(np.percentile(positive, 1))
        vmax = float(np.percentile(positive, 99.5))
        if vmax <= vmin:
            vmax = float(np.max(positive))
            vmin = max(vmax / 1000.0, 1e-12)
        im.set_norm(mcolors.LogNorm(vmin=max(vmin, 1e-12), vmax=max(vmax, 1e-11)))

    ax.set_yscale("linear")
    ax.set_title(f"Low-Frequency Wavelet Scalogram (0-100 Hz, wavelet={wavelet_name})")
    ax.set_xlabel("Time [s]")
    ax.set_ylabel("Frequency [Hz]")

    cbar = fig.colorbar(im, ax=ax)
    cbar.set_label("Wavelet magnitude [0.1 mV] (log scale)")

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
    wavelet_name: str,
) -> None:
    with gzip.open(gz_path, "rb") as f:
        payload = f.read()

    values, mode = choose_decoder(payload)
    if len(values) < 32:
        print(f"[SKIP] {gz_path.name}: zu wenige Werte ({len(values)})")
        return

    values_mv = np.asarray(values, dtype=np.float64)
    values_display = values_mv * DISPLAY_SCALE
    out_name = gz_path.with_suffix("").with_suffix("").name + "_wavelet_0_100hz.png"
    out_path = output_dir / out_name

    create_wavelet_scalogram(
        values_display=values_display,
        sample_rate_hz=sample_rate_hz,
        output_path=out_path,
        dpi=dpi,
        fmax_hz=fmax_hz,
        wavelet_name=wavelet_name,
        nfft_requested=nfft_requested,
    )

    print(
        "[OK] "
        f"{gz_path.name} -> {out_path.name} | decoder={mode} | samples={len(values_mv)} "
        f"| display_scale=x{DISPLAY_SCALE:g} | nfft_compat={nfft_requested} | overlap_compat={overlap_ratio:.2f}"
    )


def parse_args() -> CliArgs:
    parser = argparse.ArgumentParser(
        description=(
            "Kompatible Wavelet-Version: liest .bin.gz USB-Streams und erzeugt "
            "ein Skalogramm im Bereich 0-100 Hz."
        )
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
        default="spectrograms_wavelet_0_100hz",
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
        help="Kompatibilitaetsparameter: steuert CWT-Frequenzaufloesung (default: 4096)",
    )
    parser.add_argument(
        "--overlap",
        type=float,
        default=0.95,
        help="Kompatibilitaetsparameter (wird fuer CWT nicht direkt verwendet)",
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
        default=100.0,
        help="Obere Frequenzgrenze in Hz (default: 100)",
    )
    parser.add_argument(
        "--wavelet",
        default="morl",
        help="Name des Continuous-Wavelets (default: morl)",
    )

    args = CliArgs()
    parser.parse_args(namespace=args)

    if args.nfft < 64:
        parser.error("--nfft muss mindestens 64 sein.")
    if not (0.0 <= args.overlap < 1.0):
        parser.error("--overlap muss im Bereich [0.0, 1.0) liegen.")
    if args.fmax is not None and args.fmax <= 0:
        parser.error("--fmax muss > 0 sein.")

    return args


def ensure_dependencies() -> None:
    if pywt is None:
        raise RuntimeError(
            "PyWavelets ist nicht installiert. Bitte installieren mit: pip install PyWavelets"
        )


def main() -> None:
    ensure_dependencies()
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
                wavelet_name=args.wavelet,
            )
        except Exception as exc:
            print(f"[FEHLER] {gz_path.name}: {exc}")


if __name__ == "__main__":
    main()
