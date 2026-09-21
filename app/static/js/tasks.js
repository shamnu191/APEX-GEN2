(() => {
  'use strict';

  const search = document.getElementById('taskAssigneeSearch');
  const hidden = document.getElementById('taskAssigneeId');
  const results = document.getElementById('taskAssigneeResults');
  const selected = document.getElementById('taskAssigneeSelected');
  const reassignForm = document.querySelector('.task-reassign-form');
  const currentAssigneeText = selected ? selected.textContent : '';

  if (search && hidden && results) {
    let timer = null;
    let controller = null;
    const close = () => { results.hidden = true; results.innerHTML = ''; };
    const choose = (row) => {
      hidden.value = String(row.id);
      search.value = row.display_name || row.username;
      search.setCustomValidity('');
      if (selected) selected.textContent = `${row.display_name || row.username}${row.email ? ` · ${row.email}` : ''}`;
      close();
    };
    search.addEventListener('input', () => {
      hidden.value = '';
      search.setCustomValidity('');
      if (selected) selected.textContent = currentAssigneeText || 'No User selected';
      clearTimeout(timer);
      const q = search.value.trim();
      if (!q) { close(); return; }
      timer = setTimeout(async () => {
        if (controller) controller.abort();
        controller = new AbortController();
        try {
          const response = await fetch(`/tasks/users/lookup?q=${encodeURIComponent(q)}`, {credentials:'same-origin', signal:controller.signal});
          const data = await response.json();
          results.innerHTML = '';
          (data.results || []).forEach((row) => {
            const button = document.createElement('button');
            button.type = 'button';
            button.className = 'task-user-option';
            button.innerHTML = `<strong>${escapeHtml(row.display_name || row.username)}</strong><span>${escapeHtml(row.email || row.username)}</span>`;
            button.addEventListener('click', () => choose(row));
            results.appendChild(button);
          });
          results.hidden = results.children.length === 0;
        } catch (error) {
          if (error.name !== 'AbortError') close();
        }
      }, 250);
    });
    document.addEventListener('click', (event) => { if (!results.contains(event.target) && event.target !== search) close(); });

    if (reassignForm) {
      let confirming = false;
      const submitButton = reassignForm.querySelector('button[type="submit"]');
      const resetButton = reassignForm.querySelector('button[type="reset"]');
      const originalSubmitText = submitButton ? submitButton.textContent : 'Confirm Reassignment';
      const resetSubmitState = () => {
        confirming = false;
        if (submitButton) { submitButton.disabled = false; submitButton.textContent = originalSubmitText; }
        if (resetButton) resetButton.disabled = false;
      };
      reassignForm.addEventListener('reset', () => {
        window.setTimeout(() => {
          hidden.value = '';
          search.value = '';
          search.setCustomValidity('');
          if (selected) selected.textContent = currentAssigneeText || 'No User selected';
          close();
          resetSubmitState();
        }, 0);
      });
      reassignForm.addEventListener('submit', async (event) => {
        event.preventDefault();
        if (confirming) return;
        if (!hidden.value) {
          search.setCustomValidity('Select an active ERP User.');
          search.reportValidity();
          return;
        }
        search.setCustomValidity('');
        if (!reassignForm.checkValidity()) {
          reassignForm.reportValidity();
          return;
        }
        if (typeof window.erpConfirm !== 'function') {
          search.setCustomValidity('Confirmation dialog is unavailable. Refresh the page and try again.');
          search.reportValidity();
          return;
        }
        confirming = true;
        if (submitButton) submitButton.disabled = true;
        if (resetButton) resetButton.disabled = true;
        try {
          const label = search.value.trim() || `User ID ${hidden.value}`;
          const confirmed = await window.erpConfirm({
            title: 'Confirm Reassignment',
            message: `Reassign this Task to ${label}?`,
            detail: 'The existing Task, conversation, and history will remain intact.',
            confirmText: 'Confirm Reassignment',
            cancelText: 'Cancel',
          });
          if (!confirmed) {
            resetSubmitState();
            return;
          }
          if (submitButton) submitButton.textContent = 'Reassigning...';
          // Native submit bypasses this submit handler after the custom confirmation.
          HTMLFormElement.prototype.submit.call(reassignForm);
        } catch (error) {
          resetSubmitState();
          throw error;
        }
      });
      window.addEventListener('pageshow', resetSubmitState);
    }
  }

  const replyForm = document.querySelector('.task-reply-form');
  if (replyForm) {
    const submitButton = replyForm.querySelector('button[type="submit"]');
    const originalText = submitButton ? submitButton.textContent : 'Send Reply';
    let submitting = false;
    const resetReplyState = () => {
      submitting = false;
      if (submitButton) { submitButton.disabled = false; submitButton.textContent = originalText; }
    };
    replyForm.addEventListener('submit', (event) => {
      if (submitting) {
        event.preventDefault();
        return;
      }
      if (!replyForm.checkValidity()) return;
      submitting = true;
      if (submitButton) {
        submitButton.disabled = true;
        submitButton.textContent = 'Sending...';
      }
    });
    window.addEventListener('pageshow', resetReplyState);
  }

  function escapeHtml(value) { const div=document.createElement('div'); div.textContent=String(value ?? ''); return div.innerHTML; }


  document.querySelectorAll('[data-task-status-select]').forEach((select) => {
    const statusClasses = Array.from(select.options).map((option) => option.dataset.statusClass).filter(Boolean);
    const syncStatusClass = () => {
      statusClasses.forEach((name) => select.classList.remove(name));
      const selected = select.options[select.selectedIndex];
      if (selected?.dataset.statusClass) select.classList.add(selected.dataset.statusClass);
    };
    select.addEventListener('change', syncStatusClass);
    syncStatusClass();
  });
})();
