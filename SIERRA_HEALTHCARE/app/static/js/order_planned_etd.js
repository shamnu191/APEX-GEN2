/* Order-level ETD only. Reuses the ERP modal/CSRF/request helpers. */
(() => {
  'use strict';
  const modal = document.getElementById('orderPlannedEtdModal');
  const button = document.getElementById('editOrderPlannedEtd');
  const form = document.getElementById('orderPlannedEtdForm');
  if (!modal || !button || !form || !window.erpPhase4) return;
  const {fetchJson, setModal, toast} = window.erpPhase4;
  const input = document.getElementById('orderPlannedEtdInput');
  const reason = document.getElementById('orderPlannedEtdReason');
  const error = document.getElementById('orderPlannedEtdError');
  const save = document.getElementById('saveOrderPlannedEtd');
  let bound = null;
  let saving = false;
  const display = data => data.order_etd_display || data.planned_etd_display || '—';

  window.ApexOrderEtd = {
    bind(record, valueId) {
      bound = {record, valueId, id: String(record.id_exact ?? record.po_id_exact ?? record.id ?? record.po_id ?? '')};
      button.hidden = !(record.can_edit_planned_etd && record.planned_etd_update_url);
      const actions = document.getElementById('orderPlannedEtdActions');
      if (actions) actions.hidden = button.hidden;
    }
  };
  button.addEventListener('click', () => {
    if (saving || !bound || button.hidden) return;
    input.value = bound.record.planned_etd || '';
    reason.value = '';
    error.hidden = true;
    document.getElementById('orderPlannedEtdRef').textContent = bound.record.po_ref || '—';
    document.getElementById('orderPlannedEtdSource').textContent =
      `Currently displayed: ${display(bound.record)} · ${bound.record.order_etd_source_label || 'Order-level Planned ETD'}`;
    setModal(modal, true);
    input.focus();
  });
  modal.querySelectorAll('[data-order-etd-close]').forEach(el => el.addEventListener('click', () => {
    if (!saving) setModal(modal, false);
  }));
  form.addEventListener('submit', async event => {
    event.preventDefault();
    if (saving || !bound || button.hidden || !form.reportValidity()) return;
    if (!reason.value.trim()) {
      error.textContent = 'A reason for changing Planned ETD is required.';
      error.hidden = false;
      reason.focus();
      return;
    }
    const target = bound;
    saving = true;
    save.disabled = true;
    error.hidden = true;
    try {
      const result = await fetchJson(target.record.planned_etd_update_url, {
        method: 'POST', headers: {'Content-Type': 'application/json'},
        body: JSON.stringify({planned_etd: input.value || null,
          expected_planned_etd: target.record.planned_etd || null, remarks: reason.value.trim()})
      });
      Object.assign(target.record, result);
      if (bound === target) {
        window.apexFactoryPoDocuments?.render(target.record);
        const value = document.getElementById(target.valueId);
        if (value) {
          value.textContent = display(result);
          value.title = result.order_etd_source_label || 'Order-level Planned ETD';
        }
        button.hidden = !(result.can_edit_planned_etd && result.planned_etd_update_url);
      }
      document.querySelectorAll(`[data-order-etd-cell="${CSS.escape(target.id)}"]`).forEach(cell => {
        cell.textContent = display(result);
        cell.title = result.order_etd_source_label || 'Order-level Planned ETD';
      });
      setModal(modal, false);
      toast(result.message || 'Order-level Planned ETD saved.');
      document.dispatchEvent(new CustomEvent('apex:procurement-etd-saved',{detail:{id:target.id}}));
    } catch (err) {
      error.textContent = err.message || 'Planned ETD was not saved.';
      error.hidden = false;
    } finally {
      saving = false;
      save.disabled = false;
    }
  });
})();
