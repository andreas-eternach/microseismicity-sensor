(function (global) {
  'use strict';

  function fft(real, imag, inverse) {
    const n = real.length;
    for (let i = 1, j = 0; i < n; i++) {
      let bit = n >> 1;
      while (j & bit) {
        j ^= bit;
        bit >>= 1;
      }
      j ^= bit;
      if (i < j) {
        [real[i], real[j]] = [real[j], real[i]];
        [imag[i], imag[j]] = [imag[j], imag[i]];
      }
    }

    for (let size = 2; size <= n; size *= 2) {
      const angle = (inverse ? 2 : -2) * Math.PI / size;
      const stepReal = Math.cos(angle);
      const stepImag = Math.sin(angle);
      for (let start = 0; start < n; start += size) {
        let wr = 1;
        let wi = 0;
        for (let j = 0; j < size / 2; j++) {
          const a = start + j;
          const b = a + size / 2;
          const tr = wr * real[b] - wi * imag[b];
          const ti = wr * imag[b] + wi * real[b];
          real[b] = real[a] - tr;
          imag[b] = imag[a] - ti;
          real[a] += tr;
          imag[a] += ti;
          const nextWr = wr * stepReal - wi * stepImag;
          wi = wr * stepImag + wi * stepReal;
          wr = nextWr;
        }
      }
    }
    if (inverse) {
      for (let i = 0; i < n; i++) {
        real[i] /= n;
        imag[i] /= n;
      }
    }
  }

  async function decompose(samples, options = {}) {
    const { modes = 3, alpha = 2000, tau = 0, dc = true,
      tolerance = 1e-7, maxIterations = 500, shouldCancel = () => false } = options;
    if (!samples || !Number.isInteger(samples.length) || samples.length < 2 || samples.length > 65536) {
      throw new RangeError('Das Signal muss zwischen 2 und 65536 Samples enthalten.');
    }
    if (!Number.isInteger(modes) || modes < 1 || modes > 10 ||
        !Number.isFinite(alpha) || alpha <= 0 ||
        !Number.isFinite(tau) || tau < 0 ||
        !Number.isFinite(tolerance) || tolerance <= 0 ||
        !Number.isInteger(maxIterations) || maxIterations < 1) {
      throw new RangeError('Ungültige VMD-Parameter.');
    }
    for (const sample of samples) {
      if (!Number.isFinite(sample)) throw new TypeError('Das Signal enthält ungültige Samples.');
    }

    // Reflect around both ends, including odd-length signals, before transforming.
    const n = 2 ** Math.ceil(Math.log2(samples.length * 2));
    const offset = Math.floor((n - samples.length) / 2);
    const inputReal = new Float64Array(n);
    const inputImag = new Float64Array(n);
    for (let i = 0; i < n; i++) {
      let index = ((i - offset) % (2 * samples.length) + 2 * samples.length) % (2 * samples.length);
      if (index >= samples.length) index = 2 * samples.length - 1 - index;
      inputReal[i] = samples[index];
    }
    fft(inputReal, inputImag, false);

    const bins = n / 2 + 1;
    const real = Array.from({ length: modes }, () => new Float64Array(bins));
    const imag = Array.from({ length: modes }, () => new Float64Array(bins));
    const sumReal = new Float64Array(bins);
    const sumImag = new Float64Array(bins);
    const lambdaReal = new Float64Array(bins);
    const lambdaImag = new Float64Array(bins);
    const centers = Float64Array.from({ length: modes }, (_, k) => k / (2 * modes));
    let iterations = 0;
    let converged = false;

    while (iterations < maxIterations) {
      if (shouldCancel()) throw new Error('VMD-Berechnung abgebrochen: Die Daten wurden geändert.');
      let difference = 0;
      let energy = 0;
      for (let k = 0; k < modes; k++) {
        let weightedFrequency = 0;
        let modeEnergy = 0;
        for (let f = 0; f < bins; f++) {
          const oldReal = real[k][f];
          const oldImag = imag[k][f];
          const denominator = 1 + alpha * (f / n - centers[k]) ** 2;
          const nextReal = (inputReal[f] - (sumReal[f] - oldReal) - lambdaReal[f] / 2) / denominator;
          const nextImag = (inputImag[f] - (sumImag[f] - oldImag) - lambdaImag[f] / 2) / denominator;
          real[k][f] = nextReal;
          imag[k][f] = nextImag;
          sumReal[f] += nextReal - oldReal;
          sumImag[f] += nextImag - oldImag;
          difference += (nextReal - oldReal) ** 2 + (nextImag - oldImag) ** 2;
          const power = nextReal ** 2 + nextImag ** 2;
          energy += power;
          modeEnergy += power;
          weightedFrequency += (f / n) * power;
        }
        if (!(dc && k === 0) && modeEnergy > 0) centers[k] = weightedFrequency / modeEnergy;
      }
      for (let f = 0; f < bins; f++) {
        lambdaReal[f] += tau * (sumReal[f] - inputReal[f]);
        lambdaImag[f] += tau * (sumImag[f] - inputImag[f]);
      }
      iterations++;
      if (difference <= tolerance * Math.max(energy, Number.EPSILON)) {
        converged = true;
        break;
      }
      if (iterations % 5 === 0) await new Promise(resolve => setTimeout(resolve, 0));
    }

    const result = real.map((modeReal, k) => {
      const spectrumReal = new Float64Array(n);
      const spectrumImag = new Float64Array(n);
      spectrumReal.set(modeReal);
      spectrumImag.set(imag[k]);
      spectrumImag[0] = 0;
      spectrumImag[n / 2] = 0;
      for (let f = 1; f < n / 2; f++) {
        spectrumReal[n - f] = spectrumReal[f];
        spectrumImag[n - f] = -spectrumImag[f];
      }
      fft(spectrumReal, spectrumImag, true);
      return spectrumReal.slice(offset, offset + samples.length);
    });
    return { modes: result, frequencies: Array.from(centers), iterations, converged };
  }

  global.VmdTools = { decompose };
})(typeof window === 'undefined' ? globalThis : window);
