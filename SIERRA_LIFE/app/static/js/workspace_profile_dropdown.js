/* Presentation only: authorized destinations and the switch lifecycle stay canonical. */
(() => {
  'use strict';
  const dropdown = document.getElementById('workspaceProfileDropdown');
  const button = document.getElementById('workspaceProfileButton');
  const menu = document.getElementById('workspaceProfileMenu');
  if (!dropdown || !button || !menu || dropdown.dataset.initialized) return;
  dropdown.dataset.initialized = 'true';
  const dialog = document.getElementById('workspaceSwitchDialog');
  const chevron = button.querySelector('.workspace-profile-chevron');
  let selectedFromMenu = false;
  const options = () => [...menu.querySelectorAll('[data-workspace-switch]')]
    .filter(option => !option.hidden && !option.disabled);
  const close = (restoreFocus = false) => {
    if (!menu.hidden) menu.hidden = true;
    if (!button.disabled) button.setAttribute('aria-expanded', 'false');
    if (restoreFocus && !button.disabled) button.focus();
  };
  const open = (last = false) => {
    const available = options();
    if (!available.length || button.disabled) return;
    menu.hidden = false;
    button.setAttribute('aria-expanded', 'true');
    available[last ? available.length - 1 : 0].focus();
  };
  const syncAvailability = () => {
    const available = options().length > 0;
    const lostMenuFocus = !available && !menu.hidden &&
      (menu.contains(document.activeElement) || document.activeElement === document.body);
    if (!available) close(false);
    button.disabled = !available;
    if (chevron) chevron.hidden = !available;
    if (available) {
      button.setAttribute('aria-haspopup', 'menu');
      button.setAttribute('aria-controls', menu.id);
      button.setAttribute('aria-expanded', String(!menu.hidden));
    } else {
      button.removeAttribute('aria-haspopup');
      button.removeAttribute('aria-controls');
      button.removeAttribute('aria-expanded');
    }
    if (lostMenuFocus) document.getElementById('notificationBell')?.focus();
  };
  button.addEventListener('click', () => menu.hidden ? open() : close(true));
  button.addEventListener('keydown', event => {
    if (!['ArrowDown', 'ArrowUp'].includes(event.key)) return;
    event.preventDefault();
    open(event.key === 'ArrowUp');
  });
  menu.addEventListener('keydown', event => {
    const available = options();
    if (event.key === 'Tab') {
      // The menu is not an extra tab stop: continue from its controlling button.
      close(true);
      if (event.shiftKey) event.preventDefault();
      return;
    }
    if (!['ArrowDown', 'ArrowUp', 'Home', 'End'].includes(event.key) || !available.length) return;
    event.preventDefault();
    let index = available.indexOf(document.activeElement);
    if (event.key === 'Home') index = 0;
    else if (event.key === 'End') index = available.length - 1;
    else index = (index + (event.key === 'ArrowDown' ? 1 : -1) + available.length) % available.length;
    available[index].focus();
  });
  menu.addEventListener('click', event => {
    const option = event.target.closest('[data-workspace-switch]');
    if (!option || !menu.contains(option) || option.disabled || option.hidden) return;
    selectedFromMenu = true;
    close(false);
    // Do not intercept the existing delegated click in workspace_switch.js.
  });
  const outside = event => { if (!menu.hidden && !dropdown.contains(event.target)) close(false); };
  document.addEventListener('pointerdown', outside, true);
  document.addEventListener('click', outside, true);
  document.addEventListener('focusin', outside);
  document.addEventListener('keydown', event => {
    if (event.key !== 'Escape' || menu.hidden) return;
    event.preventDefault();
    close(true);
  });
  const restoreAfterSwitch = () => {
    if (!selectedFromMenu || window.ApexWorkspaceSwitch?.getState().phase !== 'idle') return;
    selectedFromMenu = false;
    if (!button.disabled) button.focus();
  };
  // Existing Cancel/Return restores its source option; that option is now hidden.
  dialog?.addEventListener('close', restoreAfterSwitch);
  window.addEventListener('apex:workspace-transition-return', restoreAfterSwitch);
  window.addEventListener('apex:workspace-transition-start', () => close(false));
  window.addEventListener('apex:workspace-access-revoked', () => close(false));
  window.addEventListener('pagehide', () => close(false));
  // notifications.js revokes destination options from fresh backend permissions.
  new MutationObserver(syncAvailability).observe(menu, {
    subtree: true, childList: true, attributes: true, attributeFilter: ['hidden', 'disabled']
  });
  syncAvailability();
})();
