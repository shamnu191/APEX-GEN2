(() => {
  const wrap = document.getElementById('apexNavEditWrap');
  if (!wrap) return;
  const form = document.getElementById('apexNavEditForm');
  const action = document.getElementById('apexNavAction');
  const key = document.getElementById('apexNavKey');
  const heading = document.getElementById('apexNavModalHeading');
  const nameField = document.getElementById('apexNavNameField');
  const parentField = document.getElementById('apexNavParentField');
  const name = document.getElementById('apexNavDisplayName');
  const parent = document.getElementById('apexNavParentKey');
  const readonly = document.getElementById('apexNavReadonlyKey');
  let previousFocus = null;
  const close = () => { wrap.hidden = true; document.body.classList.remove('apex-nav-dialog-open'); previousFocus?.focus(); };
  document.querySelectorAll('[data-nav-edit]').forEach(button => button.addEventListener('click', () => {
    previousFocus = button;
    action.value = button.dataset.action;
    key.value = button.dataset.key;
    readonly.textContent = key.value;
    const move = action.value === 'move_child';
    nameField.hidden = move;
    parentField.hidden = !move;
    name.disabled = move;
    parent.disabled = !move;
    if (move) parent.value = form.querySelector('input[name="selected_module"]').value;
    name.value = button.dataset.name || '';
    heading.textContent = move ? 'Move submodule' : 'Rename module';
    wrap.hidden = false; document.body.classList.add('apex-nav-dialog-open');
    (move ? parent : name).focus();
  }));
  wrap.querySelectorAll('[data-nav-close]').forEach(button => button.addEventListener('click', close));
  document.addEventListener('keydown', e => { if (!wrap.hidden && e.key === 'Escape') close(); });
  form.addEventListener('submit', e => {
    if (action.value !== 'move_child' && (!name.value.trim() || name.value.trim().length > 80)) { e.preventDefault(); name.focus(); }
    else form.querySelector('button[type="submit"]').disabled = true;
  });
})();
