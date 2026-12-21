/* The normal select remains the successful form control and keyboard fallback. */
(()=>{
  const form=document.getElementById('asnFilters');
  if(!form || !HTMLDialogElement.prototype.showModal)return;
  const box=document.createElement('dialog');
  box.id='asnChoiceMenu';box.setAttribute('aria-labelledby','asnChoiceTitle');
  box.innerHTML='<header><strong id="asnChoiceTitle"></strong><button type="button" aria-label="Close">×</button></header><input id="asnChoiceFind" type="search" placeholder="Search" autocomplete="off"><div role="status"></div><div id="asnChoiceRows"></div>';
  document.body.append(box);
  const [title,close,search,note,rows]=box.querySelectorAll('strong,button,input,div');
  let active,controller,seq=0;
  function cancel(){++seq;controller?.abort();}
  function draw(list){
    const fragment=document.createDocumentFragment();
    for(const row of list){
      const b=document.createElement('button');
      b.type='button'; b.dataset.value=row.value;b.textContent=row.label;
      b.setAttribute('aria-pressed',String(active.value===row.value));fragment.append(b);
    }
    rows.replaceChildren(fragment);
  }
  async function update(){
    cancel();
    const turn=seq, key=active.name;
    controller=new AbortController();
    note.textContent='Loading…';rows.replaceChildren();
    {
      const url=new URL(location.href);
      for(const [k,v] of new FormData(form))if(k)url.searchParams.set(k,String(v).trim());
      url.searchParams.set('_facets','1');url.searchParams.set('_smart','1');url.searchParams.set('_facet_fields',key);
      url.searchParams.set('_find_'+key,search.value.trim());
      url.searchParams.delete(key);
      try{
        const res=await fetch(url,{headers:{Accept:'application/json'},redirect:'error',cache:'no-store',signal:controller.signal,erpSkipLoading:true});
        const data=await res.json();
        if(turn!==seq||!box.open)return;
        if(!res.ok||!data.ok||!data.options[key])throw Error();
        const choices=data.options[key];
        note.textContent=choices.length?(data.truncated?'Refine your search for more results.':''):'No matching choices.';
        draw([{value:'',label:active.options[0].text},...choices]);
      }catch(error){if(turn===seq)note.textContent='Could not load choices. Try searching again.';}
    }
  }
  function open(field){
    active=field;search.value='';title.textContent=field.dataset.asnChoice;
    search.setAttribute('aria-label','Search '+title.textContent);
    cancel();rows.replaceChildren();note.textContent='Press Enter to search';
    box.showModal();search.focus();
  }
  for(const field of form.querySelectorAll('[data-asn-choice]')){
    field.setAttribute('aria-haspopup','dialog');
    field.addEventListener('pointerdown',e=>{if(e.button===0){e.preventDefault();open(field);}});
    field.addEventListener('keydown',e=>{if([' ','Enter','ArrowDown'].includes(e.key)){e.preventDefault();open(field);}});
  }
  box.addEventListener('keydown',e=>{
    const b=e.target.closest('button[data-value]');
    if(e.key==='ArrowDown'){e.preventDefault();(b?b.nextElementSibling:rows.firstElementChild)?.focus();}
    if(e.key==='ArrowUp'){e.preventDefault();(b?.previousElementSibling||search).focus();}
    if(e.key==='Enter'&&e.target===search){e.preventDefault();if(!e.repeat&&!e.isComposing)void update();}
  });
  rows.onclick=e=>{
    const btn=e.target.closest('button[data-value]');if(!btn)return;
    const val=btn.dataset.value;
    if(![...active.options].some(o=>o.value===val))active.add(new Option(btn.textContent,val));
    if(val && btn.textContent)for(const opt of active.options)if(opt.value===val)opt.textContent=btn.textContent;
    active.value=val;active.dispatchEvent(new Event('change',{bubbles:true}));
    box.close();
  };
  close.onclick=()=>box.close();
  box.addEventListener('click',e=>{if(e.target===box)box.close();});
  box.addEventListener('close',()=>{cancel();active?.focus();});
  search.oninput=()=>{cancel();rows.replaceChildren();note.textContent='Press Enter to search';};
  window.addEventListener('pagehide',cancel);
})();
