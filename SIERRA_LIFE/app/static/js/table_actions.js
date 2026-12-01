// Global sticky final Action column for existing ERP tables.
// Presentation only: server-side pagination/filter/sort remain authoritative.
(() => {
  'use strict';
  let pending=false;
  const actionHeader=/^actions?$/i;
  const enhance=()=>{
    pending=false;
    document.querySelectorAll('table').forEach((table)=>{
      const headers=[...table.querySelectorAll('thead tr:first-child th')];
      const last=headers.at(-1); if(!last)return;
      const actionKey=String(last.dataset.opsColumn||last.dataset.columnKey||last.dataset.actionColumn||'').trim().toLowerCase();
      const semanticAction=actionHeader.test((last.textContent||'').trim())||actionKey==='edit_line'||actionKey==='action'||actionKey==='actions'||last.classList.contains('ops-edit-line-column');
      if(!semanticAction)return;
      table.classList.add('erp-sticky-action-table');
      const wrap=table.closest('.table-wrap, .table-scroll, .commercial-table-wrap')||table.parentElement;
      if(wrap)wrap.classList.add('erp-sticky-action-wrap');
    });
  };
  const schedule=()=>{if(pending)return;pending=true;requestAnimationFrame(enhance);};
  if(document.readyState==='loading')document.addEventListener('DOMContentLoaded',enhance,{once:true});else enhance();
  new MutationObserver(schedule).observe(document.documentElement,{childList:true,subtree:true});
})();
