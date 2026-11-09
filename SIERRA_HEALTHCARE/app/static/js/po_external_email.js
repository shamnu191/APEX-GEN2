/* Existing PO composer: explicit external preparation, handoff and confirmation. */
(() => {
  'use strict';
  const form = document.getElementById('poEmailForm');
  const create = document.getElementById('poEmailCreatedButton');
  const panel = document.getElementById('poExternalDraft');
  if (!form || !create || !panel) return;
  const errorBox = document.getElementById('poEmailSendError');
  const mark = document.getElementById('poExternalMarkSent');
  const checked = document.getElementById('poExternalSentCheck');
  const outcome = document.getElementById('poExternalOutcome');
  const copyText = document.getElementById('poExternalCopyText');
  const csrf = form.querySelector('[name="csrf_token"]')?.value || '';
  const embedded = Boolean(form.closest('[data-embedded="1"]') && window.parent !== window);
  let draft = null;
  let lastSignature = '';
  const handoff = method => draft && request(draft.handoff_url, { method: 'POST', headers: { 'Content-Type': 'application/json' }, body: JSON.stringify({ method }) }).catch(cause => { outcome.textContent = `Email is available, but the handoff log was not saved: ${cause.message}`; });
  const error = (message = '') => {
    const text = errorBox?.querySelector('span');
    if (text) text.textContent = message;
    if (errorBox) errorBox.hidden = !message;
  };
  async function request(url, options = {}) {
    const response = await fetch(url, { credentials: 'same-origin', ...options,
      headers: { Accept: 'application/json', 'X-CSRFToken': csrf, ...(options.headers || {}) }, erpSkipLoading: true });
    const data = await response.json().catch(() => ({}));
    if (!response.ok || data.ok === false) throw new Error(data.message || `Request failed (HTTP ${response.status}).`);
    return data;
  }
  function showDraft(value) {
    draft = value;
    panel.hidden = false;
    document.getElementById('poExternalDraftTitle').textContent = `Email Created · ${draft.email_ref} · Version ${draft.document_version}`;
    document.getElementById('poExternalDraftStatus').textContent = draft.status === 'EXTERNAL_SENT' ? 'External send confirmed by user' : 'Prepared · Not sent';
    document.getElementById('poExternalTo').textContent = draft.to;
    document.getElementById('poExternalCc').textContent = draft.cc || '—';
    document.getElementById('poExternalSubject').textContent = draft.subject;
    copyText.value = `To: ${draft.to}\nCC: ${draft.cc || ''}\nSubject: ${draft.subject}\n\n${draft.body}`;
    document.getElementById('poExternalPdf').href = draft.pdf_url;
    document.getElementById('poExternalEml').href = draft.eml_url;
    const mailto = document.getElementById('poExternalMailto');
    mailto.href = draft.mailto;
    mailto.hidden = draft.mailto.length > 8000;
    const current = String(draft.document_version) === form.dataset.documentVersion;
    const canMark = draft.status === 'PREPARED' && current && form.dataset.canPlace === '1';
    document.getElementById('poExternalConfirmSection').hidden = !canMark;
    checked.checked = false;
    mark.disabled = true;
    outcome.textContent = draft.status === 'EXTERNAL_SENT' ? 'Sending was confirmed by an authorized user. Recipient delivery is not independently verified.'
      : !current ? 'This is a historical draft. Prepare the current PO version before sending an amendment.'
        : form.dataset.canPlace !== '1' ? 'This document cannot be placed again from this page. Its prepared email and PDF remain available.'
          : 'After you send the email externally, explicitly confirm below to place this PO version.';
    panel.scrollIntoView({ block: 'nearest', behavior: 'smooth' });
  }
  create.addEventListener('click', async () => {
    if (create.disabled || !form.reportValidity()) return;
    document.getElementById('erpEmailCC')?.blur();
    if (document.getElementById('erpEmailCC')?.getAttribute('aria-invalid') === 'true') return;
    error();
    const body = new FormData(form);
    const signature = JSON.stringify(['subject', 'email_body', 'cc_recipients', 'loaded_state_token'].map(key => body.get(key)));
    if (lastSignature && signature !== lastSignature && window.crypto?.randomUUID) {
      form.querySelector('[name="external_request_key"]').value = window.crypto.randomUUID();
      body.set('external_request_key', form.querySelector('[name="external_request_key"]').value);
    }
    lastSignature = signature;
    create.disabled = true;
    const label = create.textContent;
    create.textContent = 'Preparing…';
    try { const data = await request(form.dataset.createUrl, { method: 'POST', body }); showDraft(data.draft); }
    catch (cause) { error(cause.message); }
    finally { create.disabled = false; create.textContent = label; }
  });
  document.querySelectorAll('[data-external-draft-url]').forEach(button => button.addEventListener('click', async () => {
    error(); button.disabled = true;
    try { const data = await request(button.dataset.externalDraftUrl); showDraft(data.draft); }
    catch (cause) { error(cause.message); }
    finally { button.disabled = false; }
  }));
  checked.addEventListener('change', () => { mark.disabled = !checked.checked; });
  mark.addEventListener('click', async () => {
    if (!draft || !checked.checked || mark.disabled) return;
    mark.disabled = true; error();
    try {
      const data = await request(draft.confirm_url, { method: 'POST', headers: { 'Content-Type': 'application/json' }, body: JSON.stringify({ confirmed_sent: true }) });
      form.dataset.canPlace = '0';
      showDraft(data.draft);
      outcome.textContent = data.message;
      const erpSend = document.getElementById('poEmailSendButton');
      if (erpSend) erpSend.disabled = true;
      if (embedded) window.parent.postMessage({ type: 'apex-po-email-complete', poRef: data.po_ref }, window.location.origin);
    } catch (cause) { error(cause.message); mark.disabled = !checked.checked; }
  });
  document.getElementById('poExternalCopy').addEventListener('click', async () => {
    if (!draft) return;
    try {
      if (navigator.clipboard?.writeText) await navigator.clipboard.writeText(copyText.value);
      else { copyText.focus(); copyText.select(); if (!document.execCommand('copy')) throw new Error('Select the prepared email text and copy it manually.'); }
      outcome.textContent = 'Prepared email copied. Attach the downloaded PO PDF when sending externally.';
      handoff('COPY');
    } catch (cause) { copyText.focus(); copyText.select(); outcome.textContent = cause.message || 'Select and copy the prepared email text manually.'; }
  });
  document.getElementById('poExternalEml').addEventListener('click', () => handoff('EML'));
  document.getElementById('poExternalMailto').addEventListener('click', () => handoff('MAILTO'));
  if (embedded) document.querySelectorAll('[data-email-back]').forEach(link => link.addEventListener('click', event => {
    event.preventDefault(); window.parent.postMessage({ type: 'apex-po-email-close' }, window.location.origin);
  }));
})();
