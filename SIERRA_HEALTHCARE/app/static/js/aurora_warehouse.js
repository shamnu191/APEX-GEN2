/* Display-only summary adapter; requested items are prepared inline on one page. */
(()=>{'use strict';const $=id=>document.getElementById(id);let pending=false;
 const refresh=()=>{if(pending)return;pending=true;requestAnimationFrame(()=>{pending=false;document.dispatchEvent(new Event('apex:warehouse-presentation-request'));});};
 const text=(id,value)=>{if($(id)&&$(id).textContent!==value)$(id).textContent=value;};
 const fmt=value=>BigInt(value||'0').toLocaleString();
 document.addEventListener('apex:warehouse-presentation',e=>{const d=e.detail;text('awPlanItem',d.label);text('awPlanTotal',fmt(d.total));text('awPlanTarget',' allocated · '+fmt(d.target)+' requested');[['awPlanSatisfy','satisfy'],['awPlanOriginal','original'],['awPlanReplacement','replacement'],['awPlanCoverage','coverage'],['awPlanUncovered','uncovered']].forEach(([id,key])=>text(id,fmt(d[key])));text('awPlanValidation',d.error|| (d.loading?'Checking eligible stock…':d.dirty?'Current selection has unsaved changes. Use Add to Response.':BigInt(d.uncovered)>0n?'Requirement is not fully covered.':'Quantity covered. Review all lines and batches before sending.'));
  document.querySelectorAll('[data-aw-review]').forEach(b=>{const disabled=Boolean($('reviewResponse')?.hidden||$('reviewResponse')?.disabled);if(b.disabled!==disabled)b.disabled=disabled;});
 });
 document.addEventListener('click',e=>{if(e.target.closest('[data-aw-save-draft]'))document.dispatchEvent(new Event('apex:warehouse-save-draft'));if(e.target.closest('[data-aw-review]'))$('reviewResponse')?.click();});
 const root=$('groupOffer');if(root){new MutationObserver(refresh).observe(root,{subtree:true,childList:true,characterData:true,attributes:true,attributeFilter:['hidden','disabled']});['input','change','click'].forEach(name=>root.addEventListener(name,refresh));}refresh();
})();
