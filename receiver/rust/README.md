# Raspberry Pi BLE spectrogram receiver

This Linux application connects as a BLE central to the recorder in
`recorder/ads1115/ble/main.py`. It captures notifications for **20 seconds of
wall-clock time**, disconnects, and writes one `.bin.gz` file and one PNG to the
chosen directory. It does not configure the recorder's input pair.

The gzip payload uses the existing receiver format: `AA 55` followed by a
little-endian signed 32-bit value for each sample. The PNG shows a Hann-windowed
1024-point STFT with 95% overlap, per-window mean removal, linear time and
frequency axes, and a relative -80 to 0 dB color scale. The displayed time
assumes a continuous stream at the configured sample rate (860 Hz by default);
the actual sample count can differ from 17,200. BLE sequence discontinuities and
incomplete frames are reported, but dropped samples are not reconstructed.
Losses before the sender assigns packet sequence numbers cannot be detected by
this receiver. At least 1,024 samples are required to create the image; if
fewer arrive, the gzip file is retained and the command exits with an error.
A disconnect during capture is an error and does not produce output files.

## Build on the Raspberry Pi

Use Raspberry Pi OS with a working Bluetooth adapter, BlueZ, and an active system
D-Bus. On the Pi (not on the development machine):

```sh
sudo apt update
sudo apt install -y build-essential pkg-config libdbus-1-dev libfontconfig1-dev libfreetype6-dev bluetooth bluez
```

Install a current stable Rust toolchain using the official instructions at
<https://rustup.rs/>; restart the shell or source Cargo's environment file.
Copy this repository to the Pi, then:

```sh
cd receiver/rust
cargo test
cargo build --release
```

The executable is `target/release/ble-spectrogram-receiver`. Native builds work
on supported 32-bit and 64-bit Raspberry Pi OS installations; the executable
must match the Pi's OS architecture. Build-time dependencies are downloaded by
Cargo on the Pi.

## Run

Start the recorder and ensure Bluetooth is enabled with
`sudo systemctl enable --now bluetooth`. Make sure the running user has access to the adapter and system
D-Bus; a desktop session, pairing, or elevated permissions may be required by
the local BlueZ policy. Run:

```sh
./target/release/ble-spectrogram-receiver --output-dir /home/pi/measurements
```

By default, the first device advertising the recorder service is selected.
Use `--address AA:BB:CC:DD:EE:FF` to select a specific device,
`--scan-seconds 30` to change the scan timeout, or `--sample-rate 860` to specify the actual
sample rate for the plot (1 to 1,000,000 Hz). Run `--help` for all options.
Each invocation performs one capture. Timestamped filenames are based on Unix
nanoseconds; existing files are not overwritten. An image-write failure may
leave an incomplete PNG alongside the retained gzip. Check stderr and the exit
status for capture or output errors.

The receiver expects the packed 12-bit BLE protocol of the recorder, not the
serial USB stream. Radio throughput, the recorder's sampling rate, and BLE
notification delivery should be verified on the actual hardware.
