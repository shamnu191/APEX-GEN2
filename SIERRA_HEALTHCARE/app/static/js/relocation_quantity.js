/* Shared quantity entry for Inventory and operational 3D relocation.
 * No client stock calculations are posted as truth; the server rechecks the lot.
 */
(() => {
  'use strict';
  const maxBigInt = 9223372036854775807n;
  const uuid = () => {
    if (globalThis.crypto?.randomUUID) return crypto.randomUUID();
    if (!globalThis.crypto?.getRandomValues) throw new Error('Secure relocation confirmation is unavailable. Reload using a supported browser.');
    const bytes = crypto.getRandomValues(new Uint8Array(16));
    bytes[6] = (bytes[6] & 15) | 64; bytes[8] = (bytes[8] & 63) | 128;
    const text = [...bytes].map(b => b.toString(16).padStart(2, '0')).join('');
    return `${text.slice(0,8)}-${text.slice(8,12)}-${text.slice(12,16)}-${text.slice(16,20)}-${text.slice(20)}`;
  };
  const bind = ({input, physical, remaining}) => {
    if (!input) return null;
    let stockUnit = 'pcs', maximum = 0n, signature = null, token = null;
    const value = () => {
      const raw = String(input.value || '').trim();
      if (!/^[0-9]{1,19}$/.test(raw)) throw new Error('Enter a positive whole Relocation Quantity.');
      const result = BigInt(raw);
      if (result <= 0n || result > maxBigInt) throw new Error('Enter a positive whole Relocation Quantity.');
      if (result > maximum) throw new Error(`Relocation Quantity cannot exceed the current physical source quantity (${maximum.toLocaleString()}).`);
      return result.toString();
    };
    const paint = () => {
      try { const qty = BigInt(value()); if (remaining) remaining.textContent = `${(maximum - qty).toLocaleString()} ${stockUnit}`; input.removeAttribute('aria-invalid'); }
      catch (_) { if (remaining) remaining.textContent = '—'; input.setAttribute('aria-invalid', 'true'); }
    };
    input.addEventListener('input', paint); // Never rebuild or reset a live input.
    input.addEventListener('wheel', () => { if (input.type === 'number') input.blur(); }, {passive: true});
    return {
      setSource(raw, unit) {
        stockUnit = unit || 'pcs';
        if (typeof raw === 'number' && !Number.isSafeInteger(raw)) throw new Error('Stock quantity needs an exact server refresh.');
        const text = String(raw ?? '0').trim();
        if (!/^[0-9]{1,19}$/.test(text)) throw new Error('Stock quantity is invalid. Refresh Inventory.');
        maximum = BigInt(text); signature = null; token = null;
        input.value = maximum.toString(); input.dataset.sourceQty = maximum.toString();
        if (physical) physical.textContent = `${maximum.toLocaleString()} ${stockUnit}`;
        paint();
      },
      request(details) {
        const quantity = value();
        const next = JSON.stringify({...details, quantity});
        if (next !== signature) { token = uuid(); signature = next; }
        return {quantity, request_id: token};
      },
      value,
    };
  };
  window.ApexRelocationQuantity = Object.freeze({bind});
})();
