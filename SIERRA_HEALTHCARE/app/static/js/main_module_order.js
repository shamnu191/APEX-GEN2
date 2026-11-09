(() => {
 const list=document.getElementById('apexMainOrderList'),form=document.getElementById('apexMainOrderForm'),inputs=document.getElementById('apexMainOrderInputs');if(!list||!form||!inputs)return;
 const all=()=>Array.from(list.querySelectorAll('[data-main-order-key]'));
 const update=()=>{const rows=all();rows.forEach((row,i)=>{const up=row.querySelector('[data-main-up]'),down=row.querySelector('[data-main-down]');if(up)up.disabled=i===0;if(down)down.disabled=i===rows.length-1;});};
 list.addEventListener('click',e=>{const button=e.target.closest('[data-main-up],[data-main-down]');if(!button)return;const row=button.closest('[data-main-order-key]');const rows=all(),i=rows.indexOf(row);if(button.matches('[data-main-up]')&&i>0)list.insertBefore(row,rows[i-1]);if(button.matches('[data-main-down]')&&i<rows.length-1)rows[i+1].after(row);update();});
 let dragged=null;list.addEventListener('dragstart',e=>{dragged=e.target.closest('[data-main-order-key]');if(!dragged)return;dragged.classList.add('is-dragging');e.dataTransfer.effectAllowed='move';e.dataTransfer.setData('text/plain',dragged.dataset.mainOrderKey);});
 list.addEventListener('dragover',e=>{const target=e.target.closest('[data-main-order-key]');if(!dragged||!target||dragged===target)return;e.preventDefault();const rect=target.getBoundingClientRect();if(e.clientY<rect.top+rect.height/2)list.insertBefore(dragged,target);else target.after(dragged);update();});
 list.addEventListener('drop',e=>{if(dragged)e.preventDefault()});list.addEventListener('dragend',()=>{dragged?.classList.remove('is-dragging');dragged=null;update()});
 form.addEventListener('submit',()=>{inputs.replaceChildren();all().forEach(row=>{const el=document.createElement('input');el.type='hidden';el.name='ordered_main_keys';el.value=row.dataset.mainOrderKey;inputs.append(el);});});update();
})();
