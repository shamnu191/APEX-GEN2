/* Only display choices are persisted. Quantities and access always come from Flask. */
(() => {
 'use strict';
 const node=document.getElementById('itemAnalysisPreferences');if(!node)return;
 const state=JSON.parse(node.textContent),form=document.querySelector('.item-analysis-filters');if(!form)return;
 const status=document.createElement('div');status.className='analysis-preference-status';status.setAttribute('role','status');form.after(status);status.textContent=state.notice||'';
 let version=state.version,visible=[...state.visible_filters],chain=Promise.resolve();
 const keys=Object.keys(state.rendered_values);
 const values=()=>Object.fromEntries(keys.map(k=>[k,form.querySelector(`[name="${k}"]`)?.value||'']));
 const post=(value,fields=visible)=>{
  const run=async()=>{const r=await fetch(state.save_url,{method:'POST',credentials:'same-origin',headers:{'Content-Type':'application/json','X-CSRFToken':document.querySelector('meta[name=csrf-token]').content},body:JSON.stringify({version,values:value,visible_filters:fields})});const data=await r.json();if(!r.ok||!data.ok)throw Error(data.message||'Your Item Analysis choices could not be saved. Retry or reload this page.');version=data.configuration.version;visible=data.configuration.visible_filters;return data.configuration;};
  const task=chain.then(run);chain=task.catch(()=>{});return task;
 };
 window.ApexItemAnalysisPreferences={
  initial:()=>({preferences:{'filters.inventory.item_analysis':visible}}),
  saveVisible:async fields=>{const current=values();for(const key of state.filter_fields)if(!fields.includes(key))current[key]='';await post(current,fields);return {ok:true};}
 };
 const report=e=>{status.textContent=e.message;status.classList.add('ar-error');};
 const navigate=value=>{const url=new URL(form.action,location.href);for(const [k,v] of Object.entries(value))url.searchParams.set(k,v);const workspace=new URL(location.href).searchParams.get('workspace');if(workspace)url.searchParams.set('workspace',workspace);location.assign(url);};
 form.addEventListener('submit',async event=>{event.preventDefault();status.textContent='Saving your selections…';try{const result=await post(values());navigate(result.values);}catch(e){report(e);}});
 form.querySelector('[data-analysis-clear]')?.addEventListener('click',async event=>{event.preventDefault();try{const result=await post({},['warehouse_id','supplier_id']);navigate(result.values);}catch(e){report(e);}});
 const checks=[...form.querySelectorAll('[data-overview-check]')],hidden=form.querySelector('[data-overview-value]'),count=form.querySelector('[data-overview-count]');
 checks.forEach(c=>c.addEventListener('change',()=>{const selected=checks.filter(c=>c.checked).map(c=>c.value);hidden.value=selected.join(',');count.textContent=selected.length+' selected';}));
 // Explicit incoming links become this user's last committed view, once, not on item changes.
 if(JSON.stringify(state.rendered_values)!==JSON.stringify(state.values))post(state.rendered_values).catch(report);
})();
