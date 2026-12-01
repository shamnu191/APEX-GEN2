/* Presentation-only column rules. No row cloning, sizing, requests or stored
   preferences. Spanning cells, nested tables and sticky cells keep their boxes. */
(() => {
  'use strict';
  if(window.ApexTableBorders)return;
  const pending=new Set(),known=new Set();
  const attributes=['data-apex-column-paint','data-apex-column-hide-start'];
  const properties=['image','size','repeat','position','origin','clip'];
  const excluded='[data-table-borders="off"],[data-record-source="true"],.apex-workflow,.personal-column-settings';
  let frame=0,resizeTimer=0;
  const ownedCells=table=>[...table.rows].flatMap(row=>[...row.cells]).filter(cell=>cell.closest('table')===table);
  const eligible=table=>table instanceof HTMLTableElement&&table.getAttribute('role')!=='presentation'
    &&!table.closest(excluded)&&(table.tHead||table.matches('.erp-table,.ar-table,.wf-table,[data-layout-key]'));
  function enqueue(table){if(table instanceof HTMLTableElement){pending.add(table);if(!frame)frame=requestAnimationFrame(update);}}
  function scan(root=document){
    if(root.matches?.('table'))enqueue(root);
    root.querySelectorAll?.('table').forEach(enqueue);
  }
  function update(){
    frame=0;
    const batch=[...pending];pending.clear();
    const plans=[];
    // Remove only our paint markers in one batch before reading existing CSS.
    // This preserves an existing image/gradient rather than replacing it.
    for(const table of batch){
      if(!table.isConnected){known.delete(table);continue;}
      const cells=ownedCells(table);
      for(const cell of cells)for(const name of attributes)cell.removeAttribute(name);
      if(!eligible(table)){table.removeAttribute('data-apex-column-borders');known.delete(table);continue;}
      known.add(table);table.setAttribute('data-apex-column-borders','');
      if(['none','horizontal','grid'].includes(table.dataset.personalBorders)||!table.getClientRects().length)continue;
      plans.push({table,cells});
    }
    const paint=[];
    for(const {table,cells} of plans){
      const styles=new Map(cells.map(cell=>[cell,getComputedStyle(cell)]));
      const direction=getComputedStyle(table).direction==='rtl'?'rtl':'ltr';
      for(const row of table.rows){
        if(row.closest('table')!==table)continue;
        const visible=[...row.cells].filter(cell=>styles.has(cell)&&styles.get(cell).display!=='none'&&styles.get(cell).visibility!=='collapse');
        for(let index=0;index<visible.length-1;index++){
          const cell=visible[index],next=visible[index+1],css=styles.get(cell);
          const background=Object.fromEntries(properties.map(property=>[property,css.getPropertyValue('background-'+property)]));
          paint.push({cell,next,direction,background});
        }
      }
    }
    for(const {cell,next,direction,background} of paint){
      for(const property of properties){
        const name='--apex-column-background-'+property,value=background[property];
        if(cell.style.getPropertyValue(name)!==value)cell.style.setProperty(name,value);
      }
      cell.setAttribute('data-apex-column-paint',direction);
      next.setAttribute('data-apex-column-hide-start','');
    }
    for(const table of known)if(!table.isConnected)known.delete(table);
  }
  function start(){
    scan();
    new MutationObserver(mutations=>{
      for(const mutation of mutations){
        const target=mutation.target.nodeType===1?mutation.target:mutation.target.parentElement;
        const owner=target?.closest?.('table');
        if(owner)enqueue(owner);
        else if(mutation.type==='attributes')scan(target);
        for(const node of mutation.addedNodes)if(node.nodeType===1)scan(node);
      }
    }).observe(document.body,{childList:true,subtree:true,attributes:true,attributeFilter:['class','style','hidden','colspan','rowspan','data-personal-borders']});
    // The painted lines resize naturally. Recheck only responsive visibility
    // after a resize settles; no per-pixel layout processing is necessary.
    window.addEventListener('resize',()=>{clearTimeout(resizeTimer);resizeTimer=setTimeout(()=>known.forEach(enqueue),100);},{passive:true});
    document.addEventListener('apex:table-layout-saved',()=>known.forEach(enqueue));
  }
  window.ApexTableBorders=Object.freeze({scan});
  if(document.readyState==='loading')document.addEventListener('DOMContentLoaded',start,{once:true});else start();
})();
