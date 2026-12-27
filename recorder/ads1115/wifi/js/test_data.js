(function (global) {
  'use strict';

  function generate(samplesCount, components) {
    const samples = new Float64Array(samplesCount);

    for (let n = 0; n < samplesCount; n++) {
      let value = 0;
      for (const component of components) {
        const magnitude = Number(component.magnitude);
        const periodInSamples = Number(component.frequencySamples);
        if (!Number.isFinite(magnitude) || !Number.isFinite(periodInSamples) || periodInSamples <= 0) {
          continue;
        }
        value += magnitude * Math.sin((2 * Math.PI * n) / periodInSamples);
      }
      samples[n] = value;
    }

    return Array.from(samples);
  }

  global.TestDataTools = { generate };
})(window);
