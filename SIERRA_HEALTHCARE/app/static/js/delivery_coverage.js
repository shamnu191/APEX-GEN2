/* Read-only Delivery Request coverage presentation. Canonical requested-item
 * quantities are compared without adding unrelated products or assuming UOM
 * conversions. The backend independently validates saved stock proposals. */
(function (root, factory) {
  'use strict';
  const api = factory();
  if (typeof module === 'object' && module.exports) module.exports = api;
  else root.ApexDeliveryCoverage = api;
})(typeof globalThis !== 'undefined' ? globalThis : this, function () {
  'use strict';
  const decimal = value => {
    const raw = String(value ?? '').trim();
    return /^\d+$/.test(raw) ? BigInt(raw) : null;
  };
  const percent = (covered, requested) => Number((covered * 1000n + requested / 2n) / requested) / 10;
  const textPercent = value => Number.isInteger(value) ? String(value) : value.toFixed(1);
  function line(row) {
    const requested = decimal(row.requested), covered = decimal(row.covered);
    let state, value = null, uncovered = null;
    if (row.valid === false || requested === null || (row.covered != null && covered === null)) state = 'invalid';
    else if (requested === 0n) state = 'empty';
    else if (row.comparable === false || covered === null) state = 'indeterminate';
    else if (covered > requested) state = 'invalid';
    else {
      value = percent(covered, requested); uncovered = String(requested - covered);
      state = covered === requested ? 'full' : covered === 0n ? 'zero' : 'partial';
    }
    return {request_line_id:String(row.request_line_id ?? row.id ?? ''),item_id:String(row.item_id ?? ''),item_name:row.item_name || '',item_code:row.item_code || '',requested:requested === null ? String(row.requested ?? '') : String(requested),covered:covered === null ? null : String(covered),uncovered,percent:value,state,note:row.note || ''};
  }
  function summary(input, options = {}) {
    const kind = options.kind || 'response', label = options.label || (kind === 'available' ? 'Available Stock Coverage' : 'Warehouse Response Coverage');
    const lines = (input || []).map(line);
    const result = {kind,label,state:'empty',percent:null,text:'Enter requested quantities',message:'',lines,requested_item_count:lines.length,proposed_item_count:options.proposed_item_count ?? 0,partial_item_count:lines.filter(row => row.state === 'partial').length,has_replacement:Boolean(options.has_replacement)};
    if (options.awaiting) return {...result,state:'awaiting',text:'Awaiting Warehouse Response',message:'Available stock is not a prepared Warehouse response.'};
    if (!lines.length) return result;
    if (lines.some(row => row.state === 'invalid')) return {...result,state:'invalid',text:'Invalid coverage',message:'Correct the highlighted quantities or stock selections. An overproposal is not full coverage.'};
    if (lines.some(row => row.state === 'indeterminate')) return {...result,state:'indeterminate',text:options.collective ? 'Collective proposal — equivalence not defined' : 'Coverage not comparable',message:options.collective ? 'Requested coverage and replacement stock are separate proposal quantities. No conversion ratio is configured; requester review is required.' : 'Eligible stock or a valid item-equivalence mapping is unavailable.'};
    if (lines.some(row => row.state === 'empty')) return {...result,text:'Enter requested quantities',message:'A positive requested quantity is required before coverage can be calculated.'};
    const first = lines[0], sameItem = first.item_id && lines.every(row => row.item_id === first.item_id);
    const sameRatio = lines.every(row => decimal(row.covered) * decimal(first.requested) === decimal(first.covered) * decimal(row.requested));
    if (!sameItem && !sameRatio) return {...result,state:'indeterminate',text:'Per-item coverage',message:'Different items have no configured unit equivalence; coverage is shown per requested item.'};
    const requested = lines.reduce((n,row) => n + decimal(row.requested),0n), covered = lines.reduce((n,row) => n + decimal(row.covered),0n);
    const value = percent(covered,requested), state = covered === requested ? 'full' : covered === 0n ? 'zero' : 'partial';
    return {...result,state,percent:value,text:state === 'full' ? '100% Covered' : `${textPercent(value)}% ${state === 'zero' ? 'Not Covered' : 'Partially Covered'}`};
  }
  // Repeated PO lines share one item stock pool. Sequential allocation is a
  // display estimate only, never an Inventory reservation or a response.
  function available(input, options = {}) {
    const pool = new Map();
    for (const row of input || []) {
      const id = String(row.item_id ?? ''), value = decimal(row.available);
      if (value !== null && (!pool.has(id) || value < pool.get(id))) pool.set(id,value);
    }
    const rows = (input || []).map(row => {
      const id = String(row.item_id ?? ''), requested = decimal(row.requested), amount = pool.get(id);
      if (amount == null || requested == null) return {...row,covered:null,comparable:false};
      const covered = amount < requested ? amount : requested; pool.set(id,amount - covered);
      return {...row,covered:String(covered)};
    });
    return summary(rows,{...options,kind:'available'});
  }
  function render(host, value, options = {}) {
    if (!host) return;
    host.replaceChildren();host.classList.add('drq-live-coverage');host.dataset.coverageState = value.state;
    const doc=host.ownerDocument, header=doc.createElement('div'), label=doc.createElement('span'), text=doc.createElement('strong');
    header.className='drq-live-coverage-heading';label.textContent=value.label;text.textContent=value.text;header.append(label,text);host.append(header);
    if (value.percent !== null && ['zero','partial','full'].includes(value.state)) {
      const progress=doc.createElement('progress');progress.max=100;progress.value=value.percent;progress.setAttribute('aria-label',`${value.label}: ${textPercent(value.percent)}%`);host.append(progress);
    }
    const note=options.note || value.message;
    if (note) {const small=doc.createElement('small');small.textContent=note;host.append(small);}
    if (options.showLines && value.percent === null && value.lines.length) {
      const list=doc.createElement('ul');list.className='drq-coverage-items';
      for (const row of value.lines) {
        const li=doc.createElement('li'), title=doc.createElement('span'), state=doc.createElement('strong');
        title.textContent=[row.item_name || 'Requested item',row.item_code].filter(Boolean).join(' - ');
        state.textContent=row.percent === null ? (row.state === 'invalid' ? 'Check quantities' : row.state === 'empty' ? 'Quantity required' : value.kind === 'available' ? 'Availability unavailable' : 'Equivalence not defined') : `${textPercent(row.percent)}%`;
        li.append(title,state);list.append(li);
      }
      host.append(list);
    }
  }
  return Object.freeze({decimal,percent,line,summary,available,render});
});
