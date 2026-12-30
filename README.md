# Microseism Recorder

This project contains source code for recording and analysing
tiny vibrations in your personal environment. For example it allows you to:

* Find out the resonance frequency of walls, roof frames, etc.
* Recognize movments of persons and their rough location

## Required Parts

Following parts are required to run the project:
* Vertical Geophone with 80V/ms
* Horizontal Geophone with 80 V/ms
* 8 Schottky-Diodes for ADC protection
* Ferrit bead for noise reduction
* 100nf, 10nf Capacitators
* a switch, that can operate two lines (for overvoltage protection when moving the device)
* Rasperry Pi PICO with Bluetooh support
* ADS1115
* USB-Cable
* Powerbank or special power supply without Y-Capacitator

## Wiring the Parts

Wiring scheme and assemblation guide will be supplied later on.

## Geophone Connections

The current source code requires geophones to be wired to following digital inputs of the ADS1115.
* A0, A1 Vertikal
* A2, A3 Horitontal

## Steps to get started
- Wire everything with a bread board or similar
- Install MicroPython on the PICO
- Power the Pico up, as a first test can be connected to you PICO
- in a chromium-based browser startup receiver/ble_fft_webapp.html
- in your browser click on connect

The Pico W firmware in `recorder/ads1115/ble/main copy.py` forces the 3.3 V
regulator into PWM mode at startup to avoid its power-saving mode. This reduces
regulator ripple at light loads but increases power consumption. Deploy that
file as `main.py` on the Pico W.

## Contributing

See [CONTRIBUTING.md](CONTRIBUTING.md) for contribution guidelines.

## License

This project is licensed under the [MIT License](LICENSE).