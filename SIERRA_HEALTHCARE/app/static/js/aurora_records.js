/* Read-only record presentation. All mutations remain in the original workflow handlers. */
(() => {
  'use strict';
  const esc = v => String(v ?? '').replace(/[&<>"']/g,c=>({'&':'&amp;','<':'&lt;','>':'&gt;','"':'&quot;',"'":'&#39;'}[c]));
  const text = e => {if(!e)return '';const walker=e.ownerDocument.createTreeWalker(e,NodeFilter.SHOW_TEXT),parts=[];let node;while((node=walker.nextNode())){const part=node.textContent.replace(/\s+/g,' ').trim();if(part)parts.push(part);}return parts.join(' ');};
  const fmt = v => v === null || v === undefined || v === '' ? '—' : /^-?\d+$/.test(String(v)) ? BigInt(v).toLocaleString() : String(v);
  // Preserve PostgreSQL BIGINT values in read-only JSON previews before JS can round them.
  const parseExactJSON = raw => JSON.parse(raw.replace(/"(?:\\.|[^"\\])*"|-?\d+(?:\.\d+)?(?:[eE][+-]?\d+)?/g,token=>/^-?\d{16,}$/.test(token)?JSON.stringify(token):token));
  const safe = u => {try {const x=new URL(u,location.href);return x.origin===location.origin && /^https?:$/.test(x.protocol) ? x.href : null;} catch{return null;}};
  // Identifiers (including NUPCO and zero-padded PO lines) are never numeric-formatted.
  const display = v => v === null || v === undefined || v === '' ? '—' : String(v);
  const fact = (label,value) => `<div class="ar-fact"><small>${esc(label)}</small><strong>${esc(/qty|quantity|received|^available$|^booked|^on hold|held|^released$|^transferred$|^returned$|^still out$/i.test(label)?fmt(value):display(value))}</strong></div>`;
  const facts = rows => `<div class="ar-facts">${rows.map(r=>fact(...r)).join('')}</div>`;
  const cell = (r,k) => typeof k === 'function' ? k(r) : r[k];
  // These objects are consumed by this renderer and the server catalog compiler.
  const previewDefinitions = /* apex-table-definitions */ [{"key":"inventory.summary_preview_positions","module":"Inventory","label":"Stock by batch","permissions":["inventory"],"workspaces":["healthcare"],"columns":[{"key":"batch","label":"Batch","default_width":140},{"key":"mfg","label":"MFG","field":"mfg_date","default_width":105},{"key":"exp","label":"EXP","field":"exp_date","default_width":105},{"key":"on_hand_qty","label":"On Hand","format":"number","default_alignment":"right","min_width":72},{"key":"booked_qty","label":"Booked","format":"number","permissions":["operations_order_tracking"]},{"key":"held_stock","label":"Held Stock","format":"number"},{"key":"available_qty","label":"Available","format":"number"},{"key":"location_count","label":"Locations","format":"number"},{"key":"action","label":"Action","required":true,"fixed":true,"default_width":145}],"render_context":{"kind":"right-panel","label":"Record preview","host":"aurora","record_kind":"summary","renderer":"record-table","blueprint":"inventory","endpoint":"inventory.inventory_summary","template":"inventory/summary.html","scripts":["js/aurora_records.js"]},"submodule_id":"inventory.summary","submodule":"Inventory Summary"},{"key":"inventory.analysis_preview_positions","module":"Inventory","label":"Stock by batch and location","permissions":["inventory"],"workspaces":["healthcare"],"columns":[{"key":"batch","label":"Batch"},{"key":"mfg","label":"MFG","field":"mfg_date"},{"key":"exp","label":"EXP","field":"exp_date"},{"key":"warehouse","label":"Warehouse"},{"key":"location","label":"Location","default_width":240,"wrap_allowed":true},{"key":"on_hand_qty","label":"On Hand","format":"number","default_alignment":"right","min_width":72},{"key":"booked_qty","label":"Booked","format":"number","default_alignment":"right","min_width":72,"permissions":["operations_order_tracking"]},{"key":"held_stock","label":"Held Stock","format":"number","default_alignment":"right","min_width":72},{"key":"available_qty","label":"Available","format":"number","default_alignment":"right","min_width":72},{"key":"sfda_status","label":"SFDA"},{"key":"flag_status","label":"Flag"}],"render_context":{"kind":"right-panel","label":"Record preview","host":"aurora","record_kind":"analysis","renderer":"record-table","blueprint":"inventory","endpoint":"inventory.item_analysis","template":"inventory/item_analysis.html","scripts":["js/aurora_records.js"]},"submodule_id":"inventory.item_analysis","submodule":"Item Analysis"},{"key":"inventory.preview_commitments","module":"Inventory","label":"Commitments outside these positions","permissions":["inventory"],"workspaces":["healthcare"],"columns":[{"key":"label","label":"Scope"},{"key":"booked_qty","label":"Booked","format":"number","default_alignment":"right","min_width":72,"permissions":["operations_order_tracking"]},{"key":"on_hold_qty","label":"Sales PO On Hold","format":"number","default_alignment":"right","min_width":72,"permissions":["operations_order_tracking"]}],"render_context":{"kind":"right-panel","label":"Item Analysis \u2014 Record preview","host":"aurora","record_kind":"analysis","renderer":"record-table","blueprint":"inventory","endpoint":"inventory.item_analysis","template":"inventory/item_analysis.html","scripts":["js/aurora_records.js"],"alternates":[{"kind":"right-panel","label":"Inventory Summary \u2014 Record preview","host":"aurora","record_kind":"summary","renderer":"record-table","blueprint":"inventory","endpoint":"inventory.inventory_summary","template":"inventory/summary.html","scripts":["js/aurora_records.js"],"id":"inventory-summary"}]},"submodule_id":"inventory.commitments","submodule":"Inventory Summary / Item Analysis"},{"key":"inventory.preview_positions","module":"Inventory","label":"Exact warehouse positions","permissions":["inventory"],"workspaces":["healthcare"],"columns":[{"key":"location_label","label":"Location"},{"key":"quantity","label":"On Hand","format":"number","default_alignment":"right","min_width":72},{"key":"booking_allocated_quantity","label":"Booked","format":"number","default_alignment":"right","min_width":72,"permissions":["operations_order_tracking"]},{"key":"held_stock_quantity","label":"Held Stock","format":"number","default_alignment":"right","min_width":72},{"key":"available_quantity","label":"Available","format":"number","default_alignment":"right","min_width":72}],"render_context":{"kind":"right-panel","label":"Record preview","host":"aurora","record_kind":"inventory","renderer":"record-table","blueprint":"inventory","endpoint":"inventory.list_inventory","template":"inventory/list.html","scripts":["js/aurora_records.js"]},"submodule_id":"inventory.active_inventory","submodule":"Active Inventory"},{"key":"inventory.movement_preview","module":"Inventory","module_id":"inventory","submodule_id":"inventory.movement_history","label":"Recorded movement","permissions":["inventory"],"workspaces":["healthcare"],"columns":[{"key":"field","field":"label","label":"Field","default_width":180,"min_width":120,"required":true,"wrap_allowed":false},{"key":"details","field":"value","label":"Value","default_width":420,"min_width":180,"wrap_allowed":true}],"render_context":{"kind":"right-panel","label":"Record preview","host":"aurora","record_kind":"movement","renderer":"record-table","blueprint":"inventory","endpoint":"inventory.movement_history","template":"inventory/movement_history.html","scripts":["js/aurora_records.js"]},"submodule":"Movement History"},{"key":"warehouse.factory_preview_batches","module":"Warehouse","label":"Factory dispatch items and recorded batches","permissions":["warehouse_receipt"],"workspaces":["healthcare"],"columns":[{"key":"po_line","label":"PO Line"},{"key":"item","label":"Item","default_width":240,"wrap_allowed":true},{"key":"dispatch","label":"Factory Dispatch"},{"key":"batch","label":"Batch"},{"key":"mfg_date","label":"MFG"},{"key":"exp_date","label":"EXP"},{"key":"qty","label":"Dispatched Quantity","format":"number","default_alignment":"right","min_width":72}],"render_context":{"kind":"right-panel","label":"Record preview","host":"aurora","record_kind":"receipts","renderer":"record-table","blueprint":"warehouse_receipts","endpoint":"warehouse_receipts.list_receipts","template":"warehouse_receipts/list.html","scripts":["js/aurora_records.js"]}},{"key":"warehouse.factory_preview_quantities","module":"Warehouse","label":"Current receiving quantities","permissions":["warehouse_receipt"],"workspaces":["healthcare"],"columns":[{"key":"line_number","label":"PO Line"},{"key":"item","label":"Item","default_width":240,"wrap_allowed":true},{"key":"confirmed_qty","label":"Confirmed Quantity","format":"number","default_alignment":"right","min_width":72},{"key":"received_qty","label":"Received Quantity","format":"number","default_alignment":"right","min_width":72},{"key":"remaining_qty","label":"Remaining Quantity","format":"number","default_alignment":"right","min_width":72}],"render_context":{"kind":"right-panel","label":"Record preview","host":"aurora","record_kind":"receipts","renderer":"record-table","blueprint":"warehouse_receipts","endpoint":"warehouse_receipts.list_receipts","template":"warehouse_receipts/list.html","scripts":["js/aurora_records.js"]}},{"key":"warehouse.factory_preview_history","module":"Warehouse","label":"Receipt history","permissions":["warehouse_receipt"],"workspaces":["healthcare"],"columns":[{"key":"receipt_ref","label":"Receipt"},{"key":"batch","label":"Batch"},{"key":"mfg_date","label":"MFG"},{"key":"exp_date","label":"EXP"},{"key":"good_qty","label":"Good Quantity","format":"number","default_alignment":"right","min_width":72},{"key":"damage_qty","label":"Damaged Quantity","format":"number","default_alignment":"right","min_width":72}],"render_context":{"kind":"right-panel","label":"Record preview","host":"aurora","record_kind":"receipts","renderer":"record-table","blueprint":"warehouse_receipts","endpoint":"warehouse_receipts.list_receipts","template":"warehouse_receipts/list.html","scripts":["js/aurora_records.js"]}},{"key":"warehouse.receipt_preview_batches","module":"Warehouse","label":"Shipment items and recorded batches","permissions":["warehouse_receipt"],"workspaces":["healthcare"],"columns":[{"key":"item","label":"Item","default_width":240,"wrap_allowed":true},{"key":"batch","label":"Batch"},{"key":"mfg_date","label":"MFG"},{"key":"exp_date","label":"EXP"},{"key":"expected","label":"Expected","format":"number","default_alignment":"right","min_width":72},{"key":"status","label":"Status"}],"render_context":{"kind":"right-panel","label":"Record preview","host":"aurora","record_kind":"receipts","renderer":"record-table","blueprint":"warehouse_receipts","endpoint":"warehouse_receipts.list_receipts","template":"warehouse_receipts/list.html","scripts":["js/aurora_records.js"]}},{"key":"transfer_out.preview_batches","module":"Warehouse","label":"Transferred stock and exact batches","permissions":["transfer_out","transfer_return"],"workspaces":["healthcare"],"columns":[{"key":"item","label":"Item / NUPCO","default_width":240,"wrap_allowed":true},{"key":"batch","label":"Batch"},{"key":"mfg_date","label":"MFG"},{"key":"exp_date","label":"EXP"},{"key":"location","label":"Location","default_width":240,"wrap_allowed":true},{"key":"quantity","label":"Quantity","format":"number","default_alignment":"right","min_width":72},{"key":"returned_qty","label":"Returned","format":"number","default_alignment":"right","min_width":72}],"render_context":{"kind":"right-panel","label":"Record preview","host":"aurora","record_kind":"transfer","renderer":"record-table","blueprint":"transfer_out","endpoint":"transfer_out.list_transfers","template":"transfer_out/list.html","scripts":["js/aurora_records.js"]}},{"key":"transfer_out.preview_returns","module":"Warehouse","label":"Recorded returns","permissions":["transfer_out","transfer_return"],"workspaces":["healthcare"],"columns":[{"key":"return_ref","label":"Reference"},{"key":"quantity","label":"Quantity","format":"number","default_alignment":"right","min_width":72},{"key":"date","label":"Date"},{"key":"reason","label":"Reason","default_width":240,"wrap_allowed":true}],"render_context":{"kind":"right-panel","label":"Record preview","host":"aurora","record_kind":"transfer","renderer":"record-table","blueprint":"transfer_out","endpoint":"transfer_out.list_transfers","template":"transfer_out/list.html","scripts":["js/aurora_records.js"]}},{"key":"warehouse.holdings_celiac_preview_items","module":"Warehouse","label":"Held stock by item","permissions":["warehouse_stock_holdings"],"workspaces":["healthcare"],"columns":[{"key":"item","label":"Item Name","default_width":280,"min_width":180,"wrap_allowed":true},{"key":"held_qty","label":"Held Qty","format":"number","default_alignment":"right","min_width":70,"default_width":90},{"key":"used_qty","label":"Qty Used","format":"number","default_alignment":"right","min_width":70,"default_width":90},{"key":"remaining_qty","label":"Qty Remaining","format":"number","default_alignment":"right","min_width":70,"default_width":90},{"key":"pending_qty","label":"Pending Qty","format":"number","default_alignment":"right","min_width":70,"default_width":90},{"key":"available_qty","label":"Available for Allocation","format":"number","default_alignment":"right","min_width":70,"default_width":90},{"key":"released_qty","label":"Released Qty","format":"number","default_alignment":"right","min_width":70,"default_width":90},{"key":"cancelled_qty","label":"Cancelled Qty","format":"number","default_alignment":"right","min_width":70,"default_width":90}],"render_context":{"kind":"right-panel","label":"Celiac Holding preview","host":"aurora","record_kind":"holdings","renderer":"record-table","blueprint":"warehouse_stock_holdings","endpoint":"warehouse_stock_holdings.list_holdings","template":"warehouse_stock_holdings/list.html","scripts":["js/aurora_records.js"]},"submodule_id":"warehouse.holdings","submodule":"Celiac Holding"},{"key":"warehouse.holdings_celiac_preview_positions","module":"Warehouse","label":"Exact batches and original locations","permissions":["warehouse_stock_holdings"],"workspaces":["healthcare"],"columns":[{"key":"batch","label":"Batch","default_width":110,"wrap_allowed":false},{"key":"mfg_date","label":"MFG","default_width":95,"wrap_allowed":false},{"key":"exp_date","label":"EXP","default_width":95,"wrap_allowed":false},{"key":"location","label":"Location","default_width":180,"wrap_allowed":true},{"key":"held_qty","label":"Original Held","format":"number","default_alignment":"right","min_width":70,"default_width":90},{"key":"booked_qty","label":"Booked Qty","format":"number","default_alignment":"right","default_width":92,"min_width":65},{"key":"booking_status","label":"Booking Status","default_width":130,"min_width":80,"wrap_allowed":true},{"key":"used_qty","label":"Qty Used","format":"number","default_alignment":"right","min_width":70,"default_width":90},{"key":"remaining_qty","label":"Still Held","format":"number","default_alignment":"right","min_width":70,"default_width":90},{"key":"pending_qty","label":"Pending Claims","format":"number","default_alignment":"right","min_width":70,"default_width":90},{"key":"available_qty","label":"Remaining Unbooked","format":"number","default_alignment":"right","min_width":70,"default_width":90},{"key":"released_qty","label":"Released Qty","format":"number","default_alignment":"right","min_width":70,"default_width":90},{"key":"cancelled_qty","label":"Cancelled Qty","format":"number","default_alignment":"right","min_width":70,"default_width":90}],"render_context":{"kind":"right-panel","label":"Celiac Holding preview","host":"aurora","record_kind":"holdings","renderer":"record-table","blueprint":"warehouse_stock_holdings","endpoint":"warehouse_stock_holdings.list_holdings","template":"warehouse_stock_holdings/list.html","scripts":["js/aurora_records.js"]},"submodule_id":"warehouse.holdings","submodule":"Celiac Holding"},{"key":"warehouse.holdings_preview_positions","module":"Warehouse","label":"Staged batches and current physical positions","permissions":["warehouse_stock_holdings"],"workspaces":["healthcare"],"columns":[{"key":"item","label":"Item","default_width":240,"wrap_allowed":true},{"key":"batch","label":"Batch"},{"key":"mfg_date","label":"MFG"},{"key":"exp_date","label":"EXP"},{"key":"current_location","label":"Current Location"},{"key":"position_qty","label":"Quantity at Location","format":"number","default_alignment":"right","min_width":72},{"key":"remaining","label":"Line Remaining","format":"number","default_alignment":"right","min_width":72},{"key":"original_location","label":"Original Location","default_width":220,"wrap_allowed":true},{"key":"original","label":"Moved Qty","format":"number","default_alignment":"right","min_width":72},{"key":"transferred","label":"Transferred Qty","format":"number","default_alignment":"right","min_width":72},{"key":"released","label":"Returned to Storage Qty","format":"number","default_alignment":"right","min_width":72},{"key":"asn_number","label":"ASN Number","default_visible":false,"default_width":170,"wrap_allowed":false},{"key":"request_reference","label":"Delivery Request Reference","default_visible":false,"default_width":170,"wrap_allowed":false},{"key":"booking_reference","label":"Booking Reference","default_visible":false,"default_width":170,"wrap_allowed":false},{"key":"invoice_number","label":"Invoice Number","default_visible":false,"default_width":170,"wrap_allowed":false},{"key":"holding_area","label":"Holding Area","default_visible":false,"default_width":170,"wrap_allowed":false}],"render_context":{"kind":"right-panel","label":"Record preview","host":"aurora","record_kind":"holdings","renderer":"record-table","blueprint":"warehouse_stock_holdings","endpoint":"warehouse_stock_holdings.list_holdings","template":"warehouse_stock_holdings/list.html","scripts":["js/aurora_records.js"]}},{"key":"procurement.request_preview_lines","module":"Procurement","label":"Requested products and current response","permissions":["procurement_my_orders"],"workspaces":["healthcare"],"columns":[{"key":"po_line","label":"PO Line"},{"key":"product","label":"Product / NUPCO","default_width":240,"wrap_allowed":true},{"key":"ordered_qty","label":"Ordered","format":"number","default_alignment":"right","min_width":72},{"key":"confirmed_qty","label":"Confirmed","format":"number","default_alignment":"right","min_width":72},{"key":"waiting_qty","label":"Waiting","format":"number","default_alignment":"right","min_width":72},{"key":"confirmation_status_label","label":"Status"}],"render_context":{"kind":"right-panel","label":"Record preview","host":"aurora","record_kind":"order_requests","renderer":"record-table","blueprint":"procurement","endpoint":"procurement.my_orders","template":"procurement/my_orders.html","scripts":["js/aurora_records.js"]}},{"key":"shipments.preview_lines","module":"Procurement","label":"Shipment products","permissions":["procurement_upcoming_shipments"],"workspaces":["healthcare"],"columns":[{"key":"po_ref","label":"PO"},{"key":"product","label":"Product / NUPCO","default_width":240,"wrap_allowed":true},{"key":"shipped_qty","label":"Shipped Quantity","format":"number","default_alignment":"right","min_width":72}],"render_context":{"kind":"right-panel","label":"Record preview","host":"aurora","record_kind":"shipments","renderer":"record-table","blueprint":"shipments","endpoint":"shipments.upcoming_shipments","template":"shipments/upcoming.html","scripts":["js/aurora_records.js"]}}];
  const previewSchemas = new Map(previewDefinitions.map(definition=>[definition.key,definition]));
  function table(title,rows,cols,tableKey='') {
    if (!rows?.length) return `<section class="ar-section"><h3>${esc(title)}</h3><p class="ar-note">No records in this view.</p></section>`;
    const identity=tableKey?` data-layout-key="${esc(tableKey)}"`:'';
    const columnKey=c=>c[3]||(typeof c[1]==='string'?c[1]:'');
    const rowIdentity=r=>/^[1-9][0-9]{0,18}$/.test(String(r.id||''))?(tableKey==='transfer_out.preview_returns'?` id="transfer-return-${esc(r.id)}" tabindex="-1"`:/^inventory\.(summary|analysis)_preview_positions$/.test(tableKey)?` id="ar-position-${esc(tableKey)}-${esc(r.id)}"`:''):'';
    return `<section class="ar-section"><h3>${esc(title)}</h3><div class="ar-table-wrap"><table class="ar-table"${identity}><thead><tr>${cols.map(c=>`<th${columnKey(c)?` data-layout-column="${esc(columnKey(c))}"`:''}${c[2]?' class="ar-number"':''}>${esc(c[0])}</th>`).join('')}</tr></thead><tbody>${rows.map(r=>`<tr${rowIdentity(r)}>${cols.map(c=>`<td${columnKey(c)?` data-layout-column="${esc(columnKey(c))}"`:''}${c[2]?' class="ar-number"':''}>${esc((c[2]?fmt:display)(cell(r,c[1])))}</td>`).join('')}</tr>`).join('')}</tbody></table></div></section>`;
  }
  function previewTable(key,rows,values={}) {
    const definition=previewSchemas.get(key);
    return table(definition.label,rows,definition.columns.map(column=>[column.label,values[column.key]||column.field||column.key,column.format==='number',column.key]),key);
  }
  function steps(rows) {
    return `<div class="ar-timeline" aria-label="Recorded progress">${rows.map((s,i)=>`<div class="ar-step ${s.completed||s.done?'done':s.current||s.active?'current':''}"><b>${s.completed||s.done?'✓':i+1}</b><strong>${esc(s.label||s.title||s.name)}</strong><small>${esc(s.date_display||s.date||s.detail||'')}</small></div>`).join('')}</div>`;
  }
  const product = r => [r.item_name,r.item_code,r.nupco_code].filter(Boolean).join(' · ');
  function renderJSON(kind,data) {
    let summary='',detail='';const d=data.shipment||data.transfer||data.holding||data.inventory||data.po||data.movement||data.status||data;
    if(kind==='factory_receipts'&&d.kind==='local_factory')kind='receipts';
    if (kind==='summary'||kind==='analysis') {
      detail=(data.rows||[]).length?previewTable(kind==='analysis'?'inventory.analysis_preview_positions':'inventory.summary_preview_positions',data.rows,{on_hand_qty:r=>r.on_hand_qty??r.qty}):'<h3>Stock by batch and location</h3><p class="ar-note">No current non-expired stock.</p>';
      if(kind==='analysis'&&data.overview_metrics){summary=`<div class="ar-facts ia-overview-metrics">${data.overview_metrics.map(m=>`<div class="ar-fact" data-analysis-metric="${esc(m.key)}"><small>${esc(m.label)}</small><strong>${esc(m.value)}</strong></div>`).join('')}</div><p class="ar-note">${esc(data.scope_note)}</p>${data.cycle_scope_note?`<p class="ar-note">${esc(data.cycle_scope_note)}</p>`:''}`;}
      if(data.metrics?.visible) summary+=facts([['Booked Quantity',data.metrics.booked_qty],['Sales PO On Hold',data.metrics.on_hold_qty]]);
      if(data.summary_rows?.length)detail+=previewTable('inventory.preview_commitments',data.summary_rows);
      if(data.metrics?.reconciliation_issue)summary+='<p class="ar-error">Commitments require reconciliation. Review the full stock record.</p>';
    } else if(kind==='inventory') {
      summary=facts([['Batch',d.batch],['MFG',d.mfg_date],['EXP',d.exp_date],['SFDA',d.sfda_status_label]]);
      detail=previewTable('inventory.preview_positions',d.allocations);
      summary+=facts([['Received',d.received_qty],['Transferred Out',d.transferred_out_qty],['Returned',d.returned_qty],['Issue',d.stock_issue_label]]);
    } else if(kind==='factory_receipts') {
      if(data.dispatches){
        return {summary:facts([['PO Reference',d.po_ref]]),detail:data.dispatches.map(row=>'<p><a href="'+esc(safe(row.url))+'">'+esc(row.dispatch_ref)+' · '+esc(row.date)+'</a></p>').join('')};
      }
      const lines=data.lines||[];
      const sources=lines.flatMap(line=>(line.dispatch_options||[])
        .filter(source=>!line.selected_dispatch_id||String(source.id)===String(line.selected_dispatch_id))
        .map(source=>({...source,line})));
      summary=facts([['PO Reference',d.po_ref],['Supplier Reference',d.supplier_reference||'—'],['Factory Dispatch',sources.map(source=>source.dispatch_ref).join(' · ')],
        ['Awaiting Receipt',sources.reduce((total,source)=>total+BigInt(source.remaining_qty||0),0n).toString()]]);
      const batches=sources.flatMap(source=>(source.batches?.length?source.batches:[{}]).map(batch=>({
        ...batch,dispatch:source.dispatch_ref,item:product(source.line),po_line:source.line.line_number,
        batch:batch.batch_number||'Not recorded in historical Dispatch'})));
      detail=previewTable('warehouse.factory_preview_batches',batches);
      detail+=previewTable('warehouse.factory_preview_quantities',lines,{item:product});
      const selectedSources=new Set(sources.map(source=>String(source.id)));
      const receiptHistory=(data.receipts||[]).filter(receipt=>selectedSources.has(String(receipt.dispatch_line_id)));
      if(receiptHistory.length)detail+=previewTable('warehouse.factory_preview_history',receiptHistory);
      const receiptHistoryPage=data.receipt_history;
      if(receiptHistoryPage&&receiptHistoryPage.total>receiptHistory.length){
        const historyUrl=safe(receiptHistoryPage.full_details_url);
        detail+=`<p class="ar-note">Showing ${fmt(receiptHistory.length)} of ${fmt(receiptHistoryPage.total)} receipts.${historyUrl?` <a href="${esc(historyUrl)}">View dispatch receipts</a>`:''}</p>`;
      }
      if(d.can_receive)detail+='<p class="ar-note">Use Confirm Received to enter the actual good and damaged quantities, verify batches, and allocate stock.</p>';
    } else if(kind==='receipts') {
      summary=steps(d.steps||[])+facts([['Shipment Quantity',d.shipment_qty],['Good Received',d.good_received_qty],['Damage / Missing',`${fmt(d.damage_qty)} / ${fmt(d.missing_qty)}`],...(d.kind==='intercompany'?[]:[['Remaining',d.remaining_qty]])]);
      const batches=(d.lines||[]).flatMap(l=>(l.batches?.length?l.batches:[{}]).map(b=>({...b,item:[product(l),l.uom||l.source_uom?.display].filter(Boolean).join(' · '),batch:b.batch_number||'Not recorded',expected:b.qty??l.shipment_qty,good:l.good_received_qty,status:l.receiving_status_label})));
      detail=previewTable('warehouse.receipt_preview_batches',batches);
      if(d.kind==='local_factory'){
        summary=facts([['PO Reference',d.po_ref],['Supplier Reference',d.supplier_reference||'—'],['Life Item Line',d.life_line_reference||'—'],
          ['Dispatch',d.dispatch_ref],['Dispatched',d.shipment_qty],['Good Received',d.good_received_qty],['Damage',d.damage_qty]]);
        if(!d.lines?.some(line=>line.batches?.length))detail='';
        if(d.receipts?.length)detail+=previewTable('warehouse.factory_preview_history',d.receipts);
        detail+='<p class="ar-note"><a href="'+esc(safe(d.history_url))+'">View dispatch receipts</a></p>';
      }else{
        summary+=facts([['Supplier',d.supplier],['Supplier Reference',d.supplier_reference||'—'],['Arrival',d.warehouse_arrival_date],['BL Number',d.bl_number],['SFDA',d.sfda_status_label]]);
      }
      if(d.kind==='intercompany'){
        const verification=d.verification||{},items=verification.items||[],counts=verification.counts||{};
        summary+=facts([['Source Workspace','Sierra Life'],['Arrival Location','Sierra Healthcare Warehouse'],['Item Verification',String(counts.matched??verification.matched_items??items.filter(item=>item.status==='MATCHED').length)+' of '+String(counts.total??verification.total_items??items.length)+' items matched']]);
        if(d.arrival_block_reason)summary+='<p class="ar-note">'+esc(d.arrival_block_reason)+'</p>';
      }
    } else if(kind==='transfer') {
      summary=facts([['Transferred',d.total_quantity],['Returned',d.returned_quantity],['Still Out',d.still_out_quantity],['Date',d.transfer_date]]);
      detail=previewTable('transfer_out.preview_batches',(d.batches||[]).flatMap(b=>(b.sources?.length?b.sources:[{}]).map(s=>({...b,...s,item:product(b)}))));
      if(d.returns?.length)detail+=previewTable('transfer_out.preview_returns',d.returns);
      const delivery=d.delivery_details||{};
      summary+=`<div class="ar-facts" id="transferDeliveryMetadata-${esc(d.id)}" style="grid-template-columns:repeat(3,minmax(0,1fr))">${[['area','Area'],['facility_name','Facility Name'],['delivery_mode','Delivery Mode']].map(([key,label])=>`<div class="ar-fact" id="transferDelivery-${key}-${esc(d.id)}"><small>${esc(label)}</small><strong>${esc(delivery[key]||'—')}</strong></div>`).join('')}</div>`;
      summary+=facts([['Confirmed By',d.confirmed_by],['Confirmed At',d.confirmed_at],['Remarks',d.remarks]]);
    } else if(kind==='holdings') {
      const booked=d.reservation_mode==='BOOKED',celiac=d.purpose==='CELIAC';
      if(celiac){
        const keys=['held_qty','used_qty','remaining_qty','pending_qty','available_qty','released_qty','cancelled_qty'];
        summary=facts([['Held Qty',d.held_qty],['Qty Used',d.used_qty],['Qty Remaining',d.remaining_qty],['Pending Qty',d.pending_qty],['Available for Allocation',fmt(d.available_qty)],['Released Qty',d.released_qty],['Cancelled Qty',d.cancelled_qty],['Status',d.status_label||d.status]]);
        if(d.pdf_url && safe(d.pdf_url))summary+=`<a id="whhPreviewPdf-${esc(d.id)}" class="btn btn-secondary" href="${esc(safe(d.pdf_url))}" download>Download PDF</a>`;
        const grouped=new Map();
        for(const line of d.lines||[]){const id=String(line.item_id);if(!grouped.has(id))grouped.set(id,{id,item:product(line),lines:[],...Object.fromEntries(keys.map(key=>[key,0n]))});const item=grouped.get(id);item.lines.push(line);for(const key of keys)item[key]+=BigInt(String(line[key]||'0'));}
        detail=previewTable('warehouse.holdings_celiac_preview_items',[...grouped.values()]);
        for(const item of grouped.values()){
          const positions=item.lines.flatMap(line=>(line.positions||[]).map(position=>({...position,batch:line.batch,mfg_date:line.mfg_date,exp_date:line.exp_date,location:position.location||line.original_location})));
          detail+=`<details id="whhPreviewBatches-${esc(d.id)}-${esc(item.id)}" class="whh-celiac-batches"><summary id="whhPreviewBatchesToggle-${esc(d.id)}-${esc(item.id)}">${esc(item.item)} · Batch and location details</summary>${previewTable('warehouse.holdings_celiac_preview_positions',positions)}</details>`;
        }
        if(BigInt(d.pending_qty||'0')>0n){detail+=`<section id="whhPreviewCommitments-${esc(d.id)}" class="whh-celiac-commitments"><strong>${esc(fmt(d.pending_qty))} units committed to pending responses</strong>${(d.commitments||[]).map((claim,index)=>{const url=claim.url?safe(claim.url):null;return `<p id="whhPreviewCommitment-${esc(d.id)}-${esc(claim.holding_position_id||index)}-${esc(claim.request_id||'restricted')}">${url?`<a id="whhPreviewCommitmentLink-${esc(d.id)}-${esc(claim.holding_position_id||index)}-${esc(claim.request_id)}" href="${esc(url)}">${esc(claim.request_ref||'Delivery Request')}</a>`:esc(claim.request_ref||'Request details restricted')} · ${esc(fmt(claim.quantity))} units</p>`;}).join('')}</section>`;}
        detail+='<p class="ar-note">Qty Remaining = Held Qty − Qty Used − Released Qty − Cancelled Qty. Pending quantities stay reserved within the remaining holding.</p>';
      }else{
        summary=facts([[booked?'Original Moved':'Original Held',d.original],[booked?'Returned to Storage':'Released',d.released],['Transferred',d.transferred],[booked?'Remaining Holding':'Remaining Held',d.remaining]]);
        detail=previewTable('warehouse.holdings_preview_positions',(d.lines||[]).flatMap(l=>(l.positions?.length?l.positions:[{}]).map(p=>({...l,asn_number:d.asn_number||'—',request_reference:d.request_reference||'—',booking_reference:d.booking_reference||'—',invoice_number:d.invoice_number||'—',holding_area:p.location||d.holding_areas||'—',current_location:p.location||'—',position_qty:p.quantity||'0',item:product(l)}))));
      }
      if(booked){
        summary+=facts([['ASN Number',d.asn_number],['Delivery Request',d.request_reference],['Booking Reference',d.booking_reference],['Invoice Number',d.invoice_number||'Pending Invoicing'],['Holding Area',d.holding_areas],['Booking Status',d.booking_status||(d.reservation_released?'Cancelled · reservation released':d.booking_active?'Active':'Closed')]]);
        if(d.warning)summary+=`<p class="whh-notice" id="whhPreviewWarning-${esc(d.id)}">${esc(d.warning)}</p>`;
      }
      summary+=facts([['Warehouse',d.warehouse],['Held For',d.held_for],['Created',d.created_at],['Created By',d.created_by]]);
    } else if(kind==='open_orders'&&!d.factory_history) {
      summary=(window.ApexSupplierConfirmation?.summaryMarkup({...d.supplier_review,hide_status_badge:true})||'')+(window.ApexOpenOrderView?.metrics(d.operational_view)||'');
      detail=window.ApexOpenOrderView?.items(d.operational_view)||'';
    } else if(kind==='order_requests') {
      summary=steps([{label:'Requested',completed:true,date:d.request_date},{label:d.status,current:true,detail:d.order_etd_display?'ETD '+d.order_etd_display:''}]);
      detail=previewTable('procurement.request_preview_lines',d.lines,{product,ordered_qty:r=>r.ordered_qty_exact??r.ordered_qty,confirmed_qty:r=>r.confirmed_qty_exact??r.confirmed_qty,waiting_qty:r=>r.waiting_qty_exact??r.waiting_qty});

    } else if(kind==='shipments') {
      summary=steps(d.steps||[])+facts([['Supplier Reference',d.supplier_reference||'—'],['BL Number',d.bl_number],['Transport',d.transport_mode||d.mode],['ETD',d.dispatch_date],['ETA',d.expected_arrival_date||d.eta]]);
      detail=previewTable('shipments.preview_lines',d.lines,{product,shipped_qty:r=>r.shipped_qty??r.quantity});
    } else if(kind==='procurement') {
      const review=d.supplier_review||{},lines=review.lines||[];
      summary=window.ApexSupplierConfirmation?.summaryMarkup({...review,hide_status_badge:true})||'';
      detail='<div data-procurement-line-actions></div>';
      if(lines.length>10)detail+=`<p class="ar-note">${esc(lines.length)} PO lines · Pending lines are shown first. Open View for all lines and history.</p>`;
      if(!review.visible)detail+=`<p class="ar-note">${esc(review.status_label||'Place the Purchase Order before recording supplier responses.')}</p>`;
    } else if(kind==='movement') {
      // Only actual movement fields returned by the canonical ledger endpoint.
      const labels={inventory_ref:'Inventory',po:'PO',po_ref:'PO',item_code:'Item Code',nupco:'NUPCO',item_name:'Item',batch:'Batch',movement_type:'Movement Type',current_state:'Current State',date:'Event Date',from:'From',to:'To',move_qty:'Move Quantity',qty_in:'Quantity In',qty_out:'Quantity Out',reference:'Reference',done_by:'Done By',remark:'Remark / Reason',related_tro:'Related Transfer'};
      detail=previewTable('inventory.movement_preview',Object.entries(labels).filter(([k])=>d[k]!==undefined).map(([k,label])=>({label,value:d[k]})));
    }
    const attachmentGroup = ['procurement','open_orders'].includes(kind) && data.po ? 'purchases' :
      ['receipts','shipments'].includes(kind) && data.shipment?.document_id ? kind : '';
    const documentId = attachmentGroup === 'purchases' ? (d.id_exact ?? d.id) : d.document_id;
    if(attachmentGroup && documentId && document.querySelector('script[data-apex-storage]')){
      detail = `<button type="button" class="btn btn-secondary" id="doc-${attachmentGroup}-${esc(documentId)}" data-enter-managed="true" data-doc-group="${attachmentGroup}" data-doc-id="${esc(documentId)}">Attachments</button>`+detail;
    }
    if(['open_orders','order_requests','procurement'].includes(kind) && d.factory_html) {
      // Keep the original PO evidence, configurable columns and actions available
      // without mounting another lifecycle above the factory projection.
      const panel=document.createElement('template');panel.innerHTML=d.factory_html;
      const factory=panel.content.querySelector('[data-factory-refresh]');
      if(factory){
        const id=esc(factory.id)+'-archive';
        detail=d.factory_html+'<details class="hc-order-archive" id="'+id+'"><summary id="'+id+'-toggle">'+esc(factory.dataset.historyTitle)+'</summary><div data-hc-order-history></div>'+summary+detail+'</details>';
        summary='';
      }
    }
    return {summary,detail,workflow:data.workflow};
  }
  function bindFactoryHistory(host, source, signal) {
    const archive=host.querySelector('.hc-order-archive'),url=safe(source);
    if(!archive||!url)return;
    const history=archive.querySelector('[data-hc-order-history]');
    let busy=false,revision;
    async function load(){
      const target=host.querySelector('[data-factory-revision]')?.dataset.factoryRevision;
      if(!archive.open||busy||revision===target)return;
      busy=true;history.setAttribute('aria-busy','true');
      try{
        const response=await fetch(url,{credentials:'same-origin',cache:'no-store',redirect:'error',erpSkipLoading:true,signal,headers:{'X-Requested-With':'XMLHttpRequest','X-APEX-Preview':'record'}});
        if(!response.ok)throw Error();
        const data=parseExactJSON(await response.text());
        if(!archive.isConnected||signal.aborted)return;
        const po=data.po;
        if(!po?.operational_view)throw Error();
        const rendered=renderJSON('open_orders',{po:{...po,factory_html:''}});
        history.innerHTML=rendered.summary+rendered.detail;
        window.ApexWorkflow?.mount(history,data.workflow);
        revision=target;
      }catch(error){
        if(!signal.aborted)history.textContent='Order history unavailable. Reopen to retry.';
      }finally{busy=false;history.removeAttribute('aria-busy');}
    }
    archive.addEventListener('toggle',load);
    host.addEventListener('apex:factory-projection-updated',load);
  }
  function renderPage(html,kind) {
    const doc=new DOMParser().parseFromString(html,'text/html');let summary='',detail='';
    const scope=doc.querySelector('#apexMainContent')||doc;
    const source=doc.querySelector('[data-apex-workflow]');let workflow;try{workflow=JSON.parse(source?.dataset.apexWorkflow||'null');}catch(_){}
    // Request previews have a compact, permission-filtered server presenter.
    // Do not flatten their full comparison tables or duplicate request metadata.
    const compact=kind==='requests'&&scope.querySelector('[data-drq-compact-preview]');
    if(compact){
      let approval=null;
      if(compact.hasAttribute('data-drq-approval-preview')){
        try{approval=JSON.parse(compact.dataset.drqApprovalPreview);}catch(_){throw Error('The approval decision data could not be read. Retry this request.');}
        if(String(approval?.requestId)!==compact.dataset.requestId||!/^\d+$/.test(String(approval?.version))||!Array.isArray(approval?.actions))throw Error('The approval decision data did not match this request. Retry this request.');
      }
      return {compact:compact.outerHTML,summary:'',detail:'',workflow,approval};
    }
    const values=[...scope.querySelectorAll('.readonly-value,.system-detail,.drq-context-grid>div')].map(n=>[text(n.querySelector('span,dt')),text(n.querySelector('strong,dd'))]).filter(r=>r[0]&&r[1]).filter((r,i,a)=>a.findIndex(v=>v[0]===r[0]&&v[1]===r[1])===i);
    const approval=scope.querySelector('#deliveryApprovalReview');
    if(approval){
      scope.querySelectorAll('.drq-context-meta>span').forEach(n=>{const copy=n.cloneNode(true);copy.querySelector('strong')?.remove();values.push([text(copy),text(n.querySelector('strong'))]);});
      const remarks=approval.querySelector('.controlled-request-note');if(remarks){const copy=remarks.cloneNode(true);copy.querySelector('strong')?.remove();values.push(['Requester Remarks',text(copy)]);}
    }
    if(values.length)summary=`<div class="ar-metadata">${values.map(r=>fact(...r)).join('')}</div>`;
    const progress=scope.querySelector('.aw-progress');if(progress&&!workflow)summary=steps([...progress.children].map(n=>({label:text(n.querySelector('strong')),detail:text(n.querySelector('small')),completed:n.classList.contains('done'),current:n.classList.contains('current')})))+summary;
    [...scope.querySelectorAll(approval?'.drq-approval-items':'table')].filter(t=>!t.closest('.erp-modal,dialog')).forEach((t,i)=>{
      const headingNodes=[...t.querySelectorAll('thead tr:last-child th')].filter(h=>h.closest('table')===t);
      const heads=headingNodes.map(text);
      const rows=[...t.querySelectorAll('tbody>tr')].map(tr=>[...tr.children].map(text));
      if(heads.length&&rows.length)detail+=table(kind==='requests'?(i?'Warehouse proposal':'Original requested items'):'Record details',rows,heads.map((h,j)=>[h,r=>r[j],false,headingNodes[j].dataset.layoutColumn||'']),t.dataset.layoutKey||'');
    });
    const proposals=[...scope.querySelectorAll('.aw-proposal')];
    if(proposals.length){
      detail=proposals.map(article=>{
        const originals=[...article.querySelectorAll('header.aw-item')].map(n=>({name:text(n.querySelector('.aw-item-name')),quantity:text(n.querySelector('.aw-quantities'))}));
        return table('Requested items',originals,[['Item / PO','name'],['Quantities','quantity']])+[...article.querySelectorAll('.aw-section-title')].map(n=>{
          const batch=n.nextElementSibling?.querySelector('table');const rows=batch?[...batch.querySelectorAll('tbody tr')].map(tr=>[...tr.cells].map(text)):[];
          return table(text(n),rows,[['Batch / Item',r=>r[0]],['MFG',r=>r[1]],['EXP',r=>r[2]],['Selected Quantity',r=>r[3]]]);
        }).join('');
      }).join('');
    }
    const batches=[...doc.querySelectorAll('.pending-batch-card')].map(b=>{const o={};b.querySelectorAll('.pending-batch-fields label').forEach(l=>o[text(l.querySelector('span'))]=l.querySelector('input')?.getAttribute('value')||'—');return o;});
    if(batches.length)detail+=table('Batches awaiting physical placement',batches,Object.keys(batches[0]).map(k=>[k,k]));
    if(!summary&&!detail)throw Error('The record summary is unavailable. Open the full record to continue.');
    return {summary,detail,workflow,approval:approval?{url:approval.dataset.actionUrl,version:approval.dataset.version,
      actions:[...approval.querySelectorAll('[data-drq-approval-action]')].map(n=>n.dataset.drqApprovalAction)}:null};
  }
  function contextToFacts(node){return `<div class="ar-metadata">${[...node.querySelectorAll('dl>div')].map(n=>fact(text(n.querySelector('dt')),text(n.querySelector('dd')))).join('')}</div>`;}
  function setupFilters(form,config){
    const host=document.createElement('section');host.className='ar-filter';form.before(host);host.append(form);
    // Inventory retains its existing saved filter-picker behavior and field enablement.
    if(config.module==='Inventory'){
      const search=form.querySelector('[name=q],[name=item]');(search?.closest('label,.search-field')||search)?.classList.add('ar-search');
      const extras=[...form.children].filter(e=>e.matches('.item-cycle-picker')||e.querySelector('[name=sort],[name=direction]'));
      if(extras.length){const more=document.createElement('details');more.className='ar-filter-options';const summary=document.createElement('summary');summary.className='btn btn-secondary';summary.textContent='More Options';more.append(summary);const body=document.createElement('div');body.className='ar-options-body';extras.forEach(e=>body.append(e));more.append(body);form.append(more);}
      return host;
    }
    // Preserve original controls and their listeners, names, values and form membership.
    if(form.querySelector('.whh-filter-primary')){const p=form.querySelector('.whh-filter-primary');while(p.firstChild)form.insertBefore(p.firstChild,p);p.remove();const sec=form.querySelector('.whh-filter-secondary');sec.classList.add('ar-filter-more');}
    const controls=[...form.children].filter(e=>!e.matches('input[type=hidden],script,.ar-filter-more')&&!e.matches('.apex-filter-actions')&&!e.matches('button,a'));
    let first=true;const more=form.querySelector('.ar-filter-more')||document.createElement('div');more.classList.add('ar-filter-more');
    for(const el of controls){const input=el.matches('input,select')?el:el.querySelector('input:not([type=hidden]),select');if(!input)continue;if(first&&input.type==='search'){el.classList.add('ar-search');first=false;continue;}if(!config.primaryFilters?.includes(input.name))more.append(el);}
    if(more.children.length){more.id='arMoreFilters';more.hidden=true;const toggle=document.createElement('button');toggle.type='button';toggle.className='btn btn-secondary';toggle.textContent='All Filters';toggle.setAttribute('aria-expanded','false');toggle.setAttribute('aria-controls',more.id);toggle.addEventListener('click',()=>{more.hidden=!more.hidden;toggle.setAttribute('aria-expanded',String(!more.hidden));});form.append(toggle,more);const params=new URLSearchParams(location.search);const active=[...more.querySelectorAll('input,select')].filter(i=>i.name&&params.has(i.name)&&params.get(i.name)&&i.type!=='hidden'&&!['sort','direction'].includes(i.name));if(active.length){toggle.textContent=`All Filters (${active.length})`;more.hidden=false;toggle.setAttribute('aria-expanded','true');}}
    return host;
  }
  function recordSplit(config){
    const split=document.createElement('div');split.className='ar-split';split.innerHTML=`<section class="ar-queue" aria-label="${esc(config.title)} queue"><div class="ar-queue-head"><h2>${esc(config.queueTitle)}</h2><small>${esc(config.total)} records</small></div><div class="ar-list" role="group" aria-label="Select a record"></div></section><section class="ar-detail" aria-label="Selected record details"><div class="ar-empty">Select a record to view its details.</div></section>`;return split;
  }
  function setup(config){
    const source=document.querySelector(config.table);if(!source)return;
    const panel=source.closest('.panel'),wrap=source.closest('.table-wrap'),form=panel?.querySelector('form[method=get]');if(!panel||!wrap)return;
    const personal=window.ApexSideCards.readConfig(document);
    const cardConfig=personal||{reference:config.queue[0],fields:config.queue.slice(0,3),left_percent:null};
    if(config.kind==='analysis')config.facts=[];
    const workspace=panel.closest('[data-compact-workspace]')||document.createElement('div');workspace.className='ar-workspace';workspace.dataset.kind=config.kind;workspace.dataset.module=config.module;if(!workspace.isConnected)panel.before(workspace);config.queue=config.queue.slice(0,3);
    const heading=document.createElement('header');heading.className='ar-heading';heading.innerHTML=`<div class="ar-heading-copy"><h1>${esc(config.title)}</h1><p>${esc(config.subtitle)}</p></div><div class="ar-heading-actions"></div>`;workspace.prepend(heading);
    const oldHero=[...document.querySelectorAll('.hero-strip')].find(h=>h.compareDocumentPosition(panel)&Node.DOCUMENT_POSITION_FOLLOWING);
    if(oldHero){oldHero.style.display='none';oldHero.querySelectorAll('a.btn,button.btn').forEach(b=>heading.lastElementChild.append(b));oldHero.hidden=true;}
    panel.querySelectorAll(':scope>.panel-head .toolbar-actions>*,:scope>.panel-head .modal-footer-actions>*').forEach(b=>heading.lastElementChild.append(b));
    const oldhead=panel.querySelector(':scope>.panel-head');if(oldhead)oldhead.hidden=true;
    workspace.append(panel);panel.classList.add('ar-source-panel');
    const legacySummary=document.querySelector('#itemAnalysisSummary');if(legacySummary){legacySummary.classList.add('ar-legacy-summary');workspace.append(legacySummary);}
    if(form){const fhost=setupFilters(form,config);workspace.insertBefore(fhost,panel);}
    if(config.kind==='transfer'&&form)form.addEventListener('apex:filters-cleared',()=>{
      const applied=new URLSearchParams(location.search);
      for(const key of ['source_kind','source_id']){const field=form.elements.namedItem(key);if(field)field.value=applied.get(key)||'';}
    });
    const headers=[...source.querySelectorAll('thead tr:last-child th')].map((th,i)=>({key:th.dataset.layoutColumn||String(i),label:text(th)}));
    const readRecords=()=>window.ApexSideCards.tableRecords(source,config).map(record=>{
      const {row,fields,val}=record;
      // A linked field can precede the record action in the source row.
      const action=row.querySelector('button[data-details-url]')||row.querySelector('button[data-whh-view]')||row.querySelector('a[href]');
      let url=action?.dataset.previewUrl||action?.dataset.detailsUrl;if(!url&&action?.dataset.whhView)url=document.querySelector('#whhPanel').dataset.baseUrl.replace(/\/$/,'')+'/'+encodeURIComponent(action.dataset.whhView)+'/details';
      if(!url&&action?.tagName==='A')url=action.href;
      const status=fields[config.status]?.node.querySelector('.status-badge,.whh-status,.movement-state-badge')||fields[config.status]?.node;
      return {row,fields,val,action,url,status,statusText:text(status),statusClass:(status?.className||'').split(/\s+/).filter(c=>c==='status-badge'||c==='whh-status'||c.startsWith('status-')||['active','warning','inactive','success','danger','neutral','movement-state-badge'].includes(c)).join(' '),ref:val(config.queue[0])};
    });
    let records=readRecords();
    const kpis=document.createElement('section');kpis.id='aurora-record-summary-'+config.kind;kpis.className='ar-kpis';kpis.setAttribute('aria-label','Record totals');
    if(config.kind==='procurement'&&config.sums.length)config.sums[0][0]=headers.find(h=>h.key==='total_qty')?.label||'Order Quantity';
    const metrics=config.metrics||[{label:'Matching records',value:config.total},...(config.kind==='open_orders'?[]:[{label:'Records on this page',value:records.length}]),...config.sums.map(s=>({label:s[0]+' · this page',value:records.reduce((n,r)=>{const v=r.val(s[1]).replace(/,/g,'');return /^-?\d+$/.test(v)?n+BigInt(v):n;},0n).toString()}))];
    if(metrics.length<4)metrics.push({label:(config.kind==='procurement'?'Suppliers':config.kind==='receipts'?'PO groups':config.kind==='transfer'?'Destinations':config.kind==='damage'?'Affected Items':'Status groups')+' · this page',value:new Set(records.map(r=>r.val(config.kind==='procurement'?'supplier':config.kind==='receipts'?'po_dispatch':config.kind==='transfer'?'destination':config.kind==='damage'?'item':config.status)).filter(Boolean)).size});
    kpis.innerHTML=metrics.slice(0,4).map((m,i)=>`<article class="ar-kpi"><div><small>${esc(m.label)}</small><strong>${esc(fmt(m.value))}</strong></div><span class="ar-kpi-icon" aria-hidden="true">${['▤','◷','✓','◇'][i]}</span></article>`).join('');workspace.insertBefore(kpis,workspace.children[1]);
    // Summary values are independent of the ordinary paginated register.
    function bindSummary(){
      if(!config.summaryUrl||!window.ApexLazySections)return;
      window.ApexLazySections.register(kpis,{url:()=>config.summaryUrl,format:'json',onData:data=>{
        const metrics=data.metrics||[];
        kpis.innerHTML=metrics.slice(0,4).map((m,i)=>`<article class="ar-kpi"><div><small>${esc(m.label)}</small><strong>${esc(fmt(m.value))}</strong></div><span class="ar-kpi-icon" aria-hidden="true">${['▤','◷','✓','◇'][i]}</span></article>`).join('');
        document.dispatchEvent(new CustomEvent('apex:summary-loaded',{detail:{...data,config,root:workspace}}));
      }});
      window.ApexLazySections.scan();
    }
    if(window.ApexLazySections)bindSummary();else document.addEventListener('DOMContentLoaded',bindSummary,{once:true});
    const split=recordSplit(config);workspace.insertBefore(split,panel);if(config.kind==='holdings'){const notice=panel.querySelector('#whhNotice');if(notice)workspace.insertBefore(notice,split);}
    const queue=split.querySelector('.ar-queue'),list=split.querySelector('.ar-list'),detail=split.querySelector('.ar-detail');
    const pager=panel.querySelector(':scope>.pagination-row');if(pager)queue.append(pager);
    // Retain the authorized page's action backing nodes for the existing handlers.
    // They are not a second operational table or a Table Customization target.
    source.dataset.recordSource='true';source.dataset.layoutEligible='false';
    wrap.classList.add('ar-source-table');wrap.hidden=true;panel.hidden=true;
    const notes=[...panel.querySelectorAll(':scope>p')];notes.forEach(n=>{n.classList.add('ar-note');workspace.append(n);});
    let current=-1,controller,revision=0;
    function renderActions(rec){const footer=document.createElement('footer');footer.className='ar-detail-footer';
      if(config.kind==='summary'||config.kind==='analysis'){
        const button=document.createElement('button');button.type='button';button.className='btn btn-primary';button.textContent='Expand Stock Details';button.dataset.stockToggle='';button.disabled=true;
        button.onclick=()=>{const section=detail.querySelector('.ar-stock-details');if(section){section.open=!section.open;section.querySelector('summary').focus({preventScroll:true});}};
        footer.append(button);return footer;
      }
      if(config.kind==='transfer' && rec.action?.matches('button.transfer-out-view-trigger')){
        // A retained preview must not forward clicks to a detached table row.
        const view=rec.action.cloneNode(true);
        view.id='transferOutPreviewView-'+view.dataset.transferId;
        view.className='btn btn-primary transfer-out-view-trigger';
        footer.append(view);
        return footer;
      }
      const originals=[...rec.row.querySelectorAll('a.btn,button')];originals.forEach(original=>{if(original.disabled)return;const reject=config.kind==='requests'&&original.matches('[data-drq-reject-trigger]');const btn=document.createElement(original.tagName==='A'?'a':'button');btn.className=reject?'btn btn-danger drq-reject-outline':'btn btn-primary';if(btn.tagName==='A'){btn.href=original.href;btn.addEventListener('click',()=>remember(rec));}else{btn.type='button';btn.addEventListener('click',()=>{if(config.kind==='summary'||config.kind==='analysis'){panel.hidden=false;wrap.hidden=false;}original.click();if(config.kind==='summary'||config.kind==='analysis')wrap.scrollIntoView({block:'nearest'});});}btn.textContent=reject?'Reject Request':config.actionLabel||text(original)||'Open Full Details';if(config.kind==='holdings')btn.id='whhPreviewAction-'+String(rec.row.dataset.holdingId)+'-'+String(original.id||'view');footer.append(btn);});if(!originals.length)footer.innerHTML='<span class="ar-note">Read-only record</span>';return footer;}
    function remember(rec){try{window.ApexWorkspaceStorage.session.setItem('apex139RecordNavigation',JSON.stringify({visit:window.ApexListVisit?.id,actor:config.actor,workspace:document.querySelector('[data-page-navigation]')?.dataset.workspace||'',time:Date.now(),list:location.pathname+location.search,label:config.title,urls:records.filter(r=>r.action?.tagName==='A').map(r=>({url:new URL(r.action.href).pathname+new URL(r.action.href).search})),current:rec.action?.href}));}catch{}}
    let outsideRequest=null;
    const requestRegister=config.kind==='requests' && form?.hasAttribute('data-register-form');
    const noRequestMatches='<p class="register-empty-preview" role="status">No delivery requests match these filters.</p>';
    const openRequest=()=>requestRegister?(current>=0?records[current]:outsideRequest):null;
    // Background refresh, filtering and restoration always call select without intent.
    const reading = config.kind==='requests' && config.module==='Warehouse' && window.ApexWarehouseReads;
    let readTicket = null;
    const visit = (index,event) => select(index,{intent:!!(reading && event?.isTrusted)});
    async function select(index,{force=false,preserveScroll=false,intent=false}={}){
      const selectedRecord=records[index];
      if(!selectedRecord||window.ApexListVisit?.current===false)return;
      outsideRequest=null;
      if(intent && index===current && !force) {
        if(detail.getAttribute('aria-busy')==='true' && controller && !controller.signal.aborted) {
          readTicket=revision; // Intent arrived while an automatic preview was loading.
          return;
        }
        const shown=detail.querySelector('[data-drq-compact-preview]');
        if(shown && shown.dataset.requestId===selectedRecord.row.dataset.drqRequestId &&
            !detail.querySelector('[data-preview-retry]')) {
          reading.opened(selectedRecord.row,shown);
          return;
        }
      }
      if(!force&&index===current&&detail.getAttribute('aria-busy')==='true'&&controller&&!controller.signal.aborted)return;
      if(config.approvalPreview&&!force&&index===current&&(detail.getAttribute('aria-busy')==='true'||detail.dataset.approvalReady===String(selectedRecord.row.dataset.drqRequestId)))return;
      const previousOffset=preserveScroll?detail.scrollTop:0;
      const retainInformation=Boolean(config.approvalPreview&&preserveScroll&&index===current&&detail.querySelector('[data-drq-approval-preview]'));
      if(selectedRecord?.url){const selectedURL=new URL(selectedRecord.url,location.href),pageURL=new URL(location.href);pageURL.searchParams.set('queue_selected',selectedURL.pathname+selectedURL.search);history.replaceState(history.state,'',pageURL.pathname+pageURL.search);
      }
      current=index;detail.classList.remove('drq-compact-host-0202');detail.setAttribute('aria-busy','true');delete detail.dataset.approvalReady;detail.scrollTop=previousOffset;controller?.abort();controller=new AbortController();const ticket=++revision,rec=records[index];Object.values(rec.fields).forEach(f=>f.value=text(f.node));rec.statusText=text(rec.fields[config.status]?.node.querySelector('.status-badge,.whh-status,.movement-state-badge')||rec.fields[config.status]?.node);
      readTicket=intent ? ticket : null;
      list.querySelectorAll('.ar-record').forEach((b,i)=>b.setAttribute('aria-pressed',String(i===index)));
      if(retainInformation){
        detail.classList.add('drq-compact-host-0202');
        detail.querySelectorAll('[data-preview-approval]').forEach(button=>button.disabled=true);
        detail.querySelector('[data-preview-failure]')?.remove();
        let progress=detail.querySelector('[data-preview-refresh]');
        if(!progress){progress=document.createElement('div');progress.dataset.previewRefresh='';progress.setAttribute('role','status');detail.append(progress);}
        progress.replaceChildren(window.ApexModuleLoading?.localCard(config.title) || 'Refreshing the approval decision…');
      }else if(config.kind==='requests'){
        detail.classList.add('drq-compact-host-0202');
        detail.innerHTML=`<article class="drq-preview-0206 drq-preview-0282" id="drqPreviewLoading-${esc(rec.row.dataset.drqRequestId||rec.ref)}" aria-busy="true"><header class="drq-preview-header-0202"><div class="drq-preview-identity-0282"><h2>${esc(rec.ref)}</h2></div><nav class="drq-preview-navigation-0202" aria-label="Request navigation"><button type="button" id="drqPreviewPrevious" data-prev aria-label="Previous request" ${index===0?'disabled':''}>‹</button><button type="button" id="drqPreviewNext" data-next aria-label="Next request" ${index===records.length-1?'disabled':''}>›</button></nav></header><section class="drq-information-0282" aria-hidden="true"><div class="drq-information-core-0282">${Array.from({length:5},()=>'<div class="drq-information-field-0282"><span class="apex-aurora-skeleton short"></span><span class="apex-aurora-skeleton"></span></div>').join('')}</div><div class="drq-information-dates-0282"><div class="drq-information-field-0282"><span class="apex-aurora-skeleton"></span></div><div class="drq-information-field-0282"><span class="apex-aurora-skeleton"></span></div></div></section><div id="arOverview" role="status">${window.ApexModuleLoading?.localCard(config.title).outerHTML||window.ApexPreview?.skeletonHTML()||'<p class="ar-loading">Loading the selected request…</p>'}</div></article>`;
      }else{
      detail.innerHTML=`<header class="ar-detail-head"><div><span class="ar-eyebrow">${esc(config.title)} · Record Details</span><h2>${esc(config.name?rec.val(config.name):rec.ref)}</h2><p class="ar-detail-subtitle">${esc((config.kind==='allocation'?['receipt','good_qty']:config.queue).map(rec.val).join(' · '))}</p></div><div class="ar-navigation"><button type="button" data-prev aria-label="Previous record" ${index===0?'disabled':''}>‹</button><button type="button" data-next aria-label="Next record" ${index===records.length-1?'disabled':''}>›</button></div></header>${rec.statusText?`<p><span class="ar-pill ${esc(rec.statusClass)}">${esc(rec.statusText)}</span></p>`:''}${config.facts.length?facts(config.facts.filter(k=>rec.fields[k]).map(k=>[rec.fields[k].label,rec.fields[k].value])):''}<div class="ar-tabs" role="tablist" aria-label="Record sections"><button type="button" role="tab" id="arOverviewTab" aria-selected="true" aria-controls="arOverview">Overview</button><button type="button" role="tab" id="arMetadataTab" aria-selected="false" aria-controls="arMetadata">All Record Fields</button></div><div class="ar-detail-body"><div role="tabpanel" id="arOverview" aria-labelledby="arOverviewTab">${window.ApexModuleLoading?.localCard(config.title).outerHTML||window.ApexPreview?.skeletonHTML()||'<div class="ar-loading" role="status">Loading record details…</div>'}</div><div role="tabpanel" id="arMetadata" aria-labelledby="arMetadataTab" hidden><div class="ar-metadata">${Object.entries(rec.fields).filter(([k])=>k!=='action').map(([,f])=>fact(f.label,f.value)).join('')}</div></div></div>`;
      }
      if(config.kind==='holdings'){detail.querySelector('[data-prev]').id='whhPreviewPrevious';detail.querySelector('[data-next]').id='whhPreviewNext';}
      if(!retainInformation){detail.querySelector('[data-prev]').onclick=()=>select(index-1);detail.querySelector('[data-next]').onclick=()=>select(index+1);if(config.kind!=='requests')detail.append(renderActions(rec));}
      const tabs=[...detail.querySelectorAll('[role=tab]')];function show(tab){tabs.forEach(b=>{const on=b===tab;b.setAttribute('aria-selected',String(on));detail.querySelector('#'+b.getAttribute('aria-controls')).hidden=!on;});}tabs.forEach((b,i)=>{b.onclick=()=>show(b);b.onkeydown=e=>{if(['ArrowLeft','ArrowRight','Home','End'].includes(e.key)){e.preventDefault();const n=e.key==='Home'?0:e.key==='End'?tabs.length-1:(i+(e.key==='ArrowRight'?1:tabs.length-1))%tabs.length;tabs[n].focus();show(tabs[n]);}};});
      const host=detail.querySelector('#arOverview')||detail.querySelector('[data-preview-refresh]');const activeController=controller;let timedOut=false;const timeout=setTimeout(()=>{timedOut=true;activeController.abort();},30000);
      try{
        // Read-only users can review the same receipt and batches without opening the edit route.
        const snapshot=config.kind==='allocation'&&rec.row.querySelector('template[data-allocation-preview]');
        if(snapshot){
          const view=renderPage(snapshot.innerHTML,config.kind);
          host.innerHTML=view.summary+view.detail;
          return;
        }
        if(!rec.url){detail.setAttribute('aria-busy','false');host.innerHTML='<p class="ar-note">Use the record fields above to review this entry.</p>';return;}
        const url=new URL(safe(rec.url));
        if(config.kind==='open_orders'&&rec.row.dataset.factoryProgress==='1')url.searchParams.set('factory_preview','1');
        if(config.kind==='summary'||config.kind==='analysis'){new URLSearchParams(location.search).forEach((v,k)=>url.searchParams.set(k,v));url.searchParams.set('_stock','0');}
        const transferView=config.kind==='transfer' && detail.querySelector('.ar-detail-footer .transfer-out-view-trigger');
        let previewData,rendered;
        if(transferView){
          // The preview and View use the very same authorized JSON endpoint. Hand
          // off this selection's response once, even while its read is pending.
          const read=async()=>{
            const response=await fetch(url,{credentials:'same-origin',cache:'no-store',redirect:'error',erpSkipLoading:true,
              signal:activeController.signal,headers:{Accept:'application/json','X-Requested-With':'XMLHttpRequest','X-APEX-Preview':'record'}});
            if(!response.headers.get('content-type')?.includes('application/json'))throw Error('Unable to load Transfer Out details.');
            const data=parseExactJSON(await response.text());
            if(!response.ok||!data.ok)throw Error(data.message||'Unable to load Transfer Out details.');
            if(String(data.transfer?.id)!==transferView.dataset.transferId)throw Error('The response did not match the selected transfer.');
            return data;
          };
          transferView.selectionSignal=activeController.signal;
          const pending=transferView.transferPreview=read();
          activeController.signal.addEventListener('abort',()=>{delete transferView.transferPreview;},{once:true});
          try{previewData=await pending;}
          catch(error){delete transferView.transferPreview;throw error;}
          if(ticket!==revision)return;
          rendered=renderJSON(config.kind,previewData);
        }else{
          const response=await fetch(url,{credentials:'same-origin',cache:'no-store',redirect:'error',erpSkipLoading:true,signal:controller.signal,headers:{'X-Requested-With':'XMLHttpRequest','X-APEX-Preview':'record'}});if(!response.ok)throw Error(`Record details could not be loaded (HTTP ${response.status}). Retry or open the full record.`);if(response.redirected)throw Error('Your session has expired. Sign in again to view this record.');
          if(response.headers.get('content-type')?.includes('application/json')){const data=parseExactJSON(await response.text());previewData=data;if(data.ok===false)throw Error(data.message||'Unable to load this record.');rendered=renderJSON(rec.row.dataset.factoryReceipt==='true'?'factory_receipts':config.kind,data);}else{const html=await response.text();rendered=renderPage(html,config.kind);}
        }
        if(ticket!==revision)return;
        if(rendered.compact){
          const fragment=document.createElement('template');fragment.innerHTML=rendered.compact;
          const article=fragment.content.querySelector('[data-drq-compact-preview]');
          if(!article||article.querySelector('script'))throw Error('The request preview could not be verified. Open View Request.');
          const expected=String(rec.row.dataset.drqRequestId||'');
          if(expected&&article.dataset.requestId!==expected)throw Error('The preview did not match the selected request.');
          const navigation=document.createElement('nav');navigation.className='drq-preview-navigation-0202';navigation.setAttribute('aria-label','Request navigation');
          navigation.innerHTML=`<button type="button" id="drqPreviewPrevious" aria-label="Previous request" ${index===0?'disabled':''}>‹</button><button type="button" id="drqPreviewNext" aria-label="Next request" ${index===records.length-1?'disabled':''}>›</button>`;
          navigation.children[0].onclick=e=>visit(index-1,e);navigation.children[1].onclick=e=>visit(index+1,e);
          (article.querySelector('.drq-preview-header-0202')||article).append(navigation);
          article.querySelectorAll('a').forEach(link=>link.addEventListener('click',()=>remember(rec)));
          detail.classList.add('drq-compact-host-0202');detail.replaceChildren(fragment.content);window.ApexWorkflow?.mount(article,rendered.workflow);
          if(config.approvalPreview){
            if(!rendered.approval||!window.ApexDeliveryApprovalPreview)throw Error('The approval controls could not be initialized. Retry this request.');
            detail.dataset.approvalReady=String(rendered.approval.requestId);
            window.ApexDeliveryApprovalPreview.mount(detail,rendered.approval,()=>ticket===revision,{
              reload:()=>ticket===revision?select(index,{force:true,preserveScroll:true}):Promise.resolve(),
              saved:data=>{
                if(String(data.request_id)!==String(rec.row.dataset.drqRequestId))throw Error('The decision response did not match the selected request. Reload Review.');
                const state=data.approval_presentation;
                if(state){
                  const sourceBadge=rec.fields[config.status]?.node.querySelector('.status-badge');
                  window.ApexDeliveryStatus0208?.apply(sourceBadge,state,state.label);
                  window.ApexDeliveryStatus0208?.apply(list.children[index]?.querySelector('.sc-status'),state,state.label);
                  rec.statusText=state.label;rec.statusClass='status-delivery-badge '+state.css_class;
                  list.children[index]?.setAttribute('aria-label',config.queue.map(rec.val).join(', ')+', '+state.label);
                }
                if(ticket===revision)return select(index,{force:true,preserveScroll:true});
              }
            });
          }
          if(preserveScroll)detail.scrollTop=previousOffset;
          if(reading && readTicket===ticket && ticket===revision)reading.opened(rec.row,article);
          return;
        }
        if(config.kind==='summary'||config.kind==='analysis'){
          const itemId=rec.action.dataset.itemId;
          if(config.kind==='summary' && previewData?.flavour_groups?.length && window.ApexFlavourGroups) {
            host.innerHTML=rendered.summary;
            const toggle=detail.querySelector('[data-stock-toggle]');
            if(toggle)(toggle.closest('footer')||toggle).hidden=true;
            window.ApexFlavourGroups(host.appendChild(document.createElement('div')),previewData,controller.signal);
          } else {
          host.innerHTML=rendered.summary+`<details class="ar-stock-details" data-item-id="${esc(itemId)}"><summary id="arStockSummary-${esc(itemId)}">Stock details · ${esc(rec.val(config.name))}</summary><div data-stock-body></div><p data-stock-status role="status"></p><button id="arStockMore-${esc(itemId)}" type="button" class="btn btn-secondary" data-stock-more hidden>Load More</button></details>`;
          const section=host.querySelector('.ar-stock-details'),button=detail.querySelector('[data-stock-toggle]');
          section.id='arStockDetails-'+itemId;button.disabled=false;button.setAttribute('aria-controls',section.id);button.setAttribute('aria-expanded','false');
          const stockBody=section.querySelector('[data-stock-body]'),stockStatus=section.querySelector('[data-stock-status]'),more=section.querySelector('[data-stock-more]');
          const initialStockURL=new URL(safe(previewData?.stock_url)||url.href);initialStockURL.searchParams.set('_stock','1');initialStockURL.searchParams.set('_detail_page','1');
          if(config.kind==='summary' && window.ApexInventoryBatches) {
            more.hidden=true;stockStatus.textContent='';
            const browser=window.ApexInventoryBatches.mount(stockBody,{url:initialStockURL.href,itemId,
              signal:controller.signal,autoload:false,current:()=>ticket===revision&&section.open});
            section.addEventListener('toggle',()=>{
              button.textContent=section.open?'Collapse Stock Details':'Expand Stock Details';button.setAttribute('aria-expanded',String(section.open));
              if(section.open)void browser.load();else browser.cancel();
            });
          } else {
          const ownerSignal=controller.signal;let stockController=null,stockLoading=false,stockLoaded=false,nextStockURL=null,shown=0;
          const currentStock=()=>ticket===revision&&section.isConnected&&!ownerSignal.aborted;
          const cancelStock=()=>{stockController?.abort();stockLoading=false;};ownerSignal.addEventListener('abort',cancelStock,{once:true});
          const loadStock=async(address,append=false)=>{
            if(stockLoading||!currentStock())return;const target=safe(address);if(!target)return;
            stockLoading=true;stockController=new AbortController();const stockTurn=stockController;
            const deadline=setTimeout(()=>stockTurn.abort('timeout'),30000);
            stockStatus.replaceChildren(window.ApexModuleLoading?.localCard('Stock Positions') || 'Loading stock positions…');more.hidden=true;section.setAttribute('aria-busy','true');
            try{
              const response=await fetch(target,{credentials:'same-origin',cache:'no-store',redirect:'error',erpSkipLoading:true,signal:stockTurn.signal,headers:{'Accept':'application/json','X-APEX-Preview':'record'}});
              const data=parseExactJSON(await response.text());
              if(!response.ok||data.ok===false)throw Error(data.message||'Stock positions could not be loaded.');
              if(String(data.item_id)!==String(itemId))throw Error('Stock positions did not match this Item.');
              if(!currentStock()||!section.open||stockController!==stockTurn||stockTurn.signal.aborted)return;
              const fresh=renderJSON(config.kind,data).detail;
              if(append){
                const fragment=document.createElement('template');fragment.innerHTML=fresh;
                const key=config.kind==='analysis'?'inventory.analysis_preview_positions':'inventory.summary_preview_positions';
                const existing=stockBody.querySelector(`table[data-layout-key="${key}"] tbody`),incoming=fragment.content.querySelector(`table[data-layout-key="${key}"] tbody`);
                if(existing&&incoming)existing.append(...incoming.children);
              }else{stockBody.innerHTML=fresh;shown=0;}
              shown+=(data.rows||[]).length;stockLoaded=true;nextStockURL=data.next_url?safe(data.next_url):null;
              stockStatus.textContent=data.total!==undefined?`${shown.toLocaleString()} of ${fmt(data.total)} stock positions`:`${shown.toLocaleString()} stock positions`;
              more.textContent='Load More';more.hidden=!nextStockURL;
              more.onclick=()=>loadStock(nextStockURL,true);
            }catch(error){
              if(!currentStock()||!section.open||stockTurn.signal.aborted&&stockTurn.signal.reason!=='timeout')return;
              stockStatus.textContent=stockTurn.signal.reason==='timeout'?'Stock positions took too long to load. Retry this section.':error.message;
              more.textContent='Retry';more.hidden=false;more.onclick=()=>loadStock(target,append);
            }finally{clearTimeout(deadline);if(stockController===stockTurn){stockLoading=false;section.setAttribute('aria-busy','false');}}
          };
          section.addEventListener('toggle',()=>{
            button.textContent=section.open?'Collapse Stock Details':'Expand Stock Details';button.setAttribute('aria-expanded',String(section.open));
            if(section.open&&!stockLoaded)void loadStock(initialStockURL.href);else if(!section.open)cancelStock();
          });
          }
          }
        }else host.innerHTML=rendered.summary+rendered.detail;
        if(rendered.workflow){host.querySelectorAll('.ar-timeline').forEach(n=>n.remove());window.ApexWorkflow?.mount(host,rendered.workflow);}
        if(config.kind==='transfer'&&previewData?.transfer)window.ApexInvoiceConnections?.mountTransfer(host,{...previewData.transfer,id:rec.action?.dataset.transferId||previewData.transfer.id});
        if(config.approvalPreview&&rendered.approval){
          window.ApexDeliveryApprovalPreview?.mount(detail,rendered.approval,()=>ticket===revision);
        }
        if(config.kind==='procurement'&&previewData?.po){
          const po=previewData.po,status=detail.querySelector(':scope>p>.ar-pill');
          if(status){status.textContent=po.confirmation_summary?.status_label||po.supplier_review?.confirmation_summary?.status_label||po.status_label;}
          const actions=host.querySelector('[data-procurement-line-actions]');
          if(actions&&window.ApexSupplierConfirmation){
            const review=po.supplier_review||{};
            const lines=[...(review.lines||[])].sort((a,b)=>Number(Boolean(b.can_confirm||b.confirmation_blocker))-Number(Boolean(a.can_confirm||a.confirmation_blocker))).slice(0,10);
            window.ApexSupplierConfirmation.lineTable(actions,{...review,lines},po.lines||[],{onConfirm:lineId=>{
              document.dispatchEvent(new CustomEvent('apex:procurement-confirm-line',{detail:{poId:String(po.id_exact??po.id),lineId:String(lineId),url:po.confirmation_details_url}}));
            }});
          }
        }
        if(config.kind==='open_orders'&&previewData?.po){
          const po=previewData.po,footer=detail.querySelector('.ar-detail-footer');
          const status=detail.querySelector(':scope>p>.ar-pill');
          if(po.factory_history){
            bindFactoryHistory(host,po.factory_history,activeController.signal);
            const factory=host.querySelector('[data-customer-stage]');
            if(factory)document.dispatchEvent(new CustomEvent('apex:procurement-lifecycle-updated',{detail:{id:factory.dataset.customerPo,status:factory.dataset.customerStage,status_label:factory.dataset.customerLabel,factory:true}}));
          }else if(status)status.textContent=po.operational_view?.status_label||po.open_order_status_label;
          const subtitle=detail.querySelector('.ar-detail-subtitle');if(subtitle)subtitle.textContent=[po.supplier_name,po.order_etd_display||po.planned_etd_display].filter(Boolean).join(' · ');
          for(const [label,url,primary] of [['View Full PO',po.full_po_url,false],['Continue Line Confirmation',po.can_view_pending&&po.confirmation_action_url,false],['Add to Ready to Ship',po.can_stage_ready&&po.ready_stage_url,true]]){if(url&&safe(url)){const a=document.createElement('a');a.className='btn '+(primary?'btn-primary':'btn-secondary');a.href=url;a.textContent=label;footer.append(a);}}
        }
        if(config.kind==='transfer'&&/^#transfer-return-[1-9][0-9]{0,18}$/.test(location.hash)){
          const target=document.getElementById(location.hash.slice(1));
          if(target&&host.contains(target))requestAnimationFrame(()=>{if(ticket===revision&&target.isConnected){target.scrollIntoView({block:'center'});target.focus({preventScroll:true});}});
        }
        if(!host.textContent.trim())host.innerHTML='<p class="ar-note">Open full details for this record.</p>';
      }catch(e){if(ticket!==revision||(e.name==='AbortError'&&!timedOut))return;if(timedOut)e=new Error('This record took too long to load. Check the connection and retry.');delete detail.dataset.approvalReady;
        // A failed compact request must clear the information skeleton outside
        // arOverview as well. Preserve any already loaded decision information.
        detail.querySelectorAll('.drq-information-0282[aria-hidden="true"]').forEach(node=>node.remove());
        detail.querySelectorAll('article[aria-busy="true"]').forEach(node=>node.removeAttribute('aria-busy'));
        let failureHost=host.isConnected?host:detail.querySelector('[data-preview-failure]');
        if(!failureHost){failureHost=document.createElement('div');failureHost.dataset.previewFailure='';detail.append(failureHost);}
        failureHost.innerHTML=`<div class="ar-error" role="alert">${esc(e.message)} <button type="button" class="btn btn-secondary" data-preview-retry>Retry</button></div>`;
        const retry=failureHost.querySelector('[data-preview-retry]');retry.onclick=e=>{if(retry.disabled)return;retry.disabled=true;void select(index,{force:true,preserveScroll:true,intent:!!(reading && e.isTrusted)});};
      }finally{clearTimeout(timeout);if(ticket===revision)detail.setAttribute('aria-busy','false');}
    }
    document.addEventListener('apex:incoming-shipment-updated',event=>{
      if(config.kind!=='receipts'||!event.detail?.shipment)return;
      const shipment=event.detail.shipment,index=records.findIndex(rec=>String(rec.row.dataset.intercompanyHandoverRow)===String(shipment.id));if(index<0)return;
      const rec=records[index],badge=rec.fields.receiving_status?.node.querySelector('.status-badge');
      if(badge){badge.textContent=shipment.receiving_status_label||shipment.shipment_status_label;badge.className='status-badge '+(shipment.arrival_pending?'warning':'active');rec.statusText=badge.textContent;rec.statusClass=badge.className;}
      const readiness=rec.fields.receiving_status?.node.querySelector('small');if(readiness)readiness.textContent=shipment.verification?.status_label||String(shipment.verification?.status||'').replaceAll('_',' ').toLowerCase().replace(/\b\w/g,c=>c.toUpperCase());
      const quantity=rec.fields.shipment_qty?.node;if(quantity&&Number(shipment.accounted_qty||0)>0){let accounted=quantity.querySelector('small');if(!accounted){accounted=document.createElement('small');accounted.className='cell-secondary';quantity.append(accounted);}accounted.textContent=fmt(shipment.accounted_qty)+' accounted';}
      const arrival=rec.fields.warehouse_arrival?.node;if(arrival)arrival.textContent=shipment.warehouse_arrival_date||'—';
      if(rec.action)rec.action.textContent=shipment.can_confirm_arrival?'Confirm Arrival':shipment.arrival_pending?'View Incoming Shipment':shipment.can_receive?'Receive':'View';
      const card=list.children[index];if(card){const updated=window.ApexSideCards.render(rec,cardConfig);card.replaceChildren(...updated.childNodes);if(updated.hasAttribute('aria-label'))card.setAttribute('aria-label',updated.getAttribute('aria-label'));}
    });
    const invalidatePreview=()=>{revision++;controller?.abort();detail.replaceChildren();detail.setAttribute('aria-busy','false');};
    window.addEventListener('apex:workspace-access-revoked',invalidatePreview);
    for(const event of ['pagehide','apex:workspace-transition-start','apex:workspace-access-revoked'])window.addEventListener(event,()=>{revision++;controller?.abort();detail.setAttribute('aria-busy','false');});
    // Returning from a transition keeps the selected preview and draft controls.
    // Back/forward cache restores the existing preview and unsaved controls intact.
    window.ApexSideCards.apply(split,list,cardConfig,records.some(r=>r.statusText));
    function drawRecords(){list.replaceChildren();
    records.forEach((rec,i)=>{const button=window.ApexSideCards.render(rec,cardConfig);if(config.kind==='holdings')button.id='whhCard-'+String(rec.row.dataset.holdingId);button.classList.add('ar-record');button.setAttribute('aria-pressed','false');if(reading)reading.decorate(rec.row,button);button.onclick=e=>visit(i,e);button.onkeydown=e=>{if(['ArrowDown','ArrowUp','Home','End'].includes(e.key)){e.preventDefault();const n=e.key==='Home'?0:e.key==='End'?records.length-1:Math.max(0,Math.min(records.length-1,i+(e.key==='ArrowDown'?1:-1)));list.children[n].focus();visit(n,e);}};list.append(button);});
      if(!records.length)list.innerHTML='<p class="ar-empty">No matching records.</p>';
    }
    drawRecords();
    // Warehouse rejection changes the canonical source-row status in place;
    // refresh just its queue badge without losing filters or scroll position.
    document.addEventListener('apex:warehouse-request-rejected',event=>{
      if(config.kind!=='requests'||config.module!=='Warehouse')return;
      const i=records.findIndex(rec=>rec.row.dataset.drqRequestId===String(event.detail?.request_id));
      if(i<0)return;
      const rec=records[i],badge=list.children[i]?.querySelector('.sc-status');
      const state=window.ApexDeliveryStatus0208?.presentation(event.detail,'Rejected by Warehouse');
      rec.statusText=state?.label||String(event.detail.status_label||'Rejected by Warehouse');
      rec.statusClass='status-delivery-badge '+(state?.css_class||'status-delivery-neutral');
      if(badge){badge.className='ar-pill sc-status '+rec.statusClass;window.ApexDeliveryStatus0208?.apply(badge,event.detail,rec.statusText);}
      list.children[i]?.setAttribute('aria-label',config.queue.map(rec.val).join(', ')+', '+rec.statusText);
      // The observer ignores Action cells to avoid rerendering during button
      // changes. Explicitly refetch only the selected preview after commit.
      if(current===i){const offset=detail.scrollTop;void select(i).then(()=>{detail.scrollTop=offset;});}
    });
    document.addEventListener('apex:delivery-action-updated',event=>{
      if(config.kind!=='requests')return;
      const i=records.findIndex(rec=>rec.row.dataset.drqRequestId===String(event.detail?.request_id));
      if(i<0)return;
      const rec=records[i],state=window.ApexDeliveryStatus0208?.presentation(event.detail,'Cancelled');
      if(event.detail?.status==='CANCELLED'){
        if(event.detail.fromEvent&&rec.row.dataset.cancelledSeen)return;
        rec.row.dataset.cancelledSeen='1';
        // A status or pending-only filter can change membership, totals and pager.
        const applied=new URL(location.href).searchParams;
        if((applied.get('attention')||applied.get('status')) && window.ApexResults?.supports()){
          void window.ApexResults.refresh(location.href,{historyMode:'none',cardsOnly:true});
        }
        rec.row.querySelectorAll('[data-drq-reject-trigger],[data-delivery-cancel],[data-delivery-start]').forEach(n=>n.remove());
      }
      rec.statusText=state?.label||String(event.detail.status_label||'Cancelled');
      rec.statusClass='status-delivery-badge '+(state?.css_class||'status-delivery-neutral');
      const sourceBadge=rec.fields[config.status]?.node.querySelector('.status-badge');
      if(sourceBadge){window.ApexDeliveryStatus0208?.apply(sourceBadge,event.detail,'Cancelled');sourceBadge.dataset.requestStatus=String(event.detail.status||'CANCELLED');}
      const badge=list.children[i]?.querySelector('.sc-status');if(badge)window.ApexDeliveryStatus0208?.apply(badge,event.detail,'Cancelled');
      list.children[i]?.setAttribute('aria-label',config.queue.map(rec.val).join(', ')+', '+rec.statusText);
      if(current===i){
        const offset=detail.scrollTop;
        detail.querySelectorAll('[data-drq-reject-trigger],[data-delivery-cancel],[data-delivery-start]').forEach(n=>n.remove());
        void select(i,{force:true,preserveScroll:true}).then(()=>{detail.scrollTop=offset;});
      }
    });
    document.addEventListener('apex:shipment-saved',event=>{
      if(config.kind!=='shipments'||!event.detail?.shipment_id)return;
      const selectedId=current>=0?String(records[current]?.row.dataset.shipmentRow||''):'';
      const affected=records.findIndex(record=>String(record.row.dataset.shipmentRow)===String(event.detail.shipment_id));if(affected<0)return;
      const offset=detail.scrollTop,listOffset=list.scrollTop;
      records=readRecords();drawRecords();list.scrollTop=listOffset;
      const selected=records.findIndex(record=>String(record.row.dataset.shipmentRow)===selectedId);
      if(selected>=0){current=selected;list.children[selected]?.setAttribute('aria-pressed','true');if(selected===affected)void select(selected).then(()=>{detail.scrollTop=offset;});}
      lastSource=sourceSignature();
    });
    document.addEventListener('apex:procurement-confirmation-saved',event=>{
      if(!['procurement','open_orders'].includes(config.kind)||!event.detail?.po)return;
      const id=String(event.detail.po.id_exact??event.detail.po.id);
      const affected=records.findIndex(rec=>String(rec.row.dataset.poRow)===id);if(affected<0)return;
      const selectedId=current>=0?String(records[current]?.row.dataset.poRow||''):'';
      const offset=detail.scrollTop,listOffset=list.scrollTop;
      const removed=event.detail.removed===true&&event.detail.page_mode==='pending';
      if(removed)config.total=Math.max(0,Number(config.total)-1);
      records=readRecords();drawRecords();list.scrollTop=listOffset;
      queue.querySelector('.ar-queue-head small').textContent=String(config.total)+' records';
      const cards=kpis.querySelectorAll('.ar-kpi');if(cards[0])cards[0].querySelector('strong').textContent=fmt(config.total);
      if(config.kind==='procurement'&&cards[1])cards[1].querySelector('strong').textContent=fmt(records.length);
      const next=records.findIndex(rec=>String(rec.row.dataset.poRow)===selectedId);
      if(next>=0){current=next;if(selectedId===id)void select(next).then(()=>{detail.scrollTop=offset;});else list.children[next]?.setAttribute('aria-pressed','true');}
      else if(selectedId===id){invalidatePreview();current=-1;detail.innerHTML='<div class="ar-empty">All required confirmations for this PO are resolved. Select another pending order.</div>';const url=new URL(location.href);url.searchParams.delete('queue_selected');if(url.searchParams.get('open')===id)url.searchParams.delete('open');history.replaceState(history.state,'',url.pathname+url.search);}
      // Update the visible record count; the existing server pager remains the
      // authority on the next navigation, which refills this page normally.
      const pageSummary=queue.querySelector('[data-apex-pagination] > span');
      if(pageSummary&&removed)pageSummary.textContent=pageSummary.textContent.replace(/·\s*\d+\s+POs?/,`· ${config.total} POs`);
      lastSource=sourceSignature();
    });
    document.addEventListener('apex:procurement-etd-saved',event=>{
      if(config.kind!=='open_orders')return;
      const i=records.findIndex(rec=>String(rec.row.dataset.poRow)===String(event.detail?.id));if(i<0)return;
      const rec=records[i],card=list.children[i],offset=list.scrollTop;
      if(rec.fields.planned_etd)rec.fields.planned_etd.value=text(rec.fields.planned_etd.node);
      if(card)window.ApexSideCards.render(rec,cardConfig,card);
      list.scrollTop=offset;
      if(current===i){
        const subtitle=detail.querySelector('.ar-detail-subtitle');if(subtitle)subtitle.textContent=[rec.val('supplier'),rec.val('planned_etd')].filter(Boolean).join(' · ');
        const field=rec.fields.planned_etd;
        if(field)detail.querySelectorAll('.ar-fact').forEach(node=>{if(text(node.querySelector('small'))===field.label)node.querySelector('strong').textContent=field.value;});
      }
      // The original ETD editor already changed its source cell. Acknowledge
      // that exact mutation before the legacy modal observer can reload the
      // selected preview; the workflow event updates its read-only status.
      lastSource=sourceSignature();
    });
    document.addEventListener('apex:procurement-lifecycle-updated',event=>{
      if(config.kind!=='open_orders'||!event.detail?.status_label)return;
      const i=records.findIndex(rec=>String(rec.row.dataset.poRow)===String(event.detail.id));if(i<0)return;
      if(records[i].row.dataset.factoryProgress==='1'&&!event.detail.factory)return;
      const rec=records[i],label=String(event.detail.status_label),code=String(event.detail.status||'').toLowerCase().replace(/_/g,'-');
      rec.statusText=label;rec.statusClass='status-badge phase4-status status-'+code;
      const field=rec.fields[config.status];if(field)field.value=label;
      if(current===i&&field)detail.querySelectorAll('.ar-fact').forEach(node=>{if(text(node.querySelector('small'))===field.label)node.querySelector('strong').textContent=label;});
      const badge=list.children[i]?.querySelector('.sc-status'),sourceBadge=rec.fields[config.status]?.node.querySelector('.status-badge');
      const previewBadge=current===i?detail.querySelector(':scope>p>.ar-pill'):null;
      for(const node of [badge,sourceBadge,previewBadge])if(node){node.className=(node===badge?'ar-pill sc-status ':node===previewBadge?'ar-pill ':'')+rec.statusClass;node.textContent=label;node.title=label;}
      if(badge){badge.dataset.status=label;window.ApexCompactStatus?.set(badge,label);}
      const view=event.detail.operational_view;
      if(current===i&&view)window.ApexOpenOrderView?.update(detail,view);
      lastSource=sourceSignature();
    });
    // Ordinary visits intentionally stay empty. Only explicit deep links or
    // a selected-record URL retained by Back navigation restore a preview.
    const selectionParams=new URLSearchParams(location.search);
    const transferId=config.kind==='transfer'&&/^[1-9]\d*$/.test(selectionParams.get('open_transfer')||'')?selectionParams.get('open_transfer'):null;
    const incomingId=config.kind==='receipts'&&/^[1-9]\d*$/.test(selectionParams.get('open_incoming')||'')?selectionParams.get('open_incoming'):null;
    const selectedPath=transferId||incomingId?null:selectionParams.get('queue_selected');
    const selectedId=transferId||['open','open_inventory','open_activity','open_shipment','selected_request','request_id'].map(k=>selectionParams.get(k)).find(v=>/^[1-9]\d*$/.test(v||''));
    const restoreIndex=records.findIndex(rec=>{if(!rec.url)return false;if(incomingId)return String(rec.row.dataset.intercompanyHandoverRow)===incomingId;if(transferId)return rec.action?.dataset.transferId===transferId;const u=new URL(rec.url,location.href);if(selectedPath)return u.pathname+u.search===selectedPath;if(!selectedId)return false;return [...u.pathname.matchAll(/(?:^|\/)([1-9]\d*)(?=\/|$)/g)].some(m=>m[1]===selectedId)||Object.values(rec.action?.dataset||{}).includes(selectedId);});
    const opensReceipt=config.kind==='inventory'&&selectionParams.get('_native')==='1'&&
      selectionParams.has('open_inventory')&&['phone','tablet'].includes(document.documentElement.dataset.apexLayout);
    if(restoreIndex>=0&&!opensReceipt)select(restoreIndex);
    if(requestRegister&&!records.length)detail.innerHTML=noRequestMatches;
    if(!records.length)list.innerHTML='<p class="ar-empty">No matching records.</p>';
    document.dispatchEvent(new Event('apex:queue-ready'));
    window.ApexEmptyPreviews?.scan();
    // Refresh read-only preview after the original modal saves/updates canonical data.
    const sourceSignature=()=>JSON.stringify(records.map(rec=>Object.keys(rec.fields).filter(k=>k!=='action').sort().map(k=>text(rec.fields[k].node))));let timer,lastSource=sourceSignature();const observer=new MutationObserver(()=>{clearTimeout(timer);timer=setTimeout(()=>{const now=sourceSignature();if(now===lastSource)return;lastSource=now;if(current>=0)select(current);},180);});observer.observe(source.tBodies[0],{childList:true,subtree:true,characterData:true});
    document.querySelectorAll('.erp-modal').forEach(modal=>{const header=modal.querySelector('.erp-modal-header'),close=header?.querySelector('.modal-close-button');if(!header||!close||header.querySelector('.ar-modal-back'))return;const b=document.createElement('button');b.type='button';b.className='btn btn-secondary ar-modal-back';if(config.kind==='holdings')b.id=modal.id+'BackToList';b.textContent='← Back to '+config.title;b.addEventListener('click',()=>close.click());header.prepend(b);window.ApexListReturn?.decorate(b,'dialog',(modal.id||config.kind)+'BackToList');});
    const registerResults=()=>window.ApexResults?.register({active:()=>workspace.isConnected,host:queue,
      previewHeaders(){
        const id=openRequest()?.row.dataset.drqRequestId;
        return id?{'X-APEX-Selected-Request':id}:{};
      },
      prepare(doc,options={}){
      const next=doc.querySelector(config.table);
      const data=[...doc.querySelectorAll('[data-ar-config]')].map(node=>{try{return parseExactJSON(node.textContent);}catch(_){return null;}}).find(value=>value?.table===config.table);
      if(!next?.tBodies[0]||!data)throw Error('The returned queue does not match this module. Your results were not changed.');
      return()=>{
        const prior=openRequest();
        const held=prior&&doc.querySelector('[data-retained-request]')?.dataset.retainedRequest===prior.row.dataset.drqRequestId;
        const oldSelection=prior?.url||(current>=0?records[current]?.url:null);
        const oldScroll={top:list.scrollTop,left:list.scrollLeft};
        if(!options.cardsOnly&&!held){invalidatePreview();current=-1;}
        Object.assign(config,data);observer.disconnect();
        if(config.kind==='transfer'){
          const oldFilter=document.getElementById('transferOutSourceFilter'),nextFilter=doc.getElementById('transferOutSourceFilter');
          if(nextFilter){if(oldFilter)oldFilter.replaceWith(nextFilter);else workspace.before(nextFilter);}else oldFilter?.remove();
          for(const key of ['source_kind','source_id']){const fresh=doc.querySelector(`#transferOutSearchForm [name="${key}"]`),old=form?.elements.namedItem(key);if(fresh){if(old)old.value=fresh.value;else form?.prepend(fresh);}else old?.remove();}
        }
        source.tBodies[0].replaceChildren(...Array.from(next.tBodies[0].children));records=readRecords();drawRecords();
        queue.querySelector('.ar-queue-head small').textContent=String(config.total)+' records';
        const nextPager=next.closest('.panel')?.querySelector(':scope > .pagination-row'),oldPager=queue.querySelector('.pagination-row');
        if(nextPager){if(oldPager)oldPager.replaceWith(nextPager);else queue.append(nextPager);}else oldPager?.remove();
        const newMetrics=config.metrics||[{label:'Matching records',value:config.total},...(config.kind==='open_orders'?[]:[{label:'Records on this page',value:records.length}]),...config.sums.map(sum=>({label:sum[0]+' · this page',value:records.reduce((n,row)=>{const value=row.val(sum[1]).replace(/,/g,'');return /^-?\d+$/.test(value)?n+BigInt(value):n;},0n).toString()}))];
        kpis.querySelectorAll('.ar-kpi').forEach((card,index)=>{const metric=newMetrics[index];if(metric){card.querySelector('small').textContent=metric.label;card.querySelector('strong').textContent=fmt(metric.value);}else card.querySelector('strong').textContent='—';});
        if(requestRegister && held){
          // Preserve a matching preview, including one on another results page.
          // The response checked membership under this request's current grants.
          current=records.findIndex(record=>record.row.dataset.drqRequestId===prior.row.dataset.drqRequestId);
          outsideRequest=current<0?prior:null;
          if(current>=0)list.children[current]?.setAttribute('aria-pressed','true');
          const path=new URL((current>=0?records[current]:prior).url,location.href);
          if(path.searchParams.has('return_to')&&options.url){
            const back=new URL(options.url);
            back.searchParams.delete('queue_selected');
            path.searchParams.set('return_to',back.pathname+back.search);
            for(const link of detail.querySelectorAll('a[href]')){
              const target=new URL(link.href,location.href);
              if(target.origin===path.origin && target.pathname===path.pathname && target.searchParams.has('return_to'))link.href=path.href;
            }
          }
          options.url?.searchParams.set('queue_selected',path.pathname+path.search);
          const nav=detail.querySelector('.drq-preview-navigation-0202');
          if(nav){
            nav.children[0].disabled=current<=0;
            nav.children[1].disabled=current<0||current===records.length-1;
            nav.children[0].onclick=e=>visit(current-1,e);
            nav.children[1].onclick=e=>visit(current+1,e);
          }
          list.scrollTop=options.cardsOnly?oldScroll.top:0;
        }else if(options.cardsOnly){
          outsideRequest=null;
          current=oldSelection?records.findIndex(record=>record.url===oldSelection):-1;
          if(config.kind==='transfer'){
            const view=detail.querySelector('.ar-detail-footer .transfer-out-view-trigger');
            if(view)delete view.transferPreview;
            if(current<0)invalidatePreview();
          }
          if(config.kind==='requests'&&oldSelection&&current<0){
            if(requestRegister)options.url?.searchParams.delete('queue_selected');
            invalidatePreview();
            detail.innerHTML='<div class="ar-empty">This request no longer matches the current filters.</div>';
          }
          if(current>=0)list.children[current]?.setAttribute('aria-pressed','true');
          list.scrollTop=oldScroll.top;list.scrollLeft=oldScroll.left;
        }else if(requestRegister){
          outsideRequest=null;
          options.url?.searchParams.delete('queue_selected');
          detail.innerHTML=records.length?'<div class="ar-empty">Select a record to view its details.</div>':noRequestMatches;
          detail.removeAttribute('aria-busy');
          list.scrollTop=0;
        }else{detail.innerHTML='<div class="ar-empty">Select a record to view its details.</div>';list.scrollTop=0;}
        if(requestRegister&&!records.length)detail.innerHTML=noRequestMatches;
        bindSummary();
        lastSource=sourceSignature();observer.observe(source.tBodies[0],{childList:true,subtree:true,characterData:true});
        window.ApexSideCards.apply(split,list,cardConfig,records.some(row=>row.statusText));
      };
    }});
    // This module's deferred script precedes the shared results adapter in the
    // base template. Register after all deferred dependencies have initialized.
    if(window.ApexResults)registerResults();
    else document.addEventListener('DOMContentLoaded',registerResults,{once:true});
    window.ApexPageInfo?.scan();
    workspace.dataset.ready='true';
  }
  function detailNavigation(){
    document.querySelectorAll('[data-ar-detail-back]').forEach(nav=>{
      const container=nav.parentElement;container.classList.add('ar-detail-page');
      if(nav.dataset.arReturnExplicit==='true')return;
      try{const state=JSON.parse(window.ApexWorkspaceStorage.session.getItem('apex139RecordNavigation')||'null');if(!state?.visit||state.visit!==window.ApexListVisit?.id||state.actor!==nav.dataset.arActor||state.workspace!==(document.querySelector('[data-page-navigation]')?.dataset.workspace||'')||Date.now()-state.time>1800000)return;const here=new URL(location.href);const index=state.urls.findIndex(r=>{const candidate=new URL(r.url,location.origin);return candidate.pathname===here.pathname&&candidate.searchParams.get('dispatch_line_id')===here.searchParams.get('dispatch_line_id');});if(index<0)return;const back=nav.querySelector('a');if(safe(state.list)){back.href=state.list;back.textContent='← Back to '+state.label;}
        [[index-1,'← Previous'],[index+1,'Next →']].forEach(([n,label])=>{const r=state.urls[n];if(r&&safe(r.url)){const a=document.createElement('a');a.className='btn btn-secondary';a.href=r.url;a.textContent=label;nav.append(a);}});
      }catch{}
    });
  }
  function requestItems(){
    const buttons=[...document.querySelectorAll('[data-ar-request-select]')],rows=[...document.querySelectorAll('[data-ar-request-row]')];
    const select=id=>{buttons.forEach(b=>b.setAttribute('aria-pressed',String(b.dataset.arRequestSelect===id)));rows.forEach(r=>r.hidden=!!id&&r.dataset.arRequestRow!==id);};
    buttons.forEach(b=>b.addEventListener('click',()=>select(b.dataset.arRequestSelect)));document.querySelector('[data-ar-request-all]')?.addEventListener('click',()=>select(''));if(buttons.length)select(buttons[0].dataset.arRequestSelect);
  }
  // Table Designer uses this same record shell and table renderer with
  // representative values; it never starts operational actions or data reads.
  window.ApexRecordTables={createSplit:recordSplit,render:previewTable,page:renderPage};
  function init(){if(window.ApexListVisit?.replacing)return;requestItems();document.querySelectorAll('[data-ar-config]').forEach(node=>{try{setup(parseExactJSON(node.textContent));}catch(error){console.error('Record workspace:',error);}});detailNavigation();}
  if(document.readyState==='loading')document.addEventListener('DOMContentLoaded',init);else init();
})();

/* Manual completion uses the same committed change channel as other Warehouse actions.
   A projecting list must refresh its membership, not just repaint a badge. */
(() => {
  const register=Array.from(document.querySelectorAll('[data-ar-config]')).some(node=>{
    try{const c=JSON.parse(node.textContent);return c.kind==='requests'&&['Warehouse','Operations'].includes(c.module);}
    catch{return false;}
  });
  if(!register&&!document.querySelector('[data-requester-view], [data-drq-request-id], .ar-detail-page[data-request-id]'))return;
  const refreshed=new Set();
  let queueRefresh;
  function refreshQueue(){
    if(queueRefresh)clearTimeout(queueRefresh);
    queueRefresh=setTimeout(()=>{
      queueRefresh=null;
      // The normal results adapter keeps the current filters, selection, scroll
      // and its own retry UI. A delivery may enter an empty Delivered register.
      if(window.ApexResults?.supports())void window.ApexResults.refresh(location.href,{historyMode:'none',cardsOnly:true});
    },40);
  }
  document.addEventListener('apex:manual-delivery',async ({detail})=>{
    const id=String(detail.request_id);
    if(!/^[0-9]+$/.test(id)||refreshed.has(id))return;
    const row=document.querySelector('tr[data-drq-request-id="'+id+'"]');
    const selector='[data-requester-view="'+id+'"], .ar-detail-page[data-request-id="'+id+'"]';
    const view=document.querySelector(selector);
    if(!row&&!view&&!register)return;
    refreshed.add(id);
    document.dispatchEvent(new CustomEvent('apex:delivery-request-changed',{detail:{id}}));
    const target=view||row;
    if(!target){refreshQueue();return;}
    target.querySelectorAll('[data-delivery-start],[data-delivery-cancel],[data-drq-reject-trigger],a[href*="/prepare"],.request-cancel-section').forEach(n=>n.remove());
    target.querySelectorAll('[data-delivery-status]').forEach(n=>window.ApexDeliveryStatus0208?.apply(n,{status:'DELIVERED'},'Delivered'));
    try{
      if(row||register){refreshQueue();return;}
      const res=await fetch(location.href,{cache:'no-store',credentials:'same-origin',redirect:'error',erpSkipLoading:true});
      if(!res.ok)throw Error();
      const fresh=new DOMParser().parseFromString(await res.text(),'text/html').querySelector(selector);
      if(!fresh?.querySelector('[id^="warehouseConfirmation-"]'))throw Error();
      if(!view.isConnected)return;
      for(const node of fresh.querySelectorAll('details[id]'))node.open=!!view.querySelector('#'+CSS.escape(node.id))?.open;
      fresh.querySelectorAll('script').forEach(n=>n.remove());
      const x=scrollX,y=scrollY;
      view.replaceWith(fresh);window.scrollTo(x,y);
    }catch{
      refreshed.delete(id);
      const b=document.createElement('button');
      b.className='btn btn-secondary';b.textContent='Delivered · Retry refresh';b.type='button';
      b.onclick=()=>{b.remove();document.dispatchEvent(new CustomEvent('apex:manual-delivery',{detail}));};
      target.prepend(b);
    }
  });
})();
