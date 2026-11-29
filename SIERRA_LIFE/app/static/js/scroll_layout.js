/* Bound existing split-view panels to available viewport space. No wheel interception. */
(() => {
  'use strict';let queued=false;
  const configurations=[['.aw-split','.aw-index','.aw-card-list','.aw-detail'],['.ar-split','.ar-queue','.ar-list','.ar-detail'],['.wf-grid','.wf-queue-frame','.wf-queue','#asnPreview, #commitmentPreview']];
  function layout(){
    queued=false;
    for(const [splitSelector,queueSelector,listSelector,previewSelector] of configurations){
      document.querySelectorAll(splitSelector).forEach(split=>{
        const queue=split.querySelector(':scope > '+queueSelector),list=queue?.querySelector(listSelector);
        if(!queue||!list||!queue.querySelector('.apex-list-footer'))return;
        const desktop=innerWidth>900;
        // Use the queue's document position, independent of internal page scroll.
        const content=document.getElementById('apexMainContent');
        const top=queue.getBoundingClientRect().top+(content?.scrollTop||0);
        const height=desktop?Math.max(210,Math.min(900,innerHeight-top-24)):Math.min(360,innerHeight*.55);
        queue.classList.add('apex-bounded-queue');list.classList.add('apex-queue-scroll');
        const value=Math.round(height)+'px';if(queue.style.getPropertyValue('--apex-queue-height')!==value)queue.style.setProperty('--apex-queue-height',value);
        const preview=[...split.children].find(child=>child.matches(previewSelector));
        if(preview){preview.classList.toggle('apex-bounded-preview',desktop);if(preview.style.getPropertyValue('--apex-queue-height')!==value)preview.style.setProperty('--apex-queue-height',value);}
      });
    }
    document.querySelectorAll('.apex-list-footer [aria-current="page"]').forEach(link=>{
      const rail=link.closest('.pagination-numbers');if(!rail)return;
      const center=link.offsetLeft-rail.offsetLeft-rail.clientWidth/2+link.clientWidth/2;
      if(rail.scrollWidth>rail.clientWidth)rail.scrollLeft=Math.max(0,center);
    });
  }
  function schedule(){if(!queued){queued=true;requestAnimationFrame(layout);}}
  new MutationObserver(schedule).observe(document.getElementById('apexMainContent')||document.body,{childList:true,subtree:true});
  window.addEventListener('resize',schedule);document.addEventListener('toggle',schedule,true);schedule();
})();
