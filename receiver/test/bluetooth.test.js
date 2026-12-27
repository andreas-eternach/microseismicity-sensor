const test = require('node:test');
const assert = require('node:assert/strict');
const fs = require('node:fs');
const path = require('node:path');
const vm = require('node:vm');

const receiverDir = path.join(__dirname, '..');

class Element {
  constructor() {
    this.handlers = {};
    this.style = {};
    this.classList = { toggle() {} };
    this.value = '';
    this.disabled = false;
    this.width = 1000;
    this.height = 420;
  }

  addEventListener(type, handler) {
    (this.handlers[type] ||= []).push(handler);
  }

  getContext() {
    return new Proxy({}, { get: (target, key) => target[key] || (() => {}) });
  }

  append() {}
  appendChild() {}
  replaceChildren() {}
}

function createApp(device) {
  const html = fs.readFileSync(path.join(receiverDir, 'ble_fft_webapp.html'), 'utf8');
  const elements = new Map();
  const document = {
    getElementById(id) {
      if (!elements.has(id)) {
        const element = new Element();
        const tag = html.match(new RegExp(`<[^>]+id="${id}"[^>]*>`));
        if (tag) {
          const value = tag[0].match(/\bvalue="([^"]*)"/);
          if (value) element.value = value[1];
          element.disabled = /\bdisabled\b/.test(tag[0]);
        }
        elements.set(id, element);
      }
      return elements.get(id);
    },
    createElement() { return new Element(); },
    createTextNode() { return {}; }
  };
  document.getElementById('windowFunctionSelect').value = 'hann';
  const context = vm.createContext({
    document,
    navigator: { bluetooth: { requestDevice: async () => device } },
    isSecureContext: true,
    location: { hostname: 'localhost' },
    addEventListener() {},
    performance
  });
  context.window = context;
  for (const file of ['fft.js', 'bluetooth.js']) {
    vm.runInContext(fs.readFileSync(path.join(receiverDir, 'js', file), 'utf8'), context);
  }
  const inlineScript = html.match(/<script>\s*([\s\S]*?)<\/script>/)[1];
  vm.runInContext(inlineScript, context);
  return { document, context };
}

function createDevice() {
  const device = new EventTarget();
  const characteristic = new EventTarget();
  characteristic.startNotifications = async () => characteristic;
  const controlCharacteristic = {
    writes: [],
    async writeValueWithResponse(value) {
      this.writes.push(Array.from(value));
    }
  };
  device.characteristic = characteristic;
  device.controlCharacteristic = controlCharacteristic;
  device.name = 'test device';
  device.gatt = {
    connected: false,
    async connect() { this.connected = true; return this; },
    async getPrimaryService() {
      return {
        getCharacteristic: async uuid => uuid.includes('4fafc203') ? controlCharacteristic : characteristic
      };
    }
  };
  device.disconnect = () => {
    device.gatt.connected = false;
    device.dispatchEvent(new Event('gattserverdisconnected'));
  };
  return device;
}

test('disconnect ends capture and permits reconnect without losing collected samples', async () => {
  const device = createDevice();
  const { document, context } = createApp(device);
  const element = id => document.getElementById(id);
  const click = id => element(id).handlers.click[0]();

  assert.equal(element('windowSize').textContent, '1024');
  await click('connectBtn');
  assert.equal(element('captureBtn').disabled, false);
  assert.equal(element('inputPairSelect').disabled, false);
  assert.equal(element('switchInputPairBtn').disabled, false);
  await click('captureBtn');
  device.characteristic.value = new DataView(Uint8Array.from([0xaa, 0x55, 0, 0, 1, 0, 123, 0]).buffer);
  device.characteristic.dispatchEvent(new Event('characteristicvaluechanged'));
  device.disconnect();

  assert.equal(element('connectBtn').disabled, false);
  assert.equal(element('captureBtn').disabled, true);
  assert.equal(element('inputPairSelect').disabled, true);
  assert.equal(element('switchInputPairBtn').disabled, true);
  assert.equal(element('saveBtn').disabled, false);
  assert.equal(element('sampleCount').textContent, 1);
  assert.match(element('status').textContent, /Verbindung getrennt/);
  assert.equal(vm.runInContext('captureActive', context), false);

  await click('connectBtn');
  assert.equal(element('captureBtn').disabled, false);
  await click('captureBtn');
  device.characteristic.dispatchEvent(new Event('characteristicvaluechanged'));
  assert.equal(element('sampleCount').textContent, 1);
  device.disconnect();
  assert.equal(element('connectBtn').disabled, false);
  assert.equal(element('captureBtn').disabled, true);
});

test('switches the ADS1115 input pair through the control characteristic', async () => {
  const device = createDevice();
  const { document } = createApp(device);
  const element = id => document.getElementById(id);

  await element('connectBtn').handlers.click[0]();
  element('inputPairSelect').value = 'AIN0-AIN1';
  await element('switchInputPairBtn').handlers.click[0]();
  element('inputPairSelect').value = 'AIN2-AIN3';
  await element('switchInputPairBtn').handlers.click[0]();

  assert.match(element('status').textContent, /AIN2-AIN3 gesendet/);
  assert.deepEqual(device.controlCharacteristic.writes, [[1], [0]]);
});

test('disconnect during setup does not leave the UI connected', async () => {
  const device = createDevice();
  device.gatt.getPrimaryService = async () => {
    device.disconnect();
    return { getCharacteristic: async () => ({ startNotifications: async () => {} }) };
  };
  const { document } = createApp(device);
  const element = id => document.getElementById(id);

  await element('connectBtn').handlers.click[0]();
  assert.equal(element('connectBtn').disabled, false);
  assert.equal(element('captureBtn').disabled, true);
  assert.match(element('status').textContent, /Verbindung fehlgeschlagen/);
});
