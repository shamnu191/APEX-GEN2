/* Shared register adapter for ASN-style checkbox menus. One instance per
 * workspace document. The current draft stays local until the screen submits. */
(()=>{
  'use strict';
  const buttons=document.querySelectorAll('button[data-register-choice]');
  if(!buttons.length||window.ApexRegisterChoices)return;
  const form=document.querySelector('form[data-register-form]');
  const fields=new Map(),fallback=document.getElementById('salesHiddenChoices');
  let invoiceQuery=null;
  const box=document.createElement('div');
  box.id='asnChoiceMenu';
  box.hidden=true;
  box.setAttribute('role','dialog');
  box.setAttribute('aria-labelledby','asnChoiceTitle');
  box.innerHTML=`
    <div class="asn-choice-head">
      <strong id="asnChoiceTitle"></strong>
      <button id="asnChoiceClear" type="button">Clear selection</button>
      <button id="asnChoiceClose" type="button" aria-label="Close">×</button>
    </div>
    <input id="asnChoiceFind" enterkeyhint="search" type="search" autocomplete="off" placeholder="Search · Press Enter">
    <div id="asnChoiceStatus" role="status"></div>
    <div id="asnChoiceRows" data-enter-managed></div>
    <button type="button" id="asnChoiceMore" hidden>Load More</button>
    <button type="button" id="asnChoiceApply">Apply Filters</button>`;
  box.dataset.enterManaged='';
  document.body.append(box);
  const find=box.querySelector('input'), rows=box.querySelector('#asnChoiceRows');
  const clear=box.querySelector('#asnChoiceClear'),more=box.querySelector('#asnChoiceMore');
  const title=box.querySelector('strong'),status=box.querySelector('[role=status]');
  let active,controller,page,query,historyChange=false;
  function read(container){
    return new Map([...container.querySelectorAll('input[data-label]')].map(el=>[el.value,el.dataset.label]));
  }
  function sync(field){
    const {button,slot,values,key}=field;
    const names=[...values.values()],plural=button.dataset.plural;
    const caption=names.length>1 ? names.length+' '+plural+' selected' : names[0]||'All '+plural;
    const compact=button.closest('th')&&names.length>1;
    button.querySelector('span').textContent=compact?names.length+' selected':caption;
    button.title=names.join(' · ')||caption;
    button.setAttribute('aria-label',button.dataset.registerChoice+' — '+caption);
    button.classList.toggle('has-selection',values.size>0);
    const fragment=document.createDocumentFragment();
    for(const [value,label] of values){
      const input=document.createElement('input');
      input.type='hidden';input.name=key;input.value=value;input.dataset.label=label;
      fragment.append(input);
    }
    slot.replaceChildren(fragment);
    if(field===active)heading();
  }
  function heading(){
    clear.disabled=!active.values.size;
    title.textContent=active.button.dataset.registerChoice+' · '+active.values.size+' selected';
  }
  function position(){
    if(!active)return;
    const anchor=active.button.getBoundingClientRect();
    const below=innerHeight-anchor.bottom-14,above=anchor.top-14;
    const up=below<260 && above>below;
    const height=Math.min(426,innerHeight-16,Math.max(210,up?above:below));
    const x=document.dir==='rtl'?anchor.right-box.offsetWidth:anchor.left;
    box.style.left=Math.max(8,Math.min(x,innerWidth-box.offsetWidth-8))+'px';
    box.style.maxHeight=height+'px';
    box.style.top=Math.max(8,Math.min(up?anchor.top-box.offsetHeight-6:anchor.bottom+6,
                                     innerHeight-box.offsetHeight-8))+'px';
  }
  function cancel(){
    controller?.abort();controller=null;
  }
  function close(refocus=false){
    if(!active)return;
    const {button}=active;
    cancel();active=null;box.hidden=true;rows.replaceChildren();
    button.setAttribute('aria-expanded','false');
    if(refocus)button.focus({preventScroll:true});
  }
  function appendChoices(params){
    for(const {key,values} of fields.values()){
      params.delete(key);
      for(const value of values.keys())params.append(key,value);
    }
  }
  function columnParams(params){
    for(const control of document.querySelectorAll('[data-ops-column-filter]')){
      const key=control.dataset.opsColumnFilter;
      if(!key)continue;
      const parameter=control.dataset.queryParam||'cf_'+key;
      if(control.dataset.queryParam)params.delete('cf_'+key);
      const value=String(control.value||'').trim();
      if(value)params.set(parameter,value);else params.delete(parameter);
    }
    appendChoices(params);
  }
  function optionURL(term,number){
    // Unapplied partner selections and the other visible filters are local.
    const url=invoiceQuery?invoiceQuery():new URL(location.href);
    if(!invoiceQuery && form){
      const params=new URLSearchParams(new FormData(form));
      for(const key of ['action_required','queue_order']){
        if(!params.has(key)&&url.searchParams.has(key))params.set(key,url.searchParams.get(key));
      }
      url.search=params.toString();
    }else if(fallback)columnParams(url.searchParams);
    const params=url.searchParams;
    appendChoices(params);
    for(const key of ['page','per_page','item_page','po_page','queue_selected','selected',
                      'open_line','download','_facets','_smart',active.key])params.delete(key);
    params.set('_choice',active.key);params.set('_choice_page',number);params.set('option_q',term);
    return url;
  }
  function draw(options,append){
    if(!append)rows.replaceChildren();
    const seen=new Set([...rows.querySelectorAll('input')].map(el=>el.value));
    const fragment=document.createDocumentFragment();
    function add(value,label){
      if(seen.has(value))return;
      seen.add(value);
      const line=document.createElement('label'),check=document.createElement('input');
      check.type='checkbox';check.value=value;check.checked=active.values.has(value);
      check.id='asnChoiceOption-'+active.key+'-'+encodeURIComponent(value);
      const caption=document.createElement('span');
      caption.textContent=label;line.append(check,caption);fragment.append(line);
    }
    // A committed search narrows choices, never the underlying selections.
    for(const option of options)add(option.value,option.label);
    rows.append(fragment);
    if(!append)rows.scrollTop=0;
  }
  let retry=null;
  async function load(term,number=1){
    if(!active||window.ApexTabActivity?.active===false||document.hidden)return;
    const url=optionURL(term,number),key=active.key,append=number>1;
    cancel();
    const own=new AbortController();controller=own;
    const timer=setTimeout(()=>own.abort(),15000);
    if(!append)rows.replaceChildren();
    retry=null;more.disabled=true;more.hidden=!append;more.textContent='Load More';
    status.textContent='Loading…';position();
    try{
      const response=await fetch(url,{headers:{Accept:'application/json'},redirect:'error',
        cache:'no-store',signal:own.signal,erpSkipLoading:true});
      if(!response.ok)throw Error();
      const data=await response.json();
      if(controller!==own)return;
      if(!data.ok||!Array.isArray(data.options?.[key]))throw Error();
      query=term;page=number;
      draw(data.options[key],append);
      more.hidden=!data.more;
      status.textContent=rows.children.length?'':(term?'No matching choices.':'No matching choices for these filters.');
    }catch(error){
      if(controller===own){
        status.textContent='Could not load choices.';
        retry=()=>load(term,number);more.hidden=false;more.textContent='Retry';
      }
    }finally{
      clearTimeout(timer);
      if(controller===own){controller=null;more.disabled=false;position();}
    }
  }
  function open(field){
    close();
    active=field;query='';page=1;
    find.value='';find.setAttribute('aria-label','Search '+field.button.dataset.registerChoice);
    field.button.setAttribute('aria-expanded','true');
    heading();more.hidden=true;box.hidden=false;
    draw([],false);position();find.focus({preventScroll:true});
    void load('');
  }
  for(const button of buttons){
    const key=button.dataset.field,slot=button.parentElement.querySelector('[data-register-selected]');
    const field={key,slot,button,values:read(slot)};
    fields.set(key,field);sync(field);
    // When a Full View column is hidden by its owner's layout, keep its
    // filter reachable beside the existing column actions.
    const cell=button.closest('th'),label=button.closest('label');
    if(cell&&fallback){
      const place=()=>{
        const target=cell.hidden||getComputedStyle(cell).display==='none'?fallback:cell;
        if(label.parentElement!==target)target.append(label);
      };
      new MutationObserver(place).observe(cell,{attributes:true,attributeFilter:['class','style','hidden']});
      place();
    }
    button.addEventListener('click',()=>active===field?close(true):open(field));
    button.addEventListener('keydown',event=>{
      if(event.key==='ArrowDown'){event.preventDefault();open(field);}
    });
  }
  rows.addEventListener('change',event=>{
    const el=event.target;
    if(!active||el.type!=='checkbox')return;
    if(el.checked)active.values.set(el.value,el.nextElementSibling.textContent);
    else active.values.delete(el.value);
    sync(active);
  });
  clear.onclick=()=>{
    active.values.clear();
    for(const el of rows.querySelectorAll('input:checked'))el.checked=false;
    sync(active);find.focus({preventScroll:true});
  };
  more.onclick=()=>retry?retry():load(query,page+1);
  box.querySelector('#asnChoiceApply').onclick=()=>{
    close();
    if(form)form.requestSubmit();else document.dispatchEvent(new Event('apex:apply-sales-columns'));
  };
  box.addEventListener('click',e=>e.stopPropagation());
  box.querySelector('#asnChoiceClose').onclick=()=>close(true);
  box.addEventListener('keydown',event=>{
    const el=event.target;
    if(event.key==='Escape'){event.preventDefault();event.stopPropagation();close(true);}
    if(el.type==='checkbox'&&event.key==='Enter'){
      event.preventDefault();if(!event.repeat)el.click();
    }
    if(el!==find&&el.type!=='checkbox')return;
    if(event.key==='ArrowDown'||event.key==='ArrowUp'){
      event.preventDefault();
      const items=[find,...rows.querySelectorAll('input')];
      items[items.indexOf(el)+(event.key==='ArrowDown'?1:-1)]?.focus();
    }
  });
  function outside(event){
    if(active&&!box.contains(event.target)&&!active.button.contains(event.target))close();
  }
  for(const type of ['pointerdown','focusin'])document.addEventListener(type,outside,true);
  window.addEventListener('resize',position);
  document.addEventListener('scroll',event=>{if(active&&event.target!==rows)position();},true);
  find.addEventListener('keydown',event=>{
    if(!['Enter','Search','Go'].includes(event.key)||event.isComposing)return;
    event.preventDefault();event.stopPropagation();
    if(!event.repeat)void load(find.value.trim());
  });
  function restore(data){
    close();
    for(const field of fields.values()){
      const value=data instanceof URLSearchParams?data.getAll(field.key):data?.[field.key];
      field.values=new Map([].concat(value||[]).filter(Boolean).map(v=>[v,v]));
      sync(field);
    }
  }
  window.ApexRegisterChoices=Object.freeze({restore,columnParams,appendChoices,close,
    invoiceSource(callback){invoiceQuery=callback;}});
  form?.addEventListener('apex:filters-cleared',()=>restore({}));
  form?.addEventListener('reset',()=>restore({}));
  window.addEventListener('popstate',()=>{historyChange=true;close();},true);
  window.addEventListener('submit',event=>{
    if(event.target===form){historyChange=false;close();}
  },true);
  document.addEventListener('apex:results-updated',event=>{
    const url=new URL(event.detail?.url||location.href);
    if(historyChange)restore(url.searchParams);
    historyChange=false;close();
    const link=document.getElementById('salesViewLink');
    if(link){
      const next=new URL(link.href);
      next.search=url.search;
      if(!fallback)next.searchParams.set('page','1');
      link.href=next.href;
      // Partial Full View refreshes replace rows, leaving sort controls in place.
      for(const sort of document.querySelectorAll('#opsTable .ops-sort-link')){
        const target=new URL(sort.href);
        const key=target.searchParams.get('sort');
        target.search=url.search;
        target.searchParams.set('sort',key);
        const down=url.searchParams.get('sort')===key&&url.searchParams.get('dir')==='asc';
        target.searchParams.set('dir',down?'desc':'asc');
        target.searchParams.set('page','1');
        sort.href=target.href;
      }
    }
  });
  window.addEventListener('apex:tab-activity',e=>{if(!e.detail.active)close();});
  document.addEventListener('visibilitychange',()=>{if(document.hidden)close();});
  for(const event of ['pagehide','apex:workspace-transition-start','apex:workspace-access-revoked']){
    window.addEventListener(event,()=>close());
  }
})();
