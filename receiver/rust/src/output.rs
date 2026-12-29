use anyhow::{bail, Context, Result};
use flate2::{write::GzEncoder, Compression};
use plotters::prelude::*;
use rustfft::{num_complex::Complex, FftPlanner};
use std::{fs::OpenOptions, io::Write, path::Path};

const WINDOW: usize = 1024;
const HOP: usize = 52;

pub fn write_samples(path: &Path, samples: &[i32]) -> Result<()> {
    let file = OpenOptions::new().write(true).create_new(true).open(path)
        .with_context(|| format!("creating {}", path.display()))?;
    let mut gzip = GzEncoder::new(file, Compression::default());
    for sample in samples {
        gzip.write_all(&[0xaa, 0x55])?;
        gzip.write_all(&sample.to_le_bytes())?;
    }
    gzip.finish().with_context(|| format!("finishing {}", path.display()))?;
    Ok(())
}

fn magnitudes(samples: &[i32]) -> Result<Vec<Vec<f32>>> {
    if samples.len() < WINDOW {
        bail!("need at least {WINDOW} samples for a spectrogram, got {}", samples.len());
    }
    let mut planner = FftPlanner::<f32>::new();
    let fft = planner.plan_fft_forward(WINDOW);
    let window: Vec<f32> = (0..WINDOW)
        .map(|i| 0.5 - 0.5 * (2.0 * std::f32::consts::PI * i as f32 / (WINDOW - 1) as f32).cos())
        .collect();
    let window_sum: f32 = window.iter().sum();
    let mut frames = Vec::new();
    for slice in samples.windows(WINDOW).step_by(HOP) {
        let mean = slice.iter().map(|&v| v as f32).sum::<f32>() / WINDOW as f32;
        let mut spectrum: Vec<Complex<f32>> = slice.iter().zip(&window)
            .map(|(&v, &w)| Complex::new((v as f32 - mean) * w, 0.0))
            .collect();
        fft.process(&mut spectrum);
        frames.push(spectrum[..=WINDOW / 2].iter().map(|c| c.norm() / window_sum).collect());
    }
    Ok(frames)
}

pub fn write_spectrogram(path: &Path, samples: &[i32], sample_rate: f64) -> Result<()> {
    let frames = magnitudes(samples)?;
    drop(OpenOptions::new().write(true).create_new(true).open(path)
        .with_context(|| format!("creating {}", path.display()))?);
    let max = frames.iter().flatten().copied().fold(0.0f32, f32::max);
    let duration = samples.len() as f64 / sample_rate;
    let nyquist = sample_rate / 2.0;
    let root = BitMapBackend::new(path, (1400, 800)).into_drawing_area();
    root.fill(&WHITE)?;
    let mut chart = ChartBuilder::on(&root)
        .caption("Spectrogram (dB relative to peak; floor -80 dB)", ("sans-serif", 25))
        .margin(20)
        .x_label_area_size(55)
        .y_label_area_size(70)
        .build_cartesian_2d(0.0..duration, 0.0..nyquist)?;
    chart.configure_mesh().x_desc("Time (s)").y_desc("Frequency (Hz)").draw()?;
    let bin_hz = sample_rate / WINDOW as f64;
    let hop_seconds = HOP as f64 / sample_rate;
    for (column, frame) in frames.iter().enumerate() {
        let center = (column * HOP + WINDOW / 2) as f64 / sample_rate;
        let left = if column == 0 { 0.0 } else { center - hop_seconds / 2.0 };
        let right = if column + 1 == frames.len() { duration } else { center + hop_seconds / 2.0 };
        chart.draw_series(frame.iter().enumerate().map(|(bin, &magnitude)| {
            let db = if max > 0.0 && magnitude > 0.0 {
                (20.0 * (magnitude / max).log10()).clamp(-80.0, 0.0)
            } else {
                -80.0
            };
            let intensity = ((db + 80.0) / 80.0) as f64;
            let color = HSLColor((1.0 - intensity) * 0.7, 1.0, intensity * 0.5);
            let low = ((bin as f64 - 0.5) * bin_hz).max(0.0);
            let high = ((bin as f64 + 0.5) * bin_hz).min(nyquist);
            Rectangle::new([(left, low), (right, high)], color.filled())
        }))?;
    }
    root.present().with_context(|| format!("writing {}", path.display()))?;
    Ok(())
}

#[cfg(test)]
mod tests {
    use super::*;
    use flate2::read::GzDecoder;
    use std::{fs, io::Read, time::{SystemTime, UNIX_EPOCH}};

    #[test]
    fn gzip_contains_receiver_compatible_frames() {
        let path = std::env::temp_dir().join(format!(
            "ble-receiver-test-{}-{}.gz", std::process::id(),
            SystemTime::now().duration_since(UNIX_EPOCH).unwrap().as_nanos()
        ));
        write_samples(&path, &[123, -1, -2048]).unwrap();
        let mut decoded = Vec::new();
        GzDecoder::new(fs::File::open(&path).unwrap()).read_to_end(&mut decoded).unwrap();
        fs::remove_file(path).unwrap();
        assert_eq!(decoded, [
            0xaa, 0x55, 123, 0, 0, 0,
            0xaa, 0x55, 255, 255, 255, 255,
            0xaa, 0x55, 0, 248, 255, 255,
        ]);
    }

    #[test]
    fn spectrogram_detects_a_known_frequency() {
        let samples: Vec<i32> = (0..WINDOW).map(|i| {
            (1000.0 * (2.0 * std::f64::consts::PI * 64.0 * i as f64 / WINDOW as f64).sin()) as i32
        }).collect();
        let frames = magnitudes(&samples).unwrap();
        let peak = frames[0].iter().enumerate()
            .max_by(|a, b| a.1.total_cmp(b.1)).unwrap().0;
        assert_eq!(peak, 64);
        assert!(magnitudes(&samples[..WINDOW - 1]).is_err());
    }

    #[test]
    fn writes_png_and_does_not_overwrite() {
        let path = std::env::temp_dir().join(format!(
            "ble-receiver-test-{}-{}.png", std::process::id(),
            SystemTime::now().duration_since(UNIX_EPOCH).unwrap().as_nanos()
        ));
        let samples = vec![0; WINDOW];
        write_spectrogram(&path, &samples, 860.0).unwrap();
        let bytes = fs::read(&path).unwrap();
        assert!(bytes.starts_with(b"\x89PNG\r\n\x1a\n"));
        assert!(write_spectrogram(&path, &samples, 860.0).is_err());
        fs::remove_file(path).unwrap();
    }
}
