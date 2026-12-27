import argparse
import csv
import gzip
import struct
from pathlib import Path
from typing import Any, Callable

import numpy as np

FRAME_SYNC = b"\xAA\x55"
INT32_SIZE = 4
MM_PER_S_CONVERSION_FACTOR = 0.256 * 1000.0 / (32650.0 * 80.0)


class CliArgs(argparse.Namespace):
    input_glob: str
    base_dir: str
    out_csv: str
    fs: float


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


def to_mm_per_s(kb_value: float) -> float:
    return float(kb_value) * MM_PER_S_CONVERSION_FACTOR


def _find_kb_callable(module: Any) -> Callable[..., Any]:
    candidate_names = (
        "kb",
        "k_b",
        "calculate_kb",
        "calc_kb",
        "compute_kb",
        "kbf",
    )

    for name in candidate_names:
        fn = getattr(module, name, None)
        if callable(fn):
            return fn

    for name in dir(module):
        lname = name.lower()
        if "kb" not in lname:
            continue
        fn = getattr(module, name, None)
        if callable(fn):
            return fn

    raise RuntimeError(
        "In phonometry wurde keine kB-Funktion gefunden. "
        "Erwartete Namen: kb, calculate_kb, compute_kb, ..."
    )


def _extract_numeric_result(result: Any) -> float:
    if isinstance(result, (int, float, np.floating, np.integer)):
        return float(result)

    if isinstance(result, dict):
        for key in ("kb", "kB", "value", "result"):
            if key in result and isinstance(result[key], (int, float, np.floating, np.integer)):
                return float(result[key])

    for attr in ("kb", "kB", "value", "result"):
        if hasattr(result, attr):
            value = getattr(result, attr)
            if isinstance(value, (int, float, np.floating, np.integer)):
                return float(value)

    raise RuntimeError(
        "kB-Ergebnis aus phonometry konnte nicht als Zahl gelesen werden."
    )


def compute_kb_with_phonometry(values: np.ndarray, sample_rate_hz: float) -> float:
    try:
        import phonometry  # type: ignore
    except ImportError as exc:
        raise RuntimeError(
            "Das Paket 'phonometry' ist nicht installiert. "
            "Installiere es mit: pip install phonometry"
        ) from exc

    kb_fn = _find_kb_callable(phonometry)

    signal = np.asarray(values, dtype=np.float64)
    attempts: list[tuple[Any, ...]] = [
        (signal, sample_rate_hz),
        (signal,),
        (signal.tolist(), sample_rate_hz),
        (signal.tolist(),),
    ]

    last_error: Exception | None = None
    for args in attempts:
        try:
            result = kb_fn(*args)
            return _extract_numeric_result(result)
        except TypeError as exc:
            last_error = exc
            continue

    raise RuntimeError(
        "kB-Berechnung mit phonometry fehlgeschlagen. "
        f"Aufrufsignatur von '{kb_fn.__name__}' passt nicht zu den getesteten Varianten."
    ) from last_error


def process_file(gz_path: Path, sample_rate_hz: float) -> tuple[float, float, str, int, float, float]:
    with gzip.open(gz_path, "rb") as fh:
        payload = fh.read()

    values, mode = choose_decoder(payload)
    if len(values) < 8:
        raise ValueError(f"zu wenige Werte ({len(values)})")

    values_arr = np.asarray(values, dtype=np.float64)
    min_value = float(np.min(values_arr))
    max_value = float(np.max(values_arr))
    kb_value = compute_kb_with_phonometry(values_arr, sample_rate_hz=sample_rate_hz)
    kb_mm_s = to_mm_per_s(kb_value)

    return kb_value, kb_mm_s, mode, len(values), min_value, max_value


def parse_args() -> CliArgs:
    parser = argparse.ArgumentParser(
        description=(
            "Liest .bin.gz Messdateien, berechnet kB mit phonometry und "
            "rechnet den Wert nach mm/s um."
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
        "--out-csv",
        default="kb_values.csv",
        help="Name der CSV-Ausgabedatei (default: kb_values.csv)",
    )
    parser.add_argument(
        "--fs",
        type=float,
        default=860.0,
        help="Abtastrate in Hz (default: 860)",
    )

    args = CliArgs()
    parser.parse_args(namespace=args)

    if args.fs <= 0:
        parser.error("--fs muss > 0 sein.")

    return args


def main() -> None:
    args = parse_args()

    base_dir = Path(args.base_dir).resolve()
    files = sorted(base_dir.glob(args.input_glob))
    if not files:
        print(f"Keine Dateien gefunden: {base_dir / args.input_glob}")
        return

    out_csv = (base_dir / args.out_csv).resolve()

    print(f"Gefundene Dateien: {len(files)}")
    print(f"Ausgabe: {out_csv}")

    with out_csv.open("w", newline="", encoding="utf-8") as csvfile:
        writer = csv.writer(csvfile)
        writer.writerow(
            [
                "file",
                "decoder",
                "samples",
                "min_value",
                "max_value",
                "kb_raw",
                "kb_mm_per_s",
            ]
        )

        for gz_path in files:
            try:
                kb_raw, kb_mm_s, mode, sample_count, min_value, max_value = process_file(
                    gz_path=gz_path,
                    sample_rate_hz=args.fs,
                )
                writer.writerow(
                    [
                        gz_path.name,
                        mode,
                        sample_count,
                        f"{min_value:.12g}",
                        f"{max_value:.12g}",
                        f"{kb_raw:.12g}",
                        f"{kb_mm_s:.12g}",
                    ]
                )
                print(
                    f"[OK] {gz_path.name} | decoder={mode} | samples={sample_count} "
                    f"| min={min_value:.6g} | max={max_value:.6g} "
                    f"| kB={kb_raw:.6g} | mm/s={kb_mm_s:.6g}"
                )
            except Exception as exc:
                writer.writerow([gz_path.name, "error", 0, "", "", "", ""])
                print(f"[FEHLER] {gz_path.name}: {exc}")


if __name__ == "__main__":
    main()
