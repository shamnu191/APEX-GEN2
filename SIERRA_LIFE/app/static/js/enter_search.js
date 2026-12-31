/* Search controls share the same field-specific Enter path. No input/blur
   listener submits a query. Real GET forms retain their native submitter. */
(()=>{
  'use strict';
  if(window.ApexEnter)return;
  const handlers=new WeakMap(), pairs=new WeakMap(), busy=new WeakSet(), pending=new Set();
  const buttons='button,input[type=submit],input[type=button]';
  const candidates='input:is([type=search],[name=q],[id*="search" i],[id*="query" i],[placeholder*="search" i],[role=searchbox],[data-item-search],[data-aw-invoice-filter],[data-booking-column-filter],[data-ops-column-filter],[data-enter-search],[data-enter-bound],[role=combobox]):not([type=hidden],[type=button],[type=submit],[type=checkbox],[type=radio],[type=file],[data-apex-iso])';
  const columns='[data-booking-column-filter],[data-aw-invoice-filter],[data-ops-column-filter]';
  const controls='[data-enter-action],[data-search-run],button:not([type]),button[type=submit],input[type=submit],button[type=button]';
  const optedOut='[data-enter-managed]';
  const manual='#asnSourceSearch,#taskAssigneeSearch';
  const proxy='[data-enter-proxy],#transferItemSearchButton,#inventoryRelocationLocationFind,#invoicePoSearchButton,#invoiceBookingSearchButton,#invoiceDirectPoSearchButton,#excludedCandidateSearch,[data-wrp-find],[data-extra-go],[data-supplier-find]';
  const ar=()=>document.documentElement.lang==='ar';
  const caption=()=>ar()?'بحث':'Search';
  const label=b=>(b.tagName==='INPUT'?b.value:b.textContent).trim().replace(/\s+/g,' ');
  const isSearch=b=>{
    if(!b||!b.matches(buttons)||b.matches('[data-range-use],.jLink,[data-apex-nav],.wf-card,.lookup-option,.apex-item-result,[data-destination],[data-value],[data-item-id],[role=option],[role=tab],[role=menuitem],[aria-selected],[data-asn-id],.hospital-lookup-item,.task-card,.lookup-row,.apex-choice-option')||
       b.closest('[role=listbox],[role=menu],.lookup-results'))return false;
    if(b.matches('[data-enter-action],[data-search-run],#deliveryInvoiceCheck,#cdSearchSources,[data-apply-date-range],.apex-item-picker-search-submit,'+proxy))return true;
    return /^(search(?: items?| invoices?| hospitals?| po| suppliers?)?|find(?: code| openings| suppliers| user)?|look ?up|apply (?:column )?filters?|filter shortfalls|بحث|ابحث|تصفية|تطبيق الفلاتر)$/i.test(label(b))||
      (b.type==='submit'&&b.form?.method==='get'&&/^(apply|go|تطبيق)$/i.test(label(b)));
  };
  const realSubmit=b=>b?.type==='submit'&&b.form&&(b.form.method==='get'||b.form.getAttribute('role')==='search');
  function mark(b){
    if(!isSearch(b)||b.hasAttribute('data-search-run'))return;
    if(!b.hasAttribute('data-enter-action'))b.dataset.enterAction='';
    if(b.matches('[data-apply-date-range],#deliveryInvoiceCheck,#cdSearchSources')||b.hidden)return;
    if(!b.childElementCount&&/^(apply (column )?filters?|find|apply|go)$/i.test(label(b))){
      if(b.tagName==='INPUT')b.value=caption();else b.textContent=caption();
    }
  }
  function keyboard(field){
    if(!field||!field.matches('input:not([type=hidden],[type=submit],[type=button],[type=file],[type=checkbox],[type=radio])'))return;
    field.setAttribute('enterkeyhint','search');
  }
  function describe(field){
    keyboard(field);
    if(!field?.matches('input'))return;
    field.dataset.enterSearch='';
    schedule(field);
  }
  function bind(field,handler){
    if(!field)return;
    handlers.set(field,handler);
    if(!field.matches('input')||field.type==='hidden')return;
    keyboard(field);
    field.dataset.enterBound='';
    schedule(field);
  }
  function submitter(field){
    const form=field.form;
    if(!form||field.closest('dialog,[role=dialog]')!==form.closest('dialog,[role=dialog]'))return;
    return [...form.elements].find(b=>realSubmit(b)&&isSearch(b)&&!b.hidden);
  }
  function nextTo(field){
    const explicit=field.id&&document.getElementById(field.id+'Button');
    if(explicit&&(!explicit.hidden||explicit.matches(proxy))&&isSearch(explicit))return explicit;
    if(field.matches('[data-supplier-search]')){
      const button=field.closest('[data-life-supplier-field]')?.querySelector('[data-supplier-find]');
      if(button)return button;
    }
    if(field.matches('.apex-item-picker-search input')){
      const container=field.closest('.apex-item-picker-controls,.apex-item-picker,.apex-item-picker-toolbar');
      const trigger=container?.querySelector('.apex-item-picker-search-submit');
      if(trigger&&!trigger.hidden)return trigger;
    }
    for(let p=field.parentElement, i=0;p&&i<4;i++,p=p.parentElement){
      if(p.matches('body,main,table,tbody,form,[data-search-pair]'))break;
      const options=[...p.querySelectorAll(controls)].filter(b=>!b.hidden&&!b.hasAttribute('data-search-run')&&isSearch(b));
      if(options.length===1){
        const independent=p.querySelectorAll(candidates);
        if(independent.length<=1||field.matches(columns)||(!handlers.has(field)&&
            (p.matches('[role=search],.abr-search')||/filters|toolbar/i.test(p.className))))return options[0];
      }
      if(p.matches('dialog,td,th,section')||options.length>1)break;
    }
  }
  function runEnter(field){
    if(!field?.isConnected||field.matches(':disabled,[readonly],[hidden]'))return;
    field.dispatchEvent(new KeyboardEvent('keydown',{key:'Enter',code:'Enter',bubbles:true,cancelable:true,composed:true}));
  }
  function attach(field,b){
    if(!b)return;
    if(b.matches(proxy)||b.hasAttribute('data-search-run'))pairs.set(b,field);
    mark(b);
  }
  function make(field){
    if(field.closest('[data-search-pair]')||field.hidden||field.type==='hidden')return;
    const b=document.createElement('button');
    b.type='button';b.className='btn btn-secondary apex-search-run';
    b.dataset.searchRun='';b.textContent=caption();
    const parent=field.closest('[id]')?.id;
    const name=field.id||field.name||field.getAttribute('data-enter-search')||field.dataset.itemSearch||'';
    const id='apexSearch-'+[parent,name===parent?'':name].filter(Boolean).join('-').replace(/[^a-zA-Z0-9_-]/g,'-');
    if((name||parent)&&!document.getElementById(id))b.id=id;
    if(field.getAttribute('aria-controls'))b.setAttribute('aria-controls',field.getAttribute('aria-controls'));
    const wrap=document.createElement('span');
    wrap.dataset.searchPair='';
    field.before(wrap);wrap.append(field,b);b.disabled=field.disabled;
    attach(field,b);
  }
  function setup(field){
    if(!field.isConnected||!field.matches(candidates)||field.closest('template'))return;
    if(field.parentElement?.hasAttribute('data-search-pair')){
      const b=field.nextElementSibling;
      if(b?.hasAttribute('data-search-run'))attach(field,b);
      return;
    }
    if(field.closest(optedOut)&&!field.matches(manual)&&!handlers.has(field))return;
    if(field.closest('[role=menuitem]')||field.matches('[type=date],[type=time],[type=number]')&&!handlers.has(field))return;
    keyboard(field);
    const local=nextTo(field);
    if(local){attach(field,local);return}
    const button=submitter(field);
    if(button&&!field.matches('[data-independent-search]')){
      mark(button);return;
    }
    if(field.matches(columns)){
      const row=field.closest('tr,[role=row],.column-filters');
      if(row&&row.querySelector('[data-search-run]'))return;
    }
    if(field.matches('[role=combobox]')&&!handlers.has(field)&&!field.matches('[type=search],[data-enter-search]'))return;
    make(field);
  }
  let queued=false;
  function schedule(field){
    pending.add(field);
    if(queued)return;
    queued=true;
    queueMicrotask(()=>{queued=false;for(const f of pending)setup(f);pending.clear()});
  }
  function scan(node){
    if(node.nodeType!==1||node.matches('[data-search-pair],[data-search-run]'))return;
    if(node.matches(buttons))mark(node);
    if(node.matches(candidates))schedule(node);
    if(!node.childElementCount)return;
    for(const b of node.querySelectorAll(controls))mark(b);
    for(const field of node.querySelectorAll(candidates))schedule(field);
  }
  function watch(){
    scan(document.documentElement);
    new MutationObserver(records=>{
      for(const r of records){
        if(r.type==='attributes'){
          if(r.attributeName==='disabled'){
            const b=r.target.nextElementSibling;
            if(b&&pairs.get(b)===r.target&&b.hasAttribute('data-search-run'))b.disabled=r.target.disabled;
          }else if(!r.target.hidden&&r.target.matches(candidates))schedule(r.target);
          continue;
        }
        for(const node of r.addedNodes)scan(node);
      }
    }).observe(document.body,{subtree:true,childList:true,attributes:true,attributeFilter:['hidden','disabled']});
  }
  if(document.readyState==='loading')document.addEventListener('DOMContentLoaded',watch,{once:true});
  else watch();
  // Keep the picker open when clicking Search. Enter can still choose an active option.
  window.addEventListener('pointerdown',e=>{
    const b=e.target.closest?.(buttons);
    if(b&&pairs.has(b)&&e.button===0)e.preventDefault();
  },true);
  window.addEventListener('click',e=>{
    const b=e.target.closest?.(buttons);
    const field=b&&pairs.get(b);
    if(!field)return;
    e.preventDefault();e.stopImmediatePropagation();
    if(!b.matches(':disabled,[hidden]'))runEnter(field);
  },true);
  const supported=e=>e.target?.matches?.('input,select')&&(handlers.has(e.target)||e.target.matches(candidates)||
    (!e.target.closest(optedOut)&&!!submitter(e.target)));
  const isEnter=e=>e.key==='Enter'||e.key==='Search'||e.key==='Go';
  const turns=new WeakSet();
  window.addEventListener('keydown',e=>{
    if(!isEnter(e)||!supported(e))return;
    const field=e.target;
    if(e.isComposing||e.keyCode===229||e.repeat){
      if(e.repeat)e.preventDefault();
      e.stopImmediatePropagation();return;
    }
    if(e.key!=='Enter'){
      e.preventDefault();e.stopImmediatePropagation();runEnter(field);return;
    }
    turns.add(field);setTimeout(()=>turns.delete(field),0);
    const handler=handlers.get(field);
    if(!handler)return;
    e.preventDefault();e.stopImmediatePropagation();
    if(field.matches(':disabled,[readonly]')||busy.has(field))return;
    const result=handler(e);
    if(result?.then){
      busy.add(field);
      Promise.resolve(result).then(()=>busy.delete(field),error=>{busy.delete(field);console.error('Search failed',error)});
    }
  },true);
  // Let scoped listeners run first. A synthetic Enter never implicitly submits
  // an enclosing edit form. Only an explicit search submitter is eligible.
  window.addEventListener('keydown',e=>{
    const field=e.target;
    if(!isEnter(e)||e.defaultPrevented||e.isComposing||e.keyCode===229||
       !field?.matches?.('input,select')||field.matches('[data-list-size],[data-per-page],[data-range-bound]'))return;
    const own=field.matches(candidates);
    if(field.closest(optedOut)&&!own)return;
    const b=(own&&nextTo(field))||submitter(field);
    if(!own&&!b)return;
    e.preventDefault();
    if(!b||b.matches(':disabled,[hidden]')||pairs.has(b)||e.repeat)return;
    if(realSubmit(b))b.form.requestSubmit(b);
    else if(b.type==='button')b.click();
  });
  window.addEventListener('beforeinput',e=>{
    if(e.target?.id==='asnSourceSearch'||e.isComposing||!['insertParagraph','insertLineBreak'].includes(e.inputType)||!supported(e))return;
    e.preventDefault();
    if(!turns.has(e.target))runEnter(e.target);
  },true);
  window.ApexEnter=Object.freeze({bind,describe});
})();
