(() => {
  const filter = document.querySelector('[data-expiry-filter]');
  if (filter) {
    const operator = filter.querySelector('[data-expiry-operator]');
    const from = filter.querySelector('[data-expiry-from]');
    const to = filter.querySelector('[data-expiry-to]');
    const sync = () => {
      const op = (operator?.value || '').toUpperCase();
      if (from) from.hidden = !op;
      if (to) to.hidden = op !== 'BETWEEN';
    };
    operator?.addEventListener('change', sync);
    sync();
  }


  document.addEventListener('click', event => {
    const button=event.target.closest('.inventory-summary-expand');if(!button)return;
    const id=button.dataset.itemId,table=button.closest('table[data-layout-key="inventory.summary"]');
    const row=table?.querySelector(`:scope > tbody > [data-detail-row="${CSS.escape(id)}"]`),host=row?.querySelector('[data-detail-host]');
    if(!row||!host||!window.ApexInventoryBatches)return;
    row.hidden=!row.hidden;button.setAttribute('aria-expanded',String(!row.hidden));button.textContent=row.hidden?'Expand':'Collapse';
    if(row.hidden){host._batchBrowser?.destroy();return;}
    const url=new URL(button.dataset.detailsUrl,location.origin);
    new URLSearchParams(location.search).forEach((v,k)=>{if(k!=='page')url.searchParams.set(k,v);});
    url.searchParams.set('_stock','1');
    host._batchBrowser=window.ApexInventoryBatches.mount(host,{url:url.href,itemId:id,layoutKey:'inventory.summary_positions',current:()=>!row.hidden});
  });
})();
