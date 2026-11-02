/* Reuse the canonical PO composer inside the existing modal presentation. */
(() => {
  'use strict';
  const dialog=document.createElement('div');dialog.className='erp-modal';dialog.id='poEmailDialog';dialog.setAttribute('aria-hidden','true');dialog.setAttribute('role','dialog');dialog.setAttribute('aria-modal','true');dialog.setAttribute('aria-label','PO Email');
  dialog.innerHTML='<div class="erp-modal-backdrop" data-po-email-close></div><div class="erp-modal-card phase4-wide-modal" style="width:min(1100px,96vw);height:min(850px,92vh)"><header class="erp-modal-header"><h2>PO Email</h2><button class="modal-close-button" type="button" data-po-email-close aria-label="Close PO Email">×</button></header><iframe title="Purchase Order email preparation" style="display:block;border:0;flex:1;width:100%;min-height:0;background:transparent"></iframe></div>';
  document.body.append(dialog);const frame=dialog.querySelector('iframe');let previousFocus=null;
  function close(){dialog.classList.remove('open');dialog.setAttribute('aria-hidden','true');frame.removeAttribute('src');document.body.classList.toggle('modal-open',Boolean(document.querySelector('.erp-modal.open')));previousFocus?.focus();}
  dialog.querySelectorAll('[data-po-email-close]').forEach(button=>button.addEventListener('click',close));
  window.ApexPoEmailDialog={open:address=>{const url=new URL(address,location.origin);if(url.origin!==location.origin)return;url.searchParams.set('embedded','1');previousFocus=document.activeElement;frame.src=url.href;dialog.classList.add('open');dialog.setAttribute('aria-hidden','false');document.body.classList.add('modal-open');dialog.querySelector('.modal-close-button').focus();}};
  window.addEventListener('message',event=>{if(event.origin!==location.origin||event.source!==frame.contentWindow)return;if(event.data?.type==='apex-po-email-close')close();if(event.data?.type==='apex-po-email-complete'){close();location.reload();}});
  document.addEventListener('keydown',event=>{if(event.key==='Escape'&&dialog.classList.contains('open')){event.preventDefault();event.stopPropagation();close();}});
})();
