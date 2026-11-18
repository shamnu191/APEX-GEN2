/* Explicit browser-draft review. Stored choices are inert until Continue Draft. */
(() => {
  'use strict';
  const esc=value=>String(value??'').replace(/[&<>"']/g,c=>({'&':'&amp;','<':'&lt;','>':'&gt;','"':'&quot;',"'":'&#39;'}[c]));
  const fmt=value=>/^\d+$/.test(String(value??''))?BigInt(String(value)).toLocaleString():esc(value||'—');
  const $=id=>document.getElementById(id);
  function preview(state, originals, workspace, server=false){
    const direct=server?(state.original_stock||[]).map(item=>[String(item.request_line_id),item]):state.direct||[];
    const groups=state.groups||[],form=state.form||[],unable=state.unable||[];
    const rows=originals.map(o=>{
      const f=form.find(row=>String(row.id)===o.id)||{}, u=unable.find(row=>String(row.request_line_id)===o.id);
      const group=groups.find(g=>g.originals.some(r=>String(r.request_line_id)===o.id));
      let items=direct.filter(([id])=>String(id)===o.id).map(([,item])=>({...item,kind:'Original Item'}));
      if(group)items.push(...(group.items||[]).map(item=>({...item,kind:'Replacement Item'})));
      const active=state.active,activeGroup=groups.find(g=>g.uid===active?.groupUid);
      const belongs=active?.kind==='original'?String(active.rid)===o.id:activeGroup?.originals.some(r=>String(r.request_line_id)===o.id);
      if(belongs&&active?.draft){items=items.filter(item=>String(item.item_id)!==String(active.draft.item_id));items.push({...active.draft,kind:active.kind==='original'?'Original Item':'Replacement Item',editing:true});}
      const choice=f.supply||(f.unable||u?'Unable to Deliver':group?'Replacement Item':items.length?'Original Item':'Not chosen');
      const directQty=items.filter(item=>item.kind==='Original Item').flatMap(item=>item.allocations||[]).reduce((sum,a)=>sum+(/^\d+$/.test(String(a.quantity))?BigInt(String(a.quantity)):0n),0n);
      const satisfy=f.satisfy||group?.originals.find(r=>String(r.request_line_id)===o.id)?.qty_to_satisfy||(directQty?String(directQty):'—');
      const reason=f.reason||u?.unable_remark||'';
      return `<section><h4>${esc(o.item.item_name)}</h4><p>${esc(o.item.item_code)} · NUPCO ${esc(o.item.nupco_code||'—')} · Requested Quantity ${fmt(o.requested)}</p><p><strong>Previous choice:</strong> ${esc(choice==='original'?'Original Item':choice==='replacement'?'Replacement Item':choice)} · <strong>Quantity to Satisfy:</strong> ${fmt(satisfy)}</p>${reason?`<p>Unable to Deliver: ${esc(reason)}</p>`:''}${items.map(item=>`<article><strong>${esc(item.item?.item_name||item.item_name||item.item_id)}</strong> <small>${esc(item.kind)}${item.editing?' · Current item edits':''}</small><div class="table-wrap"><table><thead><tr><th>Batch Number</th><th>MFG</th><th>EXP</th><th>Selected Quantity</th></tr></thead><tbody>${(item.allocations||[]).map(a=>`<tr><td>${esc(a.batch||a.batch_number||'—')}</td><td>${esc(a.mfg_date||a.manufacture_date||'—')}</td><td>${esc(a.expiry||a.exp_date||'—')}</td><td>${fmt(a.quantity)}</td></tr>`).join('')||'<tr><td colspan="4">No batch quantities selected.</td></tr>'}</tbody></table></div></article>`).join('')||'<p>No stock selections saved for this line.</p>'}${(state.suggestions||[]).filter(s=>String(s.request_line_id)===o.id).map(s=>`<p>Suggested alternative: ${esc(s.item?.item_name||s.item_id)} · Quantity ${fmt(s.quantity)} · No stock allocated</p>`).join('')}${group?.originals.length>1?'<small>Shared group basket. The same batch details are shown for its related lines; quantities are counted once.</small>':''}</section>`;
    });
    $('warehouseDraftContents').innerHTML=rows.join('');
    const issues=[];
    if(state.active?.dirty)issues.push('The current item has changes that were not added to the response.');
    if(state.active?.loadError)issues.push(state.active.loadError);
    if(groups.some(g=>!g.items?.length))issues.push('A replacement selection has no stock item added yet.');
    $('warehouseDraftValidation').textContent=`${workspace} · Saved step ${state.stage||1}. Not yet revalidated. ${issues.join(' ')} Stock eligibility and quantities will be rechecked when you continue and send.`;
  }
  const hint=$('warehouseDraftLinkHint');
  if(hint){try{
    const d=hint.dataset,key=`apexWarehouseDraft:${d.workspace}:${d.actor}:${d.request}:${d.version}`,legacy=`apexWarehouseDraft:${d.actor}:${d.request}:${d.version}`;
    const state=JSON.parse(window.ApexWorkspaceStorage.session.getItem(key)||window.ApexWorkspaceStorage.session.getItem(legacy)||'null');
    if(state&&(!state.workspace||state.workspace===d.workspace)&&[1,2].includes(state.v)&&Date.now()-state.time<86400000)hint.hidden=false;
  }catch(_){} }
  window.ApexWarehouseDrafts={mount(options){
    const panel=$('warehouseDraftAvailable');if(!panel)return null;
    let pending=Boolean(options.state), state=options.state;
    panel.hidden=!pending;if($('groupOffer'))$('groupOffer').inert=pending;
    $('warehouseDraftDescription').textContent=options.server?'Previous response selections are available for this revision. Continue to load them.':'Saved in this browser tab for this workspace, user and request. Stock is not committed.';
    $('warehouseDiscardDraft').hidden=Boolean(options.server);
    const continueDraft=()=>{
      if(!pending)return;pending=false;if($('groupOffer'))$('groupOffer').inert=false;
      if(options.onContinue()===false){pending=true;if($('groupOffer'))$('groupOffer').inert=true;return;}
      panel.hidden=true;$('warehouseDraftPreview').close();
      const status=$('awDraftStatus');if(status)status.textContent='Draft continued. Review the revalidated stock before sending.';
    };
    $('warehouseViewDraft').onclick=()=>{preview(state,options.originals,options.workspace,options.server);$('warehouseDraftPreview').showModal();};
    $('warehouseCloseDraft').onclick=()=>$('warehouseDraftPreview').close();
    $('warehouseContinueDraft').onclick=continueDraft;$('warehouseContinueFromPreview').onclick=continueDraft;
    $('warehouseDiscardDraft').onclick=async()=>{
      const confirmed=window.erpConfirm?await window.erpConfirm({title:'Discard Warehouse Draft?',message:'Remove this unsent response draft for this request. Submitted responses and stock movements remain in history.',confirmText:'Discard Draft',cancelText:'Keep Draft',danger:true}):window.confirm('Discard this unsent Warehouse response draft?');
      if(!confirmed)return;options.onDiscard();pending=false;state=null;panel.hidden=true;if($('groupOffer'))$('groupOffer').inert=false;$('warehouseDraftPreview').close();
      const status=$('awDraftStatus');if(status)status.textContent='Unsent draft discarded. Choose stock explicitly to start again.';
    };
    if(pending){const intent=new URLSearchParams(location.search).get('draft');queueMicrotask(()=>{if(intent==='view')$('warehouseViewDraft').click();else if(intent==='continue')continueDraft();});}
    return {isPending:()=>pending};
  }};
})();
