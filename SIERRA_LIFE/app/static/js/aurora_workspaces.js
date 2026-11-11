/* Presentation only: existing form, table and spreadsheet handlers remain authoritative. */
(()=>{'use strict';
 document.addEventListener('click',e=>{
  const tab=e.target.closest('[data-aw-tab]');
  if(tab){const scope=tab.closest('[data-aw-tabs]');scope.querySelectorAll('[data-aw-tab]').forEach(b=>{const active=b===tab;b.setAttribute('aria-selected',String(active));b.tabIndex=active?0:-1;const panel=document.getElementById(b.dataset.awTab);if(panel)panel.hidden=!active;});}
  const trigger=e.target.closest('[data-aw-all-fields]');
  if(trigger){const details=document.getElementById(trigger.dataset.awAllFields);if(details){details.open=true;details.scrollIntoView({block:'start',behavior:'smooth'});if(details.id==='salesAllFields'&&document.getElementById('opsFilterPanel')?.hidden)document.getElementById('opsFiltersButton')?.click();}}
  if(e.target.closest('#opsColumnsButton')){const details=document.getElementById('salesAllFields');if(details)details.open=true;}
  if(e.target.closest('#invoiceColumnsButton')){const details=document.getElementById('invoiceAllFields');if(details)details.open=true;}
 });
 document.addEventListener('keydown',e=>{const tab=e.target.closest('[data-aw-tab]');if(tab&&['ArrowLeft','ArrowRight','Home','End'].includes(e.key)){e.preventDefault();const tabs=[...tab.parentElement.querySelectorAll('[data-aw-tab]')];let i=tabs.indexOf(tab);i=e.key==='Home'?0:e.key==='End'?tabs.length-1:(i+(e.key==='ArrowRight'?1:-1)+tabs.length)%tabs.length;tabs[i].click();tabs[i].focus();}
 if(e.target.matches('[data-aw-invoice-filter]')&&e.key==='Enter'){e.preventDefault();e.target.dispatchEvent(new Event('change',{bubbles:true}));}});
 document.addEventListener('change',e=>{const proxy=e.target.closest('[data-aw-invoice-filter]');if(!proxy)return;const field=document.querySelector('.invoice-column-filter-row [name="'+proxy.dataset.awInvoiceFilter+'"]');if(field){field.value=proxy.value;field.dispatchEvent(new Event('change',{bubbles:true}));document.getElementById('invoiceFiltersForm')?.requestSubmit();}});
 document.addEventListener('toggle',e=>{if(e.target.matches('.aw-all-fields'))window.ApexWorkspaceStorage.session.setItem('aw-details:'+location.pathname+':'+e.target.id,String(e.target.open));},true);
 const restore=()=>{document.querySelectorAll('.aw-all-fields').forEach(d=>{if(window.ApexWorkspaceStorage.session.getItem('aw-details:'+location.pathname+':'+d.id)==='true')d.open=true;});document.querySelectorAll('[data-aw-tab][aria-selected="false"]').forEach(t=>t.tabIndex=-1);};
 document.addEventListener('apex:invoice-results-updated',restore);document.addEventListener('apex:preview-updated',restore);restore();
})();
