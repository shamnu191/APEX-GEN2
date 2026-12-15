/* Shared Aurora controls for native Factory screens. Preferences belong to the
   authenticated Life profile; only presentation data is sent to this endpoint. */
(() => {
  'use strict';
  const source=document.getElementById('flowWorkspacePreferences');
  if(!source)return;
  const config=JSON.parse(source.textContent),settings=config.settings||{},pending=new Map();
  const fields={
    'flow.production':[['item','Item name'],['line','Order and production line'],['due','Delivery date'],['progress','Production progress']],
    'flow.quality':[['item','Item code'],['production','Production reference'],['expiry','Holding days'],['quantity','Released quantity'],['progress','Quality progress']]
  };
  const esc=v=>String(v??'').replace(/[&<>"']/g,c=>({'&':'&amp;','<':'&lt;','>':'&gt;','"':'&quot;',"'":'&#39;'}[c]));
  const prefs=screen=>settings[screen]||{};
  const tell=(rail,message,error=false)=>{
    let status=rail.querySelector('[data-ui-save-status]');
    if(!status){status=document.createElement('span');status.dataset.uiSaveStatus='';status.className='factory-ui-save-status';status.setAttribute('role','status');rail.append(status);}
    status.textContent=message;status.classList.toggle('is-error',error);
  };
  function save(screen,changes,rail){
    const run=async()=>{
      tell(rail,'Saving…');const body=new FormData();body.set('csrf_token',config.csrf);body.set('ui_screen',screen);
      for(const [key,value] of Object.entries(changes)){
        if(key==='card_fields'){body.set('ui_fields','1');value.forEach(field=>body.append('field',field));}
        else if(key==='card_widths')value.forEach(width=>body.append('width',String(width)));
        else body.set(key,String(value));
      }
      const response=await fetch(config.url,{method:'POST',body,credentials:'same-origin',erpSkipLoading:true,headers:{Accept:'application/json','X-Flow-Preferences':'1','X-CSRFToken':config.csrf}});
      const result=await response.json().catch(()=>null);
      if(!response.ok||response.redirected||!result?.ok)throw Error(result?.error||result?.message||'Display settings could not be saved.');
      settings[screen]=result.configuration;tell(rail,'Saved');return result.configuration;
    };
    const request=(pending.get(screen)||Promise.resolve()).catch(()=>{}).then(run);
    pending.set(screen,request);return request;
  }
  function layoutChanged(){document.dispatchEvent(new Event('apex:layout-sections-changed'));}
  function details(page,screen,toggle,rail){
    const apply=visible=>{
      page.dataset.factoryDetailsVisible=String(visible);toggle.setAttribute('aria-expanded',String(visible));
      const text=page.dir==='rtl'||page.closest('[dir=rtl]');
      (toggle.querySelector('[data-info-caption]')||toggle).textContent=text?(visible?'إخفاء التفاصيل العلوية':'إظهار التفاصيل العلوية'):(visible?'Hide Top Details':'Show Top Details');layoutChanged();
    };
    apply(prefs(screen).details_visible!==false);
    toggle.addEventListener('click',async()=>{
      const prior=page.dataset.factoryDetailsVisible!=='false',value=!prior;apply(value);toggle.disabled=true;
      try{await save(screen,{details_visible:value},rail);}catch(error){apply(prior);tell(rail,error.message+' Previous setting restored.',true);}finally{toggle.disabled=false;}
    });
  }
  function applyCards(page,screen){
    const setting=prefs(screen),chosen=setting.card_fields||fields[screen]?.map(([key])=>key)||[];
    for(const card of page.querySelectorAll('.aw-card-list>.aw-record')){
      const reference=card.querySelector('.record-top>strong');if(reference)reference.hidden=screen!=='flow.quality'&&setting.reference_visible===false;
      for(const node of card.querySelectorAll('[data-pq-card-field]'))node.hidden=!chosen.includes(node.dataset.pqCardField);
      if(setting.card_widths){
        let wrap=card.querySelector('.record-custom-fields');if(!wrap){wrap=document.createElement('div');wrap.className='record-custom-fields';card.append(wrap);}
        chosen.forEach((key,index)=>{const node=card.querySelector('[data-pq-card-field="'+key+'"]');if(!node)return;node.style.setProperty('--card-field-width',(setting.card_widths[index]||140)+'px');wrap.append(node);});
        for(const bottom of card.querySelectorAll('.record-bottom'))bottom.hidden=![...bottom.children].some(node=>!node.hidden);
      }
    }
  }
  function cardEditor(panel,page,screen,rail,name){
    const setting=prefs(screen),options=fields[screen];let sequence=0,rows=[];
    panel.innerHTML=`<label class="factory-reference-choice"><input id="${name}CardReference" type="checkbox" ${screen==='flow.quality'?'checked disabled':setting.reference_visible===false?'':'checked'}>Show ${screen==='flow.production'?'Production':'Batch'} Reference</label><div class="factory-card-fields"></div><div class="factory-card-actions"><button type="button" class="secondary" data-add-card-field>+ Add Field</button><button type="button" class="secondary" data-save-card-options>Save My Cards</button><small>Arrange fields with the arrows · width 30–360 px</small></div>`;
    const grid=panel.querySelector('.factory-card-fields'),add=panel.querySelector('[data-add-card-field]'),saveButton=panel.querySelector('[data-save-card-options]');
    function sync(){const chosen=new Set(rows.map(row=>row.select.value));rows.forEach((row,index)=>{row.caption.textContent='Field '+(index+1);row.up.disabled=index===0;row.down.disabled=index===rows.length-1;row.remove.disabled=rows.length===1;for(const option of row.select.options)option.disabled=option.value!==row.select.value&&chosen.has(option.value);grid.append(row.node);});add.disabled=rows.length>=options.length;}
    function append(key,width=140){
      const id=++sequence,node=document.createElement('div');node.className='factory-card-column';
      node.innerHTML=`<div class="factory-card-field-head"><label for="${name}-field-${id}"></label><div><button type="button" data-move="up" aria-label="Move field earlier">↑</button><button type="button" data-move="down" aria-label="Move field later">↓</button><button type="button" data-remove aria-label="Remove field">×</button></div></div><select id="${name}-field-${id}">${options.map(([key,label])=>`<option value="${key}">${esc(label)}</option>`).join('')}</select><label for="${name}-width-${id}">Width (pixels)</label><input id="${name}-width-${id}" type="number" min="30" max="360" step="1" value="${width}" required>`;
      const row={node,caption:node.querySelector('label'),select:node.querySelector('select'),width:node.querySelector('input'),up:node.querySelector('[data-move=up]'),down:node.querySelector('[data-move=down]'),remove:node.querySelector('[data-remove]')};row.select.value=key;
      row.select.addEventListener('change',sync);row.remove.onclick=()=>{if(rows.length<=1)return;rows=rows.filter(value=>value!==row);node.remove();sync();};
      const move=delta=>{const index=rows.indexOf(row),next=index+delta;if(next<0||next>=rows.length)return;[rows[index],rows[next]]=[rows[next],rows[index]];sync();};row.up.onclick=()=>move(-1);row.down.onclick=()=>move(1);rows.push(row);sync();
    }
    (setting.card_fields?.length?setting.card_fields:options.map(([key])=>key)).forEach((key,index)=>append(key,setting.card_widths?.[index]||140));
    add.onclick=()=>{const next=options.find(([key])=>!rows.some(row=>row.select.value===key));if(next)append(next[0]);};
    saveButton.addEventListener('click',async()=>{
      if(!rows.every(row=>row.width.reportValidity()))return;
      const card_fields=rows.map(row=>row.select.value),card_widths=rows.map(row=>Number(row.width.value));
      if(new Set(card_fields).size!==card_fields.length){tell(rail,'Choose each field only once.',true);return;}
      saveButton.disabled=true;
      try{await save(screen,{card_fields,card_widths,reference_visible:panel.querySelector('#'+name+'CardReference').checked},rail);applyCards(page,screen);}catch(error){tell(rail,error.message,true);}finally{saveButton.disabled=false;}
    });
  }
  function pq(page,screen){
    if(!page)return;
    const rail=page.querySelector('.strip-controls');if(!rail)return;
    if(!rail.dataset.factoryControls){
      rail.dataset.factoryControls='1';rail.classList.add('apex-section-controls');rail.closest('.strip').classList.add('apex-section-strip');
      const existingBack=document.getElementById('apexPageNavigation')||document.getElementById('apexPageBack'),localBack=page.querySelector('.hero .back');
      if(existingBack){const previous=existingBack.closest('#apexModuleControlStrip');localBack?.remove();rail.prepend(existingBack);if(previous&&!previous.querySelector('a,button,input,select,textarea'))previous.remove();}else if(localBack){localBack.className='apex-compact-back';rail.prepend(localBack);}
      const name=screen==='flow.production'?'production':'quality';
      const cards=document.createElement('button');cards.type='button';cards.id=name+'CardsToggle';cards.className='apex-section-toggle';cards.innerHTML='<span class="apex-section-chevron" aria-hidden="true">▸</span>Card Customization';cards.setAttribute('aria-expanded','false');cards.setAttribute('aria-controls',name+'CardOptions');
      const panel=document.createElement('div');panel.id=name+'CardOptions';panel.className='factory-card-options';panel.hidden=true;
      cardEditor(panel,page,screen,rail,name);
      rail.parentElement.append(panel);cards.addEventListener('click',()=>{panel.hidden=!panel.hidden;cards.setAttribute('aria-expanded',String(!panel.hidden));layoutChanged();});
      const info=document.createElement('button');info.id=name+'InfoToggle';info.type='button';info.className='apex-section-toggle';info.innerHTML='<span class="apex-section-chevron" aria-hidden="true">▸</span><span data-info-caption>Hide Top Details</span>';info.setAttribute('aria-controls',page.id);
      rail.querySelector('button')?.after(cards);cards.after(info);details(page,screen,info,rail);
      const filter=page.querySelector('.filters'),toggle=page.querySelector(screen==='flow.production'?'#filterToggle':'#qFilterToggle');
      if(filter&&toggle){
        toggle.classList.add('apex-section-toggle');toggle.setAttribute('aria-controls',filter.id);
        if(prefs(screen).filters_open){filter.hidden=false;toggle.setAttribute('aria-expanded','true');}
        toggle.addEventListener('click',()=>queueMicrotask(()=>save(screen,{filters_open:!filter.hidden},rail).catch(error=>tell(rail,error.message,true))));
      }
    } else {
      // The common Back link follows the active view when tabs switch in place.
      const back=document.getElementById('apexPageNavigation')||document.getElementById('apexPageBack');if(back&&rail.parentElement.offsetParent!==null&&back.parentElement!==rail)rail.prepend(back);
    }
    applyCards(page,screen);fullButtons();
  }
  function native(){
    const root=document.getElementById('ff');if(!root)return;
    const rail=root.querySelector('#ff-controls .apex-section-controls'),info=root.querySelector('#ff-info-toggle');if(!rail||!info)return;
    const content=root.querySelector('#ff-content');
    const tagHeadings=()=>{for(const node of content.querySelectorAll(':scope>h1,:scope>h2,:scope>.ff-toolbar,:scope>.ff-card>.ff-toolbar:first-child,:scope>.ff-card>.ff-register-head')){
        if(node.matches('h1,h2'))node.dataset.factoryTopDetails='';
        else for(const heading of node.querySelectorAll('h1,h2'))heading.dataset.factoryTopDetails='';
        // Add/Save/Create and related-view actions remain available even when
        // their neighbouring heading has been collapsed.
      }};
    tagHeadings();
    new MutationObserver(changes=>{if(changes.some(change=>[...change.addedNodes].some(node=>node.nodeType===1&&(node.matches('h1,h2,.ff-toolbar,.ff-card')||node.querySelector('h1,h2')))))tagHeadings();}).observe(content,{childList:true,subtree:true});
    details(root,config.screen,info,rail);
    const filter=root.querySelector('#ff-control-panels form'),toggle=root.querySelector('#ff-filters-toggle');
    if(filter&&toggle&&!toggle.hidden){
      if(prefs(config.screen).filters_open){filter.hidden=false;toggle.setAttribute('aria-expanded','true');}
      toggle.addEventListener('click',()=>queueMicrotask(()=>save(config.screen,{filters_open:!filter.hidden},rail).catch(error=>tell(rail,error.message,true))));
    }
    // Native PO and Sales Order card customisation keeps its current field
    // form and server handler; only the common control row is shared.
  }
  function fullButtons(){
    const root=document.getElementById('pq-workspace');if(!root)return;
    for(const button of root.querySelectorAll('[data-pq-full-view]')){
      const active=root.classList.contains('pq-full-view');button.setAttribute('aria-pressed',String(active));button.title=active?'Return to the list and preview':'Expand this right panel';
      const caption=button.querySelector('[data-full-view-caption]');if(caption)caption.textContent=active?'Exit Full View':'Full View';
    }
  }
  const fullButton=()=>'<button type="button" class="secondary pq-full-view-toggle" data-pq-full-view aria-pressed="false"><svg class="icon" viewBox="0 0 24 24" aria-hidden="true"><path d="M8 3H3v5m13-5h5v5M3 16v5h5m13-5v5h-5"/></svg><span data-full-view-caption>Full View</span></button>';
  function setFullView(root,enabled){
    const preview=root.querySelector(root.dataset.mode==='quality'?'#qDetail':'#production-preview');
    if(preview){preview._pqScroll??={};preview._pqScroll[root.classList.contains('pq-full-view')?'full':'split']=preview.scrollTop;}
    root.classList.toggle('pq-full-view',enabled);fullButtons();layoutChanged();
    requestAnimationFrame(()=>{if(preview)preview.scrollTop=preview._pqScroll[enabled?'full':'split']??preview.scrollTop;});
  }
  document.addEventListener('click',event=>{
    const toggle=event.target.closest('[data-pq-full-view]');if(!toggle)return;const root=toggle.closest('#pq-workspace');if(!root)return;
    setFullView(root,!root.classList.contains('pq-full-view'));
  });
  document.addEventListener('keydown',event=>{
    if(event.key!=='Escape')return;const root=document.getElementById('pq-workspace');
    if(root?.classList.contains('pq-full-view')&&!root.querySelector('dialog[open]')){setFullView(root,false);event.preventDefault();}
  });
  window.ApexFactoryControls={pq,refresh:()=>{fullButtons();},fullButton};native();
})();
