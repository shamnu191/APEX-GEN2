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
    let maximum=0n,signature=null,token=null,unit='';
    // Keep controlled material decimals exact even beyond Number.MAX_SAFE_INTEGER.
    const toScaled=raw=>{
      const text=String(raw).trim();
      if(!unit){
        if(!/^[0-9]{1,19}$/.test(text)||BigInt(text)>maxBigInt)throw new Error('Enter a whole Relocation Quantity.');
        return BigInt(text);
      }
      if(!/^(?:[0-9]{1,19}(?:[.][0-9]{1,9})?|[.][0-9]{1,9})$/.test(text))
        throw new Error('Enter the stock quantity with up to nine decimal places.');
      const [whole,fraction='']=text.split('.');
      return BigInt((whole||'0')+fraction.padEnd(9,'0'));
    };
    const plain=n=>{
      if(!unit)return n.toString();
      const digits=n.toString().padStart(10,'0');
      return digits.slice(0,-9)+('.'+digits.slice(-9)).replace(/0+$/,'').replace(/[.]$/,'');
    };
    const label=n=>unit ? plain(n)+' '+unit : n.toLocaleString()+' pcs';
    const value=()=>{
      const n=toScaled(input.value);
      if(n<=0n)throw new Error('Enter a positive Relocation Quantity.');
      if(n>maximum)throw new Error('Relocation Quantity exceeds the physical source quantity ('+label(maximum)+').');
      return plain(n);
    };
    const paint=()=>{
      try{
        const qty=toScaled(value());
        if(remaining)remaining.textContent=label(maximum-qty);
        input.removeAttribute('aria-invalid');
      }catch(_){if(remaining)remaining.textContent='—';input.setAttribute('aria-invalid','true');}
    };
    input.addEventListener('input',paint);
    input.addEventListener('wheel',()=>{if(input.type==='number')input.blur();},{passive:true});
    return {
      setSource(raw,stockUnit=''){
        if(typeof raw==='number'&&!Number.isSafeInteger(raw))throw new Error('Stock quantity needs an exact server refresh.');
        unit=stockUnit;
        input.maxLength=unit?29:19;
        input.inputMode=unit?'decimal':'numeric';
        input.pattern=unit?'[0-9]*([.][0-9]{1,9})?':'[0-9]+';
        maximum=toScaled(raw??'0'); signature=null;token=null;
        input.value=plain(maximum);input.dataset.sourceQty=plain(maximum);
        if(physical)physical.textContent=label(maximum);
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
