(function (global) {
  'use strict';

  const SERVICE_UUID = '4fafc201-1fb5-459e-8fcc-c5c9cfd1bc00';
  const CHARACTERISTIC_UUID = '4fafc202-1fb5-459e-8fcc-c5c9cfd1bc00';
  const PACKET_SAMPLES = 32;
  const PACKET_HEADER_BYTES = 6;
  const FRAME_SYNC = [0xAA, 0x55];

  function packed12ByteCount(sampleCount) {
    return Math.floor((sampleCount * 12 + 7) / 8);
  }

  function unpack12BitSamples(payload, sampleCount) {
    const values = [];
    let byteIndex = 0;
    let bitBuffer = 0;
    let bitCount = 0;

    for (let i = 0; i < sampleCount; i++) {
      while (bitCount < 12 && byteIndex < payload.length) {
        bitBuffer |= payload[byteIndex++] << bitCount;
        bitCount += 8;
      }
      const u12 = bitBuffer & 0x0FFF;
      bitBuffer >>= 12;
      bitCount -= 12;
      values.push(u12 & 0x0800 ? u12 - 0x1000 : u12);
    }
    return values;
  }

  function decodePacket(dataView, offset) {
    if (offset + PACKET_HEADER_BYTES > dataView.byteLength) {
      return { ok: false, incomplete: true, bytesConsumed: 0 };
    }
    if (dataView.getUint8(offset) !== FRAME_SYNC[0] || dataView.getUint8(offset + 1) !== FRAME_SYNC[1]) {
      return { ok: false, bytesConsumed: 1 };
    }

    const packetSeq = dataView.getUint16(offset + 2, true);
    const packetCount = dataView.getUint16(offset + 4, true);
    if (packetCount <= 0 || packetCount > PACKET_SAMPLES) {
      return { ok: false, bytesConsumed: 1 };
    }

    const packetBytes = PACKET_HEADER_BYTES + packed12ByteCount(packetCount);
    if (offset + packetBytes > dataView.byteLength) {
      return { ok: false, incomplete: true, bytesConsumed: 0 };
    }

    const payload = new Uint8Array(
      dataView.buffer,
      dataView.byteOffset + offset + PACKET_HEADER_BYTES,
      packetBytes - PACKET_HEADER_BYTES
    );
    return {
      ok: true,
      packetSeq,
      packetCount,
      values: unpack12BitSamples(payload, packetCount),
      bytesConsumed: packetBytes
    };
  }

  function concatBytes(a, b) {
    const out = new Uint8Array(a.length + b.length);
    out.set(a, 0);
    out.set(b, a.length);
    return out;
  }

  class BluetoothReceiver {
    constructor(onStatus, onSamples, onDisconnect) {
      this.onStatus = onStatus;
      this.onSamples = onSamples;
      this.onDisconnect = onDisconnect;
      this.device = null;
      this.characteristic = null;
      this.rxBuffer = new Uint8Array(0);
      this.handleCharacteristicNotification = event => this.handleNotification(event);
      this.handleDisconnect = () => {
        if (this.characteristic) {
          this.characteristic.removeEventListener('characteristicvaluechanged', this.handleCharacteristicNotification);
        }
        this.characteristic = null;
        this.resetBuffer();
        this.onDisconnect();
        this.onStatus('Verbindung getrennt. Bitte erneut verbinden.', true);
      };
    }

    isSecureContext() {
      return window.isSecureContext || ['localhost', '127.0.0.1'].includes(window.location.hostname);
    }

    async connect() {
      if (!navigator.bluetooth) throw new Error('Web Bluetooth wird in diesem Browser nicht unterstützt.');
      if (!this.isSecureContext()) throw new Error('Web Bluetooth erfordert HTTPS oder localhost.');

      let device;
      try {
        device = await navigator.bluetooth.requestDevice({
          filters: [{ services: [SERVICE_UUID] }, { namePrefix: 'vmd' }, { namePrefix: 'pico' }],
          optionalServices: [SERVICE_UUID]
        });
      } catch (selectionError) {
        if (selectionError && selectionError.name === 'NotFoundError') {
          device = await navigator.bluetooth.requestDevice({
            acceptAllDevices: true,
            optionalServices: [SERVICE_UUID]
          });
        } else {
          throw selectionError;
        }
      }

      if (this.device) this.device.removeEventListener('gattserverdisconnected', this.handleDisconnect);
      this.device = device;
      device.addEventListener('gattserverdisconnected', this.handleDisconnect);

      await device.gatt.connect();
      const service = await device.gatt.getPrimaryService(SERVICE_UUID);
      const characteristic = await service.getCharacteristic(CHARACTERISTIC_UUID);
      await characteristic.startNotifications();
      if (!device.gatt.connected) throw new Error('Verbindung während der Einrichtung getrennt.');
      this.characteristic = characteristic;
      characteristic.addEventListener('characteristicvaluechanged', this.handleCharacteristicNotification);
      this.onStatus(`Verbunden mit ${device.name || 'BLE-Gerät'}`);
    }

    handleNotification(event) {
      const value = event.target.value;
      const chunk = new Uint8Array(value.buffer, value.byteOffset, value.byteLength);
      const merged = concatBytes(this.rxBuffer, chunk);
      const view = new DataView(merged.buffer, merged.byteOffset, merged.byteLength);
      let offset = 0;
      let consumed = 0;

      while (offset + PACKET_HEADER_BYTES <= merged.length) {
        const packet = decodePacket(view, offset);
        if (packet.incomplete) break;
        if (!packet.ok) {
          offset += packet.bytesConsumed;
          consumed = offset;
          continue;
        }
        this.onSamples(packet.values);
        consumed = offset + packet.bytesConsumed;
        offset += packet.bytesConsumed;
      }
      this.rxBuffer = merged.slice(consumed);
    }

    resetBuffer() {
      this.rxBuffer = new Uint8Array(0);
    }
  }

  global.BluetoothTools = {
    SERVICE_UUID,
    CHARACTERISTIC_UUID,
    PACKET_SAMPLES,
    PACKET_HEADER_BYTES,
    FRAME_SYNC,
    decodePacket,
    BluetoothReceiver
  };
})(window);
