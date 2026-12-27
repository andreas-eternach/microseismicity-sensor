(function (global) {
  'use strict';

  const FRAME_SYNC = [0xAA, 0x55];

  function buildReceiverFrameBytes(samples) {
    const out = new Uint8Array(samples.length * (FRAME_SYNC.length + 4));
    const view = new DataView(out.buffer);
    for (let i = 0; i < samples.length; i++) {
      let value = Math.round(samples[i]);
      value = Math.max(-32768, Math.min(32767, value));
      const base = i * (FRAME_SYNC.length + 4);
      out[base] = FRAME_SYNC[0];
      out[base + 1] = FRAME_SYNC[1];
      view.setInt32(base + FRAME_SYNC.length, value, true);
    }
    return out;
  }

  async function gzipBytes(rawBytes) {
    if (typeof CompressionStream !== 'function') return null;
    const stream = new Blob([rawBytes]).stream().pipeThrough(new CompressionStream('gzip'));
    return new Uint8Array(await new Response(stream).arrayBuffer());
  }

  async function gunzipBytes(compressedBytes) {
    if (typeof DecompressionStream !== 'function') {
      throw new Error('Dieser Browser unterstützt DecompressionStream für .gz-Dateien nicht.');
    }
    const stream = new Blob([compressedBytes]).stream().pipeThrough(new DecompressionStream('gzip'));
    return new Uint8Array(await new Response(stream).arrayBuffer());
  }

  function decodeFramedInt32(payload) {
    const values = [];
    const view = new DataView(payload.buffer, payload.byteOffset, payload.byteLength);
    const frameSize = FRAME_SYNC.length + 4;
    for (let offset = 0; offset + frameSize <= payload.length;) {
      if (payload[offset] !== FRAME_SYNC[0] || payload[offset + 1] !== FRAME_SYNC[1]) {
        offset++;
        continue;
      }
      values.push(view.getInt32(offset + 2, true));
      offset += frameSize;
    }
    return values;
  }

  function decodePlainInt32(payload) {
    const values = [];
    const view = new DataView(payload.buffer, payload.byteOffset, payload.byteLength);
    const completeBytes = Math.floor(payload.length / 4) * 4;
    for (let offset = 0; offset < completeBytes; offset += 4) {
      values.push(view.getInt32(offset, true));
    }
    return values;
  }

  function decodeFilePayload(payload) {
    const framed = decodeFramedInt32(payload);
    if (framed.length > 0) return { values: framed, mode: 'framed-int32' };
    const plain = decodePlainInt32(payload);
    return plain.length > 0
      ? { values: plain, mode: 'plain-int32' }
      : { values: [], mode: 'none' };
  }

  function buildExportFilename(sampleCount, sampleRateHz) {
    const now = new Date();
    const yy = String(now.getFullYear()).slice(-2);
    const MM = String(now.getMonth() + 1).padStart(2, '0');
    const dd = String(now.getDate()).padStart(2, '0');
    const HH = String(now.getHours()).padStart(2, '0');
    const mm = String(now.getMinutes()).padStart(2, '0');
    const ss = String(now.getSeconds()).padStart(2, '0');
    const timestamp = `${yy}${MM}${dd}${HH}${mm}${ss}`;
    const elapsedSec = (sampleCount / sampleRateHz).toFixed(3).replace('.', '_');
    return `wifi_data_cycle_1_${timestamp}_samples_${sampleCount}_time_${elapsedSec}s.bin.gz`;
  }

  function downloadBlob(blob, filename) {
    const url = URL.createObjectURL(blob);
    const link = document.createElement('a');
    link.href = url;
    link.download = filename;
    document.body.appendChild(link);
    link.click();
    link.remove();
    URL.revokeObjectURL(url);
  }

  async function loadFiles(fileList) {
    const allValues = [];
    const modes = [];
    for (const file of Array.from(fileList)) {
      let payload = new Uint8Array(await file.arrayBuffer());
      if (file.name.toLowerCase().endsWith('.gz')) payload = await gunzipBytes(payload);
      const decoded = decodeFilePayload(payload);
      if (decoded.values.length > 0) {
        allValues.push(...decoded.values);
        modes.push(`${file.name}=${decoded.mode}:${decoded.values.length}`);
      }
    }
    return { values: allValues, modes };
  }

  global.BinGzTools = {
    FRAME_SYNC,
    buildReceiverFrameBytes,
    gzipBytes,
    gunzipBytes,
    decodeFramedInt32,
    decodePlainInt32,
    decodeFilePayload,
    buildExportFilename,
    downloadBlob,
    loadFiles
  };
})(window);
