/* UI-only visibility. Existing rows, selections, filters and scroll containers stay mounted. */
(()=>{'use strict';
const config=window.APEX_PAGE_INFO_CONFIG,main=document.getElementById('apexMainContent');if(!config||!main)return;
if(main.querySelector('#ff,#pq-workspace')){window.ApexPageInfo={scan:()=>window.ApexFactoryControls?.refresh()};return;}
const html=document.documentElement,key='apex.pageInfo.v1:'+config.workspace+':'+config.user_id+':'+config.identity;
let control=null,toggle=null,status=null,retry=null,saving=false,pending=null,confirmed=config.visible,scanQueued=false;
const excluded='.ar-detail,.aw-detail,.iv-detail,#asnPreview,#commitmentPreview,#icPreview,.osh-preview,dialog,.erp-modal,[data-invoice-detail-page="true"]';
const tag=(node,name)=>{if(!node||node.closest(excluded))return;if(node.matches('[data-compact-module-back]')||node.querySelector('[data-compact-module-back]')){[...node.children].filter(child=>!child.matches('[data-compact-module-back]')&&!child.querySelector('[data-compact-module-back]')).forEach((child,index)=>tag(child,name+'-'+index));return;}node.dataset.pageInfoPart=name;if(!node.id)node.id='apexPageInfo-'+config.identity.replace(/[^a-zA-Z0-9_-]/g,'-')+'-'+name;};
function cache(){try{localStorage.setItem(key,JSON.stringify({visible:confirmed,version:config.version}));}catch(_){}}
function apply(value){config.visible=value;html.dataset.pageInfoVisible=String(value);toggle?.setAttribute('aria-expanded',String(value));document.dispatchEvent(new Event('apex:layout-sections-changed'));}
async function persist(){
 if(saving)return;saving=true;let conflicts=0;
 while(pending!==null){const value=pending;pending=null;status.textContent='Saving…';status.classList.remove('is-error');retry.hidden=true;
  try{const response=await fetch(config.save_url,{method:'POST',credentials:'same-origin',erpSkipLoading:true,headers:{'Content-Type':'application/json','X-CSRFToken':document.querySelector('meta[name="csrf-token"]')?.content||''},body:JSON.stringify({identity:config.identity,visible:value,version:config.version})});const result=await response.json();
   if(response.status===409&&result.configuration&&conflicts++<2){config.version=result.configuration.version;confirmed=result.configuration.visible;if(pending===null)pending=value;continue;}
   if(!response.ok||!result.ok)throw Error(result.message||'Page Info could not be saved.');
   config.version=result.configuration.version;confirmed=result.configuration.visible;cache();status.textContent='';
  }catch(error){pending=null;apply(confirmed);status.textContent=error.message+' Previous saved setting restored.';status.classList.add('is-error');retry.hidden=false;retry.onclick=()=>{pending=value;apply(value);void persist();};break;}
 }
 saving=false;
}
function mount(){
 if(control)return;
 control=document.createElement('div');control.id='apexPageInfoControl';control.className='apex-page-info-control';
 toggle=document.createElement('button');toggle.id='apexPageInfoToggle';toggle.type='button';toggle.className='apex-page-info-toggle';toggle.setAttribute('aria-expanded',String(config.visible));toggle.setAttribute('aria-controls','apexMainContent');toggle.title='Show or hide the module heading and page actions';
 const marker=document.createElement('span');marker.className='apex-page-info-chevron';marker.setAttribute('aria-hidden','true');marker.textContent='▸';toggle.append(marker,document.createTextNode('Page Info'));
 status=document.createElement('span');status.id='apexPageInfoSaveStatus';status.className='apex-page-info-status';status.setAttribute('role','status');
 retry=document.createElement('button');retry.id='apexPageInfoRetry';retry.type='button';retry.className='btn btn-secondary btn-small';retry.textContent='Retry';retry.hidden=true;
 control.append(toggle,status,retry);toggle.onclick=()=>{pending=!config.visible;apply(pending);void persist();};
}
function scan(){
 scanQueued=false;mount();const detailMode=main.querySelector('[data-invoice-detail-page="true"]');control.hidden=!!detailMode;
 if(detailMode){html.dataset.pageInfoEnabled='false';return;}html.dataset.pageInfoEnabled='true';
 const roots=[main,...main.querySelectorAll(':scope>.aurora-workspace,:scope>.ar-workspace,:scope>.operations-holdings-page,:scope>.osh-workspace')];
 for(const root of roots){
  tag(root.querySelector(':scope>.hero-strip'),'heading');
  for(const heading of root.querySelectorAll(':scope>.panel>.panel-head')){
   if(heading.querySelector('input,select,textarea,form,[data-clear-filters]'))continue;
   tag(heading,'register-heading-'+(heading.parentElement.id||heading.parentElement.className.split(/\s+/).find(v=>v!=='panel')||'main'));
  }
 }
 tag(main.querySelector('.ar-heading-copy'),'heading-copy');tag(main.querySelector('.ar-heading-actions'),'page-actions');
 tag(main.querySelector('#invoiceWorkspace>.iv-heading'),'invoice-heading');
 tag(main.querySelector('#dnWorkspace>.iv-heading'),'delivery-note-heading');
 tag(main.querySelector(':scope>.wf-page>.wf-top'),'workflow-heading');
 tag(main.querySelector('#oshApp>.osh-panel>.panel-head'),'holdings-heading');
 // Native register layouts keep their Back controls outside these info regions.
 for(const node of main.querySelectorAll('.wf-top>.wf-heading,.wf-top>.wf-title,.wf-top>.wf-actions,.osh-page-actions,.apex-visible-actions'))if(!node.closest(excluded))tag(node,'info-'+(node.id||node.classList[0]));
 const nativeCustomization=main.querySelector('#invoiceCardsToggle,#dnCardsToggle,#requestReportCustomization');
 const rail=main.querySelector('.apex-section-controls');
 const card=main.querySelector('[data-card-customization],[data-invoice-card-customization]');
 if(nativeCustomization){control.style.order='';if(control.previousElementSibling!==nativeCustomization)nativeCustomization.after(control);}
 else if(rail){const cardControl=rail.querySelector('#apex-section-cards-control')||[...rail.children].find(n=>n.querySelector('[aria-controls="'+(card?.id||'__none__')+'"]'));if(cardControl){control.style.order=String((Number(cardControl.style.order)||0)+1);if(control.previousElementSibling!==cardControl)cardControl.after(control);}else if(control.parentElement!==rail)rail.append(control);}
 else if(card){if(control.previousElementSibling!==card)card.after(control);}
 else{let strip=main.querySelector('#apexPageInfoStrip');if(!strip){strip=document.createElement('div');strip.id='apexPageInfoStrip';strip.className='apex-page-info-strip';const first=main.querySelector('.aw-split,.ar-split,.wf-grid,.osh-list-layout,#invoiceWorkspace,.panel');if(first)first.before(strip);else main.append(strip);}if(control.parentElement!==strip)strip.append(control);}
 const emptyStrip=main.querySelector('#apexPageInfoStrip');if(emptyStrip&&!emptyStrip.children.length)emptyStrip.remove();
 apply(config.visible);
}
function schedule(){if(!scanQueued){scanQueued=true;queueMicrotask(scan);}}
for(const name of ['DOMContentLoaded','apex:queue-ready','apex:side-cards-ready','apex:card-customization-ready','apex:results-updated','apex:invoice-results-updated','apex:invoice-detail-mode'])document.addEventListener(name,schedule);
new MutationObserver(changes=>{if(changes.some(change=>[...change.addedNodes].some(node=>node.nodeType===1&&!control?.contains(node))))schedule();}).observe(main,{childList:true,subtree:true});
window.ApexPageInfo={scan};scan();
})();
