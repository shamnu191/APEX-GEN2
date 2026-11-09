(() => {
  const list = document.getElementById('moduleControlSortList');
  const form = document.getElementById('moduleControlSaveOrder');
  const inputs = document.getElementById('moduleControlOrderInputs');
  if (!list || !form || !inputs) return;
  const rows = () => Array.from(list.querySelectorAll('[data-sort-key]:not([draggable="false"])'));
  const sortable = () => rows().filter(row => row.draggable);
  const update = () => {
    Array.from(list.querySelectorAll('[data-sort-key]')).forEach((row, i) => {
      const number = row.querySelector('.module-control-number');
      if (number) number.textContent = String(i+1);
    });
    sortable().forEach((row,i,all) => {
      const up=row.querySelector('[data-sort-up]');const down=row.querySelector('[data-sort-down]');
      if(up)up.disabled=i===0;if(down)down.disabled=i===all.length-1;
    });
  };
  list.addEventListener('click',event => {
    const button=event.target.closest('[data-sort-up],[data-sort-down]');
    if(!button)return;
    const row=button.closest('[data-sort-key]');const all=sortable();const i=all.indexOf(row);
    if(i<0)return;
    if(button.hasAttribute('data-sort-up')&&i>0)list.insertBefore(row,all[i-1]);
    else if(button.hasAttribute('data-sort-down')&&i<all.length-1)all[i+1].after(row);
    update();
  });
  let dragged=null;
  list.addEventListener('dragstart',event=>{
    const row=event.target.closest('[data-sort-key]');if(!row||!row.draggable)return;
    dragged=row;row.classList.add('is-dragging');event.dataTransfer.effectAllowed='move';event.dataTransfer.setData('text/plain',row.dataset.sortKey);
  });
  list.addEventListener('dragover',event=>{
    if(!dragged)return;const target=event.target.closest('[data-sort-key]');
    if(!target||target===dragged||!target.draggable)return;event.preventDefault();
    const rect=target.getBoundingClientRect();if(event.clientY<rect.top+rect.height/2)list.insertBefore(dragged,target);else target.after(dragged);
    update();
  });
  list.addEventListener('drop',event=>{if(dragged)event.preventDefault()});
  list.addEventListener('dragend',()=>{dragged?.classList.remove('is-dragging');dragged=null;update()});
  form.addEventListener('submit',()=>{
    inputs.replaceChildren();
    sortable().forEach(row=>{const hidden=document.createElement('input');hidden.type='hidden';hidden.name='ordered_keys';hidden.value=row.dataset.sortKey;inputs.appendChild(hidden)});
  });
  update();
})();
