/* Invoice upload uses the Sales PO workspace presentation and the canonical
 * invoice validator. Only one server-paged snapshot is displayed at a time. */
(() => {
  'use strict';
  const root = document.getElementById('invoiceExcelWorkspace');
  let submittedFilters = {q:'',status:''};
  if (!root) return;
  const $ = id => document.getElementById(id);
  const cfg = JSON.parse($('invoiceExcelConfig').textContent);
  const csrf = document.querySelector('meta[name="csrf-token"]')?.content || '';
  const file = $('invoiceExcelFile'), classification = $('invoiceExcelClassification');
  const dialog = $('invoiceExcelConfirmDialog');
  const pendingKey = `apex.invoices.xlsx.confirmation.${cfg.userId}`;
  let preview = null, cacheToken = '', token = '', validatedFile = null;
  let busy = false, dirty = false, committed = false, confirming = false, pendingToken = '';
  let options = {invoice_classification: '', opening_modes: {}, opening_default: {}};
  const previewKeys = ['invoice_number', 'po_type', 'invoice_qty', 'value', 'gr_received', 'nupco_gr_number', 'nupco_invoice_number', 'references', 'payment_status', 'payment_date', 'invoice_date', 'currency', 'remarks', 'import_action', 'status_error', 'items'];
  const amount = value => {
    if (value == null || value === '') return '—';
    const parts = String(value).split('.');
    try { return BigInt(parts[0]).toLocaleString('en-US') + (parts.length > 1 ? '.' + parts[1] : ''); }
    catch (_) { return String(value); }
  };
  const date = value => {
    if (!value) return '—';
    const match = String(value).match(/^(\d{4})-(\d{2})-(\d{2})/);
    return match ? `${match[3]}-${match[2]}-${match[1]}` : String(value);
  };
  const businessTime = value => {
    if (!value) return '';
    const parsed = new Date(value);
    return Number.isNaN(parsed.getTime()) ? String(value) : new Intl.DateTimeFormat('en-GB', {
      timeZone: 'Asia/Riyadh', year: 'numeric', month: '2-digit', day: '2-digit', hour: '2-digit', minute: '2-digit', hour12: false,
    }).format(parsed) + ' · Asia/Riyadh';
  };
  const showError = message => { $('invoiceExcelError').textContent = message || ''; $('invoiceExcelError').hidden = !message; };
  function rememberConfirmation(value) {
    pendingToken = value || '';
    try { pendingToken ? window.ApexWorkspaceStorage.session.setItem(pendingKey, pendingToken) : window.ApexWorkspaceStorage.session.removeItem(pendingKey); } catch (_) {}
    $('invoiceExcelCheck').hidden = !pendingToken;
    $('invoiceExcelRecoveryHelp').textContent = pendingToken ? 'If confirmation was interrupted, check its recorded result before starting another import.' : '';
  }
  function progress(phase, detail, working = false) {
    $('invoiceExcelPreviewWrap').hidden = false;
    $('invoiceExcelPhase').textContent = phase;
    $('invoiceExcelProgressText').textContent = detail;
    const bar = $('invoiceExcelProgressBar'); bar.hidden = !working; bar.removeAttribute('value');
    $('invoiceExcelState').textContent = phase;
  }
  function sync() {
    root.setAttribute('aria-busy', String(busy));
    root.querySelectorAll('button, input, select').forEach(control => { control.disabled = busy || control.dataset.itemUnavailable === 'true' || control.dataset.itemBusy === 'true'; });
    $('invoiceExcelSave').disabled = busy || !token || dirty || committed || !classification.value;
    $('invoiceExcelPrev').disabled = busy || !cacheToken || (preview?.page || 1) <= 1;
    $('invoiceExcelNext').disabled = busy || !cacheToken || !preview?.preview_truncated;
    $('invoiceExcelCheck').disabled = busy || !pendingToken;
    $('invoiceExcelRecompare').disabled = busy || !file.files?.[0];
    $('invoiceExcelConfirmApply').disabled = busy || !token || dirty || committed;
    root.dataset.unsavedChanges = String(!!file.files?.[0] && !committed);
  }
  function invalidate(message) {
    token = ''; validatedFile = null; dirty = true; committed = false;
    $('invoiceExcelResult').hidden = true;
    if (message) { showError(message); $('invoiceExcelState').textContent = 'Compare again'; }
    sync();
  }
  function makeCell(value, className = '') {
    const cell = document.createElement('td');
    cell.textContent = value == null || value === '' ? '—' : String(value);
    cell.title = cell.textContent;
    if (className) cell.className = className;
    return cell;
  }
  const references = (values, autoFields = [], historical = false) => [
    ['ASN','asn_number'],['Proforma','proforma_number'],['Marketplace','marketplace_reference'],['RGR','rgr_number'],
    ['Hospital Upload','hospital_portal_reference'],['NUPCO GR','gr_number'],['NUPCO GR','nupco_gr_number'],['NUPCO Invoice','nupco_invoice_number'],['Hospital Approval','hospital_approval_status'],
  ].filter(([,key]) => values[key] && !(key==='gr_number' && values.nupco_gr_number===values.gr_number) && (key !== 'hospital_approval_status' || values.hospital_portal_reference
      || (historical && values[key] !== 'PENDING')))
    .map(([label,key]) => `${label}: ${key === 'hospital_approval_status' && values[key] === 'PENDING' ? 'Submitted' : values[key]}${key === 'proforma_number' && autoFields.includes(key) ? ' (from RGR Number)' : ''}`).join('\n');
  const openingTreatment = row => row.invoice_mode === 'HISTORICAL' ? 'Opening treatment: reconcile existing opening' :
    row.invoice_mode === 'NEW' ? 'Financial treatment: additional invoice quantity' : '';
  function metric(host, id, label, value, issue = false) {
    const box = document.createElement('div'), title = document.createElement('dt'), content = document.createElement('dd');
    box.id = id; if (issue && Number(value)) box.className = 'has-issues';
    title.textContent = label; content.textContent = amount(value ?? 0); box.append(title, content); host.append(box);
  }
  function renderOpening(data) {
    const host = $('invoiceExcelOpeningRows'); host.replaceChildren();
    const count = Number(data.opening_requirement_count || 0);
    $('invoiceExcelOpening').hidden = !count;
    $('invoiceExcelOpeningPageHelp').textContent = `${amount(count)} uploaded line(s) have an actual opening balance. Expand an invoice to review individual opening controls; use the Opening balance rows filter to find affected invoices. Upload & Compare again after any change.`;
    for (const entry of data.opening_requirements || []) {
      const line = document.createElement('div'); line.className = 'invoice-excel-opening-row'; line.id = `invoiceExcelOpeningRow-${entry.excel_row}`;
      const label = document.createElement('label'); label.htmlFor = `invoiceExcelOpeningMode-${entry.excel_row}`;
      label.textContent = `Row ${entry.excel_row} · ${entry.po_number} / ${entry.line_number} · ${amount(entry.unmatched_qty)} unmatched`;
      const select = document.createElement('select'); select.id = label.htmlFor;
      [['','Choose opening treatment'],['NEW','NEW — additional financial quantity'],['HISTORICAL','HISTORICAL — reconcile opening']].forEach(([value,text]) => select.append(new Option(text,value)));
      const reason = document.createElement('input'); reason.id = `invoiceExcelOpeningReason-${entry.excel_row}`; reason.maxLength = 2000;
      reason.setAttribute('aria-label', `Opening reconciliation reason for Excel row ${entry.excel_row}`);
      reason.placeholder = 'Reason for historical opening reconciliation';
      const saved = Object.hasOwn(options.opening_modes, String(entry.excel_row)) ? options.opening_modes[String(entry.excel_row)] :
        (options.opening_default?.mode ? options.opening_default : entry);
      select.value = saved.mode || ''; reason.value = saved.reason || '';
      const change = () => {
        options.opening_modes[String(entry.excel_row)] = {mode: select.value, reason: reason.value.trim()};
        invalidate('Opening balance treatment changed. Upload & Compare again before confirming.');
      };
      select.addEventListener('change', change); reason.addEventListener('input', change);
      line.append(label, select, reason); host.append(line);
    }
  }

  const summaryIdentity = row => String(row.invoice_key ?? row.invoice_id ?? row.invoice_number ?? 'unresolved');
  const summaryDomId = row => 'invoiceExcelSummary-'+encodeURIComponent(summaryIdentity(row));
  const parentPayment = row => row.payment_status_label || ({PAID:'Paid',PARTIAL:'Partially Paid',PENDING:'Unpaid',UNPAID:'Unpaid'})[row.payment_status] || row.payment_status || 'Unpaid';
  const parentGR = row => row.gr_status_label || ({NO:'No GR / POD',POD:'POD Received',GR:'GR Received'})[row.gr_status] || row.gr_status || 'No GR / POD';
  function renderInvoiceSummaries(data) {
    const body=$('invoiceExcelPreviewBody');body.replaceChildren();
    for(const row of data.rows || []) {
      const tr=document.createElement('tr'),id=summaryDomId(row),refs=row.references || {};
      tr.id=id;tr.dataset.invoiceId=row.invoice_id || '';tr.dataset.invoiceKey=summaryIdentity(row);tr.dataset.importAction=row.action_key || (row.errors?.length?'conflict':'unchanged');
      const otherRefs={...refs};delete otherRefs.gr_number;delete otherRefs.nupco_gr_number;delete otherRefs.nupco_invoice_number;
      const total=data.money_hidden?'Restricted':[amount(row.total_value),row.net_value!=null?'Net '+amount(row.net_value):'',row.vat_value!=null?'VAT '+amount(row.vat_value):''].filter(Boolean).join('\n');
      const values=[row.invoice_number,row.operation_label || row.po_type,amount(row.invoice_qty ?? row.effective_qty),total,parentGR(row),
        row.nupco_gr_number || refs.nupco_gr_number || refs.gr_number,row.nupco_invoice_number || refs.nupco_invoice_number,
        references(otherRefs,[],row.invoice_classification==='HISTORICAL'),parentPayment(row),date(row.payment_date || refs.payment_date),date(row.invoice_date),row.currency,[row.remarks, row.remarks ? (row.new_remarks || 0)+' new · '+(row.ignored_remarks || 0)+' ignored' : ''].filter(Boolean).join('\n'),
        row.action,(row.errors?.length?row.errors:row.warnings?.length?['Valid',...row.warnings]:['Valid']).join('\n')];
      values.forEach((value,index)=>{const key=previewKeys[index],cell=makeCell(value,['invoice_qty','value'].includes(key)?'invoice-excel-number':'invoice-excel-wrap');cell.id=id+'-'+key;cell.dataset.layoutColumn=key;tr.append(cell);});
      const itemCell=document.createElement('td');itemCell.id=id+'-items';itemCell.dataset.layoutColumn='items';itemCell.className='invoice-excel-wrap';
      const toggle=document.createElement('button');toggle.type='button';toggle.id=id+'-toggle';toggle.className='btn btn-secondary btn-small';toggle.textContent='View '+amount(row.uploaded_row_count ?? row.item_count ?? row.row_count ?? 0)+' uploaded rows';toggle.setAttribute('aria-expanded','false');toggle.setAttribute('aria-controls',id+'-details');
      itemCell.append(toggle);tr.append(itemCell);body.append(tr);
      const details=document.createElement('tr');details.id=id+'-details';details.hidden=true;details.className='invoice-excel-item-details';
      const detailCell=document.createElement('td');detailCell.colSpan=previewKeys.length;const content=document.createElement('div');content.id=id+'-items-content';content.className='invoice-excel-item-content';detailCell.append(content);details.append(detailCell);body.append(details);
      toggle.addEventListener('click',()=>{if(busy)return;details.hidden=!details.hidden;toggle.setAttribute('aria-expanded',String(!details.hidden));if(!details.hidden&&!content.dataset.loaded)loadInvoiceItems(row,content,1,10);});
    }
    if(!(data.rows || []).length){const empty=document.createElement('tr');empty.id='invoiceExcelEmptyRow';const cell=makeCell(cacheToken?'No invoices match these search filters.':'No invoice summaries are available. Review the workbook errors below.','invoice-excel-empty');cell.colSpan=previewKeys.length;empty.append(cell);body.append(empty);}
  }
  async function loadInvoiceItems(invoice,host,pageNumber=1,pageSize=10) {
    if(busy||!cacheToken||host.dataset.loading==='true')return;
    const snapshot=cacheToken,id=summaryDomId(invoice);host.dataset.loading='true';host.setAttribute('aria-busy','true');
    host.querySelectorAll('button,input').forEach(node=>{node.disabled=true;node.dataset.itemBusy='true';});
    const pendingItems=window.ApexModuleLoading?.localCard('Invoice Items',true);
    if(!host.dataset.loaded)host.replaceChildren(pendingItems || 'Loading item quantities…');
    else if (pendingItems)host.prepend(pendingItems);
    try{
      const data=await postJSON(cfg.pageUrl,{preview_cache_token:snapshot,view:'items',invoice_key:summaryIdentity(invoice),page:Math.max(1,pageNumber),per_page:Math.max(1,Math.min(100,pageSize))});
      if(snapshot!==cacheToken||!host.isConnected)return;
      renderInvoiceItems(invoice,host,data);host.dataset.loaded='true';
      if(Number(data.opening_requirement_count)){renderOpening(data);$('invoiceExcelOpeningPageHelp').textContent='Individual opening controls below are for Invoice '+invoice.invoice_number+' · item page '+(data.page||1)+'. Existing choices are preserved when moving between pages.';}
    }catch(error){if(snapshot!==cacheToken||!host.isConnected)return;let notice=host.querySelector('[data-item-error]');if(!notice){notice=document.createElement('p');notice.id=id+'-item-error';notice.dataset.itemError='true';notice.className='iv-error';notice.setAttribute('role','alert');host.prepend(notice);}notice.textContent=error.message;const retry=document.createElement('button');retry.type='button';retry.id=id+'-item-retry';retry.className='btn btn-secondary btn-small';retry.textContent='Retry items';retry.addEventListener('click',()=>loadInvoiceItems(invoice,host,pageNumber,pageSize));notice.append(' ',retry);}
    finally{pendingItems?.remove();host.dataset.loading='false';host.removeAttribute('aria-busy');host.querySelectorAll('button,input').forEach(node=>{delete node.dataset.itemBusy;node.disabled=busy||node.dataset.itemUnavailable==='true';});}
  }
  function renderInvoiceItems(invoice,host,data) {
    host.replaceChildren();const id=summaryDomId(invoice),title=document.createElement('h3');title.id=id+'-items-title';title.textContent='Invoice '+invoice.invoice_number+' · Item / PO Quantity Validation';host.append(title);
    const note=document.createElement('p');note.className='cell-secondary';note.textContent='Combined uploaded quantities include all invoices against the same canonical PO line in this workbook. Available Financial Qty uses invoiceable or unmatched opening quantity, according to the selected treatment.';host.append(note);
    const wrap=document.createElement('div');wrap.className='table-wrap invoice-excel-item-scroll';wrap.tabIndex=0;wrap.setAttribute('aria-label','Item quantities for invoice '+invoice.invoice_number);
    const table=document.createElement('table');table.id=id+'-items-table';table.className='erp-table';table.dataset.layoutEligible='false';
    const columns=[['row','Excel Row'],['po','PO Number'],['line','PO Line'],['item','Item'],['po_type','PO Type'],['qty','Row Qty'],['combined','Combined Uploaded Qty'],['available','Available Financial Qty'],['price','Unit Price'],['vat','VAT %'],['total','Total Incl. VAT'],['remarks','Remarks'],['action','Action'],['validation','Validation']];
    const heading=table.createTHead().insertRow();columns.forEach(([key,label])=>{const th=document.createElement('th');th.id=id+'-item-head-'+key;th.scope='col';th.textContent=label;heading.append(th);});
    const body=table.createTBody();for(const row of data.rows || []){const tr=body.insertRow();tr.id=id+'-source-row-'+row.excel_row;tr.dataset.sourceLineId=row.operations_line_id || '';tr.dataset.invoiceLineId=row.invoice_line_id || '';tr.dataset.importAction=row.action_key || '';
      const values=[row.excel_row,row.po_number,row.line_number,[row.item_name,row.item_code?'Item: '+row.item_code:'',row.nupco_code?'NUPCO: '+row.nupco_code:''].filter(Boolean).join('\n'),row.po_type,amount(row.row_invoice_qty ?? row.invoice_qty),[amount(row.combined_uploaded_qty),row.repeated_line?'Repeated source line · this invoice '+amount(row.combined_invoice_line_qty):'',row.combined_additional_qty!=null?'Additional financial qty '+amount(row.combined_additional_qty):'',row.contributing_excel_rows?.length?'Contributing rows '+row.contributing_excel_rows.slice(0,12).join(', ')+(Number(row.contributing_row_count||row.contributing_excel_rows.length)>12?' (+'+amount(Number(row.contributing_row_count||row.contributing_excel_rows.length)-12)+' more)':''):''].filter(Boolean).join('\n'),[amount(row.invoice_mode==='HISTORICAL'||row.opening_mode==='HISTORICAL'?row.available_opening_qty:row.available_invoiceable_qty??row.invoiceable_qty??row.remaining_qty),openingTreatment(row)].filter(Boolean).join('\n'),data.money_hidden?'Restricted':amount(row.net_unit_price),data.money_hidden?'Restricted':amount(row.vat_rate),data.money_hidden?'Restricted':amount(row.total_value),row.remarks,row.action,(row.errors?.length?row.errors:row.warnings?.length?['Valid',...row.warnings]:['Valid']).join('\n')];
      values.forEach((value,index)=>{const key=columns[index][0],cell=makeCell(value,['qty','price','vat','total'].includes(key)?'invoice-excel-number':'invoice-excel-wrap');cell.id=tr.id+'-'+key;tr.append(cell);});
    }
    if(!(data.rows||[]).length){const tr=body.insertRow(),cell=tr.insertCell();cell.colSpan=columns.length;cell.textContent='No item rows are available for this invoice.';}
    wrap.append(table);host.append(wrap);
    const pager=document.createElement('div');pager.id=id+'-items-pager';pager.className='invoice-excel-preview-nav';
    const count=Number(data.filtered_count||0),offset=Number(data.preview_offset||0),label=document.createElement('span');label.textContent='Items '+amount(count?offset+1:0)+'–'+amount(offset+(data.rows||[]).length)+' of '+amount(count);pager.append(label);
    const controls=document.createElement('div'),sizeLabel=document.createElement('label'),size=document.createElement('input');size.type='number';size.min='1';size.max='100';size.value=String(data.page_size||data.per_page||data.preview_limit||10);size.id=id+'-item-page-size';sizeLabel.htmlFor=size.id;sizeLabel.append('Rows ',size);
    const previous=document.createElement('button');previous.type='button';previous.id=id+'-item-previous';previous.className='btn btn-ghost btn-small';previous.textContent='Previous';previous.dataset.itemUnavailable=String((data.page||1)<=1);previous.disabled=previous.dataset.itemUnavailable==='true';
    const pageLabel=document.createElement('label'),pageInput=document.createElement('input');pageInput.id=id+'-item-page';pageInput.type='number';pageInput.min='1';pageInput.max=String(data.page_count||1);pageInput.value=String(data.page||1);pageLabel.htmlFor=pageInput.id;pageLabel.append('Page ',pageInput);
    const pageCount=document.createElement('span');pageCount.textContent='of '+amount(data.page_count||1);
    const next=document.createElement('button');next.type='button';next.id=id+'-item-next';next.className='btn btn-ghost btn-small';next.textContent='Next';next.dataset.itemUnavailable=String(!data.preview_truncated);next.disabled=next.dataset.itemUnavailable==='true';
    const refresh=page=>loadInvoiceItems(invoice,host,page,Math.max(1,Math.min(100,Number(size.value)||10)));
    previous.addEventListener('click',()=>refresh((data.page||1)-1));next.addEventListener('click',()=>refresh((data.page||1)+1));size.addEventListener('change',()=>refresh(1));pageInput.addEventListener('change',()=>refresh(Math.max(1,Math.min(Number(data.page_count||1),Number(pageInput.value)||1))));
    controls.append(sizeLabel,previous,pageLabel,pageCount,next);pager.append(controls);host.append(pager);
  }

  function render(data) {
    preview = data;
    cacheToken = data.preview_cache_token || '';
    $('invoiceExcelPreviewWrap').hidden = false;
    $('invoiceExcelFilename').textContent = data.file_name || file.files?.[0]?.name || '';
    $('invoiceExcelComparedAt').textContent = [data.comparison_reference, businessTime(data.compared_at)].filter(Boolean).join(' · ');
    renderInvoiceSummaries(data);
    const errors = $('invoiceExcelErrorBody'); errors.replaceChildren();
    (data.errors || []).forEach((error,index) => {
      const tr = document.createElement('tr'); tr.id = `invoiceExcelIssue-${error.row || 'workbook'}-${index}`;
      [error.row,error.invoice_number,error.po_number,error.line_number,error.column || error.field || 'Workbook',error.value,error.saved_source_value,error.reason || error.message,[error.correction_guidance || error.expected || '',error.excess_qty != null ? 'Ordered '+amount(error.ordered_qty)+' · Already invoiced '+amount(error.effective_already_invoiced_qty)+' · Available '+amount(error.available_qty)+' · Combined proposed '+amount(error.combined_proposed_qty)+' · Excess '+amount(error.excess_qty) : ''].filter(Boolean).join('\n')].forEach((value,position) => {
        const cell = makeCell(value); cell.dataset.layoutColumn = ['row','invoice_number','po_number','line_number','field','value','saved_source_value','error','expected'][position]; tr.append(cell);
      }); errors.append(tr);
    });
    $('invoiceExcelErrors').hidden = !(data.errors || []).length;
    $('invoiceExcelIssuesTitle').textContent = cacheToken ? 'Validation issues on this page' : 'Workbook validation issues';
    $('invoiceExcelIssuesHelp').textContent = `${amount(data.error_count || 0)} issue(s) across the workbook. ${data.errors_truncated ? 'The first 200 issues on this page are shown. ' : ''}Filter by Validation issues to inspect all affected rows.${Number(data.error_count) > 10000 ? ' The Excel error download contains the first 10,000 issues and reports the complete error count.' : ''}`;
    $('invoiceExcelErrorDownload').hidden = !Number(data.error_count || 0);
    const stats = data.summary || {}, metrics = $('invoiceExcelMetrics'); metrics.replaceChildren();
    [['Total rows',data.line_count],['Valid rows',data.valid_rows],['Invalid rows',data.invalid_rows],['New invoices',stats.new_invoices],['Existing updates',stats.proposed_updates],['New remarks',stats.new_remarks],['Ignored remarks',stats.duplicate_remarks],['Repeated-line warnings',stats.repeated_rows ?? stats.duplicate_rows],['Validation issues',data.error_count]]
      .forEach(([label,value],index) => metric(metrics,`invoiceExcelMetric-${index}`,label,value,[2,6].includes(index)));
    $('invoiceExcelSummary').textContent = [data.invoice_classification_label ? 'Invoice Classification: '+data.invoice_classification_label : '',
      `${amount(stats.existing_invoices || 0)} existing invoice(s) · ${amount(stats.new_lines || 0)} new line(s) · ${amount(stats.unchanged_rows || 0)} unchanged line(s)`,data.message || data.error || ''].filter(Boolean).join(' · ');
    const totals = $('invoiceExcelTotals'); totals.replaceChildren();
    for (const [currency,total] of Object.entries(stats.totals_by_currency || {})) {
      const paragraph = document.createElement('p'); paragraph.textContent = total.breakdown_complete === false
        ? `${currency} · ${amount(total.total)} recorded gross · Net/VAT breakdown needs review for ${amount(total.unknown_breakdown_lines)} historical line(s).`
        : `${currency} · Net ${amount(total.net)} + VAT ${amount(total.vat)} = ${amount(total.total)} including VAT`;
      totals.append(paragraph);
    }
    if (stats.missing_currency_lines) { const note = document.createElement('p'); note.textContent = `${amount(stats.missing_currency_lines)} historical line(s) have no recorded currency; their values are excluded from currency totals.`; totals.append(note); }
    if (data.money_hidden) totals.textContent = 'Financial values are restricted by your existing Sales scope.';
    totals.hidden = !totals.textContent;
    const filtered = Number(data.filtered_count ?? data.invoice_count ?? 0), start = filtered ? Number(data.preview_offset || 0)+1 : 0;
    const end = Number(data.preview_offset || 0)+(data.rows || []).length;
    $('invoiceExcelPageLabel').textContent = `Invoices ${amount(start)}–${amount(end)} of ${amount(filtered)} matching · ${amount(data.line_count || 0)} uploaded rows. Summary includes the complete workbook.`;
    $('invoiceExcelPage').value = data.page || 1; $('invoiceExcelPage').max = data.page_count || 1;
    $('invoiceExcelPageCount').textContent = 'of '+amount(data.page_count || 1);
    $('invoiceExcelPager').hidden = !cacheToken; $('invoiceExcelFilters').hidden = !cacheToken;
    renderOpening(data);
    if (!dirty && !committed) progress(data.ok ? 'Ready for confirmation' : 'Review required', data.message || data.error || '', false);
    document.dispatchEvent(new Event('apex:results-updated')); sync();
  }
  function formData() {
    const selected = file.files?.[0];
    if (!selected) { file.focus(); throw new Error('Choose an .xlsx Invoice workbook.'); }
    if (!selected.name.toLowerCase().endsWith('.xlsx') || selected.size > 50*1024*1024) throw new Error('Choose an .xlsx workbook no larger than 50 MB.');
    if (!['HISTORICAL','NEW'].includes(classification.value)) { classification.focus(); throw new Error('Choose Invoice Classification: Historical Invoices (Old) or New Invoices.'); }
    options.invoice_classification = classification.value;
    const data = new FormData(); data.append('file',selected,selected.name); data.append('options',JSON.stringify(options)); return data;
  }
  function postWorkbook(url, body, phase) {
    return new Promise((resolve,reject) => {
      const request = new XMLHttpRequest(); request.open('POST',url); request.withCredentials = true;
      request.setRequestHeader('Accept','application/json'); if (csrf) request.setRequestHeader('X-CSRFToken',csrf);
      request.upload.addEventListener('progress',event => {
        if (!event.lengthComputable) return;
        const bar = $('invoiceExcelProgressBar'); bar.hidden = false; bar.max = event.total; bar.value = event.loaded;
        $('invoiceExcelProgressText').textContent = `Uploading workbook · ${amount(Math.round(event.loaded/1024))} / ${amount(Math.round(event.total/1024))} KB sent`;
      });
      request.upload.addEventListener('load',() => progress(phase, phase === 'Confirming import'
        ? 'Revalidating current records and applying the complete import in one transaction. Keep this page open.'
        : 'Validating every invoice and financial quantity, and preparing its combined document references. No invoice changes have been saved.',true));
      request.addEventListener('load',() => {
        let data; try { data = JSON.parse(request.responseText); } catch (_) {
          reject(new Error(request.status === 413 ? 'Upload exceeds the 50 MB workbook limit.' : 'The service response could not be confirmed. Check your session and, after confirmation, use Check Current Import.')); return;
        } resolve({status:request.status,data});
      });
      request.addEventListener('error',() => reject(new Error('Connection interrupted. If you were confirming, use Check Current Import before retrying.')));
      request.addEventListener('abort',() => reject(new Error('The request was interrupted. If you were confirming, check its recorded result.')));
      request.send(body);
    });
  }
  async function postJSON(url, body) {
    const response = await fetch(url,{method:'POST',credentials:'same-origin',cache:'no-store',headers:{Accept:'application/json','Content-Type':'application/json',...(csrf ? {'X-CSRFToken':csrf} : {})},body:JSON.stringify(body)});
    const data = await response.json().catch(() => { throw new Error('The invoice service response is unavailable. Check your session and try again.'); });
    if (!response.ok) throw new Error(data.error || 'Unable to retrieve this invoice upload.');
    return data;
  }
  async function compare() {
    if (busy) return;
    let body; try { body = formData(); } catch (error) { showError(error.message); return; }
    token = ''; validatedFile = null; cacheToken = ''; dirty = false; committed = false;
    $('invoiceExcelResult').hidden = true; $('invoiceExcelSearch').value = ''; $('invoiceExcelStatus').value = ''; submittedFilters={q:'',status:''};
    showError(''); busy = true; sync(); progress('Uploading workbook','The workbook is being uploaded for comparison.',true);
    try {
      const {status,data} = await postWorkbook(cfg.previewUrl,body,'Validating workbook'); render(data);
      if (status >= 200 && status < 300 && data.ok) { token = data.preview_token || ''; validatedFile = file.files[0]; }
      else showError(data.error || 'Resolve the validation issues and Upload & Compare again. No invoice changes have been saved.');
    } catch (error) { showError(error.message); progress('Comparison interrupted','Your file and classification are preserved. Upload & Compare again.',false); }
    finally { busy = false; sync(); }
  }
  async function page(number = 1) {
    if (busy || !cacheToken) return;
    const pageSize = Math.max(1,Math.min(100,Number($('invoiceExcelPageSize').value) || 10));
    $('invoiceExcelPageSize').value = pageSize; busy = true; showError(''); sync();
    try { render(await postJSON(cfg.pageUrl,{preview_cache_token:cacheToken,page:Math.max(1,number),per_page:pageSize,view:'invoices',...submittedFilters})); }
    catch (error) { showError(error.message); }
    finally { busy = false; sync(); }
  }
  function complete(data) {
    committed = true; token = ''; validatedFile = null; dirty = false; rememberConfirmation('');
    const result = $('invoiceExcelResult'); result.hidden = false;
    result.textContent = `${data.upload_reference || 'Invoice import'} · ${data.message || 'Import completed.'} ${amount(data.invoice_count || 0)} invoice(s), ${amount(data.line_count || 0)} workbook rows. Remarks · ${amount(data.summary?.new_remarks || 0)} added · ${amount(data.summary?.duplicate_remarks || 0)} ignored.`;
    $('invoiceExcelCommitHelp').textContent = 'The reviewed import is committed. Its invoice and audit records retain their permanent identities.';
    progress('Import committed','The complete invoice import was saved successfully.',false);
    document.dispatchEvent(new CustomEvent('apex:invoice-imported',{detail:data})); sync();
  }
  $('invoiceExcelUploadForm').addEventListener('submit',event => { event.preventDefault(); compare(); });
  $('invoiceExcelRecompare').addEventListener('click',compare);
  file.addEventListener('change',() => {
    options = {invoice_classification:classification.value,opening_modes:{},opening_default:{}};
    preview = null; cacheToken = ''; token = ''; validatedFile = null; dirty = false; committed = false;
    $('invoiceExcelPreviewWrap').hidden = true; $('invoiceExcelOpeningMode').value = ''; $('invoiceExcelOpeningReason').value = ''; showError(''); sync();
  });
  classification.addEventListener('change',() => { options.invoice_classification = classification.value; invalidate(preview ? 'Invoice Classification changed. Upload & Compare again before confirming.' : ''); });
  $('invoiceExcelOpeningApply').addEventListener('click',() => {
    const mode = $('invoiceExcelOpeningMode').value, reason = $('invoiceExcelOpeningReason').value.trim();
    if (!mode) { showError('Choose an opening balance treatment before applying it.'); return; }
    if (mode === 'HISTORICAL' && reason.length < 5) { showError('Opening reconciliation requires an audit reason of at least five characters.'); return; }
    options.opening_default = {mode,reason}; options.opening_modes = {};
    invalidate('Opening treatment applied to all actual opening rows. Upload & Compare again to review the complete result.');
    if (preview) renderOpening(preview);
  });
  $('invoiceExcelFilters').addEventListener('submit',event => { event.preventDefault(); if(!busy)submittedFilters={q:$('invoiceExcelSearch').value.trim(),status:$('invoiceExcelStatus').value}; page(1); });
  $('invoiceExcelFilterClear').addEventListener('click',() => { $('invoiceExcelSearch').value = ''; $('invoiceExcelStatus').value = ''; submittedFilters={q:'',status:''}; page(1); });
  $('invoiceExcelPrev').addEventListener('click',() => page((preview?.page || 1)-1));
  $('invoiceExcelNext').addEventListener('click',() => page((preview?.page || 1)+1));
  $('invoiceExcelPageSize').addEventListener('change',() => page(1));
  $('invoiceExcelPage').addEventListener('change',() => page(Math.min(Number(preview?.page_count || 1),Math.max(1,Number($('invoiceExcelPage').value) || 1))));
  $('invoiceExcelSave').addEventListener('click',() => {
    if (busy || !token || dirty || committed || file.files[0] !== validatedFile) return;
    $('invoiceExcelConfirmFile').textContent = preview?.file_name || validatedFile.name;
    $('invoiceExcelConfirmClassification').textContent = 'Invoice Classification: '+preview.invoice_classification_label;
    const stats = preview.summary || {}, host = $('invoiceExcelConfirmSummary'); host.replaceChildren();
    [['Workbook rows',preview.line_count],['New invoices',stats.new_invoices],['Existing updates',stats.proposed_updates],['New remarks',stats.new_remarks],['Ignored remarks',stats.duplicate_remarks],['New lines',stats.new_lines],['Repeated-line warnings',stats.repeated_rows ?? stats.duplicate_rows],['New line quantity',stats.new_quantity]]
      .forEach(([label,value],index) => metric(host,`invoiceExcelConfirmMetric-${index}`,label,value));
    $('invoiceExcelConfirmFinancial').textContent = Number(stats.remarks_only_rows)===Number(preview.line_count)
      ? 'Only independent invoice remarks will change. Quantities, workflow, payment and stock remain unchanged.'
      : Number(preview.opening_requirement_count)
      ? 'The reviewed opening balance treatments will be applied separately from Historical / New classification. Physical delivery records remain unchanged.'
      : 'These new invoice quantities are financially counted against their actual Sales PO lines, including Historical invoices on fully open POs.';
    dialog.showModal();
  });
  $('invoiceExcelConfirmBack').addEventListener('click',() => { if (!busy) dialog.close(); });
  dialog.addEventListener('cancel',event => { if (busy) event.preventDefault(); });
  $('invoiceExcelConfirmApply').addEventListener('click',async () => {
    if (busy || !token || dirty || committed || file.files[0] !== validatedFile) return;
    let body; try { body = formData(); body.append('preview_token',token); } catch (error) { showError(error.message); return; }
    const confirmingToken = token; dialog.close(); busy = true; confirming = true; showError(''); rememberConfirmation(confirmingToken); sync();
    progress('Uploading confirmation','Confirming the exact workbook and reviewed choices.',true);
    try {
      const {status,data} = await postWorkbook(cfg.saveUrl,body,'Confirming import');
      if (status >= 200 && status < 300 && data.ok) complete(data);
      else {
        if (data.rows) render(data);
        if (!data.outcome_unknown) { rememberConfirmation(''); token = ''; validatedFile = null; dirty = true; }
        showError(data.error || data.message || 'Confirmation was rejected. Review the validation issues and compare again.');
        progress(data.outcome_unknown ? 'Check import result' : 'Import not saved',data.outcome_unknown
          ? 'Use Check Current Import to resolve the recorded transaction outcome.'
          : 'No partial import was committed. Your selected workbook and entered choices are preserved.',false);
      }
    } catch (error) { showError(error.message); progress('Check import result','The confirmation response was interrupted. Use Check Current Import before retrying.',false); }
    finally { confirming = false; busy = false; sync(); }
  });
  $('invoiceExcelCheck').addEventListener('click',async () => {
    if (busy || !pendingToken) return; busy = true; showError(''); sync();
    try { const data = await postJSON(cfg.statusUrl,{preview_token:pendingToken}); if (data.committed) complete(data); else showError(data.message); }
    catch (error) { showError(error.message); }
    finally { busy = false; sync(); }
  });
  $('invoiceExcelErrorDownload').addEventListener('click',async () => {
    if (busy) return; busy = true; showError(''); sync();
    try {
      let body; if (cacheToken) { body = new FormData(); body.append('preview_cache_token',cacheToken); } else body = formData();
      const response = await fetch(cfg.errorsUrl,{method:'POST',credentials:'same-origin',headers:csrf ? {'X-CSRFToken':csrf} : {},body});
      if (!response.ok) { const data = await response.json().catch(() => ({})); throw new Error(data.error || 'Unable to create the validation error workbook.'); }
      const url = URL.createObjectURL(await response.blob()), link = document.createElement('a'); link.href = url; link.download = 'APEX_Invoice_Upload_Errors.xlsx'; link.click(); setTimeout(() => URL.revokeObjectURL(url),1000);
    } catch (error) { showError(error.message); }
    finally { busy = false; sync(); }
  });
  window.addEventListener('beforeunload',event => { if (confirming) { event.preventDefault(); event.returnValue = ''; } });
  try { rememberConfirmation(window.ApexWorkspaceStorage.session.getItem(pendingKey) || ''); } catch (_) {}
  sync();
})();
