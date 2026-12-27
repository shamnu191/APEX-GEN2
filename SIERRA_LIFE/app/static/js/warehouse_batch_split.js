/* Warehouse Receipt only. Never submit the surrounding receipt or mutate its draft on cancel. */
(() => {
  'use strict';
  const format = value => value.toLocaleString('en-US');
  const maximum = 9223372036854775807n;

  function open({line, batch, unit, incoming, save}) {
    if (document.getElementById('warehouseBatchCorrectionModal')) return;
    const trigger = document.activeElement;
    const {setModal} = window.erpPhase4;
    const expected = BigInt(batch.qty), limit = incoming ? 500 : 100;
    const panel = document.createElement('div');
    panel.id = 'warehouseBatchCorrectionModal';
    panel.className = 'erp-modal';
    panel.setAttribute('role','dialog');
    panel.setAttribute('aria-modal','true');
    panel.setAttribute('aria-labelledby','wbcTitle');
    panel.innerHTML = `
      <div class="erp-modal-backdrop" data-wbc-close></div>
      <div class="erp-modal-card">
        <header class="erp-modal-header">
          <div><h2 id="wbcTitle">Correct Batch Details</h2><div data-wbc-item></div></div>
          <button class="modal-close-button" type="button" data-wbc-close aria-label="Close batch correction">×</button>
        </header>
        <div class="wbc-summary" aria-live="polite" aria-atomic="true">
          <div><span>Expected Quantity</span><strong data-wbc-qty></strong></div>
          <div><span>Total Entered</span><strong data-wbc-total></strong></div>
          <div data-wbc-balance><span></span><strong data-wbc-diff></strong></div>
        </div>
        <div class="erp-modal-body">
          <div data-wbc-rows></div>
          <button type="button" id="wbcAddBatch" class="btn btn-secondary" data-wbc-add>+ Add Batch</button>
          <label class="form-field wbc-reason"><span>Reason for Correction *</span>
            <textarea data-wbc-reason id="wbcReason" required rows="2" maxlength="1000" placeholder="Explain the change"></textarea>
          </label>
        </div>
        <div class="wbc-message" role="alert" data-wbc-error hidden></div>
        <footer class="erp-modal-footer">
          <div class="modal-footer-actions">
            <button id="wbcCancel" class="btn btn-secondary" type="button" data-wbc-close>Cancel</button>
            <button id="wbcSave" class="btn btn-primary" type="button" data-wbc-save disabled>Save Correction</button>
          </div>
        </footer>
      </div>`;
    const get = q => panel.querySelector(q);
    const list = get('[data-wbc-rows]'), submit = get('[data-wbc-save]'), reason = get('[data-wbc-reason]');
    const add = get('[data-wbc-add]'), error = get('[data-wbc-error]'), balance = get('[data-wbc-balance]');
    const show = message => { error.textContent = message; error.hidden = !message; };
    let busy = false, stale = false, next = 0;
    get('[data-wbc-item]').textContent = [line.item_code, line.item_name, batch.batch_number].filter(Boolean).join(' · ');
    get('[data-wbc-qty]').textContent = format(expected)+' '+unit;

    function row(initial) {
      const key = 'wbcRow'+(++next);
      const block = document.createElement('div');
      block.className = 'wbc-batch'; block.id = key;
      block.innerHTML = `
        <div class="wbc-rowhead"><strong></strong>${initial ? '' : '<button type="button" data-wbc-remove>Remove</button>'}</div>
        <label class="detail-field"><span>Batch Number *</span><input data-wbc-batch id="${key}Number" type="text" maxlength="128" autocomplete="off" required></label>
        <label class="detail-field"><span>Quantity *</span><input data-wbc-expected data-wbc-quantity id="${key}Qty" inputmode="numeric" type="text" pattern="[0-9]+" maxlength="19" autocomplete="off" required></label>
        <label class="detail-field"><span>MFG Date *</span><input data-wbc-mfg id="${key}Mfg" type="date" required></label>
        <label class="detail-field"><span>EXP Date *</span><input data-wbc-exp id="${key}Exp" type="date" required></label>`;
      const [name, qty, mfg, exp] = block.querySelectorAll('input');
      if (initial) {
        name.value = batch.batch_number;
        qty.value = batch.qty;
        mfg.value = batch.mfg_date;
        exp.value = batch.exp_date;
      } else {
        const remove = block.querySelector('[data-wbc-remove]');
        remove.id = key+'Remove';
        remove.onclick = () => {
          if (busy) return;
          block.remove();
          validate();
          add.focus({preventScroll:true});
        };
      }
      list.append(block);
      validate();
      if (!initial) {
        name.focus({preventScroll:true});
        block.scrollIntoView({block:'nearest'});
      }
    }

    function validate() {
      const today = window.ApexBusinessDates.today(), seen = new Set(), rows = [];
      let total = 0n, problem = '', complete = true;
      for (const [index, el] of Array.from(list.children).entries()) {
        const field = k => el.querySelector('[data-wbc-'+k+']');
        const number = field('batch').value.trim(), qty = field('quantity').value.trim();
        const mfg = field('mfg').value, exp = field('exp').value;
        const previous = !incoming && index === 0;
        const n = /^[0-9]{1,19}$/.test(qty) ? BigInt(qty) : 0n;
        const key = JSON.stringify([number, mfg, exp]);
        el.querySelector('strong').textContent = 'Batch '+(index+1);
        total += n;
        if (!number || !qty || !mfg || !exp || !field('mfg').validity.valid || !field('exp').validity.valid) complete = false;
        let issue = '';
        if (/[\x00-\x1f\x7f]/.test(number)) issue = 'Enter a single-line batch number.';
        else if (qty && (!n || n > maximum)) issue = 'Enter a positive whole quantity.';
        else if (mfg && mfg >= today && !(previous && mfg === batch.mfg_date)) issue = 'MFG must be earlier than today.';
        else if (exp && exp <= today && !(previous && exp === batch.exp_date)) issue = 'EXP must be later than today.';
        else if (mfg && exp && mfg >= exp) issue = 'EXP must follow MFG.';
        else if (number && mfg && exp && seen.has(key)) issue = 'Combine duplicate batch rows.';
        if (issue && !problem) problem = 'Batch '+(index+1)+' — '+issue;
        seen.add(key);
        rows.push({batch_number:number, qty, mfg_date:mfg, exp_date:exp});
      }
      const delta = expected-total;
      get('[data-wbc-total]').textContent = format(total)+' '+unit;
      balance.dataset.state = delta < 0n ? 'excess' : delta > 0n ? 'remaining' : 'matched';
      balance.querySelector('span').textContent = delta < 0n ? 'Excess' : 'Remaining';
      get('[data-wbc-diff]').textContent = format(delta < 0n ? -delta : delta)+' '+unit;
      add.disabled = busy || rows.length >= limit;
      const changed = rows.length > 1 || ['batch_number','mfg_date','exp_date'].some(k => rows[0][k] !== batch[k]);
      submit.disabled = busy || stale || !complete || !!problem || !!delta || !reason.value.trim() || !changed;
      if (!stale && !busy) show(problem);
      return rows;
    }
    function close() {
      if (busy) return;
      setModal(panel, false);
      panel.remove();
      if (trigger?.isConnected) trigger.focus({preventScroll:true});
    }
    panel.addEventListener('input', validate);
    panel.addEventListener('change', validate);
    panel.addEventListener('keydown', event => {
      if (event.key === 'Escape' && !document.querySelector('apex-date-picker')) {
        event.preventDefault(); event.stopPropagation(); close();
      }
      if (event.key !== 'Tab') return;
      const focusable = Array.from(panel.querySelectorAll('input,textarea,button,apex-date-field')).filter(el =>
        el.getClientRects().length && !el.disabled && (el.tabIndex >= 0 || el.shadowRoot));
      const first = focusable[0], last = focusable[focusable.length-1];
      if (event.shiftKey && event.target === first) { event.preventDefault(); last?.focus(); }
      if (!event.shiftKey && event.target === last) { event.preventDefault(); first?.focus(); }
    });
    panel.querySelectorAll('[data-wbc-close]').forEach(el => el.onclick = close);
    add.onclick = () => { if (!busy && list.childElementCount < limit) row(false); };
    submit.onclick = async () => {
      if (busy) return;
      const batches = validate();
      if (submit.disabled) return;
      busy = true;
      panel.setAttribute('aria-busy','true');
      get('.erp-modal-body').inert = true;
      submit.disabled = true; submit.textContent = 'Saving…';
      try {
        await save({batches, reason:reason.value.trim()});
        busy = false;
        close();
      } catch (e) {
        stale = !!e.data?.manifest_conflict || e.status === 409;
        busy = false;
        panel.removeAttribute('aria-busy');
        get('.erp-modal-body').inert = false;
        submit.textContent = 'Save Correction';
        validate();
        show(e.message || 'Unable to verify this correction. Reopen the receipt to check its current batches.');
      }
    };
    document.body.append(panel);
    row(true);
    setModal(panel, true);
    get('[data-wbc-batch]').focus({preventScroll:true});
  }

  function update({linesBox, placements, render, refresh, selected, lines}) {
    // A corrected batch must have its own reviewed outcomes. Preserve all other drafts by permanent ID.
    const drafts = new Map(), wrap = linesBox.closest('.table-wrap');
    const top = wrap?.scrollTop, left = wrap?.scrollLeft;
    for (const row of linesBox.querySelectorAll('.wr-physical-line')) {
      const id = row.dataset.batchId;
      if (id === String(selected) || row.dataset.canReceive !== '1') continue;
      drafts.set(id, {line:row.dataset.lineId, expected:row.dataset.expected,
        values:['good','damage','missing'].map(part => row.querySelector('.wr-line-'+part).value),
        reason:row.nextElementSibling?.querySelector('.wr-line-reason')?.value || ''});
    }
    placements.delete(String(selected));
    render(lines.filter(line => line.can_receive && Number(line.remaining_qty)>0));
    const kept = new Set();
    for (const row of linesBox.querySelectorAll('.wr-physical-line')) {
      const id = row.dataset.batchId, prior = drafts.get(id);
      if (!prior || row.dataset.canReceive !== '1' || row.dataset.expected !== prior.expected || row.dataset.lineId !== prior.line) continue;
      kept.add(id);
      ['good','damage','missing'].forEach((part,i) => {row.querySelector('.wr-line-'+part).value = prior.values[i];});
      row.nextElementSibling.querySelector('.wr-line-reason').value = prior.reason;
    }
    for (const id of placements.keys()) if (!kept.has(id)) placements.delete(id);
    refresh();
    if (wrap) {wrap.scrollTop = top; wrap.scrollLeft = left;}
  }
  window.ApexReceiptSplit = {open, update};
})();

