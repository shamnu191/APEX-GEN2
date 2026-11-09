(() => {
  'use strict';
  const form = document.getElementById('notificationPreferenceForm');
  if (!form) return;

  const refreshRow = (row) => {
    const system = row.querySelector('input[data-notification-channel="system"]');
    const email = row.querySelector('input[data-notification-channel="email"]');
    const summary = row.querySelector('td:first-child small');
    if (!system || !email || !summary) return;
    summary.textContent = system.checked && email.checked ? 'In-app + email'
      : system.checked ? 'In-app only'
      : email.checked ? 'Email only'
      : 'No workflow notifications';
  };

  form.querySelectorAll('[data-notification-preference-row]').forEach((row) => {
    row.querySelectorAll('input[type="checkbox"]').forEach((input) => {
      input.addEventListener('change', () => refreshRow(row));
    });
  });

  form.querySelectorAll('[data-notification-bulk]').forEach((button) => {
    button.addEventListener('click', () => {
      const channel = button.dataset.notificationBulk;
      const enabled = button.dataset.enabled === '1';
      form.querySelectorAll(`input[data-notification-channel="${channel}"]`).forEach((input) => {
        input.checked = enabled;
        const row = input.closest('[data-notification-preference-row]');
        if (row) refreshRow(row);
      });
    });
  });
})();
