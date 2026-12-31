/* Shared accessible split controller, also used inside Tasks' shadow root.
 * All preferences are local. The existing card and table settings remain the
 * source of the default width, including after Reset. */
(()=>{
  'use strict';
  if(window.ApexPanelResize)return;
  const bound=new WeakMap();
  const value=n=>typeof n==='number'&&Number.isFinite(n)&&n>=326&&n<=645?n:0;
  const clamp=(n,min,max)=>Math.min(max,Math.max(min,Math.round(n)));
  const set=(el,k,v)=>{if(el.getAttribute(k)!==String(v))el.setAttribute(k,String(v))};
  function bind(split,handle,settings){
    if(bound.has(handle))return bound.get(handle);
    let limits,position,drag,deferred=false;
    const doc=split.ownerDocument;
    const paint=width=>{
      position=clamp(width,limits.min,limits.max);
      settings.paint(position);
      set(handle,'aria-valuenow',position);
      set(handle,'aria-valuetext',position+' pixels');
    };
    function refresh(){
      // A reflow may request a measurement on every pointer movement.
      // Keep the live track and capture until this gesture actually ends.
      if(drag){deferred=true;return}
      deferred=false;
      limits=settings.measure();
      if(!limits){handle.hidden=true;return}
      handle.hidden=false;
      set(handle,'aria-valuemin',limits.min);
      set(handle,'aria-valuemax',limits.max);
      paint(value(settings.read())||limits.initial);
    }
    function escape(event){
      if(drag&&event.key==='Escape'){
        event.preventDefault();event.stopImmediatePropagation();finish(false);
      }
    }
    const cancel=()=>finish(false);
    function finish(commit){
      if(!drag)return;
      const {id,initial}=drag;
      drag=null;
      doc.removeEventListener('keydown',escape,true);
      window.removeEventListener('blur',cancel);
      if(handle.hasPointerCapture?.(id))handle.releasePointerCapture(id);
      settings.dragging(false);
      doc.documentElement.classList.remove('apex-panel-drag');
      if(!commit)paint(initial);
      else if(position!==initial)settings.save(position);
      if(deferred&&handle.isConnected)refresh();
      settings.done?.();
    }
    handle.addEventListener('pointerdown',e=>{
      if(!limits||drag||!e.isPrimary||e.button!==0)return;
      try{handle.setPointerCapture(e.pointerId)}catch{return}
      e.preventDefault();
      handle.focus({preventScroll:true});
      drag={id:e.pointerId,initial:position,x:e.clientX};
      doc.addEventListener('keydown',escape,true);
      window.addEventListener('blur',cancel);
      doc.documentElement.classList.add('apex-panel-drag');
      settings.dragging(true);
    });
    handle.addEventListener('pointermove',e=>{
      if(drag?.id===e.pointerId)paint(drag.initial+e.clientX-drag.x);
    });
    handle.addEventListener('pointerup',e=>{if(drag?.id===e.pointerId)finish(true)});
    for(const type of ['lostpointercapture','pointercancel'])
      handle.addEventListener(type,e=>{if(drag?.id===e.pointerId)finish(false)});
    handle.addEventListener('keydown',e=>{
      if(!limits||drag||!['ArrowLeft','ArrowRight','Home','End'].includes(e.key))return;
      e.preventDefault();e.stopPropagation();
      paint(e.key==='Home'?limits.min:e.key==='End'?limits.max:position+(e.key==='ArrowLeft'?-15:15));
      settings.save(position);settings.done?.();
    });
    handle.addEventListener('dblclick',e=>{
      e.preventDefault();finish(false);settings.save(0);refresh();settings.done?.();
    });
    const api={refresh,cancel};
    bound.set(handle,api);
    return api;
  }
  window.ApexPanelResize=Object.freeze({bind});
  const selector='[data-apex-split],.aw-split,.ar-split,.iv-split,.wf-grid,.osh-list-layout,.ar-response-layout,.ar-request-layout,.q-layout,.module-control-grid,#inspectShell';
  const tracked=new Map();
  const sizes=window.ResizeObserver&&new ResizeObserver(entries=>{
    for(const entry of entries){
      const state=tracked.get(entry.target);
      if(state&&entry.target.clientWidth!==state.width)state.refresh();
    }
  });
  // Ignore helpers, mobile-only controls and hidden form fields. Prefer the
  // native record panes even when a toolbar precedes or separates them.
  const lists='#abrQueue,.aw-index,.ar-queue,.iv-index,.wf-queue-frame,.osh-queue,.aw-item-nav,#batchSide';
  const details='#abrDetail,.aw-detail,.ar-detail,.iv-detail,#asnPreview,#commitmentPreview,#icPreview,#glPreview,.osh-preview';
  function panes(split){
    const native=[...split.children].filter(el=>!el.matches('script,style,template,link,[data-split-handle],input[type=hidden],dialog,[data-panel-helper]'));
    const first=native.find(el=>el.matches(lists));
    const second=native.find(el=>el.matches(details));
    if(first&&second&&first!==second)return [first,second];
    const visible=native.filter(el=>!el.hidden&&el.offsetWidth&&el.offsetHeight&&
      !['absolute','fixed'].includes(getComputedStyle(el).position));
    if(first)return [first,visible.find(el=>el!==first)];
    if(second)return [visible.find(el=>el!==second),second];
    return visible.length===2?visible:[];
  }
  const px=s=>parseFloat(s)||0;
  function mount(split){
    if(!split.isConnected||!document.body||split.closest('[data-no-resize]'))return;
    const existing=tracked.get(split);
    if(existing?.handle.parentElement===split){existing.refresh();return}
    if(existing){existing.dispose();tracked.delete(split)}
    const [leftPanel,rightPanel]=panes(split);
    let first=leftPanel,second=rightPanel;
    if(!first||!second)return;
    split.setAttribute('data-panel-mounted','');
    const body=document.body.dataset;
    const user=body.workspaceUserId||body.sidebarUser;
    const endpoint=body.splitScreen||location.pathname.replace(/\/\d+(?=\/|$)/g,'');
    const kind=split.dataset.apexSplit||split.id||split.dataset.recordPreview||split.closest('[data-layout-key]')?.dataset.layoutKey||
      split.closest('.ar-workspace')?.dataset.compactWorkspace||[...split.classList].find(k=>k.endsWith('split')||k.endsWith('grid')||k.endsWith('layout'));
    const key=['apex.split.v1',body.workspace,user,endpoint,kind].map(s=>encodeURIComponent(s||'')).join('.');
    let preferred=0;
    if(user)try{preferred=value(Number(localStorage.getItem(key)))}catch{}
    const handle=document.createElement('div');
    handle.dataset.splitHandle='';
    handle.className='apex-pane-grip';handle.hidden=true;handle.tabIndex=0;
    const slug=String(kind||'records').replace(/[^A-Za-z0-9_-]/g,'-');
    const id=split.id||first.id||second.id||slug;
    handle.id='apexGrip-'+id;
    set(handle,'role','separator');set(handle,'aria-orientation','vertical');
    set(handle,'aria-label','Resize list and details');
    handle.title='Drag to resize. Use the arrow keys or double-click to reset.';
    split.insertBefore(handle,second);
    let gap,start,origin,rtl;
    const record={handle};
    const observer=new MutationObserver(changes=>{
      if(changes.some(c=>c.oldValue!==c.target.getAttribute(c.attributeName)))record.refresh();
    });
    function observe(){
      observer.disconnect();
      for(const node of [split,first,second]){
        observer.observe(node,{attributes:true,attributeOldValue:true,attributeFilter:['class','hidden']});
      }
      first.dataset.panelPane='first';
      second.dataset.panelPane='second';
      if(!first.id)first.id='apexList-'+id;
      set(handle,'aria-controls',first.id);
    }
    const controller=bind(split,handle,{
      read:()=>preferred,
      save:n=>{
        preferred=n;
        if(user)try{if(n)localStorage.setItem(key,String(n));else localStorage.removeItem(key)}catch{}
      },
      measure(){
        record.width=split.clientWidth;
        split.removeAttribute('data-panel-active');
        if(!record.width||document.documentElement.dataset.apexLayout==='phone')return;
        const [aPane,bPane]=panes(split);
        if(!aPane||!bPane)return;
        if(first!==aPane||second!==bPane){
          delete first.dataset.panelPane;delete second.dataset.panelPane;
          first=aPane;second=bPane;
          if(handle.nextElementSibling!==second)split.insertBefore(handle,second);
          observe();
        }
        if(!first.offsetWidth||!second.offsetWidth)return;
        const css=getComputedStyle(split);
        const columns=css.gridTemplateColumns.trim().split(/\s+/);
        if(css.display!=='grid'||columns.length!==2||columns.some(x=>!px(x)))return;
        const width=split.clientWidth-px(css.paddingLeft)-px(css.paddingRight);
        const a=first.getBoundingClientRect(),b=second.getBoundingClientRect();
        if(Math.abs(a.left-b.left)<1||a.bottom<=b.top||b.bottom<=a.top)return;
        rtl=a.left>b.left;
        const left=rtl?second:first,right=rtl?first:second;
        const min=Math.max(326,px(getComputedStyle(left).minWidth),!rtl&&split.matches('.osh-list-layout.sc-split:not(.sc-personal-split)')?420:0);
        const rightMin=Math.max(px(getComputedStyle(right).minWidth),split.matches('.abr-columns')?405:300);
        gap=clamp(px(css.columnGap)||14,12,18);
        if(width<min+gap+rightMin)return;
        const max=Math.min(width-gap-rightMin,Math.max(min,Math.min(645,Math.floor(width*.475))));
        origin=px(css.paddingLeft);
        start=left.offsetWidth;
        split.style.setProperty('--ap-gap',gap+'px');
        split.setAttribute('data-panel-active',rtl?'rtl':'ltr');
        return {min,max,initial:start};
      },
      paint:n=>{
        split.style.setProperty('--ap-left',n+'px');
        handle.style.left=(origin+n+gap/2)+'px';
      },
      dragging:on=>handle.classList.toggle('grabbing',on)
    });
    record.refresh=controller.refresh;
    record.dispose=()=>{observer.disconnect();sizes?.unobserve(split);controller.cancel()};
    tracked.set(split,record);sizes?.observe(split);observe();
    record.refresh();
  }
  function scan(node){
    if(node.nodeType!==1)return;
    if(node.matches(selector))mount(node);
    if(node.childElementCount)node.querySelectorAll(selector).forEach(mount);
  }
  const dom=new MutationObserver(records=>{
    let prune=false;
    for(const r of records){
      if(r.removedNodes.length)prune=true;
      if(r.target.matches?.(selector))mount(r.target);
      for(const el of r.addedNodes)scan(el);
    }
    if(prune)for(const [el,state] of tracked){
      if(el.isConnected&&state.handle.parentElement===el)continue;
      state.dispose();tracked.delete(el);
    }
  });
  function refresh(){for(const state of tracked.values())state.refresh()}
  const root=document.documentElement;
  dom.observe(root,{subtree:true,childList:true});
  new MutationObserver(refresh).observe(root,{attributes:true,attributeFilter:['data-apex-layout','data-display-mode','dir']});
  window.addEventListener('resize',refresh,{passive:true});
  window.addEventListener('apex:layout',refresh);
  window.addEventListener('apex:tab-activity',e=>{if(e.detail?.active)refresh()});
  document.addEventListener('DOMContentLoaded',()=>{scan(root);refresh()},{once:true});
})();
