/* One calendar/range field per business date. Hidden ISO bounds preserve the
   existing query contract. Calendar interactions never query the database. */
(() => {
  'use strict';
  const widgets = [...document.querySelectorAll('.apex-date-range')];
  const iso = date => `${String(date.getFullYear()).padStart(4,'0')}-${String(date.getMonth()+1).padStart(2,'0')}-${String(date.getDate()).padStart(2,'0')}`;
  function parse(value) {
    if(!/^\d{4}-\d{2}-\d{2}$/.test(value || '')) return null;
    const [year,month,day] = value.split('-').map(Number);
    const result = new Date(year,month-1,day,12);return iso(result) === value ? result : null;
  }
  const display = value => { const d=parse(value);return d ? d.toLocaleDateString('en-GB',{day:'2-digit',month:'short',year:'numeric'}) : ''; };
  function bounds(widget) { return [widget.querySelector('[data-range-bound="from"]'), widget.querySelector('[data-range-bound="to"]')]; }
  function refresh(widget) {
    const [from,to]=bounds(widget),text=widget.querySelector('[data-range-display]');
    text.textContent=from.value && to.value ? `${display(from.value)} — ${display(to.value)}` : from.value ? `From ${display(from.value)}` : to.value ? `Until ${display(to.value)}` : 'Any date';
  }
  function commit(widget,from,to) {
    // The existing toolbar and column filter can represent the same date. Keep
    // them in sync so an Apply never submits a stale second copy of the range.
    for(const other of widgets.filter(w=>w.dataset.dateRange===widget.dataset.dateRange)) {
      const [a,b]=bounds(other);a.value=from;b.value=to;refresh(other);
    }
  }
  function validate(root=document) {
    for(const widget of root.querySelectorAll('.apex-date-range')) {
      const [a,b]=bounds(widget);
      if((a.value&&!parse(a.value))||(b.value&&!parse(b.value))||(a.value&&b.value&&a.value>b.value)) {
        open(widget);error.textContent='Choose a valid start date followed by an end date.';return false;
      }
    }
    // Other existing created/update filters retain their established interface.
    const groups=new Map();
    root.querySelectorAll('input[type="date"]').forEach(input=>{
      const name=input.dataset.queryParam||input.name||'',match=name.match(/^(schedule|delivery|created|update)_(from|to)$/);if(!match)return;
      const scope=input.form||root;let entry=groups.get(scope);if(!entry){entry={};groups.set(scope,entry);}
      (entry[match[1]]||(entry[match[1]]={}))[match[2]]=input;input.setCustomValidity('');
    });
    for(const entry of groups.values())for(const pair of Object.values(entry))if(pair.from?.value&&pair.to?.value&&pair.from.value>pair.to.value){pair.to.setCustomValidity('Start Date must not be after End Date.');pair.to.reportValidity();return false;}
    return true;
  }
  window.apexDateRanges={validate};
  if(!widgets.length)return;
  const dialog=document.createElement('dialog');dialog.className='apex-range-dialog';dialog.id='apexRangeCalendar';dialog.setAttribute('aria-labelledby','apexRangeTitle');
  dialog.innerHTML=`<div class="apex-range-head"><strong id="apexRangeTitle">Date Range</strong><button type="button" class="btn btn-ghost btn-small" data-range-cancel aria-label="Close calendar">×</button></div>
    <div class="apex-range-month"><button type="button" class="btn btn-ghost btn-small" data-prev aria-label="Previous month">‹</button><select data-month aria-label="Calendar month"></select><select data-year aria-label="Calendar year"></select><button type="button" class="btn btn-ghost btn-small" data-next aria-label="Next month">›</button></div>
    <div class="apex-range-weekdays" aria-hidden="true"><span>Su</span><span>Mo</span><span>Tu</span><span>We</span><span>Th</span><span>Fr</span><span>Sa</span></div>
    <div class="apex-range-days" role="group" aria-label="Choose start and end dates"></div><span class="apex-range-hint" role="status" aria-live="polite"></span><div class="apex-range-error" role="alert"></div>
    <div class="apex-range-actions"><button type="button" class="btn btn-ghost btn-small" data-range-clear>Clear</button><button type="button" class="btn btn-secondary btn-small" data-range-cancel>Cancel</button><button type="button" class="btn btn-primary btn-small" data-range-use disabled>Use Range</button></div>`;
  document.body.append(dialog);
  const $=s=>dialog.querySelector(s),days=$('.apex-range-days'),hint=$('.apex-range-hint'),error=$('.apex-range-error'),month=$('[data-month]'),year=$('[data-year]'),use=$('[data-range-use]');
  let active=null,start='',end='',view=new Date();
  for(let m=0;m<12;m++){const option=new Option(new Date(2026,m,1).toLocaleString('en-GB',{month:'short'}),String(m));month.add(option);}
  function render(focusDate=null) {
    month.value=String(view.getMonth());year.replaceChildren();
    for(let y=Math.min(1900,view.getFullYear());y<=Math.max(new Date().getFullYear()+50,view.getFullYear());y++)year.add(new Option(String(y),String(y)));
    year.value=String(view.getFullYear());days.replaceChildren();
    const y=view.getFullYear(),m=view.getMonth(),first=new Date(y,m,1,12).getDay(),count=new Date(y,m+1,0,12).getDate();
    for(let n=0;n<first;n++)days.append(document.createElement('span'));
    for(let d=1;d<=count;d++) {
      const date=iso(new Date(y,m,d,12)),button=document.createElement('button');button.type='button';button.textContent=String(d);button.dataset.date=date;
      button.setAttribute('aria-label',display(date));button.setAttribute('aria-pressed',String(date===start||date===end));button.dataset.inRange=String(Boolean(start&&end&&date>=start&&date<=end));
      button.onclick=()=>{
        error.textContent='';
        if(!start||end){start=date;end='';}
        else if(date<start){error.textContent='End Date must not be before Start Date. Choose a later date, or Clear to restart.';return;}
        else end=date;
        render(date);
      };
      button.onkeydown=event=>{
        const offsets={ArrowLeft:-1,ArrowRight:1,ArrowUp:-7,ArrowDown:7};
        if(!(event.key in offsets))return;event.preventDefault();const target=parse(date);target.setDate(target.getDate()+offsets[event.key]);view=new Date(target.getFullYear(),target.getMonth(),1,12);render(iso(target));
      };
      days.append(button);
    }
    hint.textContent=!start?'Select a start date.':!end?`Start: ${display(start)}. Select an end date (the same day is allowed).`:`${display(start)} — ${display(end)}`;
    use.disabled=!start||!end;
    if(focusDate)days.querySelector(`[data-date="${focusDate}"]`)?.focus();
  }
  function open(widget) {
    active=widget;const [a,b]=bounds(widget);start=a.value;end=b.value;view=parse(start)||parse(end)||new Date();error.textContent='';
    $('strong').textContent=widget.dataset.dateLabel||'Date Range';render();widget.querySelector('.apex-range-trigger').setAttribute('aria-expanded','true');
    if(!dialog.open)dialog.showModal();days.querySelector(`[data-date="${start}"]`)?.focus();
  }
  widgets.forEach(w=>{refresh(w);w.querySelector('.apex-range-trigger').onclick=()=>open(w);});
  $('[data-prev]').onclick=()=>{view=new Date(view.getFullYear(),view.getMonth()-1,1,12);render();};
  $('[data-next]').onclick=()=>{view=new Date(view.getFullYear(),view.getMonth()+1,1,12);render();};
  month.onchange=()=>{view=new Date(view.getFullYear(),Number(month.value),1,12);render();};
  year.onchange=()=>{view=new Date(Number(year.value),view.getMonth(),1,12);render();};
  use.onclick=()=>{if(active&&parse(start)&&parse(end)&&start<=end){commit(active,start,end);dialog.close();}};
  $('[data-range-clear]').onclick=()=>{if(active)commit(active,'','');start='';end='';dialog.close();};
  dialog.querySelectorAll('[data-range-cancel]').forEach(button=>button.onclick=()=>dialog.close());
  dialog.addEventListener('close',()=>{active?.querySelector('.apex-range-trigger').setAttribute('aria-expanded','false');active?.querySelector('.apex-range-trigger').focus();});
  document.addEventListener('input',event=>{if(event.target.matches('input[type="date"]'))event.target.setCustomValidity('');});
  document.addEventListener('submit',event=>{if(event.target instanceof HTMLFormElement&&!validate(event.target))event.preventDefault();},true);
})();
