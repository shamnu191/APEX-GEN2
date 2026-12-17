(() => {
  'use strict';
  const root = document.getElementById('ff');
  if (!root || root.dataset.shippingNav) return;
  root.dataset.shippingNav = '1';
  let busy = false;
  async function navigate(url) {
    if (busy || !window.ApexLifeFlow) return;
    if (window.ApexDispatchUI && !window.ApexDispatchUI.beforeNavigate(url)) return;
    if (root.querySelector('#ship-picks input[data-free]') &&
        [...root.querySelectorAll('#ship-picks input[data-free]')].some(input => input.value && input.value !== '0') &&
        !(await window.erpDiscard(root.dir === 'rtl' ? 'ترك الكميات غير المحفوظة؟' : 'Leave unsaved dispatch quantities?'))) return;
    busy = true;
    try { await window.ApexLifeFlow.navigate(url); } finally { busy = false; }
  }
  root.addEventListener('click', event => {
    const link = event.target.closest('a[data-shipping-nav],#ff-watch .ff-pager a');
    if (!link || !window.ApexLifeFlow || event.defaultPrevented || event.ctrlKey || event.metaKey || event.shiftKey || event.button) return;
    const url = new URL(link.href, location.href);
    if (url.origin !== location.origin || url.pathname !== location.pathname) return;
    event.preventDefault(); navigate(url.href);
  });
  root.addEventListener('submit', event => {
    const form = event.target;
    if (event.defaultPrevented || !window.ApexLifeFlow || form.method.toUpperCase() !== 'GET' ||
        !form.matches('#ship-filter,#dispatch-request-filter,#dispatched-filter,[data-shipping-nav],#ff-watch .ff-pager form')) return;
    event.preventDefault();
    const url = new URL(location.pathname, location.href);
    url.search = new URLSearchParams(new FormData(form)).toString();
    navigate(url.href);
  });
})();
