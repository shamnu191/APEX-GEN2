(() => {
  'use strict';
  const root = document.querySelector('[data-entry-list]');
  if (!root) return;
  const preview = document.getElementById('entryListPreview');
  const resize = () => {
    if (window.innerWidth <= 900) root.style.removeProperty('height');
    else root.style.height = `${Math.max(540, window.innerHeight - root.getBoundingClientRect().top - 16)}px`;
  };
  resize();
  window.addEventListener('resize', resize, {passive: true});
  let controller = null;
  let selected = null;
  const registerResults=()=>window.ApexResults?.register({
    active:()=>root.isConnected,host:root.querySelector('.entry-list-queue'),
    prepare(doc,options={}) {
      const next=doc.getElementById('inventoryEntryList');
      const fresh=next?.querySelector('#entryListQueue');
      if(!fresh)throw Error('Entry results could not be read. Your current list is unchanged.');
      return()=>{
        const queue=root.querySelector('#entryListQueue'),scroll={top:queue.scrollTop,left:queue.scrollLeft};
        queue.replaceChildren(...fresh.childNodes);
        const currentPager=root.querySelector('.pagination-row'),nextPager=next.querySelector('.pagination-row');
        if(currentPager&&nextPager)currentPager.replaceWith(nextPager);
        root.querySelector('.entry-list-queue-heading').replaceChildren(...next.querySelector('.entry-list-queue-heading').childNodes);
        document.getElementById('entryListExport').href=next.querySelector('#entryListExport').href;
        if(options.cardsOnly){
          queue.scrollTop=scroll.top;queue.scrollLeft=scroll.left;
          root.querySelectorAll('[data-entry-key][data-preview-url]').forEach(card=>{
            const active=card.dataset.entryKey===selected;card.classList.toggle('is-active',active);card.setAttribute('aria-pressed',String(active));
          });
        }else{
          controller?.abort();controller=null;selected=null;
          preview.replaceChildren(...next.querySelector('#entryListPreview').childNodes);
          queue.scrollTop=0;
        }
      };
    }
  });
  if(window.ApexResults)registerResults();
  else document.addEventListener('DOMContentLoaded',registerResults,{once:true});
  root.addEventListener('click', async (event) => {
    const card = event.target.closest('[data-entry-key][data-preview-url]');
    if (!card || !root.contains(card)) return;
    controller?.abort();
    controller = new AbortController();
    const current = controller;
    selected = card.dataset.entryKey;
    root.querySelectorAll('[data-preview-url]').forEach((other) => {
      other.setAttribute('aria-pressed', String(other === card));
      other.classList.toggle('is-active', other === card);
    });
    preview.setAttribute('aria-busy', 'true');
    preview.replaceChildren();
    const loading = document.createElement('p');
    loading.className = 'entry-list-feedback';
    loading.replaceChildren(window.ApexModuleLoading?.localCard() || 'Loading entry…');
    preview.append(loading);
    try {
      const response = await fetch(card.dataset.previewUrl, {
        credentials: 'same-origin', signal: current.signal, headers: {'X-Requested-With': 'XMLHttpRequest'}
      });
      if (!response.ok || response.redirected) throw new Error('The entry could not be loaded. Refresh the page and try again.');
      const html = await response.text();
      if (controller !== current || selected !== card.dataset.entryKey) return;
      const content = document.createElement('template');
      content.innerHTML = html;
      const record = content.content.querySelector('[data-entry-key]');
      if (!record || record.dataset.entryKey !== selected) throw new Error('The entry could not be loaded. Refresh the page and try again.');
      preview.replaceChildren(content.content);
      preview.scrollTop = 0;
      document.dispatchEvent(new CustomEvent('apex:content-updated', {detail: {root: preview}}));
    } catch (error) {
      if (error.name !== 'AbortError' && controller === current) {
        loading.textContent = error.message || 'Unable to load this entry.';
        loading.setAttribute('role', 'alert');
        const retry=document.createElement('button');retry.type='button';retry.className='btn btn-secondary';
        retry.id='entryPreviewRetry_'+selected;retry.textContent='Retry';retry.addEventListener('click',()=>card.click());
        preview.append(retry);
      }
    } finally {
      if (controller === current) preview.removeAttribute('aria-busy');
    }
  });
})();
