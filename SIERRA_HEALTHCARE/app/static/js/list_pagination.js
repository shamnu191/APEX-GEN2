/* Saved, bounded server pagination. Typing is local until Enter. */
(() => {
  'use strict';
  let opened=null, sequence=0;
  const inputFor=c=>c.querySelector('input');
  function close(control,restore=true){
    if(!control)return;
    const menu=control.querySelector('[data-list-size-menu]');
    if(menu.matches(':popover-open'))menu.hidePopover();menu.hidden=true;
    control.querySelectorAll('[aria-expanded]').forEach(n=>n.setAttribute('aria-expanded','false'));
    if(restore)inputFor(control).value=control.dataset.currentSize;
    if(opened===control)opened=null;
  }
  function position(control){
    const box=control.getBoundingClientRect(),menu=control.querySelector('[data-list-size-menu]');
    const width=Math.min(220,innerWidth-24);menu.style.width=width+'px';
    menu.style.left=Math.max(12,Math.min(innerWidth-width-12,box.right-width))+'px';
    const height=menu.getBoundingClientRect().height;
    menu.style.top=(box.top>=height+12?box.top-height-6:Math.min(innerHeight-height-12,box.bottom+6))+'px';
  }
  function open(control){
    if(opened!==control)close(opened);opened=control;
    const menu=control.querySelector('[data-list-size-menu]');
    if(!menu.id)menu.id='apex-list-size-options-'+(++sequence);
    control.querySelectorAll('[aria-expanded]').forEach(n=>{n.setAttribute('aria-expanded','true');n.setAttribute('aria-controls',menu.id);});
    menu.hidden=false;if(menu.showPopover&&!menu.matches(':popover-open'))menu.showPopover();position(control);
  }
  async function apply(control,raw){
    if(control.dataset.busy==='true')return;
    const input=inputFor(control),error=control.querySelector('[role="alert"]'),max=Number(input.dataset.maximum);
    error.hidden=true;
    if(!/^[1-9][0-9]*$/.test(raw)||Number(raw)>max){
      error.textContent=`Enter a whole number from 1 to ${max}.`;error.hidden=false;open(control);input.focus();return;
    }
    control.dataset.busy='true';input.disabled=true;close(control,false);
    try{
      const response=await fetch(control.dataset.saveUrl,{method:'POST',credentials:'same-origin',headers:{'Content-Type':'application/json','X-CSRFToken':document.querySelector('meta[name="csrf-token"]')?.content||''},body:JSON.stringify({identity:control.dataset.listId,per_page:raw,version:Number(control.dataset.version)})});
      const result=await response.json();
      if(!response.ok||!result.ok)throw Error(result.message||'The page size could not be saved. Try again.');
      control.dataset.version=String(result.version);control.dataset.currentSize=String(result.per_page);input.value=String(result.per_page);
      control.querySelectorAll('[data-list-size-option]').forEach(n=>n.setAttribute('aria-selected',String(n.dataset.listSizeOption===String(result.per_page))));
      const event=new CustomEvent('apex:list-size',{bubbles:true,cancelable:true,detail:{per_page:result.per_page,identity:control.dataset.listId}});
      if(!control.dispatchEvent(event))return;
      const url=new URL(location.href);url.searchParams.set('per_page',String(result.per_page));url.searchParams.set(control.dataset.pageParam,'1');
      if(control.dataset.pageParam==='po_page'){url.searchParams.delete('po_id');url.searchParams.delete('item_page');}
      if(control.dataset.pageParam==='invoice_page'){url.searchParams.delete('selected_invoice');url.searchParams.delete('invoice_item_page');}
      location.assign(url.href);
    }catch(e){error.textContent=e.message;error.hidden=false;input.value=control.dataset.currentSize;open(control);}
    finally{control.dataset.busy='false';input.disabled=false;}
  }
  document.addEventListener('click',event=>{
    const control=event.target.closest('[data-list-size]');
    if(!control){close(opened);return;}
    const option=event.target.closest('[data-list-size-option]'),toggle=event.target.closest('[data-list-size-toggle]');
    if(option){event.preventDefault();event.stopPropagation();apply(control,option.dataset.listSizeOption);}
    else if(toggle){event.preventDefault();event.stopPropagation();if(opened===control)close(control);else open(control);}
  },true);
  document.addEventListener('keydown',event=>{
    const control=event.target.closest('[data-list-size]');if(!control)return;
    if(event.key==='Escape'){event.preventDefault();event.stopPropagation();close(control);inputFor(control).focus();}
    else if(event.key==='Enter'&&event.target===inputFor(control)){event.preventDefault();event.stopPropagation();apply(control,inputFor(control).value);}
    else if(event.key==='ArrowDown'&&event.target===inputFor(control)){event.preventDefault();open(control);control.querySelector('[role="option"]').focus();}
    else if(['ArrowDown','ArrowUp','Home','End'].includes(event.key)&&event.target.matches('[role="option"]')){
      event.preventDefault();const options=[...control.querySelectorAll('[role="option"]')],index=options.indexOf(event.target);
      options[event.key==='Home'?0:event.key==='End'?options.length-1:(index+(event.key==='ArrowDown'?1:options.length-1))%options.length].focus();
    }
  },true);
  window.addEventListener('resize',()=>{if(opened)position(opened);});
  document.addEventListener('scroll',()=>{if(opened)position(opened);},{capture:true,passive:true});
})();
