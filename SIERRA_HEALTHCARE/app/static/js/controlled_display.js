/* Visibility only: the existing GET forms remain the sole filter implementation. */
(() => {
 'use strict';
 const cfg=document.getElementById('displayPreferences');if(!cfg)return;
 const endpoint=cfg.dataset.endpoint;
 const csrf=document.querySelector('meta[name="csrf-token"]')?.content||'';
 const analysis=endpoint==='inventory.item_analysis'?window.ApexItemAnalysisPreferences:null;
 const save=async(key,value)=>{if(analysis&&key==='filters.inventory.item_analysis')return analysis.saveVisible(value);const response=await fetch(cfg.dataset.url,{method:'POST',headers:{'Content-Type':'application/json','X-CSRFToken':csrf},body:JSON.stringify({key,value})});const data=await response.json();if(!response.ok||!data.ok)throw new Error(data.error||'Display settings could not be saved.');return data;};
 window.saveDisplayPreference=save;
 const applicable=endpoint.startsWith('inventory.')||endpoint==='admin.stock_activity';
 const forms=applicable?[...document.querySelectorAll('#apexMainContent form[method="get"]')].filter(f=>f.querySelector('[name]:not([type=hidden])')):[];
 const summary=document.getElementById('itemAnalysisSummary');
 if(!forms.length&&!summary)return;
 const status=document.createElement('span');status.className='display-save-status';status.setAttribute('role','status');
 const report=error=>{status.textContent=error.message;status.classList.add('error');};
 (analysis?Promise.resolve(analysis.initial()):fetch(cfg.dataset.url).then(r=>{if(!r.ok)throw new Error('Display preferences could not be loaded.');return r.json();})).then(data=>{
  const prefs=data.preferences||{};
  forms.forEach((form,index)=>{
   const key=`filters.${endpoint}`;
   const fields=[...form.querySelectorAll('input[name]:not([type=hidden]):not([type=checkbox]),select[name]')].filter(el=>!['q','sort','direction','page','per_page','expiry_from','expiry_to'].includes(el.name));
   if(!fields.length)return;
   const entries=fields.map(el=>{let wrapper=el.closest('[data-expiry-filter]')||el.closest('label');if(!wrapper||!form.contains(wrapper)){wrapper=document.createElement('label');el.before(wrapper);wrapper.append(el);const span=document.createElement('span');span.textContent=el.getAttribute('aria-label')||el.options?.[0]?.textContent?.replace(/^All /,'')||el.name.replaceAll('_',' ');wrapper.prepend(span);}wrapper.classList.add('selectable-filter-field');return {el,wrapper,controls:[...wrapper.querySelectorAll('input[name],select[name]')].map(control=>({control,disabled:control.disabled})),label:wrapper.querySelector('span')?.textContent||el.name};});
   let selected=new Set(Array.isArray(prefs[key])?prefs[key]:entries.slice(0,2).map(e=>e.el.name));
   // A direct filtered link must never conceal its active condition.
   const url=new URL(location.href);entries.forEach(e=>{if(e.controls.some(c=>url.searchParams.get(c.control.name)))selected.add(e.el.name);});
   const picker=document.createElement('details');picker.className='select-filters-picker';
   const trigger=document.createElement('summary');trigger.className='btn btn-secondary';picker.append(trigger);
   const menu=document.createElement('div');menu.className='select-filters-menu';menu.setAttribute('role','group');menu.setAttribute('aria-label','Visible existing filter fields');picker.append(menu);
   const checks=[];entries.forEach(entry=>{const label=document.createElement('label');const check=document.createElement('input');check.type='checkbox';check.value=entry.el.name;check.checked=selected.has(entry.el.name);label.append(check,document.createTextNode(entry.label));menu.append(label);checks.push(check);});
   const apply=document.createElement('button');apply.type='button';apply.className='btn btn-primary btn-small';apply.textContent='Apply selection';menu.append(apply);
   const sync=()=>{entries.forEach(e=>{e.wrapper.hidden=!selected.has(e.el.name);e.controls.forEach(c=>c.control.disabled=e.wrapper.hidden||c.disabled);});trigger.textContent=`${form.closest(".ar-filter") ? "All Filters" : "Select Filters"} (${selected.size})`;};
   apply.addEventListener('click',async()=>{apply.disabled=true;status.textContent='';const next=new Set(checks.filter(c=>c.checked).map(c=>c.value));try{await save(key,[...next]);let removedActive=false;entries.forEach(e=>{if(!next.has(e.el.name)){e.controls.forEach(c=>{if(url.searchParams.has(c.control.name)){url.searchParams.delete(c.control.name);removedActive=true;}c.control.value='';});e.el.dispatchEvent(new Event('change')); }});selected=next;sync();picker.open=false;if(removedActive){url.searchParams.delete('page');location.assign(url);}}catch(error){report(error);}finally{apply.disabled=false;}});
   form.classList.add('selected-filter-toolbar');
   const main=document.getElementById('apexMainContent');
   const scope=form.closest('.panel')||main;
   // Hero page actions precede the filter panel on Summary and Item Analysis.
   const candidates=[...main.querySelectorAll('.hero-actions a,.hero-actions button,.panel-head a,.panel-head button,.toolbar-actions a,.toolbar-actions button,[data-excel-export-choice],[data-excel-download]')];
   const exports=[...new Set(candidates.filter(el=>el.matches('a,button'))),...scope.querySelectorAll('a[href],button')];
   const exportAction=exports.find(el=>/export\s+(?:to\s+)?excel|download\s+excel/i.test(el.textContent||''))
      ||exports.find(el=>/export/.test(el.getAttribute('href')||'')&&!/template/.test(el.getAttribute('href')||''));
   if(form.closest(".ar-filter")){form.append(picker);}
   else if(exportAction){exportAction.before(picker);exportAction.parentElement.classList.add('inventory-page-actions');}
   else {
    const actions=scope.querySelector('.toolbar-actions,.panel-actions,.panel-head .controlled-inline')
      ||main.querySelector('.hero-actions,.toolbar-actions');
    if(actions){actions.append(picker);actions.classList.add('inventory-page-actions');}
    else {const heading=scope.querySelector('.panel-head,.hero-strip');if(heading)heading.append(picker);}
   }
   menu.append(status);sync();
   document.addEventListener('click',event=>{if(!picker.contains(event.target))picker.open=false;});
   picker.addEventListener('keydown',event=>{if(!window.ApexWorkspaceOverlays&&event.key==='Escape'){picker.open=false;trigger.focus();}});
  });
  if(summary){summary.open=Boolean(prefs.item_analysis_expanded);summary.addEventListener('toggle',()=>save('item_analysis_expanded',summary.open).catch(report));summary.after(status);}
 }).catch(error=>{forms[0]?.append(status);report(error);});
})();
