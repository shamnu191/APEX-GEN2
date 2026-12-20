/* Uses the active tab's shared count stream. No independent listener connection or timer. */
(()=>{
  'use strict';
  const $=id=>document.getElementById(id);
  const trigger=$('apexTasksInbox'),badge=$('apexTasksCount'),panel=$('apexTaskPanel'),list=$('apexInboxList');
  if(!trigger||!panel||trigger.dataset.bound)return;
  trigger.dataset.bound='yes';
  document.body.append(panel);
  let controller,serial=0,summary;
  const active=()=>window.ApexTabActivity?.active!==false;
  const node=(tag,txt,style)=>{
    const el=document.createElement(tag);el.textContent=txt||'';if(style)el.className=style;return el;
  };
  const position=()=>{
    const rect=trigger.getBoundingClientRect();
    panel.style.right=Math.max(8,Math.min(innerWidth-panel.offsetWidth-8,innerWidth-rect.right))+'px';
    const top=rect.bottom+7;panel.style.top=top+'px';
    panel.style.maxHeight=Math.max(140,innerHeight-top-12)+'px';
  };
  function hide(focus=false) {
    if(panel.hidden)return;
    ++serial;controller?.abort();panel.hidden=true;list.replaceChildren();
    trigger.setAttribute('aria-expanded','false');if(focus)trigger.focus();
  }
  async function load(before='',refresh=false) {
    if(panel.hidden||!active())return;
    const url=new URL(panel.dataset.source,location.href);
    if(before)url.searchParams.set('before',before);
    const turn=++serial;controller?.abort();controller=new AbortController();
    if(!before&&!refresh)list.replaceChildren(node('p','Loading tasks…'));
    const more=$('apexInboxMore');
    if(more)more.disabled=true;
    try{
      const res=await fetch(url,{headers:{Accept:'application/json'},signal:controller.signal,redirect:'error',cache:'no-store',erpSkipLoading:true});
      if(!res.ok)throw Error();
      const data=await res.json();
      if(turn!==serial || !active() || panel.hidden)return;
      if(data.workspace!==panel.dataset.workspace||String(data.user_id)!==panel.dataset.user||!data.ok)throw Error();
      const fragment=document.createDocumentFragment();
      for(const item of data.items){
        const entry=node('a');entry.id='apexTaskEntry_'+item.id;entry.href=item.url;
        const status=node('b',item.status==='IN_PROGRESS'?'In Progress':'Open',item.status);
        const title=node('strong',item.title);
        const text=node('small',item.reference+' · '+item.assigner+' · '+(item.due?item.due.split('-').reverse().join('/'):'No deadline'));
        entry.append(title,status,text);fragment.append(entry);
      }
      if(data.next){
        const next=node('button','Show more');next.type='button';next.id='apexInboxMore';
        next.onclick=()=>load(data.next);fragment.append(next);
      }
      const first=fragment.firstElementChild;
      const focus=document.activeElement;
      if(before){more?.remove();list.append(fragment);if(focus===more)first?.focus();}
      else{
        const onList=list.contains(focus), scroll=list.scrollTop;
        list.replaceChildren(fragment);
        if(!data.items.length)list.append(node('p','No unresolved tasks.'));
        if(onList)($(focus.id)||$('apexInboxClose')).focus({preventScroll:true});
        list.scrollTop=scroll;
      }
    }catch(error){
      if(turn!==serial||error.name==='AbortError')return;
      const retry=node('button','Unable to load tasks. Try again.');retry.type='button';retry.onclick=()=>load();list.replaceChildren(retry);
    }
  }
  function paint(data){
    const changed=summary&&(summary.count!==data.count||summary.updated!==data.updated);
    summary=data;
    badge.textContent=data.count.toLocaleString();badge.hidden=data.count===0;
    trigger.setAttribute('aria-label','Tasks inbox, '+data.count+' unresolved');
    if(!data.cached&&(data.ids?.length||changed||data.force)){
      if(!panel.hidden)load('',true);
      if(data.ids?.length||changed)window.dispatchEvent(new CustomEvent('apex:task-update',{detail:{ids:data.ids||[]}}));
    }
  }
  window.addEventListener('apex:inbox-summary',e=>paint(e.detail));
  if(window.apexInboxSummary)paint(window.apexInboxSummary);
  trigger.addEventListener('click',()=>{
    if(!panel.hidden){hide(true);return;}
    window.dispatchEvent(new Event('apex:inbox-open'));
    for(const id of ['workspaceProfileButton','auroraLauncherTrigger']){
      const b=$(id);if(b?.getAttribute('aria-expanded')==='true')b.click();
    }
    panel.hidden=false;trigger.setAttribute('aria-expanded','true');position();load();
    $('apexInboxClose').focus({preventScroll:true});
  });
  $('apexInboxClose').onclick=()=>hide(true);
  window.addEventListener('click',e=>{
    if(panel.hidden||trigger.contains(e.target))return;
    if(!panel.contains(e.target)){hide();return;}
    const a=e.target.closest('a[href]');
    if(a){
      if(!e.ctrlKey&&!e.metaKey&&!e.shiftKey&&window.ApexTabs?.preserveDraftForInbox?.(a.href))e.preventDefault();
      // Leave the anchor mounted until its default navigation runs.
      setTimeout(()=>hide(),0);
    }
  },true);
  document.addEventListener('keydown',e=>{
    if(panel.hidden)return;
    if(e.key==='Escape'){e.preventDefault();hide(true);}
    if(['ArrowDown','ArrowUp'].includes(e.key)&&panel.contains(e.target)){
      const controls=[...panel.querySelectorAll('a,button:not(:disabled)')];
      e.preventDefault();controls[(controls.indexOf(document.activeElement)+(e.key==='ArrowDown'?1:-1)+controls.length)%controls.length].focus();
    }
  });
  document.addEventListener('focusin',e=>{if(!panel.hidden&&!panel.contains(e.target)&&!trigger.contains(e.target))hide();});
  window.addEventListener('resize',()=>{if(!panel.hidden)position();});
  window.addEventListener('apex:tab-activity',e=>{if(!e.detail.active)hide();});
  for(const ev of ['pagehide','apex:workspace-transition-start','apex:workspace-access-revoked'])window.addEventListener(ev,()=>hide());
})();
