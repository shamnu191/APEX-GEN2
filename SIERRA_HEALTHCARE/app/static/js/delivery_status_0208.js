/* Apply authoritative server presentation after a committed delivery action.
 * No lifecycle inference, approval checks or stock calculations belong here. */
(() => {
  'use strict';
  if (window.ApexDeliveryStatus0208) return;
  const approvedClass = /^status-delivery-(?:neutral|amber|blue|cyan|orange|teal|indigo|green|red|coral)$/;
  const presentation = (payload, fallbackLabel='Status unavailable') => {
    const state = payload?.lifecycle || payload || {};
    return {
      code: String(state.code || payload?.status || ''),
      label: String(state.label || payload?.status_label || fallbackLabel),
      css_class: approvedClass.test(String(state.css_class || '')) ? state.css_class : 'status-delivery-neutral',
    };
  };
  const apply = (node, payload, fallbackLabel) => {
    const state = presentation(payload, fallbackLabel);
    if (!node) return state;
    for (const name of [...node.classList]) {
      if (/^status-(?:delivery-|tone-)/.test(name) || /^is-(?:pending|delivered|returned|partially-returned|cancelled)$/.test(name)
          || ['active','warning','inactive','success','danger','neutral','error'].includes(name)) node.classList.remove(name);
    }
    node.classList.add('status-delivery-badge', state.css_class);
    node.textContent = state.label;
    node.title = state.label;
    node.dataset.deliveryStatusCode = state.code;
    window.ApexCompactStatus?.set(node, state.label);
    return state;
  };
  window.ApexDeliveryStatus0208 = Object.freeze({presentation, apply});
})();
