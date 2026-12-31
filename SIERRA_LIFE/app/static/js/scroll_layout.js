/* Size only registered record surfaces. Native wheel/trackpad scrolling stays native. */
(() => {
  'use strict';let queued=false;
  const main=document.getElementById('apexMainContent');if(!main)return;
  const configurations=[['#dnSplit','.iv-index','.iv-records','.iv-detail'],['.aw-split','.aw-index','.aw-card-list','.aw-detail'],['.ar-split','.ar-queue','.ar-list','.ar-detail'],['.wf-grid','.wf-queue-frame','.wf-queue','#asnPreview, #commitmentPreview, #icPreview'],['.osh-list-layout','.osh-queue','.sc-native-list','.osh-preview']];
  const observer=new ResizeObserver(schedule),observed=new WeakSet();
  function watch(node){if(node&&!observed.has(node)){observed.add(node);observer.observe(node);}}
  function layout(){
    queued=false;
    const bounds=main.getBoundingClientRect(),bottom=Math.min(innerHeight,window.visualViewport?.height||innerHeight,bounds.bottom)-8;
    for(const [splitSelector,queueSelector,listSelector,previewSelector] of configurations){
      main.querySelectorAll(splitSelector).forEach(split=>{
        // Production/Quality own a fixed flex viewport. Applying the legacy
        // queue-only measurement here shrinks the list and lets detail scroll
        // escape into the whole page.
        if(split.closest('#pq-workspace'))return;
        const queue=split.querySelector(':scope > '+queueSelector),list=queue?.querySelector(listSelector);
        if(!queue||!list||!split.getClientRects().length)return;
        if(split.matches('.osh-list-layout')&&!queue.querySelector('.apex-list-footer')){const pager=split.parentElement.querySelector(':scope>.apex-list-footer');if(pager)queue.append(pager);}
        const preview=[...split.children].find(child=>child.matches(previewSelector));
        const columns=getComputedStyle(split).gridTemplateColumns.trim().split(/\s+/).length;
        const desktop=innerWidth>900&&columns>1;
        // Use the unscrolled top: scrolling a long page must not grow its panels.
        // Border/padding below the split belongs to its parent, not the preview.
        let tail=0;
        for(let node=split;node&&node!==main;node=node.parentElement){const css=getComputedStyle(node);tail+=parseFloat(css.paddingBottom)||0;tail+=parseFloat(css.borderBottomWidth)||0;tail+=parseFloat(css.marginBottom)||0;
          // Registers and existing actions below the split also occupy viewport
          // space. Count their actual flow height without hiding their controls.
          for(let next=node.nextElementSibling;next;next=next.nextElementSibling){const style=getComputedStyle(next);if(style.display==='none'||style.position==='absolute'||style.position==='fixed')continue;tail+=next.getBoundingClientRect().height+(parseFloat(style.marginTop)||0)+(parseFloat(style.marginBottom)||0);watch(next);}
        }
        const top=queue.getBoundingClientRect().top+main.scrollTop;
        const height=desktop?Math.max(210,bottom-top-tail):Math.min(360,innerHeight*.55);
        split.classList.toggle('apex-desktop-split',desktop);
        if(!queue.classList.contains('apex-bounded-queue'))queue.classList.add('apex-bounded-queue');
        if(!list.classList.contains('apex-queue-scroll'))list.classList.add('apex-queue-scroll');
        if(!list.hasAttribute('tabindex'))list.tabIndex=0;
        const value=Math.floor(height)+'px';
        if(split.id==='dnSplit'){if(desktop){split.style.setProperty('--iv-split-height',value);split.style.minHeight='0';}else{split.style.removeProperty('--iv-split-height');split.style.removeProperty('min-height');}}
        for(const node of [queue,preview].filter(Boolean)){
          if(node.style.getPropertyValue('--apex-queue-height')!==value)node.style.setProperty('--apex-queue-height',value);
        }
        if(preview){preview.classList.toggle('apex-bounded-preview',desktop);if(!preview.hasAttribute('tabindex'))preview.tabIndex=0;}
        watch(split.parentElement);watch(queue.querySelector('header,.ar-queue-head'));watch(queue.querySelector('.apex-list-footer'));
      });
    }
    main.querySelectorAll('.apex-section-strip,.ar-heading,.wf-top,.aw-heading,.page-return-nav').forEach(watch);
    main.querySelectorAll('.apex-list-footer [aria-current="page"]').forEach(link=>{
      const rail=link.closest('.pagination-numbers');if(!rail)return;
      const center=link.offsetLeft-rail.offsetLeft-rail.clientWidth/2+link.clientWidth/2;
      if(rail.scrollWidth>rail.clientWidth)rail.scrollLeft=Math.max(0,center);
    });
  }
  function schedule(){if(!queued){queued=true;requestAnimationFrame(layout);}}
  new MutationObserver(schedule).observe(main,{childList:true,subtree:true});
  watch(main);watch(document.querySelector('.topbar'));
  window.addEventListener('resize',schedule);window.visualViewport?.addEventListener('resize',schedule);
  document.addEventListener('fullscreenchange',schedule);document.addEventListener('toggle',schedule,true);
  window.ApexScrollLayout={layout};
  document.addEventListener('apex:layout-sections-changed',schedule);window.addEventListener('pageshow',schedule);schedule();
})();
