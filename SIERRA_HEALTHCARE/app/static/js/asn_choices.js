/* Draft selections live in this form. Only a main submit publishes them
 * to the applied URL used by paging, summaries and Excel. */
(()=>{
  'use strict';
  const form=document.getElementById('asnFilters');
  if(!form?.querySelector('button[data-asn-choice]') || form.dataset.choicesBound)return;
  form.dataset.choicesBound='1';
  const fields=new Map(),cache=new Map();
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
    <input id="asnChoiceFind" type="search" autocomplete="off" placeholder="Search · Press Enter">
    <div id="asnChoiceStatus" role="status"></div>
    <div id="asnChoiceRows" data-enter-managed></div>
    <button type="button" id="asnChoiceMore" hidden>More choices</button>`;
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
    button.querySelector('span').textContent=caption;
    button.title=names.join(' · ')||caption;
    button.setAttribute('aria-label',button.dataset.asnChoice+' — '+caption);
    button.classList.toggle('has-selection',values.size>0);
    const fragment=document.createDocumentFragment();
    for(const [value,label] of values){
      const input=document.createElement('input');
      input.type='hidden';input.name=key;input.value=value;input.dataset.label=label;
      fragment.append(input);
    }
    slot.replaceChildren(fragment);
    if(field===active)clear.disabled=!values.size;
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
  function optionURL(term,number){
    // Header criteria come from the last applied register. Link both draft
    // dimensions, omitting the one being searched so more choices can be added.
    const url=new URL(location.href),params=url.searchParams;
    for(const key of ['page','per_page','order','open_booking'])params.delete(key);
    for(const field of fields.values()){
      params.delete(field.key);
      if(field!==active)for(const value of field.values.keys())params.append(field.key,value);
    }
    params.set('_facets','1');params.set('_facet_fields',active.key);
    params.set('_choice_page',number);params.set('_find_'+active.key,term);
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
    if(!append&&!query)for(const [value,label] of active.values)add(value,label);
    for(const option of options)add(option.value,option.label);
    rows.append(fragment);
    if(!append)rows.scrollTop=0;
  }
  async function load(term,number=1,reuse=false){
    const url=optionURL(term,number),key=active.key,append=number>1;
    cancel();
    const own=new AbortController();controller=own;
    const timer=setTimeout(()=>own.abort(),15000);
    more.disabled=true;status.textContent='Loading…';
    try{
      const entry=reuse&&cache.get(url.href);
      let data=entry && performance.now()-entry.fetched<60000 && entry.data;
      if(!data){
        const response=await fetch(url,{headers:{Accept:'application/json'},redirect:'error',
          cache:'no-store',signal:own.signal,erpSkipLoading:true});
        if(!response.ok)throw Error();
        data=await response.json();
        if(controller!==own)return;
        if(!data.ok||!Array.isArray(data.options?.[key]))throw Error();
        if(!term&&!append){
          if(cache.size>=8)cache.delete(cache.keys().next().value);
          cache.set(url.href,{data,fetched:performance.now()});
        }
      }
      query=term;page=number;
      const options=data.options[key];
      draw(options,append);
      more.hidden=!data.more;
      status.textContent=options.length?'':(term?'No matching choices.':'No matching choices for these filters.');
    }catch(error){
      if(controller===own)status.textContent='Could not load choices. Press Enter to retry.';
    }finally{
      clearTimeout(timer);
      if(controller===own){controller=null;more.disabled=false;position();}
    }
  }
  function open(field){
    close();
    active=field;query='';page=1;
    title.textContent=field.button.dataset.asnChoice;
    find.value='';find.setAttribute('aria-label','Search '+title.textContent);
    field.button.setAttribute('aria-expanded','true');
    clear.disabled=!field.values.size;more.hidden=true;box.hidden=false;
    draw([],false);position();find.focus({preventScroll:true});
    void load('',1,true);
  }
  for(const button of form.querySelectorAll('[data-asn-choice]')){
    const key=button.dataset.field,slot=form.querySelector('[data-asn-selected="'+key+'"]');
    const field={key,slot,button,values:read(slot)};
    fields.set(key,field);sync(field);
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
  more.onclick=()=>load(query,page+1);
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
  function bind(el,action){
    if(window.ApexEnter)return window.ApexEnter.bind(el,action);
    el.addEventListener('keydown',event=>{
      if(event.key!=='Enter'||event.isComposing)return;
      event.preventDefault();if(!event.repeat)action();
    });
  }
  bind(find,()=>load(find.value.trim()));
  const submit=document.getElementById('asnApplyFilters');
  for(const el of form.querySelectorAll('input:not([type=hidden]),select')){
    bind(el,()=>form.requestSubmit(submit));
  }
  form.addEventListener('apex:filters-cleared',()=>{
    close();for(const field of fields.values()){field.values.clear();sync(field);}
  });
  window.addEventListener('popstate',()=>{historyChange=true;close();},true);
  window.addEventListener('submit',event=>{
    if(event.target===form){historyChange=false;close();}
  },true);
  form.addEventListener('apex:asn-filter-labels',event=>{
    const fresh=event.detail;
    for(const field of fields.values()){
      const returned=read(fresh.querySelector('[data-asn-selected="'+field.key+'"]'));
      if(historyChange)field.values=returned;
      else for(const [key,label] of returned)if(field.values.has(key))field.values.set(key,label);
      sync(field);
    }
    historyChange=false;
  });
  document.addEventListener('apex:business-record-saved',()=>cache.clear());
  document.addEventListener('apex:results-updated',()=>{cache.clear();close();});
  for(const event of ['pagehide','apex:workspace-transition-start','apex:workspace-access-revoked']){
    window.addEventListener(event,()=>{close();cache.clear();});
  }
})();
