import argparse
import csv
from pathlib import Path

import matplotlib
matplotlib.use("Agg")
import matplotlib.pyplot as plt


def parse_args() -> argparse.Namespace:
    parser = argparse.ArgumentParser(
        description="Plottet Energie pro 0,5 Hz aus einer CSV-Datei."
    )
    parser.add_argument("--csv", type=str, required=True, help="Pfad zur CSV-Datei")
    parser.add_argument(
        "--out",
        type=str,
        default=None,
        help="Optionaler Ausgabepfad für das PNG. Standard: gleiche Datei mit .png-Endung",
    )
    parser.add_argument(
        "--title",
        type=str,
        default="Energie pro 0,5 Hz",
        help="Titel für das Diagramm",
    )
    parser.add_argument(
        "--log-y",
        action="store_true",
        help="logarithmische y-Achse für bessere Sichtbarkeit",
    )
    return parser.parse_args()


def main() -> None:
    args = parse_args()
    csv_path = Path(args.csv).resolve()
    if not csv_path.exists():
        raise FileNotFoundError(f"CSV nicht gefunden: {csv_path}")

    with csv_path.open("r", newline="", encoding="utf-8") as fh:
        reader = csv.DictReader(fh)
        if reader.fieldnames is None:
            raise ValueError("CSV muss Spalten fuer Frequenzbereiche und Amplituden enthalten.")

        value_key = None
        for candidate in ("avg_amplitude", "energy"):
            if candidate in reader.fieldnames:
                value_key = candidate
                break
        if value_key is None or "freq_start_hz" not in reader.fieldnames or "freq_end_hz" not in reader.fieldnames:
            raise ValueError("CSV muss die Spalten freq_start_hz, freq_end_hz und avg_amplitude oder energy enthalten.")

        freqs_start = []
        freqs_end = []
        amplitudes = []
        for row in reader:
            freqs_start.append(float(row["freq_start_hz"]))
            freqs_end.append(float(row["freq_end_hz"]))
            amplitudes.append(float(row[value_key]))

    x = [(start + end) / 2.0 for start, end in zip(freqs_start, freqs_end)]
    y = amplitudes

    out_path = Path(args.out) if args.out else csv_path.with_suffix(".png")
    out_path = Path(out_path).resolve()
    out_path.parent.mkdir(parents=True, exist_ok=True)

    fig, ax = plt.subplots(figsize=(16, 9), dpi=180)
    ax.plot(x, y, linewidth=1.5)
    ax.set_xlabel("Frequenz [Hz]")
    ax.set_ylabel("Average amplitude")
    ax.set_title(args.title)
    ax.grid(True, alpha=0.3)

    if args.log_y:
        ax.set_yscale("log")

    fig.tight_layout()
    fig.savefig(out_path)
    plt.close(fig)

    print(f"[OK] {csv_path} -> {out_path}")


if __name__ == "__main__":
    main()
