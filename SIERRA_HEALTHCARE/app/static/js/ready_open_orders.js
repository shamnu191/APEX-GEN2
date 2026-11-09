(() => {
  'use strict';
  const link = document.getElementById('readyStageFromView');
  if (!link) return;
  const showFor = button => {
    const url = button?.dataset.readyStageUrl;
    link.hidden = !url;
    link.href = url || '#';
  };
  document.addEventListener('click', event => {
    const button = event.target.closest('.po-details-trigger[data-open-order-operational]');
    if (!button) return;
    showFor(button);
  });
  // The existing PO view can open automatically before deferred extension
  // scripts finish. Resolve that authorized row on initialization as well.
  const openId = new URLSearchParams(location.search).get('open');
  if (openId) showFor(document.querySelector(`[data-po-row="${CSS.escape(openId)}"] .po-details-trigger[data-open-order-operational]`));
})();
