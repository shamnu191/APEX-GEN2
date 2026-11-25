/* Healthcare Excel Booking Upload — one read-only FEFO proposal, existing draft
 * and canonical Booking commit. No location selections or duplicate ledger. */
(() => {
  'use strict';
  const root = document.getElementById('aaExcelWorkspace');
  const dataNode = document.getElementById('aaExcelConfig');
  if (!root || !dataNode) return;
  const config = JSON.parse(dataNode.textContent);
  const $ = id => document.getElementById(id);
  const esc = value => String(value ?? '').replace(/[&<>"']/g, ch => ({'&':'&amp;','<':'&lt;','>':'&gt;','"':'&quot;',"'":'&#39;'}[ch]));
  const units = qty => BigInt(String(qty ?? '0'));
  const fmt = qty => { try { return units(qty).toLocaleString('en-US'); } catch (_) { return String(qty ?? '0'); } };
  let state = {context:null,proposal:null,selection:config.session_token,entries:{},version:null,draftId:config.draft_id,dirty:false,busy:false};

  function message(text, type='info') {
    const el = $('aaExcelMessage');
    el.hidden = !text; el.textContent = text || '';
    el.className = 'aa-message' + (type==='error' ? ' aa-excel-errors' : type==='success' ? ' aa-excel-status ok' : '');
  }
  function busy(on) {
    state.busy = on;
    ['aaExcelUploadBtn','aaExcelSave','aaExcelRecalc','aaExcelDownload','aaExcelConfirm','aaExcelCommit'].forEach(id => {
      const el = $(id); if (el) el.disabled = !!on;
    });
    if (!on) refreshActions();
  }
  function refreshActions() {
    if (state.busy) return;
    const loaded = Boolean(state.context && state.proposal);
    const valid = loaded && !state.dirty && state.proposal.rows.length && state.proposal.rows.every(row => row.eligible && units(row.qty) === units(row.requested_qty) && units(row.shortfall || '0') === 0n);
    if ($('aaExcelSave')) $('aaExcelSave').disabled = !loaded || state.dirty || !!config.view_only;
    if ($('aaExcelDownload')) $('aaExcelDownload').disabled = !loaded || state.dirty || !state.proposal.review_token || !!config.view_only;
    if ($('aaExcelConfirm')) $('aaExcelConfirm').disabled = !valid || !state.proposal.review_token || !!config.view_only;
    if ($('aaExcelRecalc')) $('aaExcelRecalc').disabled = !loaded || !!config.view_only;
    if ($('aaExcelReadyNote')) $('aaExcelReadyNote').textContent = !loaded ? 'Upload a file to prepare a provisional allocation.' : state.dirty ?
      'Quantity changed. Recalculate FEFO before saving or booking.' : valid ?
      'Fully funded provisional FEFO plan. Confirm & Book rechecks the actual source locations under lock.' :
      'One or more lines have a shortage or validation error. You may Save as Draft; Confirm & Book is blocked.';
  }
  function showErrors(errors) {
    const node = $('aaExcelInvalidRows'); if (!node) return;
    node.hidden = !(errors && errors.length);
    if (errors && errors.length) {
      node.innerHTML = '<h2>Excel validation errors</h2><p>Correct these rows and upload again. No stock is reserved.</p><ul class="aa-excel-errors">' +
        errors.map(err => '<li>Row ' + esc(err.row || '?') + ': ' + esc(err.message) + '</li>').join('') + '</ul>';
    } else node.innerHTML = '';
  }
  async function jsonRequest(url, value, upload=false) {
    const headers = {'X-CSRFToken':document.querySelector('meta[name="csrf-token"]')?.content || '',Accept:'application/json'};
    if (!upload) headers['Content-Type'] = 'application/json';
    const response = await fetch(url,{method:'POST',credentials:'same-origin',cache:'no-store',headers,
      body:upload ? value : JSON.stringify(value)});
    const data = await response.json().catch(() => ({}));
    if (!response.ok || !data.ok) {
      if (data.errors) showErrors(data.errors);
      throw Error(data.message || 'Booking request failed. No booking was committed.');
    }
    return data;
  }
  function payload(extra={}) {
    return {...extra,context:state.context,session_token:state.selection,version:state.version,entries:state.entries};
  }
  function getEditable() {
    const rows = state.proposal?.rows || [];
    for (const row of rows) {
      const input = root.querySelector('[data-excel-qty="' + row.id + '"]');
      if (input) state.context.manual_quantities[row.id] = input.value.trim();
    }
    const refs = {};
    root.querySelectorAll('[data-excel-po-ref]').forEach(node => {refs[node.dataset.excelPoRef] = node.value.trim();});
    const dates = {};
    root.querySelectorAll('[data-excel-po-date]').forEach(node => {dates[node.dataset.excelPoDate] = node.value;});
    rows.forEach(row => {state.entries[row.id] = {reference:refs[row.order_id] || '',delivery_date:dates[row.order_id] || null};});
  }
  function markDirty() {
    if (!state.context) return;
    state.dirty = true;
    if (state.proposal) state.proposal.review_token = null;
    message('Qty to Book changed. Click Recalculate FEFO to prepare a fresh proposal.');
    refreshActions();
  }
  function render(proposal) {
    state.proposal = proposal;
    state.dirty = false;
    $('aaExcelResult').hidden = false;
    $('aaExcelInvalidRows').hidden = true;
    const rows = proposal.rows || [];
    const groups = new Map();
    rows.forEach(row => {
      const key = String(row.item_id || '?');
      const g = groups.get(key) || {label:row.item_code || row.item_name || 'Item',wanted:0n,planned:0n,shortfall:0n};
      g.wanted += units(row.requested_qty || '0'); g.planned += units(row.qty || '0');g.shortfall += units(row.shortfall || '0');
      groups.set(key,g);
    });
    const compact = field => {
      if (groups.size === 1) return fmt([...groups.values()][0][field]);
      return [...groups.values()].map(item => esc(item.label) + ': ' + fmt(item[field])).join(' · ');
    };
    $('aaExcelMetrics').innerHTML = [
      ['Total PO Lines',fmt(rows.length),'Unique Sales PO line requests'],
      ['Requested Booking Qty',compact('wanted'),groups.size > 1 ? 'Totals shown per Item' : 'Exact requested units'],
      ['Proposed FEFO Allocation',compact('planned'),'Not physically reserved'],
      ['Remaining Shortfall',compact('shortfall'),'Direct booking requires zero shortfall'],
    ].map(([label,value,note]) => '<div class="aa-excel-metric"><small>'+esc(label)+'</small><strong>'+value+'</strong><small>'+esc(note)+'</small></div>').join('');
    $('aaExcelLines').innerHTML = rows.map(row => {
      const changed = row.open_qty_changed && row.excel_open_qty !== null;
      const statusClass = row.eligible ? 'ok' : 'bad';
      const item = [row.item_name,row.item_code].filter(Boolean).join(' - ');
      const qty = config.view_only ? fmt(row.requested_qty) : '<input type="text" pattern="[0-9]+" inputmode="numeric" data-excel-qty="'+esc(row.id)+'" aria-label="Qty to Book for PO '+esc(row.po_number)+' line '+esc(row.line_number)+'" value="'+esc(row.requested_qty)+'">';
      return '<tr><td><strong>'+esc(row.po_number)+'</strong><small>Line '+esc(row.line_number)+'</small></td>'+ 
        '<td>'+esc(item)+'</td><td>'+fmt(row.remaining)+(changed?'<small class="aa-excel-warning">Excel Open Qty was '+fmt(row.excel_open_qty)+' — current ERP value used</small>':'')+'</td>'+ 
        '<td>'+qty+'</td><td>'+fmt(row.qty)+'</td><td>'+fmt(row.shortfall)+'</td><td class="aa-excel-status '+statusClass+'">'+esc(row.validation)+'</td></tr>';
    }).join('');
    const batchLines=[];
    rows.forEach(row => {
      const item=[row.item_name,row.item_code].filter(Boolean).join(' - ');
      for(const b of row.batch_rows || []) {
        batchLines.push('<tr><td>'+esc(row.po_number)+'</td><td>'+esc(row.line_number)+'</td><td>'+esc(item)+'</td>'+ 
          '<td>'+esc(b.batch)+'</td><td>'+esc(b.mfg_date||'—')+'</td><td>'+esc(b.exp_date||'—')+'</td><td>'+fmt(b.qty)+'</td></tr>');
      }
    });
    $('aaExcelBatches').innerHTML = batchLines.length ? batchLines.join('') : '<tr><td colspan="7">No eligible FEFO batches were proposed. Check the line validation and stock shortfalls above.</td></tr>';
    if ($('aaExcelReferences')) {
      const orders = new Map();
      rows.forEach(row => {
        const order = orders.get(row.order_id) || {po:row.po_number,order_id:row.order_id,entry:state.entries[row.id] || {}};
        orders.set(row.order_id,order);
      });
      $('aaExcelReferences').innerHTML = [...orders.values()].map(order => {
        return '<div class="aa-excel-reference"><strong>PO '+esc(order.po)+'</strong>'+ 
          '<label>Booking Reference (optional)<input data-excel-po-ref="'+esc(order.order_id)+'" maxlength="32" placeholder="Auto-generated BK reference" value="'+esc(order.entry.reference||'')+'"></label>'+ 
          '<label>Delivery Date (optional)<input type="date" data-excel-po-date="'+esc(order.order_id)+'" value="'+esc(order.entry.delivery_date||'')+'"></label></div>';
      }).join('');
    }
    refreshActions();
  }
  function resetUpload(result) {
    state.context=result.context;state.selection=result.session_token;
    state.entries={};state.version=null;state.draftId=null;
    (result.proposal.rows || []).forEach(row => {state.entries[row.id]={reference:'',delivery_date:null};});
    render(result.proposal);
  }
  async function recalculate() {
    if (!state.context || !state.proposal) return;
    getEditable();busy(true);showErrors([]);
    try {
      const result=await jsonRequest(config.replan_url,payload());
      state.context=result.context;render(result.proposal);message(result.message,'success');
    } catch(error){state.dirty=true;state.proposal.review_token=null;message(error.message,'error');}
    finally {busy(false);}
  }
  if ($('aaExcelUpload')) $('aaExcelUpload').addEventListener('submit',async event=>{
    event.preventDefault();
    const file=$('aaExcelFile').files?.[0];if(!file){message('Choose an XLSX file.','error');return;}
    if(file.size>2*1024*1024){message('Upload must be less than 2 MB.','error');return;}
    const form=new FormData();form.append('file',file);
    busy(true);showErrors([]);message('Validating Sales PO lines and calculating FEFO…');
    try{const result=await jsonRequest(config.upload_url,form,true);resetUpload(result);message(result.message,'success');}
    catch(error){message(error.message,'error');}
    finally{busy(false);}
  });
  root.addEventListener('input',event=>{
    if(event.target.matches('[data-excel-qty]'))markDirty();
  });
  $('aaExcelRecalc')?.addEventListener('click',()=>{void recalculate();});
  $('aaExcelSave')?.addEventListener('click',async()=>{
    if(!state.context || state.dirty){message('Recalculate FEFO before saving the updated request.','error');return;}
    getEditable();busy(true);
    try {
      const result=await jsonRequest(config.save_url,payload());
      state.version=result.draft.version;state.draftId=result.draft.id;
      message(result.message+' Draft '+result.draft.draft_ref+'.','success');
    } catch(error){message(error.message,'error');}
    finally{busy(false);}
  });
  $('aaExcelDownload')?.addEventListener('click',async()=>{
    if(!state.proposal?.review_token || state.dirty)return;
    getEditable();busy(true);
    try{
      const response=await fetch(config.export_url,{method:'POST',credentials:'same-origin',cache:'no-store',
        headers:{'Content-Type':'application/json','X-CSRFToken':document.querySelector('meta[name="csrf-token"]')?.content||''},
        body:JSON.stringify(payload({review_token:state.proposal.review_token}))});
      if(!response.ok){const info=await response.json().catch(()=>({}));throw Error(info.message || 'Export unavailable. Recalculate FEFO and retry.');}
      const blob=await response.blob();const url=URL.createObjectURL(blob);const link=document.createElement('a');link.href=url;
      link.download='Auto_Allocation_Excel_Batch_Proposal.xlsx';document.body.append(link);link.click();link.remove();setTimeout(()=>URL.revokeObjectURL(url),1000);
      message('Batch allocation Excel exported from the current validated proposal.','success');
    }catch(error){message(error.message,'error');}finally{busy(false);}
  });
  $('aaExcelConfirm')?.addEventListener('click',()=>{
    if(state.dirty || !state.proposal?.review_token || state.proposal.rows.some(r=>!r.eligible))return;
    getEditable();const lines=state.proposal.rows;const totalBatches=lines.reduce((sum,row)=>sum+(row.batch_rows||[]).length,0);
    $('aaExcelConfirmSummary').textContent=`${new Set(lines.map(r=>r.po_number)).size} Sales PO(s), ${lines.length} PO line(s), ${totalBatches} distinct proposed FEFO batch/lot row(s). No stock has been reserved yet.`;
    $('aaExcelConfirmDialog').showModal();
  });
  $('aaExcelCancel')?.addEventListener('click',()=>$('aaExcelConfirmDialog').close());
  $('aaExcelCommit')?.addEventListener('click',async()=>{
    const dlg=$('aaExcelConfirmDialog');dlg.close();busy(true);message('Revalidating Sales PO balances, exclusions and FEFO sources under database locks…');
    try {
      const result=await jsonRequest(config.confirm_url,payload({review_token:state.proposal.review_token,confirmed:true}));
      $('aaExcelResult').hidden=true;
      const data=result.draft;
      $('aaExcelSuccess').hidden=false;
      $('aaExcelSuccess').innerHTML='<h2>Booking Created Successfully</h2><p>'+esc(result.message)+'</p>'+ 
        '<p>Draft '+esc(data.draft_ref)+' · '+fmt(data.count)+' PO line(s) · Booking Reference(s): <strong>'+esc(data.references.join(', '))+'</strong></p>'+ 
        '<a class="btn btn-primary" href="'+esc(data.view_url)+'">View Booking History</a>'+ 
        '<a class="btn btn-secondary" href="'+esc(data.booking_url)+'">Open Bookings / Delivery Schedule</a>';
      state.version=data.version;state.draftId=data.id;
      message(result.message,'success');
    } catch(error){state.proposal.review_token=null;state.dirty=true;message(error.message+' No new booking was confirmed. Recalculate FEFO and review the proposal.','error');}
    finally{busy(false);}
  });
  async function loadDraft(){
    busy(true);message('Loading saved Excel Booking and rechecking current stock…');
    try {
      const response=await fetch(config.details_url,{credentials:'same-origin',cache:'no-store',headers:{Accept:'application/json'}});
      const value=await response.json().catch(()=>({}));
      if(!response.ok || !value.ok)throw Error(value.message||'Draft could not be loaded.');
      const draft=value.draft;if(draft.filters?.mode!=='excel_booking')throw Error('This is not an Excel Booking draft.');
      state.context=draft.filters;state.selection=draft.session_token;state.entries=draft.entries||{};
      state.version=draft.version;state.draftId=draft.id;
      if(draft.status==='BOOKED'){
        render({rows:draft.rows||[],review_token:null});
        if($('aaExcelReadyNote'))$('aaExcelReadyNote').textContent='Committed canonical Booking history. No new allocation will be created.';
        message('Booking history loaded. Exact stock commitments are already recorded.','success');
      } else {
        render(draft.proposal);message('Draft revalidated against current Open Qty and stock. No reservation was created.','success');
      }
    }catch(error){message(error.message,'error');}
    finally{busy(false);}
  }
  if(config.draft_id)void loadDraft();
})();
