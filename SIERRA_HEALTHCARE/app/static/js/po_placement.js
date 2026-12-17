(() => {
  'use strict';
  const placeButton = document.getElementById('placePoButton');
  const resendButton = document.getElementById('resendFactoryButton');
  if (!placeButton && !resendButton) return;
  const token = () => window.crypto?.randomUUID?.().replaceAll('-', '') || `factory${Date.now()}${Math.random().toString(36).slice(2)}`;
  const value = (id, text) => { const element = document.getElementById(id); if (element) element.textContent = text; };
  window.apexFactoryPoDocuments = {
    render(po) {
      const internal = !!po.internal_factory;
      const editor = document.getElementById('poReturnedEditButton');
      if (editor) { editor.hidden = !po.can_edit_returned_order; editor.href = po.returned_order_edit_url || '#'; }
      window.apexFactoryProposalReview?.render(po, document.getElementById('poFactoryProposalReview'));
      value('poDocumentHeading', internal ? 'Internal Factory Order / Documents' : 'PO Documents / Email');
      value('poDocumentHelp', internal
        ? (Number(po.issued_version) > 0 ? 'The issued PO and its PDF are available inside Factory.' : 'Place this PO to make the order and its PDF available inside Factory.')
        : 'Review the current PO PDF or prepare an email now or later');
      const email = document.getElementById('sendPoButton');
      if (email && internal) email.hidden = true;
      if (placeButton) { placeButton.dataset.internalFactory = internal ? '1' : '0'; placeButton.hidden = !(po.can_place && po.is_sierra_local); }
      const pdf = document.getElementById('issuedFactoryPdfButton');
      if (pdf) { pdf.hidden = !(internal && po.internal_pdf_url); pdf.href = po.internal_pdf_url || '#'; }
      if (resendButton) {
        resendButton.hidden = !(internal && po.can_resend_internal && document.getElementById('poDetailsModal')?.dataset.pageMode !== 'open');
        resendButton.dataset.url = po.internal_resend_url || '';
        resendButton.dataset.token = po.internal_resend_token || '';
        resendButton.dataset.reference = po.po_ref || '';
        resendButton.dataset.poId = po.id_exact || po.id || '';
        resendButton.dataset.requestKey = token();
      }
      const note = document.getElementById('factoryReviewNote');
      if (note) {
        note.hidden = !internal || Number(po.issued_version) <= 0;
        const review = po.factory_review || {};
        note.textContent = internal ? [
          review.needs_internal_resend ? `Changes await internal resend. Factory still has issued version ${po.issued_version}.` : `Issued document version ${po.issued_version}.`,
          review.remarks ? `Factory remarks: ${review.remarks}` : ''
        ].filter(Boolean).join(' ') : '';
      }
    }
  };
  async function submit(button, kind) {
    if (button.dataset.busy === '1' || !button.dataset.url) return;
    const resend = kind === 'resend';
    const approved = await window.erpConfirm({
      title: resend ? 'Resend to Factory' : 'Place Order',
      message: resend ? `Make the current corrected ${button.dataset.reference} and its PDF available to Factory?`
        : button.dataset.internalFactory === '1'
          ? `Place ${button.dataset.reference} internally with its current items and quantities? Its PO PDF will be attached automatically.`
          : `Place ${button.dataset.reference} with its current items and quantities?`,
      confirmText: resend ? 'Resend to Factory' : 'Place Order', cancelText: 'Cancel'
    });
    if (!approved) return;
    button.dataset.busy = '1'; button.disabled = true;
    const error = document.getElementById('poModalError') || document.getElementById('poSaveState');
    if (error) { error.textContent = ''; error.hidden = true; }
    try {
      const payload = {state_token: button.dataset.token};
      if (resend) payload.request_key = button.dataset.requestKey;
      const response = await fetch(button.dataset.url, {method: 'POST', credentials: 'same-origin',
        headers: {'Content-Type': 'application/json', 'X-CSRFToken': document.querySelector('meta[name="csrf-token"]')?.content || ''},
        body: JSON.stringify(payload)});
      const data = await response.json();
      if (!response.ok || data.ok === false) throw Error(data.message || 'Unable to complete this Purchase Order action.');
      const target = new URL(location.href);
      if (resend && button.dataset.poId) target.searchParams.set('open', button.dataset.poId);
      location.assign(target.href);
    } catch (exc) {
      if (error) { error.textContent = exc.message; error.hidden = false; }
      else (await window.erpAlert(exc.message));
    } finally { button.dataset.busy = '0'; button.disabled = false; }
  }
  placeButton?.addEventListener('click', () => submit(placeButton, 'place'));
  resendButton?.addEventListener('click', () => submit(resendButton, 'resend'));
})();
