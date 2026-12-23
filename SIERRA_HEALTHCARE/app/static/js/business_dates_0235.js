/* Date-only Saudi business rules. No UTC slicing and no changes to stored history. */
(() => {
  'use strict';
  const today=()=>{const parts=new Intl.DateTimeFormat('en-GB-u-ca-gregory-nu-latn',{timeZone:'Asia/Riyadh',year:'numeric',month:'2-digit',day:'2-digit'}).formatToParts(new Date());const values=Object.fromEntries(parts.map(part=>[part.type,part.value]));return `${values.year}-${values.month}-${values.day}`;};
  const shift=(value,days)=>{const d=new Date(value+'T12:00:00Z');d.setUTCDate(d.getUTCDate()+days);return d.toISOString().slice(0,10);};
  const actualIds=new Set(['newDispatchDate','statusConfirmDate','transfer_date','factoryDispatchDate','oshTransferDate','whhTransferDate','wrArrivalDate','wrClearedPortDate','mpdDispatchDate','readyDispatchDate','shipmentPortArrivalDate','shipmentClearedPortDate','shipmentWarehouseArrivalDate']);
  const readyIds=new Set(['readyCommonDate']);
  const initialized=new WeakSet();
  function mount(scope=document){
    for(const input of scope.querySelectorAll('input')){
      const key=input.name||input.id;
      if(actualIds.has(key))input.dataset.businessDate='actual';
      if(readyIds.has(key)||input.hasAttribute('data-ready-date'))input.dataset.businessDate='ready';
      const mfg=input.matches('.batch-mfg,[data-k="mfg_date"],[name="mfg_date"],[data-wbc-mfg],#modalInventoryMfg'),exp=input.matches('.batch-exp,[data-k="exp_date"],[name="exp_date"],[data-wbc-exp],#modalInventoryExp');
      // Existing receipt correction modal captures authoritative originals itself;
      // return/disposal screens never acquire new-stock restrictions.
      if(!input.dataset.businessDate&&(mfg||exp)&&!location.pathname.includes('expired-return')&&!input.readOnly)input.dataset.businessDate=mfg?'mfg':'exp';
      const rule=input.dataset.businessDate;if(!rule)continue;
      const day=today(),past=shift(day,-1),future=shift(day,1);
      if(rule==='actual')input.max=day;
      if(rule==='planned')input.min=day;
      if(rule==='future'||(rule==='exp'&&(!input.value||input.value>=future)))input.min=future;
      if(rule==='mfg'&&(!input.value||input.value<=past))input.max=past;
      if((rule==='actual'||rule==='ready')&&!initialized.has(input)&&!input.value&&!input.disabled&&input.getClientRects().length){input.value=day;initialized.add(input);}
      if(input.dataset.businessReady)continue;input.dataset.businessReady='1';
      input.addEventListener('input',()=>{initialized.add(input);const rule=input.dataset.businessDate,value=input.value;let error='';if(value){if(!/^\d{4}-\d{2}-\d{2}$/.test(value))error='Use DD-MM-YYYY.';else if((rule==='planned'&&value<today())||(['future','exp'].includes(rule)&&value<=today()))error=rule==='planned'?'Choose today or a future date (Saudi time).':'Choose a date after today (Saudi time).';else if(rule==='actual'&&value>today())error='Actual event dates cannot be in the future (Saudi time).';else if(rule==='mfg'&&value>=today())error='MFG must be before today (Saudi time).';}input.setCustomValidity(error);});

    }
  }
  window.ApexBusinessDates={today,mount};
  let scheduled=false;
  const refresh=()=>{if(scheduled)return;scheduled=true;requestAnimationFrame(()=>{scheduled=false;mount();});};
  document.addEventListener('DOMContentLoaded',()=>{mount();new MutationObserver(refresh).observe(document.body,{childList:true,subtree:true});});
  document.addEventListener('click',refresh,true);mount();
})();
