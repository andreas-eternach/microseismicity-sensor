const test = require('node:test');
const assert = require('node:assert/strict');
require('../js/vmd.js');

test('zerlegt gerade und ungerade Signale und rekonstruiert sie', async () => {
  for (const length of [1024, 1025]) {
    const signal = Array.from({ length }, (_, i) =>
      2 + Math.sin(2 * Math.PI * 0.05 * i) + 0.5 * Math.cos(2 * Math.PI * 0.18 * i));
    const result = await VmdTools.decompose(signal);
    assert.equal(result.converged, true);
    assert.equal(result.modes.length, 3);
    assert.ok(result.modes.every(mode => mode.length === length));
    assert.equal(result.frequencies[0], 0);
    const frequencies = result.frequencies.slice(1).sort((a, b) => a - b);
    assert.ok(Math.abs(frequencies[0] - 0.05) < 0.002);
    assert.ok(Math.abs(frequencies[1] - 0.18) < 0.002);
    let error = 0;
    let energy = 0;
    for (let i = 0; i < length; i++) {
      const reconstructed = result.modes.reduce((sum, mode) => sum + mode[i], 0);
      error += (signal[i] - reconstructed) ** 2;
      energy += signal[i] ** 2;
    }
    assert.ok(Math.sqrt(error / energy) < 0.03);
  }
});

test('behandelt Nullsignal und meldet das Iterationslimit', async () => {
  const zero = await VmdTools.decompose(new Float64Array(17));
  assert.equal(zero.converged, true);
  assert.ok(zero.modes.every(mode => mode.every(value => value === 0)));
  const limited = await VmdTools.decompose([1, 2, 3, 4], { maxIterations: 1 });
  assert.equal(limited.converged, false);
  assert.equal(limited.iterations, 1);
});

test('kann die Zentralfrequenz der ersten Mode von DC lösen', async () => {
  const signal = Array.from({ length: 1024 }, (_, i) => Math.sin(2 * Math.PI * 0.08 * i));
  const fixed = await VmdTools.decompose(signal, { modes: 1, dc: true });
  const free = await VmdTools.decompose(signal, { modes: 1, dc: false });
  assert.equal(fixed.frequencies[0], 0);
  assert.ok(Math.abs(free.frequencies[0] - 0.08) < 0.002);
});

test('lehnt ungültige Eingaben ab und unterstützt Abbruch', async () => {
  await assert.rejects(VmdTools.decompose([1]), RangeError);
  await assert.rejects(VmdTools.decompose([1, NaN]), TypeError);
  await assert.rejects(VmdTools.decompose([1, 2], { modes: 0 }), RangeError);
  await assert.rejects(VmdTools.decompose([1, 2], { shouldCancel: () => true }), /abgebrochen/);
});
