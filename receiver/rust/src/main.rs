mod output;
mod protocol;

use anyhow::{anyhow, bail, Context, Result};
use btleplug::{
    api::{Central, Manager as _, Peripheral as _, ScanFilter},
    platform::{Manager, Peripheral},
};
use clap::Parser;
use futures::StreamExt;
use protocol::Decoder;
use std::{path::PathBuf, time::{Duration, SystemTime, UNIX_EPOCH}};
use tokio::time::{sleep, timeout, Instant};
use uuid::Uuid;

const SERVICE_UUID: &str = "4fafc201-1fb5-459e-8fcc-c5c9cfd1bc00";
const DATA_UUID: &str = "4fafc202-1fb5-459e-8fcc-c5c9cfd1bc00";
const CAPTURE_SECONDS: u64 = 20;

#[derive(Parser)]
#[command(about = "Capture 20 seconds from the ADS1115 BLE recorder")]
struct Args {
    /// Directory for the .bin.gz and PNG files
    #[arg(long, default_value = "data")]
    output_dir: PathBuf,
    /// Bluetooth address of the recorder; by default the first matching service is used
    #[arg(long)]
    address: Option<String>,
    /// ADS1115 sampling rate in Hz, used for the spectrogram axes
    #[arg(long, default_value_t = 860.0, value_parser = positive_rate)]
    sample_rate: f64,
    /// Maximum time to look for the recorder
    #[arg(long, default_value_t = 20, value_parser = clap::value_parser!(u64).range(1..))]
    scan_seconds: u64,
}

fn positive_rate(value: &str) -> std::result::Result<f64, String> {
    let rate: f64 = value.parse().map_err(|_| "sample rate must be a number")?;
    if !rate.is_finite() || !(1.0..=1_000_000.0).contains(&rate) {
        return Err("sample rate must be between 1 and 1000000 Hz".into());
    }
    Ok(rate)
}

async fn find_recorder(args: &Args) -> Result<Peripheral> {
    let manager = Manager::new().await.context("opening Bluetooth manager")?;
    let adapter = manager.adapters().await.context("listing Bluetooth adapters")?
        .into_iter().next().context("no Bluetooth adapter found")?;
    let service = Uuid::parse_str(SERVICE_UUID)?;
    adapter.start_scan(ScanFilter::default()).await.context("starting Bluetooth scan")?;
    let result = timeout(Duration::from_secs(args.scan_seconds), async {
        loop {
            for peripheral in adapter.peripherals().await.context("listing Bluetooth devices")? {
                if let Some(properties) = peripheral.properties().await.context("reading Bluetooth device properties")? {
                    let matches = match &args.address {
                        Some(address) => properties.address.to_string().eq_ignore_ascii_case(address),
                        None => properties.services.contains(&service),
                    };
                    if matches {
                        println!("Found {} ({})", properties.local_name.as_deref().unwrap_or("unnamed"), properties.address);
                        return Ok(peripheral);
                    }
                }
            }
            sleep(Duration::from_millis(250)).await;
        }
    }).await;
    adapter.stop_scan().await.context("stopping Bluetooth scan")?;
    result.context("timed out looking for the BLE recorder")?
}

async fn receive(peripheral: &Peripheral) -> Result<Vec<i32>> {
    peripheral.discover_services().await.context("discovering GATT services")?;
    let data_uuid = Uuid::parse_str(DATA_UUID)?;
    let service_uuid = Uuid::parse_str(SERVICE_UUID)?;
    let characteristic = peripheral.characteristics().into_iter()
        .find(|characteristic| characteristic.uuid == data_uuid && characteristic.service_uuid == service_uuid)
        .context("recorder data characteristic not found")?;
    let mut notifications = peripheral.notifications().await.context("opening notification stream")?;
    peripheral.subscribe(&characteristic).await.context("subscribing to recorder notifications")?;

    let deadline = Instant::now() + Duration::from_secs(CAPTURE_SECONDS);
    let mut decoder = Decoder::default();
    let mut samples = Vec::new();
    let mut previous: Option<u16> = None;
    let mut discontinuities = 0usize;
    let check_connection = async {
        loop {
            sleep(Duration::from_secs(1)).await;
            if !peripheral.is_connected().await.context("checking Bluetooth connection")? {
                bail!("recorder disconnected during capture");
            }
        }
        #[allow(unreachable_code)]
        Ok::<(), anyhow::Error>(())
    };
    tokio::pin!(check_connection);

    println!("Receiving for {CAPTURE_SECONDS} seconds...");
    loop {
        tokio::select! {
            biased;
            _ = tokio::time::sleep_until(deadline) => break,
            result = &mut check_connection => result?,
            notification = notifications.next() => {
                let notification = notification.context("Bluetooth notification stream ended during capture")?;
                if notification.uuid != data_uuid {
                    continue;
                }
                for packet in decoder.push(&notification.value) {
                    if let Some(last) = previous {
                        if packet.sequence != last.wrapping_add(1) {
                            discontinuities += 1;
                            eprintln!("Warning: BLE packet sequence jumped from {last} to {}", packet.sequence);
                        }
                    }
                    previous = Some(packet.sequence);
                    samples.extend(packet.samples);
                }
            }
        }
    }
    if decoder.has_pending_bytes() {
        eprintln!("Warning: incomplete BLE frame at end of capture was discarded");
    }
    if discontinuities > 0 {
        eprintln!("Warning: {discontinuities} sequence discontinuities; spectrogram time axis assumes contiguous samples");
    }
    if samples.is_empty() {
        bail!("no complete samples received during capture");
    }
    Ok(samples)
}

#[tokio::main]
async fn main() -> Result<()> {
    let args = Args::parse();
    let peripheral = find_recorder(&args).await?;
    timeout(Duration::from_secs(15), peripheral.connect()).await
        .context("timed out connecting to recorder")?
        .context("connecting to recorder")?;
    let capture = receive(&peripheral).await;
    let disconnect = async {
        if peripheral.is_connected().await.context("checking connection before disconnect")? {
            peripheral.disconnect().await.context("disconnecting from recorder")?;
        }
        Ok::<(), anyhow::Error>(())
    }.await;
    if let Err(error) = &disconnect {
        eprintln!("Warning: {error:#}");
    }
    let samples = capture?;

    std::fs::create_dir_all(&args.output_dir)
        .with_context(|| format!("creating {}", args.output_dir.display()))?;
    let timestamp = SystemTime::now().duration_since(UNIX_EPOCH)
        .context("system clock is before the Unix epoch")?.as_nanos();
    let base = format!("usb_data_cycle_1_{timestamp}_samples_{}", samples.len());
    let binary_path = args.output_dir.join(format!("{base}.bin.gz"));
    let image_path = args.output_dir.join(format!("{base}_spectrogram.png"));
    output::write_samples(&binary_path, &samples)
        .map_err(|error| anyhow!("saving samples: {error:#}"))?;
    println!("Saved {} samples to {}", samples.len(), binary_path.display());
    output::write_spectrogram(&image_path, &samples, args.sample_rate)
        .map_err(|error| anyhow!("creating spectrogram (samples were saved): {error:#}"))?;
    println!("Saved spectrogram to {}", image_path.display());
    disconnect?;
    Ok(())
}
