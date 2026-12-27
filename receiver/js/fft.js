(function (global) {
  'use strict';

  function rectangularWindow(n) {
    return new Float32Array(n).fill(1);
  }

  function hannWindow(n) {
    const window = new Float32Array(n);
    for (let i = 0; i < n; i++) {
      window[i] = 0.5 - 0.5 * Math.cos((2 * Math.PI * i) / Math.max(1, n - 1));
    }
    return window;
  }

  function hammingWindow(n) {
    const window = new Float32Array(n);
    for (let i = 0; i < n; i++) {
      window[i] = 0.54 - 0.46 * Math.cos((2 * Math.PI * i) / Math.max(1, n - 1));
    }
    return window;
  }

  function buildWindow(n, key) {
    if (key === 'hamming') return hammingWindow(n);
    if (key === 'rectangular') return rectangularWindow(n);
    return hannWindow(n);
  }

  function windowLabel(key) {
    if (key === 'hamming') return 'Hamming';
    if (key === 'rectangular') return 'Rechteck';
    return 'Hann';
  }

  function removeDrift(samples, movingWindow = 257) {
    const window = Math.max(3, Math.min(movingWindow, samples.length));
    const kernelSize = window % 2 === 0 ? window + 1 : window;
    const radius = Math.floor(kernelSize / 2);
    const detrended = new Float64Array(samples.length);

    for (let i = 0; i < samples.length; i++) {
      const start = Math.max(0, i - radius);
      const end = Math.min(samples.length - 1, i + radius);
      let sum = 0;
      for (let j = start; j <= end; j++) sum += samples[j];
      detrended[i] = samples[i] - sum / kernelSize;
    }
    return detrended;
  }

  function fftMagnitude(samples, windowKey) {
    const n = samples.length;
    const window = buildWindow(n, windowKey);
    const windowSum = window.reduce((sum, value) => sum + value, 0);
    const safeWindowSum = Math.max(1e-12, windowSum);
    const magnitudes = new Array(Math.floor(n / 2) + 1);

    for (let k = 0; k < magnitudes.length; k++) {
      let real = 0;
      let imag = 0;
      for (let t = 0; t < n; t++) {
        const angle = -2 * Math.PI * k * t / n;
        const value = samples[t] * window[t];
        real += value * Math.cos(angle);
        imag += value * Math.sin(angle);
      }
      magnitudes[k] = Math.sqrt(real * real + imag * imag) / safeWindowSum;
    }
    return magnitudes;
  }

  function stftMagnitudes(samples, windowSize, hopSize, windowKey) {
    const frames = [];
    if (samples.length < windowSize) {
      const padded = samples.slice();
      while (padded.length < windowSize) padded.push(0);
      frames.push(fftMagnitude(padded, windowKey));
      return frames;
    }

    for (let start = 0; start + windowSize <= samples.length; start += hopSize) {
      frames.push(fftMagnitude(samples.slice(start, start + windowSize), windowKey));
    }
    return frames;
  }

  function effectiveNfft(samplesLength, requestedNfft) {
    const maxPowerOfTwo = samplesLength >= 16
      ? 2 ** Math.floor(Math.log2(samplesLength))
      : 16;
    return Math.max(16, Math.min(requestedNfft, maxPowerOfTwo));
  }

  global.FftTools = {
    rectangularWindow,
    hannWindow,
    hammingWindow,
    buildWindow,
    windowLabel,
    removeDrift,
    fftMagnitude,
    stftMagnitudes,
    effectiveNfft
  };
})(window);
