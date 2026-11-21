// Barcode scanning: the camera via BarcodeDetector where the browser has it (Chrome/Android),
// otherwise typing the digits.  Resolves with the code, or null if cancelled.
import { h } from '../util.js';
import { dialog } from './common.js';

export const scannerSupported = () => 'BarcodeDetector' in window && !!navigator.mediaDevices?.getUserMedia;

export async function scan() {
  let stream = null;
  let stop = false;
  let found = null;
  const manual = h('input', { type: 'text', inputmode: 'numeric', placeholder: 'or type the digits under the barcode', 'aria-label': 'barcode digits' });
  const video = h('video', { playsinline: true, muted: true, style: { width: '100%', borderRadius: '10px', background: '#000', maxHeight: '45vh' } });
  const status = h('p', { class: 'muted' }, scannerSupported() ? 'Point the camera at a barcode…' : 'This browser cannot scan with the camera; type the number instead.');
  const body = [scannerSupported() ? video : null, status, manual];
  const done = dialog({
    title: 'Scan a barcode', body,
    actions: [{ label: 'Cancel', value: null }, { label: 'Use typed code', cls: 'primary', onclick: () => manual.value.trim() || false }],
    onClose: () => { stop = true; stream?.getTracks().forEach((t) => t.stop()); },
  });
  if (scannerSupported()) {
    try {
      stream = await navigator.mediaDevices.getUserMedia({ video: { facingMode: 'environment' } });
      video.srcObject = stream;
      await video.play();
      const det = new BarcodeDetector({ formats: ['ean_13', 'ean_8', 'upc_a', 'upc_e', 'code_128', 'code_39', 'qr_code'] });
      (async function loop() {
        while (!stop) {
          try {
            const codes = await det.detect(video);
            if (codes.length) { found = codes[0].rawValue; status.textContent = `Found ${found}`; manual.value = found; document.querySelector('dialog .btn.primary')?.click(); return; }
          } catch { /* keep trying */ }
          await new Promise((r) => setTimeout(r, 250));
        }
      })();
    } catch (e) {
      status.textContent = `Camera unavailable (${e.name}); type the number instead.`;
    }
  }
  return done;
}
