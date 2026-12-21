/* One keyboard submission path for list forms and embedded search pickers.
 * Adapters register the search control, never the surrounding business form.
 * A page's result handler remains responsible for applying its own response. */
(() => {
  'use strict';
  if (window.ApexEnter) return;
  const handlers = new WeakMap(), actions = new WeakMap(), allowed = new WeakSet();
  const hint = 'Press Enter to search';
  const fields = 'input:not([type=hidden]):not([type=button]):not([type=submit]),select';
  const controls = 'button,input[type=submit],input[type=button]';
  const candidates = 'input[type=search],input[name=q],input[id*="search" i],input[id*="query" i],input[placeholder*="search" i],input[role=searchbox],input[data-item-search],input[data-aw-invoice-filter],input[data-booking-column-filter],input[data-ops-column-filter],input[role=combobox],input[data-enter-search]';
  const optedOut = '[data-enter-managed]';
  function describe(input) {
    if (!input || input.closest(optedOut) || !input.matches(fields)) return;
    if (input.matches('input:not([type=checkbox]):not([type=radio])')) input.setAttribute('enterkeyhint','search');
    if (!input.title) input.title=hint;
  }
  function bind(input, handler) {
    if (!input) return;
    describe(input);
    handlers.set(input,handler);
  }
  function isSearch(button) {
    if (!button || button.closest(optedOut)) return false;
    if (button.matches('[data-enter-action],#deliveryInvoiceCheck,#cdSearchSources,[data-apply-date-range]')) return true;
    if (button.matches('[data-range-use],.jLink,[data-apex-nav],.wf-card,.lookup-option,.apex-item-result,[data-destination],[data-value],[data-item-id],[role=option],[role=tab],[role=menuitem],[aria-selected],[data-asn-id],.hospital-lookup-item,.task-card,.lookup-row,.apex-choice-option') ||
        button.closest('[role=listbox],[role=menu],.lookup-results')) return false;
    const label=(button.tagName==='INPUT' ? button.value : button.textContent).trim().replace(/\s+/g,' ');
    if (/^(search(?: items?| invoices?| hospitals?| po| suppliers?)?|find(?: code| openings| suppliers| user)?|look ?up|apply (?:column )?filters?|filter(?: shortfalls)?|بحث|ابحث|تصفية|تطبيق الفلاتر)$/i.test(label)) return true;
    return button.type==='submit' && button.form?.method==='get' && /^(apply|go|تطبيق)$/i.test(label);
  }
  function mark(button) {
    if (!isSearch(button)) return;
    const form=button.form;
    if (form && button.type==='submit' && form.method==='get') {
      actions.set(form,button);
      for (const field of form.elements) describe(field);
    }
    if (button.hasAttribute('data-enter-action')) return;
    button.setAttribute('data-enter-action','');
    button.tabIndex=-1;
    button.setAttribute('aria-hidden','true');
    // Keep the technical button for module handlers, permissions and busy states.
    if (!button.hidden && button.type==='submit' && form && !button.closest('table') && !form.querySelector('[data-enter-hint]')) {
      const note=document.createElement('small');
      note.setAttribute('data-enter-hint','');
      note.textContent=hint;
      button.after(note);
    }
  }
  function scan(node) {
    if (node.nodeType!==1) return;
    if (node.matches(controls)) mark(node);
    if (node.matches(candidates)) describe(node);
    if(!node.childElementCount)return;
    for (const button of node.querySelectorAll(controls)) mark(button);
    for (const input of node.querySelectorAll(candidates)) describe(input);
  }
  function watch() {
    scan(document.documentElement);
    new MutationObserver(changes=>{
      for (const change of changes) {
        if(change.target.matches?.(controls)) mark(change.target);
        for(const node of change.addedNodes) scan(node);
      }
    }).observe(document.body,{subtree:true,childList:true});
  }
  if(document.readyState==='loading')document.addEventListener('DOMContentLoaded',watch,{once:true});
  else watch();
  function run(button) {
    if (!button?.isConnected || button.matches(':disabled')) return;
    allowed.add(button);
    try {
      if (button.type==='submit' && button.form?.method==='get') button.form.requestSubmit(button);
      else button.click();
    } finally {allowed.delete(button);}
  }
  function nearby(el) {
    let parent=el.parentElement;
    for(let i=0;parent && i<3 && !parent.matches('form,body,table,dialog,main');i++,parent=parent.parentElement){
      const options=parent.querySelectorAll('button[type=button][data-enter-action]');
      if(options.length===1 && parent.querySelectorAll('input:not([type=hidden])').length<=1)return options[0];
      if(options.length>1)break;
    }
  }
  function listAction(input) {
    const form=input.form;
    if(!form || form.method!=='get')return;
    const button=actions.get(form);
    if(button?.isConnected && button.form===form)return button;
    for(const field of form.elements) {
      if(field.type==='submit' && isSearch(field)){mark(field);return field;}
    }
  }
  const searchField = e=>e.target?.matches?.(fields) && !e.target.closest(optedOut);
  const managedTask = e=>e.target?.matches?.('input[data-enter-managed][enterkeyhint=search]:not(#asnSourceSearch)');
  let enterTurn=false;
  const enter = e=>e.key==='Enter'||e.key==='Search'||e.key==='Go';
  window.addEventListener('keydown',e=>{
    if(!enter(e))return;
    if(managedTask(e)&&!e.isComposing&&e.key!=='Enter'){
      e.preventDefault();e.stopImmediatePropagation();
      if(!e.repeat)e.target.dispatchEvent(new KeyboardEvent('keydown',{key:'Enter',bubbles:true,cancelable:true}));
      return;
    }
    if(e.isComposing||e.keyCode===229){
      if(searchField(e)&&(handlers.has(e.target)||e.target.matches(candidates)||listAction(e.target)))e.stopImmediatePropagation();
      return;
    }
    if((e.key==='Search'||e.key==='Go')&&searchField(e)&&(handlers.has(e.target)||e.target.matches(candidates)||listAction(e.target))){
      e.preventDefault();e.stopImmediatePropagation();
      if(!e.repeat)e.target.dispatchEvent(new KeyboardEvent('keydown',{key:'Enter',bubbles:true,cancelable:true}));
      return;
    }
    if(!e.repeat){enterTurn=true;setTimeout(()=>{enterTurn=false;},0);}
    if(!searchField(e))return;
    const field=e.target,handler=handlers.get(field);
    if(e.repeat && (handler||field.matches(candidates+', [data-booking-column-filter],[data-aw-invoice-filter],[data-ops-column-filter],#srWarehouse')||listAction(field))){
      e.preventDefault();e.stopImmediatePropagation();return;
    }
    if(handler && !field.disabled && !field.readOnly) {
      e.preventDefault();e.stopImmediatePropagation();
      if(!e.repeat)handler(e);
    }
  },true);
  // Existing row pickers get first refusal, including selection of a highlighted result.
  window.addEventListener('keydown',e=>{
    if(!enter(e)||e.defaultPrevented||e.isComposing||e.keyCode===229||!searchField(e))return;
    const field=e.target;
    if(field.matches('[data-list-size],[data-per-page],[data-range-bound]'))return;
    const local=field.matches(candidates)?nearby(field):null;
    const button=local||listAction(field);
    if(button || field.matches(candidates))e.preventDefault();
    if(button && !e.repeat)run(button);
  });
  window.addEventListener('click',e=>{
    const button=e.target.closest?.(controls);
    if(button && isSearch(button) && !allowed.has(button) && (e.isTrusted || !enterTurn)){
      e.preventDefault();e.stopImmediatePropagation();
    }
  },true);
  // Some mobile keyboards only dispatch a line-break beforeinput.
  window.addEventListener('beforeinput',e=>{
    if(e.isComposing||!['insertParagraph','insertLineBreak'].includes(e.inputType)||!(searchField(e)||managedTask(e)))return;
    if(!handlers.has(e.target)&&!e.target.matches(candidates)&&!listAction(e.target))return;
    if(enterTurn){e.preventDefault();return;}
    e.preventDefault();
    e.target.dispatchEvent(new KeyboardEvent('keydown',{key:'Enter',bubbles:true,cancelable:true}));
  },true);
  window.ApexEnter=Object.freeze({bind,describe});
})();
