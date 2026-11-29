// APEX Gen2 — shared viewport-level modal presentation controller.
// UI-only: preserves each module's existing modal forms/actions/business logic.
(() => {
  'use strict';

  const MODAL_SELECTOR = '.erp-modal';
  const OPEN_CLASS = 'open';
  const BASE_Z = 1000;
  const STEP_Z = 20;
  let sequence = 0;
  let lockedScrollY = 0;
  let bodyLocked = false;

  const allModals = () => Array.from(document.querySelectorAll(MODAL_SELECTOR));
  const openModals = () => allModals().filter((modal) => modal.classList.contains(OPEN_CLASS));

  const mountAtViewportRoot = (modal) => {
    if (!(modal instanceof HTMLElement) || modal.parentElement === document.body) return;
    document.body.appendChild(modal);
    modal.dataset.viewportMounted = 'true';
  };

  const lockBody = () => {
    if (bodyLocked) return;
    lockedScrollY = window.scrollY || window.pageYOffset || 0;
    const scrollbarWidth = Math.max(0, window.innerWidth - document.documentElement.clientWidth);
    document.documentElement.style.setProperty('--erp-modal-scrollbar-compensation', `${scrollbarWidth}px`);
    document.body.style.setProperty('--erp-modal-scroll-y', `${lockedScrollY}px`);
    document.body.classList.add('modal-open');
    bodyLocked = true;
  };

  const unlockBody = () => {
    if (!bodyLocked) {
      document.body.classList.remove('modal-open');
      return;
    }
    document.body.classList.remove('modal-open');
    document.documentElement.style.removeProperty('--erp-modal-scrollbar-compensation');
    document.body.style.removeProperty('--erp-modal-scroll-y');
    bodyLocked = false;
    window.scrollTo({ top: lockedScrollY, left: 0, behavior: 'auto' });
  };

  const sync = () => {
    const opened = openModals();
    if (opened.length) lockBody();
    else unlockBody();

    // Opening order, not template location, decides nested-modal stacking.
    opened
      .sort((a, b) => Number(a.dataset.modalOpenSequence || 0) - Number(b.dataset.modalOpenSequence || 0))
      .forEach((modal, index) => {
        modal.style.zIndex = String(BASE_Z + (index * STEP_Z));
        modal.dataset.modalStackIndex = String(index);
      });
  };

  const register = (modal) => {
    if (!(modal instanceof HTMLElement) || modal.dataset.apexModalRegistered === 'true') return;
    modal.dataset.apexModalRegistered = 'true';
    mountAtViewportRoot(modal);

    const observer = new MutationObserver(() => {
      if (modal.classList.contains(OPEN_CLASS) && !modal.dataset.modalOpenSequence) {
        sequence += 1;
        modal.dataset.modalOpenSequence = String(sequence);
      }
      if (!modal.classList.contains(OPEN_CLASS)) {
        delete modal.dataset.modalOpenSequence;
        modal.style.removeProperty('z-index');
        delete modal.dataset.modalStackIndex;
      }
      sync();
    });
    observer.observe(modal, { attributes: true, attributeFilter: ['class', 'aria-hidden'] });

    if (modal.classList.contains(OPEN_CLASS)) {
      sequence += 1;
      modal.dataset.modalOpenSequence = String(sequence);
    }
  };

  const discover = (root = document) => {
    if (root instanceof HTMLElement && root.matches(MODAL_SELECTOR)) register(root);
    root.querySelectorAll?.(MODAL_SELECTOR).forEach(register);
    sync();
  };

  const init = () => {
    discover(document);
    const observer = new MutationObserver((records) => {
      records.forEach((record) => record.addedNodes.forEach((node) => {
        if (node instanceof HTMLElement) discover(node);
      }));
      // A modal removed by an AJAX refresh must release the same body lock.
      sync();
    });
    observer.observe(document.body, { childList: true, subtree: true });
    window.addEventListener('pageshow', sync);
  };

  if (document.readyState === 'loading') document.addEventListener('DOMContentLoaded', init, { once: true });
  else init();

  window.apexModalSystem = Object.freeze({ sync, discover });
})();
