/* One lookup per deliberate submission. The frame and its user own all state. */
(()=>{
 'use strict';
 const $=id=>document.getElementById(id),btn=$('apexQuickJump');
 if(!btn||btn.dataset.bound)return;
 btn.dataset.bound='yes';
 const panel=$('apexJumpPopover'),box=$('quickPanel'),form=$('jumpForm'),query=$('jumpQuery'),clear=$('jumpClear'),submit=$('jumpSubmit'),res=$('jumpResults');
 document.body.append(panel);
 const paths={"search": "M17 10a7 7 0 1 1-14 0 7 7 0 1 1 14 0ZM15 15l6 6", "x": "M6 6l12 12M6 18 18 6", "building": "M3 21h18M5 21V4h10v17m0-13h4v13M8 8h4m-4 4h4m-4 4h2", "factory": "M3 21V10l6-3v4l6-3v3l3-1V4h3v17ZM7 16h1m3 0h1m3 0h1", "section": "M4 5h16a2 2 0 0 1 2 2v11a2 2 0 0 1-2 2H4a2 2 0 0 1-2-2V7a2 2 0 0 1 2-2ZM2 10h20M7 5v5", "next": "m9 6 6 6-6 6", "tasks": "M9 5h11M9 12h11M9 19h11M3 5l1 1 2-2M3 12l1 1 2-2M3 19l1 1 2-2", "so": "M8 5H5a1 1 0 0 0-1 1v14a1 1 0 0 0 1 1h14a1 1 0 0 0 1-1V6a1 1 0 0 0-1-1h-3M8 3h8v4H8zM8 12h8m-8 4h5", "invoice": "M5 3h14v18l-3.5-2-3.5 2-3.5-2L5 21V3Zm4 5h6M9 12h6M9 16h3", "delivery": "M3 17V5h11v12H9m5-9h4l4 5v4h-2m-6 0h2M2 17h3m4 1a2 2 0 1 1-4 0 2 2 0 1 1 4 0Zm11 0a2 2 0 1 1-4 0 2 2 0 1 1 4 0ZM14 13h8", "asn": "M3 7l9-5 9 5v10l-9 5-9-5zM3 7l9 5 9-5M12 12v10M7.5 4.5l9 5v4", "schedule": "M3 6q0-2 2-2h14q2 0 2 2v13q0 2-2 2H5q-2 0-2-2ZM7 2v4M17 2v4M3 9h18m-13 6 3 3 5-5", "shelf": "M2 21V8l10-5 10 5v13M6 21V10h12v11M6 14h12M6 18h12", "moveOut": "M10 4H5a2 2 0 0 0-2 2v12a2 2 0 0 0 2 2h5m-1-8h12m-5-5 5 5-5 5", "date": "M5 5h14a2 2 0 0 1 2 2v12a2 2 0 0 1-2 2H5a2 2 0 0 1-2-2V7a2 2 0 0 1 2-2ZM7 3v4M17 3v4M3 10h18", "panels": "M5 4h14q2 0 2 2v12q0 2-2 2H5q-2 0-2-2V6q0-2 2-2ZM10 4v16M3 9h7M3 14h7"};
 const svg=key=>{
   const ns='http://www.w3.org/2000/svg',s=document.createElementNS(ns,'svg'),p=document.createElementNS(ns,'path');
   s.setAttribute('viewBox','0 0 24 24');s.setAttribute('class','i');s.setAttribute('aria-hidden','true');
   p.setAttribute('d',paths[key]||paths.so);s.append(p);return s;
 };
 for(const i of [btn,...box.querySelectorAll('[data-glyph]')])i.prepend(svg(i.dataset.glyph));
 const node=(tag,cls,text='')=>{const el=document.createElement(tag);el.className=cls;el.textContent=text;return el;};
 const user=btn.dataset.user, workspace=btn.dataset.workspace, session=document.body.dataset.workspaceUserId;
 let request=0,current,controller;
 const valid=()=>!panel.hidden&&window.ApexTabActivity?.active!==false&&window.ApexTabs?.active!==false&&
   document.body.dataset.workspace===workspace&&document.body.dataset.workspaceUserId===session&&
   document.body.dataset.sidebarUser===user&&document.contains(btn)&&!document.documentElement.hasAttribute('data-apex-suspended');
 function place(){
   if(panel.hidden)return;
   const rect=btn.getBoundingClientRect(),w=panel.offsetWidth,mid=rect.left+rect.width/2;
   const y=Math.max(rect.bottom+14,btn.closest('header').getBoundingClientRect().bottom+3);
   const edge=Math.min(44,innerWidth-(document.querySelector('.topbar .profile-chip')?.getBoundingClientRect().right||0));
   const x=Math.max(12,Math.min(innerWidth-w-12,Math.max(mid-w+24,Math.min(innerWidth-w-edge,mid-20))));
   panel.style.top=y+'px';panel.style.left=x+'px';
   panel.style.setProperty('--stem',Math.min(w-18,Math.max(18,mid-x))+'px');
   panel.style.setProperty('--jumpH',Math.max(80,(window.visualViewport?.height||innerHeight)-y-16)+'px');
 }
 function cancel(){
   request++;controller?.abort();controller=null;current=null;
   submit.disabled=false;form.removeAttribute('aria-busy');
 }
 function close(restore=false){
   if(panel.hidden)return;
   cancel();panel.hidden=true;btn.setAttribute('aria-expanded','false');
   query.value='';res.replaceChildren();clear.hidden=true;
   if(restore)btn.focus({preventScroll:true});
 }
 function reset(){
   cancel();clear.hidden=!query.value;box.scrollTop=0;
   const intro=node('div','jExamples');
   intro.append(node('p','jHelp','Type an exact reference and press Enter to find linked records.'));
   res.replaceChildren(intro);
 }
 function message(title,help){
   const text=node('div','jEmpty');
   text.append(svg('search'),node('b','',title),help);res.replaceChildren(text);
   query.focus({preventScroll:true});query.select();
 }
 async function navigate(group){
   if(!valid()||!current||current.value!==query.value.trim()||!current.rows.includes(group))return;
   const url=new URL(group.url,location.href);
   if(url.origin!==location.origin||(workspace==='life')!==url.pathname.startsWith('/life/'))return;
   close();
   const token=request;
   const same=()=>request===token&&document.body.dataset.workspaceUserId===session&&
     document.body.dataset.sidebarUser===user&&document.body.dataset.workspace===workspace;
   if(window.ApexJumpNavigate)await window.ApexJumpNavigate(url.href,same);
   else {
     const dirty=window.ApexWorkspaceSwitch?.hasUnsavedChanges?.()||document.querySelector('[data-workspace-dirty=true],[data-unsaved-changes=true]');
     if(dirty&&!(await window.erpDiscard()))return;
     if(same())window.location.assign(url.href);
   }
 }
 function render(rows){
   const groups=node('div','jResults');
   for(const direct of [true,false]){
     const entries=rows.filter(r=>r.direct===direct);
     if(!entries.length)continue;
     const group=node('div','jGroup'),label=node('div','jChoice');
     label.append(node('span','',direct?'Exact matches':'Linked records'),node('span','resultTotal',entries.length+' submodule'+(entries.length===1?'':'s')));
     group.append(label);
     for(const row of entries){
       const item=node('button','jLink'),icon=node('span','jBadge '+row.color);
       item.type='button';item.dataset.destination=row.key;item.id='match-'+row.key;
       icon.append(svg(row.icon));item.append(icon,node('b','',row.name),node('span','matchCount',row.count.toLocaleString()),svg('next'));
       item.onclick=()=>navigate(row);group.append(item);
     }
     groups.append(group);
   }
   res.replaceChildren(groups);box.scrollTop=0;
 }
 btn.onclick=()=>{
   if(!panel.hidden){close(true);return;}
   window.dispatchEvent(new Event('apex:inbox-open'));
   for(const id of ['workspaceProfileButton','auroraLauncherTrigger']){
     const other=$(id);if(other?.getAttribute('aria-expanded')==='true')other.click();
   }
   reset();panel.hidden=false;btn.setAttribute('aria-expanded','true');place();
   query.focus({preventScroll:true});
 };
 $('jumpClose').onclick=()=>close(true);
 query.oninput=reset;clear.onclick=()=>{query.value='';reset();query.focus();};
 form.onsubmit=async e=>{
   e.preventDefault();
   const value=query.value.trim();if(!value||!valid()){query.focus();return;}
   if(controller)return;
   const token=++request;
   controller=new AbortController();submit.disabled=true;form.setAttribute('aria-busy','true');
   res.replaceChildren(node('p','jExamples','Searching…'));
   const live=()=>token===request&&valid()&&query.value.trim()===value;
   try{
     const reply=await fetch(btn.dataset.source,{method:'POST',cache:'no-store',credentials:'same-origin',redirect:'error',
       signal:controller.signal,erpSkipLoading:true,
       headers:{'Content-Type':'application/json',Accept:'application/json','X-CSRFToken':document.querySelector('meta[name=csrf-token]')?.content||''},
       body:JSON.stringify({value,user,workspace})});
     if(!live())return;
     if(!reply.ok)throw Error();
     const data=await reply.json();
     if(!live())return;
     if(data.user!==user||data.workspace!==workspace){close();return;}
     if(!Array.isArray(data.rows))throw Error();
     current={value,rows:data.rows};
     if(!data.rows.length)message('No matching records.','Check the number and any leading zeros.');
     else if(data.rows.length===1)navigate(data.rows[0]);
     else {render(data.rows);query.focus({preventScroll:true});}
   }catch(error){
     if(live()&&error.name!=='AbortError')message('Search unavailable.','Try again or reopen this workspace.');
   }finally{
     if(token===request){controller=null;submit.disabled=false;form.removeAttribute('aria-busy');}
   }
 };
 window.addEventListener('keydown',e=>{
   if(panel.hidden)return;
   if(e.key==='Escape'){e.stopImmediatePropagation();e.preventDefault();close(true);return;}
   if(!['ArrowDown','ArrowUp'].includes(e.key)||!panel.contains(e.target))return;
   const options=[...res.querySelectorAll('[data-destination]')];if(!options.length)return;
   e.preventDefault();e.stopPropagation();const n=options.indexOf(e.target);
   if(n===0&&e.key==='ArrowUp')query.focus();
   else options[n<0?(e.key==='ArrowUp'?options.length-1:0):(n+(e.key==='ArrowDown'?1:-1)+options.length)%options.length].focus();
 },true);
 for(const ev of ['pointerdown','click','focusin'])window.addEventListener(ev,e=>{
   if(!panel.hidden&&!btn.contains(e.target)&&!panel.contains(e.target))close();
 },true);
 window.addEventListener('resize',place);window.visualViewport?.addEventListener('resize',place);
 window.addEventListener('apex:tab-activity',()=>{request++;close();});
 for(const ev of ['pagehide','apex:workspace-transition-start','apex:workspace-access-revoked'])window.addEventListener(ev,()=>close());
})();
