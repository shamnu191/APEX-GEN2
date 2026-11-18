/* Request-wide presentation and validation around the established stock engine.
   Every requested row remains in the DOM; IDs and whole-unit quantities are
   strings/BigInt. This module never writes stock or invents line quantities. */
(() => {
  'use strict';
  const $ = id => document.getElementById(id);
  const whole = value => /^\d+$/.test(String(value ?? '')) ? BigInt(String(value)) : 0n;
  const display = value => value == null ? '—' : /^\d+$/.test(String(value)) ? whole(value).toLocaleString() : String(value);
  window.ApexWarehousePage = { mount(options) {
    const { originals, cfg, state, updateContext } = options;
    const context = new Map(Object.entries(cfg.celiacValidation || {}).map(([id, row]) => [String(id), row]));
    let showIncomplete = false;
    const rowFor = id => originals.find(row => row.id === String(id));
    function contextError(o) {
      const value = context.get(o.id);
      // Physical-stock conflicts must remain editable in this same line.
      if (value?.error && value.kind !== 'stock') return value.error;
      if (cfg.requestType === 'CELIAC') {
        if (value && value.requested_qty == null) return 'The selected box denomination is not configured for this item.';
        const requested = value?.requested_qty == null ? o.requested : whole(value.requested_qty);
        const remaining = value?.remaining_eligible_qty == null ? whole(o.el.dataset.remaining) : whole(value.remaining_eligible_qty);
        if (requested > remaining) return `Requested Quantity ${display(requested)} exceeds Remaining Eligible Quantity ${display(remaining)} by ${display(requested - remaining)}.`;
      }
      return '';
    }
    function issue(o) {
      const error = contextError(o) || context.get(o.id)?.error; if (error) return error;
      const s = state(o);
      if (s.covered > o.eligible) return 'Prepared coverage exceeds the current remaining eligible request quantity.';
      if (s.unable && s.covered) return 'Clear the stock selections before marking this item Unable to Supply.';
      if (s.unable && !s.reason) return 'Enter an Unable to Supply reason.';
      if (s.reason.length > 2000) return 'Unable to Supply reasons must be 2,000 characters or fewer.';
      if (!s.covered && !s.suggested && !s.unable) return 'Prepare stock, propose an allowed alternative, or enter an Unable to Supply reason.';
      if (s.incompleteGroup) return 'This replacement proposal has no stock item added yet.';
      if (s.suggested && s.covered >= o.requested) return 'Remove the suggestion because this item is already covered.';
      return '';
    }
    function refresh() {
      const counts = { total:originals.length, full:0, partial:0, replacements:0, unable:0, invalid:0 };
      const errors = [];
      for (const o of originals) {
        const s = state(o), problem = issue(o), visible = contextError(o) || (context.get(o.id)?.kind==='stock' ? context.get(o.id).error : '') || (showIncomplete ? problem : '');
        o.el.hidden = false;
        if (s.covered >= o.requested && o.requested > 0n) counts.full++;
        else if (s.covered > 0n) counts.partial++;
        if (s.replacement || s.suggested) counts.replacements++;
        if (s.unable && s.reason) counts.unable++;
        if (problem) counts.invalid++;
        o.el.classList.toggle('stock-line-invalid', Boolean(visible));
        const err = o.el.querySelector('[data-line-error]');
        err.textContent = visible; err.hidden = !visible;
        const cell = o.el.querySelector('[data-requested-cell]');
        cell.classList.toggle('stock-requested-invalid', Boolean(contextError(o)));
        cell.setAttribute('aria-invalid', String(Boolean(contextError(o))));
        const control = o.el.querySelector('[data-prepare-line]');
        control.disabled = Boolean(contextError(o)) || s.unable;
        control.textContent = s.covered || s.replacement ? 'Edit Stock' : 'Prepare Stock';
        const derived = o.el.querySelector('[data-prepare]');
        if (derived) derived.value = String(s.covered);
        const draft = o.el.querySelector('[data-draft-coverage]');
        if (draft) draft.textContent = s.covered ? `${display(s.covered)} covered${s.replacement ? ' · replacement proposed' : ''}` : s.suggested ? 'Alternative proposed; no stock allocated' : 'No draft stock';
        if (visible) errors.push({o, text:visible});
      }
      const totals = $('stockRequestTotals');
      totals.replaceChildren();
      [['Requested items',counts.total],['Fully covered',counts.full],['Partially covered',counts.partial],['With replacements',counts.replacements],['Unable to Supply',counts.unable],['Invalid / incomplete',counts.invalid]].forEach(([label,value]) => {
        const box=document.createElement('span'), strong=document.createElement('strong');
        box.append(`${label}: `); strong.textContent=String(value); box.append(strong); totals.append(box);
      });
      const summary = $('stockLineErrors'); summary.replaceChildren(); summary.hidden = !errors.length;
      if (errors.length) {
        const title=document.createElement('strong');
        title.textContent=`${errors.length} requested item${errors.length===1?'':'s'} require correction.`; summary.append(title);
        const list=document.createElement('ul');
        errors.forEach(({o,text}) => {
          const li=document.createElement('li'), link=document.createElement('a');
          link.href=`#requested-line-${o.id}`; link.textContent=`${o.item.item_name}: ${text}`;
          link.onclick=event=>{event.preventDefault();o.el.scrollIntoView({block:'center'});o.el.querySelector('input:not(:disabled)')?.focus({preventScroll:true});};
          li.append(link); list.append(li);
        }); summary.append(list);
      }
      return errors;
    }
    function validateAll() {
      showIncomplete=true; const errors=refresh();
      if (errors.length) {
        errors[0].o.el.scrollIntoView({block:'center'});
        throw new Error(`${errors.length} requested item${errors.length===1?'':'s'} require correction. Review the highlighted lines on this page.`);
      }
    }
    function placeEditor(id, show) {
      const editor=$('replacementStep');
      document.querySelectorAll('[data-inline-host]').forEach(row => {
        const open=Boolean(show && row.dataset.inlineHost===String(id));
        row.hidden=!open;
        const o=rowFor(row.dataset.inlineHost);o?.el.querySelector('[data-prepare-line]')?.setAttribute('aria-expanded',String(open));
        if(open && editor.parentElement!==row.firstElementChild)row.firstElementChild.append(editor);
      });
      editor.hidden=!show || !id;
      $('originalStep').hidden=false;
      originals.forEach(o=>o.el.hidden=false);
    }
    function applyContext(data) {
      if (!data || typeof data !== 'object') return;
      const current=data.celiac_validation || data.celiacValidation;
      if(current){context.clear();Object.entries(current).forEach(([id,value])=>context.set(String(id),value));}
      for(const row of data.line_errors || []) {
        const id=String(row.request_line_id), previous=context.get(id)||{};
        context.set(id,{...previous,...row});
      }
      for (const o of originals) {
        const value=context.get(o.id);
        const remaining=data.remaining_by_line?.[o.id] ?? value?.remaining_eligible_qty;
        if(remaining != null) {
          const live=whole(remaining);o.el.dataset.remaining=String(live);
          o.eligible=live<o.requested?live:o.requested;
          o.el.dataset.eligible=String(o.eligible);
          o.el.querySelector('[data-remaining-display]').textContent=display(live);
        }
        if(value && cfg.requestType==='CELIAC') {
          o.el.querySelector('[data-requested-display]').textContent=display(value.requested_qty);
          const denom=o.el.querySelector('[data-denomination-display]');
          if(denom)denom.textContent=value.denomination==null?'Denomination not configured':`${value.denomination} per meal`;
        }
        const stock=data.original_availability?.[o.id];
        if(stock != null)o.el.querySelector('[data-available-display]').textContent=display(stock);
      }
      updateContext?.(data); refresh();
    }
    async function revalidate() {
      if(!cfg.validationUrl)return;
      const response=await fetch(cfg.validationUrl,{credentials:'same-origin',cache:'no-store',headers:{Accept:'application/json'}});
      const type=response.headers.get('content-type')||'';
      if(!type.includes('application/json'))throw new Error('Unable to revalidate this request. Keep your edits here, sign in in another tab, and retry.');
      const data=await response.json();applyContext(data);
      if(!response.ok || data.ok===false)throw new Error(data.error||'The request changed. Review the highlighted items before continuing.');
    }
    document.addEventListener('apex:warehouse-context-error',event=>applyContext(event.detail));
    return {refresh,validateAll,placeEditor,applyContext,revalidate,contextError};
  }};
})();
