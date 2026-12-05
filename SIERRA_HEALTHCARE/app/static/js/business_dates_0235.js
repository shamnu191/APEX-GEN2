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
      input.addEventListener('input',()=>{initialized.add(input);const rule=input.dataset.businessDate,value=input.value;let error='';if(value){if(!/^\d{4}-\d{2}-\d{2}$/.test(value))error='Use YYYY-MM-DD.';else if((rule==='planned'&&value<today())||(['future','exp'].includes(rule)&&value<=today()))error=rule==='planned'?'Choose today or a future date (Saudi time).':'Choose a date after today (Saudi time).';else if(rule==='actual'&&value>today())error='Actual event dates cannot be in the future (Saudi time).';else if(rule==='mfg'&&value>=today())error='MFG must be before today (Saudi time).';}input.setCustomValidity(error);});
      if(input.hasAttribute('data-saudi-calendar'))calendar(input);
    }
  }
  function calendar(input){
    input.type='text';input.placeholder='YYYY-MM-DD';input.inputMode='numeric';
    const open=document.createElement('button');open.type='button';open.className='business-calendar-open';open.textContent='▦';open.setAttribute('aria-label','Choose '+(input.name.endsWith('_to')?'delivery end date':'delivery date'));
    input.after(open);const modal=document.createElement('dialog');modal.className='business-calendar';modal.setAttribute('aria-label','Saudi delivery calendar');input.parentElement.append(modal);
    let month,year;
    const button=(text,fn)=>{const b=document.createElement('button');b.type='button';b.textContent=text;b.onclick=fn;return b;};
    function render(){
      modal.replaceChildren();const header=document.createElement('header'),title=document.createElement('strong');title.textContent=new Intl.DateTimeFormat('en-GB',{month:'long',year:'numeric',timeZone:'UTC'}).format(new Date(Date.UTC(year,month,1)));
      header.append(button('‹',()=>{month--;if(month<0){month=11;year--;}render();}),title,button('›',()=>{month++;if(month>11){month=0;year++;}render();}));modal.append(header);
      const grid=document.createElement('div');grid.className='business-calendar-grid';
      for(const label of ['Sun','Mon','Tue','Wed','Thu','Fri','Sat']){const n=document.createElement('span');n.textContent=label;grid.append(n);}
      for(let i=0;i<new Date(Date.UTC(year,month,1)).getUTCDay();i++)grid.append(document.createElement('span'));
      for(let d=1;d<=new Date(Date.UTC(year,month+1,0)).getUTCDate();d++){
        const value=`${year}-${String(month+1).padStart(2,'0')}-${String(d).padStart(2,'0')}`,day=new Date(value+'T12:00:00Z').getUTCDay();
        const b=button(String(d),()=>{input.value=value;input.dispatchEvent(new Event('input',{bubbles:true}));input.dispatchEvent(new Event('change',{bubbles:true}));modal.close();input.focus();});
        b.dataset.date=value;b.disabled=!!input.min&&value<input.min||!!input.max&&value>input.max;b.classList.toggle('weekend',day===5||day===6);b.classList.toggle('selected',value===input.value);b.setAttribute('aria-label',value);b.setAttribute('aria-pressed',String(value===input.value));grid.append(b);
      }
      modal.append(grid,button('Close',()=>modal.close()));
    }
    open.onclick=()=>{if(input.disabled)return;const value=/^\d{4}-\d{2}-\d{2}$/.test(input.value)?input.value:today();year=+value.slice(0,4);month=+value.slice(5,7)-1;render();modal.showModal();};
  }
  window.ApexBusinessDates={today,mount};
  let scheduled=false;
  const refresh=()=>{if(scheduled)return;scheduled=true;requestAnimationFrame(()=>{scheduled=false;mount();});};
  document.addEventListener('DOMContentLoaded',()=>{mount();new MutationObserver(refresh).observe(document.body,{childList:true,subtree:true});});
  document.addEventListener('click',refresh,true);mount();
})();
