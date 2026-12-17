/* Canonical read-only workflow projection; no lifecycle mutations or timers. */
(() => {
  'use strict';
  const labels={completed:'Completed',current:'Current',partial:'Partially completed',pending:'Pending',review:'Review Required',rejected:'Rejected',cancelled:'Cancelled',returned:'Returned',reopened:'Reopened',not_applicable:'Not Applicable'};
  const icons={completed:'✓',current:'●',partial:'◐',pending:'○',review:'!',rejected:'×',cancelled:'⊘',returned:'↩',reopened:'↻',not_applicable:'—'};
  const esc=v=>String(v??'').replace(/[&<>"']/g,c=>({'&':'&amp;','<':'&lt;','>':'&gt;','"':'&quot;',"'":'&#39;'}[c]));
  const qty=v=>/^-?\d+$/.test(String(v??0))?BigInt(String(v??0)).toLocaleString():Number(v??0).toLocaleString(undefined,{maximumFractionDigits:3});
  const humanDate=v=>{if(!v)return '';const m=String(v).match(/^(\d{4})-(\d{2})-(\d{2})(.*)$/);return m?`${m[3]}-${m[2]}-${m[1]}${m[4].replace('T',' ')}`:String(v);};
  const scheduleMarkup=s=>s.schedule?`<small class="apex-workflow-plan-date" data-workflow-plan-date title="${esc(s.schedule.tooltip)}"><b>${esc(s.schedule.label)}:</b> ${esc(s.schedule.display)}${s.schedule.missing_count&&s.schedule.date_count?' <span aria-label="Some dates are not recorded">· not all set</span>':''}</small>`:'';
  const scheduleEvidence=(s,r)=>!s.schedule?'':(r.schedule?.length?r.schedule.map(d=>`<small class="apex-workflow-date-evidence" data-workflow-date-source="${esc(d.unit_id)}"><b>${esc(s.schedule.label)}: ${esc(d.display)}</b> · ${esc(d.reference)} · ${qty(d.quantity)} PCS<span>${esc(d.source)}</span></small>`).join(''):`<small class="apex-workflow-date-evidence">${esc(s.schedule.label)}: — · No outstanding quantity in this stage.</small>`);
  const planRequests=new Map(),announcedPlans=new WeakSet();
  function readOpenOrderPlans(url){
    if(planRequests.has(url))return planRequests.get(url);
    const controller=new AbortController(),timer=setTimeout(()=>controller.abort(),15000);
    const request=(async()=>{try{
      const response=await fetch(url,{headers:{'Accept':'application/json','X-Requested-With':'XMLHttpRequest'},credentials:'same-origin',cache:'no-store',signal:controller.signal,erpSkipLoading:true});
      return response.ok?await response.json():null;
    }finally{clearTimeout(timer);planRequests.delete(url);}})();
    planRequests.set(url,request);return request;
  }
  function source(data){return data?`<div class="apex-workflow-source" data-apex-workflow="${esc(JSON.stringify(data))}"></div>`:'';}
  function build(data){
    const box=document.createElement('section');box.className='apex-workflow';box.dataset.workflowRecord=`${data.kind}:${data.id}`;box.setAttribute('aria-label','Workflow progress');box._workflowSnapshot=JSON.stringify(data);
    box.innerHTML=`<div class="apex-workflow-track">${data.stages.map(s=>`<button type="button" class="apex-workflow-stage is-${esc(s.state)}" data-stage="${esc(s.key)}" aria-expanded="false" title="${esc([s.note||labels[s.state],s.schedule?.tooltip].filter(Boolean).join(' '))}"><span class="apex-workflow-icon" aria-hidden="true">${icons[s.state]||'○'}</span><strong>${esc(s.label)}</strong><span class="apex-workflow-state">${esc(labels[s.state]||s.state)}</span>${s.cancelled_lines!==undefined?`<small>${qty(s.cancelled_lines)} ${s.cancelled_lines===1?'line':'lines'} affected</small>`:(s.total_lines>1||(s.outstanding_lines!==undefined&&s.total_lines>0))?`<small>${qty(s.outstanding_lines??s.completed_lines)}/${qty(s.total_lines)} ${s.outstanding_lines!==undefined?'lines outstanding':'lines complete'}${s.partial_lines&&s.quantity_mode!=='outstanding'?` · ${qty(s.partial_lines)} partial`:''}</small>`:''}${s.quantities.map(q=>`<small>${qty(q.completed)}${['outstanding','cancelled'].includes(s.quantity_mode)?'':' / '+qty(q.required)} ${esc(q.unit)}</small>`).join('')}${scheduleMarkup(s)}</button>`).join('')}</div><div class="apex-workflow-breakdown" hidden></div>`;
    const detail=box.querySelector('.apex-workflow-breakdown');let aborter,detailPage=1;
    async function show(key,page=1){
      detailPage=page;
      if(aborter)aborter.abort();aborter=new AbortController();
      box.querySelectorAll('[data-stage]').forEach(b=>b.setAttribute('aria-expanded',String(b.dataset.stage===key)));
      detail.hidden=false;detail.replaceChildren(window.ApexModuleLoading?.localCard('Stage Details') || 'Loading stage details…');
      // Invoice milestones are committed invoice-level facts already returned
      // by the authorized detail API. Reuse this read-only component without
      // inventing line-level events or issuing another request on each click.
      if(data.inline_details===true){
        const s=data.stages.find(stage=>stage.key===key);if(!s){detail.hidden=true;return;}
        const evidence=Object.entries(s.evidence||{}).filter(([,value])=>value!==null&&value!==undefined&&value!=='');
        detail.innerHTML=`<div class="apex-workflow-detail-heading"><strong>${esc(s.label)} · ${esc(labels[s.state]||s.state)}</strong><button type="button" data-close aria-label="Close stage details">×</button></div>${s.note?`<p>${esc(s.note)}</p>`:''}${evidence.map(([label,value])=>`<p><b>${esc(label.replaceAll('_',' '))}:</b> ${esc(value)}</p>`).join('')}`;
        detail.querySelector('[data-close]').onclick=()=>{detail.hidden=true;box.querySelectorAll('[data-stage]').forEach(b=>b.setAttribute('aria-expanded','false'));};
        return;
      }
      const url=new URL(data.details_url,location.href);url.searchParams.set('workflow_stage',key);url.searchParams.set('workflow_page',String(page));
      try{
        const response=await fetch(url,{headers:{'X-APEX-Workflow':'stage'},credentials:'same-origin',cache:'no-store',signal:aborter.signal,erpSkipLoading:true});
        if(!response.ok)throw new Error('Stage details are unavailable.');
        const payload=await response.json();const w=payload.workflow;if(!w||String(w.id)!==String(data.id)||w.kind!==data.kind)throw new Error('Stage identity changed.');
        const s=w.stage;const evidence=Object.entries(s.evidence||{}).filter(([,v])=>v&&v!=='None');
        detail.innerHTML=`<div class="apex-workflow-detail-heading"><strong>${esc(s.label)} · ${esc(labels[s.state])}</strong><button type="button" data-close aria-label="Close stage details">×</button></div>${s.note?`<p>${esc(s.note)}</p>`:''}${evidence.map(([k,v])=>`<p><b>${esc(k.replaceAll('_',' '))}:</b> ${esc(k==='at'?humanDate(v):v)}</p>`).join('')}${s.excluded_lines?`<p>${qty(s.excluded_lines)} cancelled or inapplicable lines excluded from active progress.</p>`:''}${w.rows.length?`<div class="apex-workflow-table"><table><thead><tr><th>Line / Item</th><th>Progress</th>${s.show_quantities===false?'':s.quantity_mode==='cancelled'?'<th>Cancelled</th>':(s.quantity_mode==='outstanding'?'<th>Outstanding</th><th>Confirmed / Ordered</th>':'<th>Completed</th><th>Remaining</th>')}<th>Evidence</th></tr></thead><tbody>${w.rows.map(r=>`<tr data-workflow-line="${esc(r.id)}"><td>${esc(r.label)}</td><td>${esc(labels[r.state])}</td>${s.show_quantities===false?'':s.quantity_mode==='cancelled'?`<td class="num">${qty(r.completed)} ${esc(r.unit)}</td>`:`<td class="num">${qty(r.completed)} ${esc(r.unit)}</td><td class="num">${qty(s.quantity_mode==='outstanding'?r.required:r.remaining)} ${esc(r.unit)}</td>`}<td>${[r.reference,humanDate(r.at),r.actor,r.reason].filter(v=>v&&v!=='None').map(esc).join(' · ')||'—'}${scheduleEvidence(s,r)}</td></tr>`).join('')}</tbody></table></div>`:''}${w.pages>1?`<div class="apex-workflow-pager"><button type="button" data-page="${w.page-1}" ${w.page<=1?'disabled':''}>Previous</button><span>${w.page} / ${w.pages}</span><button type="button" data-page="${w.page+1}" ${w.page>=w.pages?'disabled':''}>Next</button></div>`:''}`;
        detail.querySelector('[data-close]').onclick=()=>{detail.hidden=true;box.querySelectorAll('[data-stage]').forEach(b=>b.setAttribute('aria-expanded','false'));};
        detail.querySelectorAll('[data-page]').forEach(b=>b.onclick=()=>show(key,Number(b.dataset.page)));
      }catch(error){if(error.name!=='AbortError'){detail.textContent=error.message||'Unable to load stage details.';const retry=document.createElement('button');retry.id=`workflow-${data.kind}-${data.id}-${key}-retry`;retry.type='button';retry.className='btn btn-secondary btn-small';retry.textContent='Retry';retry.onclick=()=>show(key,page);detail.append(' ',retry);}}
    }
    box.refreshOpenOrderPlans=async()=>{
      if(!data.stages.some(stage=>stage.schedule)||!data.details_url)return;
      const pending={};box._scheduleRequest=pending;
      try{
        const payload=await readOpenOrderPlans(data.details_url),fresh=payload?.workflow;
        if(!box.isConnected||box._scheduleRequest!==pending||!fresh||fresh.kind!==data.kind||String(fresh.id)!==String(data.id))return;
        for(const stage of fresh.stages||[]){
          const button=box.querySelector(`[data-stage="${CSS.escape(stage.key)}"]`);if(!button)continue;
          button.title=[stage.note||labels[stage.state],stage.schedule?.tooltip].filter(Boolean).join(' ');
          const previous=data.stages.find(value=>value.key===stage.key);
          if(previous){button.classList.remove('is-'+previous.state);button.classList.add('is-'+stage.state);Object.assign(previous,stage);}
          button.querySelector('.apex-workflow-state').textContent=labels[stage.state]||stage.state;
          button.querySelector('.apex-workflow-icon').textContent=icons[stage.state]||'○';
          // Only the existing read-only stage metadata is replaced. Record
          // editors, selection and unsaved inputs remain attached and intact.
          button.querySelectorAll(':scope > small').forEach(node=>node.remove());
          let facts=stage.cancelled_lines!==undefined?`<small>${qty(stage.cancelled_lines)} ${stage.cancelled_lines===1?'line':'lines'} affected</small>`:(stage.total_lines>1||(stage.outstanding_lines!==undefined&&stage.total_lines>0))?`<small>${qty(stage.outstanding_lines??stage.completed_lines)}/${qty(stage.total_lines)} ${stage.outstanding_lines!==undefined?'lines outstanding':'lines complete'}${stage.partial_lines&&stage.quantity_mode!=='outstanding'?` · ${qty(stage.partial_lines)} partial`:''}</small>`:'';
          facts+=(stage.quantities||[]).map(q=>`<small>${qty(q.completed)}${['outstanding','cancelled'].includes(stage.quantity_mode)?'':' / '+qty(q.required)} ${esc(q.unit)}</small>`).join('');
          button.insertAdjacentHTML('beforeend',facts+scheduleMarkup(stage));
        }
        box._workflowSnapshot=JSON.stringify(data);
        if(!announcedPlans.has(payload)){
          announcedPlans.add(payload);const record=payload.po||payload;
          document.dispatchEvent(new CustomEvent('apex:procurement-lifecycle-updated',{detail:{
            id:String(fresh.id),status:record.operational_view?.status||record.status,
            status_label:record.operational_view?.status_label||record.open_order_status_label||record.status_label,
            operational_view:record.operational_view
          }}));
        }
        const expanded=box.querySelector('[data-stage][aria-expanded="true"]');
        if(expanded){
          const offset=detail.scrollTop;await show(expanded.dataset.stage,detailPage);detail.scrollTop=offset;
        }
        delete box.dataset.scheduleRefresh;
      }catch(error){if(error.name!=='AbortError')box.dataset.scheduleRefresh='unavailable';}
    };
    box.querySelectorAll('[data-stage]').forEach(b=>b.addEventListener('click',()=>{if(b.getAttribute('aria-expanded')==='true'){detail.hidden=true;b.setAttribute('aria-expanded','false');if(aborter)aborter.abort();}else show(b.dataset.stage);}));
    return box;
  }
  function scan(root=document){
    const sources=[...(root.matches?.('[data-apex-workflow]')?[root]:[]),...root.querySelectorAll('[data-apex-workflow]')];
    for(const marker of sources){
      if(!marker.isConnected)continue;
      let data;try{data=JSON.parse(marker.dataset.apexWorkflow);}catch(_){continue;}
      if(!data?.stages||(!data.details_url&&data.inline_details!==true))continue;
      // Mount at the record's scroll surface, even when a renderer supplied the
      // source inside Overview or another inner component. Never mount in a queue.
      const surface=marker.closest('.ar-detail,#asnPreview,#commitmentPreview,#icPreview,#schedulePreview,.osh-preview')
        ||marker.closest('.aw-detail,[data-schedule-record],[data-asn-editor],.erp-modal-body,.internal-detail-page,.order-request-record,.wf-page,#apexMainContent,main')||marker.parentElement;
      // A managed factory PO already has a live supplier lifecycle.
      const host=surface.querySelector('[data-hc-order-history]')||surface;
      host.classList.add('apex-workflow-host');
      const identity=`${data.kind}:${data.id}`;
      const existing=host.querySelector(`.apex-workflow[data-workflow-record="${identity}"]`);
      if(existing&&existing._workflowSnapshot===JSON.stringify(data)){if(host.firstElementChild!==existing)host.prepend(existing);marker.remove();continue;}
      if(existing)existing.remove();
      host.querySelectorAll(':scope > .apex-workflow').forEach(old=>old.remove());
      const widget=build(data);marker.remove();host.prepend(widget);
      // Replace only the old informational DRQ progress bar; wizard steps stay.
      host.querySelectorAll('.ar-request-progress,.aw-progress[aria-label="Request progress"]').forEach(old=>old.remove());
    }
  }
  function mount(host,data){if(!host||!data)return;host.insertAdjacentHTML('afterbegin',source(data));scan(host);}
  const refreshOpenOrderPlans=poId=>{for(const box of document.querySelectorAll('.apex-workflow')){
    if(poId&&box.dataset.workflowRecord!=='procurement:'+String(poId))continue;
    void box.refreshOpenOrderPlans?.();
  }};
  document.addEventListener('apex:procurement-etd-saved',event=>refreshOpenOrderPlans(event.detail?.id));
  document.addEventListener('apex:shipment-saved',()=>refreshOpenOrderPlans());
  window.ApexWorkflow={source,mount,scan,refreshOpenOrderPlans};
  function start(){scan();new MutationObserver(mutations=>{for(const m of mutations)for(const n of m.addedNodes)if(n.nodeType===1)scan(n);}).observe(document.body,{childList:true,subtree:true});}
  if(document.readyState==='loading')document.addEventListener('DOMContentLoaded',start,{once:true});else start();
})();
