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
    dpi: int
    fmax: float
    fmin: float
    num_freqs: int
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


def build_scales_for_frequency_band(
    wavelet_name: str,
    fs_hz: float,
    fmin_hz: float,
    fmax_hz: float,
    num_freqs: int,
) -> tuple[np.ndarray, np.ndarray]:
    wavelet = pywt.ContinuousWavelet(wavelet_name)

    # Frequencies are sampled linearly to keep the y-axis visually intuitive.
    freqs = np.linspace(fmin_hz, fmax_hz, num_freqs, dtype=np.float64)

    central_freq = pywt.central_frequency(wavelet)
    scales = central_freq * fs_hz / freqs
    return scales, freqs


def create_wavelet_scalogram(
    values_display: np.ndarray,
    sample_rate_hz: float,
    output_path: Path,
    dpi: int,
    fmin_hz: float,
    fmax_hz: float,
    num_freqs: int,
    wavelet_name: str,
) -> None:
    signal = values_display.astype(np.float64)
    signal = remove_drift(signal, moving_window=257)

    scales, freqs_target = build_scales_for_frequency_band(
        wavelet_name=wavelet_name,
        fs_hz=sample_rate_hz,
        fmin_hz=fmin_hz,
        fmax_hz=fmax_hz,
        num_freqs=num_freqs,
    )

    coeffs, _ = pywt.cwt(signal, scales, wavelet_name, sampling_period=1.0 / sample_rate_hz)
    magnitude = np.abs(coeffs)

    duration_s = len(signal) / sample_rate_hz
    extent = [0.0, duration_s, fmin_hz, fmax_hz]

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

    ax.set_title(f"Wavelet Scalogram ({wavelet_name}, {fmin_hz:.1f}-{fmax_hz:.1f} Hz)")
    ax.set_xlabel("Time [s]")
    ax.set_ylabel("Frequency [Hz]")

    # Keep major y ticks readable for low-frequency analysis.
    tick_step = 10.0 if (fmax_hz - fmin_hz) > 30 else 5.0
    y_ticks = np.arange(np.ceil(fmin_hz / tick_step) * tick_step, fmax_hz + 0.1, tick_step)
    if y_ticks.size > 0:
        ax.set_yticks(y_ticks)

    cbar = fig.colorbar(im, ax=ax)
    cbar.set_label("Wavelet magnitude [0.1 mV] (log scale)")

    fig.tight_layout()
    fig.savefig(output_path)
    plt.close(fig)


def process_file(
    gz_path: Path,
    output_dir: Path,
    sample_rate_hz: float,
    dpi: int,
    fmin_hz: float,
    fmax_hz: float,
    num_freqs: int,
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
        fmin_hz=fmin_hz,
        fmax_hz=fmax_hz,
        num_freqs=num_freqs,
        wavelet_name=wavelet_name,
    )

    print(
        f"[OK] {gz_path.name} -> {out_path.name} | decoder={mode} | samples={len(values_mv)} | display_scale=x{DISPLAY_SCALE:g}"
    )


def parse_args() -> CliArgs:
    parser = argparse.ArgumentParser(
        description=(
            "Liest .bin.gz USB-Streams und erzeugt ein Wavelet-Skalogramm "
            "im Bereich 0-100 Hz."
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
        "--dpi",
        type=int,
        default=300,
        help="Bildaufloesung in DPI (default: 300)",
    )
    parser.add_argument(
        "--fmin",
        type=float,
        default=0.5,
        help="Untere Frequenzgrenze in Hz (default: 0.5)",
    )
    parser.add_argument(
        "--fmax",
        type=float,
        default=100.0,
        help="Obere Frequenzgrenze in Hz (default: 100)",
    )
    parser.add_argument(
        "--num-freqs",
        type=int,
        default=256,
        help="Anzahl berechneter Frequenzlinien fuer CWT (default: 256)",
    )
    parser.add_argument(
        "--wavelet",
        default="morl",
        help="Name des Continuous-Wavelets (default: morl)",
    )

    args = CliArgs()
    parser.parse_args(namespace=args)

    if args.fmin <= 0:
        parser.error("--fmin muss > 0 sein.")
    if args.fmax <= args.fmin:
        parser.error("--fmax muss groesser als --fmin sein.")
    if args.num_freqs < 16:
        parser.error("--num-freqs muss mindestens 16 sein.")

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
                dpi=args.dpi,
                fmin_hz=args.fmin,
                fmax_hz=args.fmax,
                num_freqs=args.num_freqs,
                wavelet_name=args.wavelet,
            )
        except Exception as exc:
            print(f"[FEHLER] {gz_path.name}: {exc}")


if __name__ == "__main__":
    main()
