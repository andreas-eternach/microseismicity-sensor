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

  setPointerCapture() {}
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
  assert.equal(element('captureBtn').disabled, true);
  assert.equal(element('inputPairSelect').disabled, false);
  assert.equal(element('switchInputPairBtn').disabled, false);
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
  assert.equal(element('captureBtn').disabled, true);
  device.characteristic.dispatchEvent(new Event('characteristicvaluechanged'));
  assert.equal(element('sampleCount').textContent, 1);
  device.disconnect();
  assert.equal(element('connectBtn').disabled, false);
  assert.equal(element('captureBtn').disabled, true);
});

test('zeigt nach dem Verbinden und einer erneuten Aufnahme ein Spektrogramm', async () => {
  const device = createDevice();
  const { document, context } = createApp(device);
  const element = id => document.getElementById(id);
  const packet = new Uint8Array(54);
  packet.set([0xaa, 0x55, 0, 0, 32, 0]);
  device.characteristic.value = new DataView(packet.buffer);
  const sendPacket = () => device.characteristic.dispatchEvent(new Event('characteristicvaluechanged'));
  const initialSpectrogram = vm.runInContext('lastSpectrogram', context);
  vm.runInContext(`
    let stftInputLength = 0;
    FftTools.stftMagnitudes = samples => {
      stftInputLength = samples.length;
      return [[1]];
    };
  `, context);

  await element('connectBtn').handlers.click[0]();
  assert.equal(vm.runInContext('captureActive', context), true);
  for (let i = 0; i < 537; i++) sendPacket();
  assert.equal(element('sampleCount').textContent, 17184);
  assert.equal(vm.runInContext('lastSpectrogram', context), initialSpectrogram);
  sendPacket();
  assert.equal(element('sampleCount').textContent, 17200);
  assert.equal(element('captureBtn').disabled, false);
  assert.match(element('status').textContent, /abgeschlossen/);
  assert.ok(vm.runInContext('lastSpectrogram.frames.length', context) > 0);
  assert.notEqual(vm.runInContext('lastSpectrogram', context), initialSpectrogram);
  assert.equal(vm.runInContext('stftInputLength', context), 17200);

  element('captureBtn').handlers.click[0]();
  assert.equal(element('sampleCount').textContent, '0');
  packet[6] = 1;
  vm.runInContext('stftInputLength = 0', context);
  for (let i = 0; i < 538; i++) sendPacket();
  assert.equal(element('sampleCount').textContent, 17200);
  assert.equal(vm.runInContext('captureActive', context), false);
  assert.equal(element('captureBtn').disabled, false);
  assert.match(element('status').textContent, /abgeschlossen/);
  assert.equal(vm.runInContext('stftInputLength', context), 17200);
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

test('übernimmt den Zeitbereich des Spektrogramms für die VMD', () => {
  const { document, context } = createApp(createDevice());
  const element = id => document.getElementById(id);
  const canvas = element('fftCanvas');
  canvas.getBoundingClientRect = () => ({ left: 0, top: 0, width: 1000, height: 420 });
  vm.runInContext(`
    collectedSamples = Array(1400).fill(0);
    lastSpectrogram = { windowSize: 1024, hopSize: 52, frames: [[0], [0], [0]], bins: 1 };
    renderSpectrogramView();
    syncVmdRangeFromZoom();
  `, context);

  assert.equal(element('vmdStart').value, '0');
  assert.equal(element('vmdLength').value, '1128');
  for (const pointerType of ['mouse', 'touch']) {
    const pointer = { pointerId: 1, pointerType, button: 0, isPrimary: true };
    for (const [startX, startY, endX, endY] of [
      [100, 125, 900, 295],
      [900, 295, 100, 125],
      [900, 125, 100, 295],
      [100, 295, 900, 125]
    ]) {
      element('vmdDownload').disabled = false;
      canvas.handlers.pointerdown[0]({ ...pointer, clientX: startX, clientY: startY });
      canvas.handlers.pointermove[0]({ ...pointer, clientX: endX, clientY: endY });
      canvas.handlers.pointerup[0]({ ...pointer, clientX: endX, clientY: endY });
      element('vmdTabButton').handlers.click[0]();
      assert.equal(element('vmdStart').value, '282');
      assert.equal(element('vmdLength').value, '564');
      assert.equal(element('vmdDownload').disabled, true);

      element('zoomResetBtn').handlers.click[0]();
      assert.equal(element('vmdStart').value, '0');
      assert.equal(element('vmdLength').value, '1128');
    }
  }
});

test('begrenzt eine Touch-Auswahl am Rand auf die Zeichenfläche', () => {
  const { document, context } = createApp(createDevice());
  const canvas = document.getElementById('fftCanvas');
  canvas.getBoundingClientRect = () => ({ left: 0, top: 0, width: 1000, height: 420 });
  const pointer = { pointerId: 1, pointerType: 'touch', button: 0, isPrimary: true };

  canvas.handlers.pointerdown[0]({ ...pointer, clientX: 980, clientY: 400 });
  canvas.handlers.pointermove[0]({ ...pointer, clientX: 500, clientY: 210 });
  canvas.handlers.pointerup[0]({ ...pointer, clientX: 500, clientY: 210 });
  assert.equal(vm.runInContext('zoomView.frequencyMin', context), 0.5);
  assert.equal(vm.runInContext('zoomView.frequencyMax', context), 1);
  assert.equal(vm.runInContext('zoomView.timeMin', context), 0.5);
  assert.equal(vm.runInContext('zoomView.timeMax', context), 1);

  document.getElementById('zoomResetBtn').handlers.click[0]();
  canvas.handlers.pointerdown[0]({ ...pointer, clientX: 500, clientY: 210 });
  canvas.handlers.pointerup[0]({ ...pointer, clientX: 20, clientY: 20 });
  assert.equal(vm.runInContext('zoomView.frequencyMin', context), 0);
  assert.equal(vm.runInContext('zoomView.frequencyMax', context), 0.5);
  assert.equal(vm.runInContext('zoomView.timeMin', context), 0);
  assert.equal(vm.runInContext('zoomView.timeMax', context), 0.5);
});

test('ordnet Farben und Hover-Werte den gezeichneten Spektrogrammzellen zu', () => {
  const { document, context } = createApp(createDevice());
  const canvas = document.getElementById('fftCanvas');
  canvas.getBoundingClientRect = () => ({ left: 0, top: 0, width: 1000, height: 420 });
  document.getElementById('clippingInput').value = '5';
  vm.runInContext(`
    const drawnColors = [];
    ctx.fillRect = () => drawnColors.push(ctx.fillStyle);
    lastSpectrogram = {
      windowSize: 400, hopSize: 200, bins: 4,
      frames: [[0.5, 0.5, 0.5, 0.5], [2.5, 2.5, 2.5, 2.5], [5, 5, 5, 5], [7, 7, 7, 7]]
    };
    renderSpectrogramView();
  `, context);

  const colors = vm.runInContext('drawnColors.slice(1, 17)', context);
  const channels = color => color.match(/\d+/g).map(Number);
  const [blueR, blueG, blueB] = channels(colors[0]);
  const [yellowR, yellowG, yellowB] = channels(colors[4]);
  const [redR, redG, redB] = channels(colors[8]);
  assert.ok(blueB > blueR && blueB > blueG);
  assert.ok(yellowR > 200 && yellowG > 200 && yellowB < 50);
  assert.ok(redR > 200 && redG < 50 && redB < 50);
  assert.equal(colors[8], colors[12]);

  canvas.handlers.pointermove[0]({ pointerType: 'mouse', clientX: 132, clientY: 82.5 });
  assert.match(document.getElementById('hoverInfo').textContent, /0\.145 s \| 0\.5 Magnitude/);
  canvas.handlers.pointermove[0]({ pointerType: 'mouse', clientX: 132, clientY: 337.5 });
  assert.match(document.getElementById('hoverInfo').textContent, /1\.017 s \| 7\.0 Magnitude/);

  vm.runInContext(`
    lastSpectrogram.frames = Array.from({ length: 4 }, (_, t) =>
      Array.from({ length: 4 }, (_, f) => 10 * t + f));
    zoomView = { frequencyMin: 0.26, frequencyMax: 0.51, timeMin: 0.26, timeMax: 0.51 };
    renderSpectrogramView();
  `, context);
  canvas.handlers.pointermove[0]({ pointerType: 'mouse', clientX: 592, clientY: 244 });
  assert.match(document.getElementById('hoverInfo').textContent, /22\.0 Magnitude/);
});

test('zeigt beim Tippen den Spektrogrammwert und behält ihn nach dem Loslassen', () => {
  const { document, context } = createApp(createDevice());
  const canvas = document.getElementById('fftCanvas');
  const hover = document.getElementById('hoverInfo');
  canvas.getBoundingClientRect = () => ({ left: 0, top: 0, width: 1000, height: 420 });
  vm.runInContext(`
    lastSpectrogram = {
      windowSize: 400, hopSize: 200, bins: 1,
      frames: [[0.5], [2.5], [5], [7]]
    };
    renderSpectrogramView();
  `, context);
  const pointer = { pointerId: 1, pointerType: 'touch', button: 0, isPrimary: true };

  canvas.handlers.pointerdown[0]({ ...pointer, clientX: 132, clientY: 82.5 });
  canvas.handlers.pointermove[0]({ ...pointer, clientX: 134, clientY: 84.5 });
  canvas.handlers.pointerup[0]({ ...pointer, clientX: 134, clientY: 84.5 });
  canvas.handlers.pointerleave[0](pointer);
  assert.match(hover.textContent, /0\.5 Magnitude/);
  assert.notEqual(vm.runInContext('crosshair', context), null);
  assert.equal(vm.runInContext('zoomView.timeMin', context), 0);
  assert.equal(vm.runInContext('zoomView.timeMax', context), 1);

  canvas.handlers.pointerdown[0]({ ...pointer, clientX: 132, clientY: 337.5 });
  canvas.handlers.pointerup[0]({ ...pointer, clientX: 132, clientY: 337.5 });
  assert.match(hover.textContent, /7\.0 Magnitude/);

  canvas.handlers.pointerdown[0]({ ...pointer, clientX: 132, clientY: 82.5 });
  canvas.handlers.pointermove[0]({ ...pointer, clientX: 200, clientY: 82.5 });
  canvas.handlers.pointerup[0]({ ...pointer, clientX: 132, clientY: 82.5 });
  assert.equal(hover.textContent, '-');
  assert.equal(vm.runInContext('zoomView.timeMax', context), 1);

  canvas.handlers.pointermove[0]({ pointerType: 'mouse', clientX: 132, clientY: 82.5 });
  assert.match(hover.textContent, /0\.5 Magnitude/);
  canvas.handlers.pointerleave[0]({ pointerType: 'mouse' });
  assert.equal(hover.textContent, '-');
});

test('übernimmt einen asymmetrischen Zeit-Zoom und verschachtelten Zoom für VMD', () => {
  const { document, context } = createApp(createDevice());
  const canvas = document.getElementById('fftCanvas');
  canvas.getBoundingClientRect = () => ({ left: 0, top: 0, width: 1000, height: 420 });
  vm.runInContext(`
    collectedSamples = Array(1200).fill(0);
    lastSpectrogram = { windowSize: 400, hopSize: 200, frames: [[0], [0], [0], [0]], bins: 1 };
    renderSpectrogramView();
  `, context);
  const pointer = { pointerId: 1, pointerType: 'touch', button: 0, isPrimary: true };
  const select = (startY, endY) => {
    canvas.handlers.pointerdown[0]({ ...pointer, clientX: 100, clientY: startY });
    canvas.handlers.pointerup[0]({ ...pointer, clientX: 900, clientY: endY });
  };
  select(125, 210);
  assert.equal(document.getElementById('vmdStart').value, '250');
  assert.equal(document.getElementById('vmdLength').value, '250');
  select(125, 210);
  assert.equal(document.getElementById('vmdStart').value, '312');
  assert.equal(document.getElementById('vmdLength').value, '63');
});

test('verwirft abgebrochene Touch-Auswahl und ignoriert weitere Finger', () => {
  const { document, context } = createApp(createDevice());
  const canvas = document.getElementById('fftCanvas');
  canvas.getBoundingClientRect = () => ({ left: 0, top: 0, width: 1000, height: 420 });
  const first = { pointerId: 1, pointerType: 'touch', button: 0, isPrimary: true };
  const second = { ...first, pointerId: 2, isPrimary: false };

  canvas.handlers.pointerdown[0]({ ...first, clientX: 100, clientY: 125 });
  canvas.handlers.pointerdown[0]({ ...second, clientX: 200, clientY: 150 });
  canvas.handlers.pointerup[0]({ ...second, clientX: 900, clientY: 295 });
  assert.equal(vm.runInContext('dragSelection.pointerId', context), 1);
  canvas.handlers.pointercancel[0](first);
  canvas.handlers.pointerup[0]({ ...first, clientX: 900, clientY: 295 });
  assert.equal(vm.runInContext('dragSelection', context), null);
  assert.equal(vm.runInContext('zoomView.timeMin', context), 0);
  assert.equal(vm.runInContext('zoomView.timeMax', context), 1);
});

test('zoomt Rohdaten per Maus und Touch in allen Ziehrichtungen', () => {
  const { document, context } = createApp(createDevice());
  const canvas = document.getElementById('rawCanvas');
  canvas.getBoundingClientRect = () => ({ left: 0, top: 0, width: 1000, height: 420 });
  vm.runInContext('collectedSamples = Array.from({ length: 101 }, (_, i) => i); rawAutoscale();', context);

  for (const pointerType of ['mouse', 'touch']) {
    const pointer = { pointerId: 1, pointerType, button: 0, isPrimary: true };
    for (const [startX, startY, endX, endY] of [
      [297.5, 111, 752.5, 293],
      [752.5, 293, 297.5, 111],
      [752.5, 111, 297.5, 293],
      [297.5, 293, 752.5, 111]
    ]) {
      canvas.handlers.pointerdown[0]({ ...pointer, clientX: startX, clientY: startY });
      canvas.handlers.pointermove[0]({ ...pointer, clientX: endX, clientY: endY });
      canvas.handlers.pointerup[0]({ ...pointer, clientX: endX, clientY: endY });
      assert.equal(vm.runInContext('rawView.xMin', context), 25);
      assert.equal(vm.runInContext('rawView.xMax', context), 75);
      assert.equal(vm.runInContext('rawView.yMin', context), 22.5);
      assert.equal(vm.runInContext('rawView.yMax', context), 77.5);
      document.getElementById('rawAutoscaleBtn').handlers.click[0]();
    }
  }
});

test('begrenzt und verwirft Rohdaten-Touch-Auswahlen korrekt', () => {
  const { document, context } = createApp(createDevice());
  const canvas = document.getElementById('rawCanvas');
  canvas.getBoundingClientRect = () => ({ left: 0, top: 0, width: 1000, height: 420 });
  vm.runInContext('collectedSamples = Array.from({ length: 101 }, (_, i) => i); rawAutoscale();', context);
  const first = { pointerId: 1, pointerType: 'touch', button: 0, isPrimary: true };
  const second = { ...first, pointerId: 2, isPrimary: false };

  canvas.handlers.pointerdown[0]({ ...first, clientX: 999, clientY: 419 });
  canvas.handlers.pointerup[0]({ ...first, clientX: 525, clientY: 202 });
  assert.equal(vm.runInContext('rawView.xMin', context), 50);
  assert.equal(vm.runInContext('rawView.xMax', context), 100);
  assert.equal(vm.runInContext('rawView.yMin', context), -5);
  assert.equal(vm.runInContext('rawView.yMax', context), 50);

  document.getElementById('rawAutoscaleBtn').handlers.click[0]();
  canvas.handlers.pointerdown[0]({ ...first, clientX: 297.5, clientY: 111 });
  canvas.handlers.pointerdown[0]({ ...second, clientX: 400, clientY: 150 });
  canvas.handlers.pointerup[0]({ ...second, clientX: 752.5, clientY: 293 });
  assert.equal(vm.runInContext('rawDrag.pointerId', context), 1);
  canvas.handlers.pointercancel[0](first);
  canvas.handlers.pointerup[0]({ ...first, clientX: 752.5, clientY: 293 });
  assert.equal(vm.runInContext('rawDrag', context), null);
  assert.equal(vm.runInContext('rawView.xMin', context), 0);
  assert.equal(vm.runInContext('rawView.xMax', context), 100);
});

test('zeigt Rohdaten beim Tippen und erhält Maus-Hover und Mausrad-Zoom', () => {
  const { document, context } = createApp(createDevice());
  const canvas = document.getElementById('rawCanvas');
  const hover = document.getElementById('rawHoverInfo');
  canvas.getBoundingClientRect = () => ({ left: 0, top: 0, width: 1000, height: 420 });
  vm.runInContext('collectedSamples = Array.from({ length: 101 }, (_, i) => i); rawAutoscale();', context);
  const pointer = { pointerId: 1, pointerType: 'touch', button: 0, isPrimary: true };

  canvas.handlers.pointerdown[0]({ ...pointer, clientX: 525, clientY: 202 });
  canvas.handlers.pointerup[0]({ ...pointer, clientX: 525, clientY: 202 });
  canvas.handlers.pointerleave[0](pointer);
  assert.equal(hover.textContent, '#50 | 0.058 s | 50');
  assert.equal(vm.runInContext('rawView.xMin', context), 0);
  assert.equal(vm.runInContext('rawView.xMax', context), 100);

  canvas.handlers.pointermove[0]({ pointerType: 'mouse', clientX: 297.5, clientY: 202 });
  assert.match(hover.textContent, /^#25 /);
  canvas.handlers.pointerleave[0]({ pointerType: 'mouse' });
  assert.equal(hover.textContent, '-');
  let prevented = false;
  canvas.handlers.wheel[0]({ clientX: 525, clientY: 202, deltaY: -1, preventDefault() { prevented = true; } });
  assert.equal(prevented, true);
  assert.equal(vm.runInContext('rawView.xMax - rawView.xMin', context), 80);
  canvas.handlers.dblclick[0]();
  assert.equal(vm.runInContext('rawView.xMax - rawView.xMin', context), 100);
});

test('meldet einen für die VMD zu großen Zeitbereich', async () => {
  const { document, context } = createApp(createDevice());
  const element = id => document.getElementById(id);
  vm.runInContext(`
    collectedSamples = Array(70000).fill(0);
    lastSpectrogram = { windowSize: 65536, hopSize: 1000, frames: [[0], [0]], bins: 1 };
    syncVmdRangeFromZoom();
  `, context);

  assert.equal(element('vmdLength').value, '66536');
  await element('vmdRun').handlers.click[0]();
  assert.match(element('vmdStatus').textContent, /höchstens 65536 Samples/);
});
