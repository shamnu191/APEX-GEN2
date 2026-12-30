/* Shared single-day/inclusive-range calendar. Existing ISO query fields remain
   authoritative; operational single-date fields are never converted. */
(() => {
  'use strict';
  const iso=d=>`${String(d.getFullYear()).padStart(4,'0')}-${String(d.getMonth()+1).padStart(2,'0')}-${String(d.getDate()).padStart(2,'0')}`;
  const parse=v=>{if(!/^\d{4}-\d{2}-\d{2}$/.test(v||''))return null;const [y,m,d]=v.split('-').map(Number),r=new Date(y,m-1,d,12);return iso(r)===v?r:null;};
  const display=v=>window.ApexDates.format(v);
  const widgets=()=>[...document.querySelectorAll('.apex-date-range')];
  const bounds=w=>[w.querySelector('[data-range-bound="from"]'),w.querySelector('[data-range-bound="to"]')];
  // Keep the server's minimum until the Saudi clock is ready. Refresh it at
  // each interaction, including a picker left open across Saudi midnight.
  function minimum(w){
    if(!w)return '';
    if(w.dataset.dateRule==='future' && window.ApexBusinessDates){
      const day=parse(window.ApexBusinessDates.today());
      day.setDate(day.getDate()+1);
      const tomorrow=iso(day);
      if(!w.dataset.minDate || w.dataset.minDate<tomorrow)w.dataset.minDate=tomorrow;
    }
    return w.dataset.minDate||'';
  }
  function refresh(w){const [a,b]=bounds(w),t=w.querySelector('[data-range-display]');if(!a||!b||!t)return;t.textContent=a.value&&b.value&&a.value!==b.value?`${display(a.value)} – ${display(b.value)}`:display(a.value||b.value)||w.dataset.datePlaceholder||'Select Date';}
  function commit(w,a,b){
    const scope=w.closest('form')||document;
    for(const other of widgets().filter(x=>x.dataset.dateRange===w.dataset.dateRange&&(x.closest('form')||document)===scope)){
      const [from,to]=bounds(other);from.value=a;to.value=b;
      refresh(other);for(const input of [from,to]){input.dispatchEvent(new Event('input',{bubbles:true}));input.dispatchEvent(new Event('change',{bubbles:true}));}
      other.dispatchEvent(new CustomEvent('apex:date-selected',{bubbles:true,detail:{from:a,to:b}}));
    }
  }
  function decorate(a,b,label){
    const w=document.createElement('div');w.className='apex-date-range';w.dataset.dateRange=a.name||a.dataset.configField||a.id;w.dataset.dateLabel=label;
    w.innerHTML='<button type="button" class="apex-range-trigger" aria-haspopup="dialog" aria-expanded="false"><span data-range-display>Select Date</span><span aria-hidden="true">▾</span></button>';
    const oldB=b.closest('label'),oldA=a.closest('label');a.before(w);
    for(const [input,bound] of [[a,'from'],[b,'to']]){input.type='hidden';input.dataset.rangeBound=bound;input.required=false;input.disabled=false;w.append(input);}
    if(oldB&&oldB!==oldA&&!oldB.querySelector('input,select,textarea'))oldB.hidden=true;
    if(oldA)for(const node of oldA.childNodes){if(node.nodeType===Node.TEXT_NODE&&node.textContent.trim())node.textContent=label+' ';else if(node instanceof HTMLElement&&node.tagName==='SPAN')node.textContent=label;}
    return w;
  }
  function discover(){
    for(const a of document.querySelectorAll('input[type="date"]')){
      if(a.closest('.apex-date-range')||a.dataset.businessDate||a.hasAttribute('data-saudi-calendar'))continue;
      const key=a.name||a.dataset.configField||'',match=key.match(/^(.*)_from$/);
      const form=a.form,scope=form||a.closest('.smart-custom-dates');
      if(!scope||form&&form.method.toLowerCase()!=='get')continue;
      if(match){
        const b=[...scope.querySelectorAll('input')].find(x=>(x.name||x.dataset.configField)===match[1]+'_to');if(!b)continue;
        const label=(a.getAttribute('aria-label')||a.closest('label')?.textContent||match[1]+' Date').trim().replace(/\bFrom\b/gi,'').replace(/\s+/g,' ').trim()||'Date';decorate(a,b,label);
      }else if(['payment_date','requested_date'].includes(key)){
        let b=scope.querySelector(`[name="${key}_to"]`);if(!b){b=document.createElement('input');b.type='hidden';b.name=key+'_to';b.value=new URLSearchParams(location.search).get(b.name)||a.value;a.after(b);}
        decorate(a,b,a.getAttribute('aria-label')||key.replaceAll('_',' ').replace(/\b\w/g,x=>x.toUpperCase()));
      }
    }
  }
  const dialog=document.createElement('dialog');dialog.className='apex-range-dialog';dialog.id='apexRangeCalendar';dialog.setAttribute('aria-labelledby','apexRangeTitle');
  dialog.innerHTML='<div class="apex-range-head"><strong id="apexRangeTitle">Select Date</strong><button type="button" class="btn btn-ghost btn-small" data-range-cancel aria-label="Close calendar">×</button></div><div class="apex-range-entry" data-workspace-ignore><input aria-label="From date" data-range-first inputmode="numeric" placeholder="DD-MM-YYYY" autocomplete="off"><input aria-label="To date" data-range-last inputmode="numeric" placeholder="DD-MM-YYYY" autocomplete="off"></div><div class="apex-range-month" data-workspace-ignore><button type="button" class="btn btn-ghost btn-small" data-prev aria-label="Previous month">‹</button><select data-month aria-label="Calendar month"></select><select data-year aria-label="Calendar year"></select><button type="button" class="btn btn-ghost btn-small" data-next aria-label="Next month">›</button></div><div class="apex-range-weekdays" aria-hidden="true"><span>Su</span><span>Mo</span><span>Tu</span><span>We</span><span>Th</span><span>Fr</span><span>Sa</span></div><div class="apex-range-days" role="group" aria-label="Choose one date or two date boundaries"></div><span class="apex-range-hint" role="status" aria-live="polite"></span><div class="apex-range-error" role="alert"></div><div class="apex-range-actions"><button type="button" class="btn btn-ghost btn-small" data-range-clear>Clear</button><button type="button" class="btn btn-secondary btn-small" data-range-cancel>Cancel</button><button type="button" class="btn btn-primary btn-small" data-range-use disabled>Apply</button></div>';
  document.body.append(dialog);
  const $=s=>dialog.querySelector(s),days=$('.apex-range-days'),month=$('[data-month]'),year=$('[data-year]'),use=$('[data-range-use]'),error=$('.apex-range-error');
  let single=null;
  let active=null,start='',end='',view=new Date(),replaceOnPick=false;
  for(let m=0;m<12;m++)month.add(new Option(new Date(2026,m,1).toLocaleString('en-GB',{month:'short'}),String(m)));
  const firstField=$('[data-range-first]'),lastField=$('[data-range-last]');
  function editBounds(){
    const a=firstField.value.trim(),b=lastField.value.trim();
    const from=window.ApexDates.parse(a),to=window.ApexDates.parse(b);
    const min=minimum(active),max=active?.dataset.maxDate;
    const msg=!from||b&&!to?'Enter a valid date in DD-MM-YYYY format.':
      to&&to<from?'The end date must be on or after the start date.':
      min&&from<min&&active?.dataset.dateRule==='future'?'Select a date after today in Saudi Arabia.':
      min&&from<min||max&&(to||from)>max?'Choose dates inside the allowed range.':'';
    error.textContent=msg;use.disabled=!!msg;
    if(msg)return false;
    start=from;end=to;view=parse(from);render();return true;
  }
  for(const field of [firstField,lastField]){
    field.addEventListener('input',()=>{
      if(replaceOnPick && field===firstField)lastField.value='';
      replaceOnPick=false;
      editBounds();
    });
    field.addEventListener('keydown',e=>{if(e.key==='Enter'){e.preventDefault();if(editBounds())use.click();}});
  }
  function render(focus){
    const range=!single;
    dialog.querySelector('.apex-range-entry').hidden=!range;
    if(range){firstField.value=display(start);lastField.value=display(end);}
    // Date controls which explicitly opt in start at their earliest selectable month.
    const floor = single ? (single.input.hasAttribute('data-future-calendar') && parse(single.input.min))
                         : active?.dataset.dateRule==='future' && parse(minimum(active));
    if (floor && view < floor) view = floor;
    $('[data-prev]').disabled = !!floor && view.getFullYear()===floor.getFullYear() && view.getMonth()===floor.getMonth();
    for (const option of month.options) option.disabled = !!floor && view.getFullYear()===floor.getFullYear() && Number(option.value)<floor.getMonth();
    month.value=String(view.getMonth());year.replaceChildren();for(let y=floor ? floor.getFullYear() : Math.min(1900,view.getFullYear());y<=Math.max(new Date().getFullYear()+50,view.getFullYear());y++)year.add(new Option(String(y),String(y)));year.value=String(view.getFullYear());days.replaceChildren();
    const y=view.getFullYear(),m=view.getMonth(),first=new Date(y,m,1,12).getDay(),count=new Date(y,m+1,0,12).getDate();
    for(let n=0;n<first;n++)days.append(document.createElement('span'));
    for(let n=1;n<=count;n++){
      const d=new Date(y,m,n,12),value=iso(d),button=document.createElement('button');button.type='button';button.textContent=String(n);button.dataset.date=value;
      button.disabled=single?!!((single.input.min&&value<single.input.min.slice(0,10))||(single.input.max&&value>single.input.max.slice(0,10))):
        !!((active?.dataset.minDate&&value<active.dataset.minDate)||(active?.dataset.maxDate&&value>active.dataset.maxDate));
      button.classList.toggle('weekend',d.getDay()===5||d.getDay()===6);button.setAttribute('aria-label',display(value));button.setAttribute('aria-pressed',String(value===start||value===end));button.dataset.inRange=String(!!start&&!!end&&value>=start&&value<=end);
      button.onclick=()=>{error.textContent='';if(single){single.set(value);dialog.close();return;}if(replaceOnPick||!start||end){start=value;end='';}else{[start,end]=[start,value].sort();}replaceOnPick=false;render(value);};
      button.onkeydown=e=>{const shifts={ArrowLeft:-1,ArrowRight:1,ArrowUp:-7,ArrowDown:7};if(!(e.key in shifts))return;e.preventDefault();const next=parse(value);next.setDate(next.getDate()+shifts[e.key]);view=next;render(iso(next));};days.append(button);
    }
    $('.apex-range-hint').textContent=single?(display(start)||'Choose a date.'):!start?'Choose a date, or choose two dates for a range.':!end?`${display(start)} · Apply this day, or select another date for a range.`:`${display(start)} – ${display(end)}`;
    use.hidden=!!single;use.disabled=!start||!!(range&&floor&&start<iso(floor));if(focus)days.querySelector(`[data-date="${focus}"]`)?.focus();
  }
  function pick(input,set){
    single={input,set};active=null;start=window.ApexDates.parse(input.value)||input.value.slice(0,10);end='';
    view=parse(start)||parse(window.ApexBusinessDates?.today())||new Date();
    error.textContent='';$('strong').textContent='Select Date';render();dialog.showModal();
    days.querySelector('[aria-pressed="true"]')?.focus();
  }
  function open(w){
    single=null;
    active=w;
    if(w.dataset.dateRule==='planned')w.dataset.minDate=window.ApexBusinessDates.today();
    const [a,b]=bounds(w);
    start=a.value;
    end=b.value&&b.value!==a.value?b.value:'';
    if(start&&end&&end<start)[start,end]=[end,start];
    const future=w.dataset.dateRule==='future';
    const min=minimum(w);
    // Reopening a saved single day starts a fresh selection on the first click.
    // Never carry an expired boundary into a revised delivery window.
    if(future && start && start<min)start=end='';
    replaceOnPick=!!(future && start);
    view=parse(start)||parse(end)||parse(future ? min : window.ApexBusinessDates?.today())||new Date();
    error.textContent='';
    $('strong').textContent=w.dataset.dateLabel||'Select Date';
    render();
    w.querySelector('.apex-range-trigger').setAttribute('aria-expanded','true');
    dialog.showModal();
  }
  function mount(){discover();for(const w of widgets()){refresh(w);const trigger=w.querySelector('.apex-range-trigger');if(!trigger||trigger.dataset.rangeReady)continue;trigger.dataset.rangeReady='1';trigger.setAttribute('aria-label',w.dataset.dateLabel||'Select Date');trigger.onclick=()=>open(w);}}
  function validate(root=document){for(const w of root.querySelectorAll('.apex-date-range')){const [a,b]=bounds(w);if((a.value&&!parse(a.value))||(b.value&&!parse(b.value))||(a.value&&b.value&&a.value>b.value)){open(w);error.textContent='Choose valid date boundaries.';return false;}}return true;}
  $('[data-prev]').onclick=()=>{view=new Date(view.getFullYear(),view.getMonth()-1,1,12);render();};$('[data-next]').onclick=()=>{view=new Date(view.getFullYear(),view.getMonth()+1,1,12);render();};month.onchange=()=>{view=new Date(view.getFullYear(),+month.value,1,12);render();};year.onchange=()=>{view=new Date(+year.value,view.getMonth(),1,12);render();};
  use.onclick=()=>{if(active&&editBounds()){commit(active,start,end||start);dialog.close();}};$('[data-range-clear]').onclick=()=>{if(single)single.set('');else if(active)commit(active,'','');dialog.close();};dialog.querySelectorAll('[data-range-cancel]').forEach(b=>b.onclick=()=>dialog.close());
  dialog.addEventListener('close',()=>{if(single){single.input.focus();single=null;}active?.querySelector('.apex-range-trigger')?.setAttribute('aria-expanded','false');active?.querySelector('.apex-range-trigger')?.focus();});
  document.addEventListener('submit',e=>{if(e.target instanceof HTMLFormElement&&!validate(e.target))e.preventDefault();},true);
  window.apexDateRanges={mount,refresh(w){minimum(w);refresh(w);},commit,validate,pick,minimum};
  let scheduled=false;new MutationObserver(records=>{if(records.every(r=>dialog.contains(r.target)||r.target.matches?.('[data-range-display]')))return;if(!scheduled){scheduled=true;requestAnimationFrame(()=>{scheduled=false;mount();});}}).observe(document.body,{childList:true,subtree:true});
  document.addEventListener('DOMContentLoaded',mount);mount();
})();
