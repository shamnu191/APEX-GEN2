(()=>{
'use strict';
const host=document.getElementById('apexTaskDesk');
if(!host||host.shadowRoot)return;
const root=host.attachShadow({mode:'open'}),cfg=host.dataset,me=cfg.viewer;
const fragment=host.querySelector('template').content.cloneNode(true);
const style=fragment.querySelector('link');
const $=id=>root.getElementById(id),all=(q,node=root)=>Array.from(node.querySelectorAll(q));
const theme=()=>host.toggleAttribute('data-dark',document.documentElement.dataset.theme==='dark');
theme();
new MutationObserver(theme).observe(document.documentElement,{attributes:true,attributeFilter:['data-theme']});
function fit(){
 if(!host.isConnected||!host.offsetWidth)return;
 host.style.height=Math.max(210,Math.floor(innerHeight-host.getBoundingClientRect().top-12))+'px';
}
style.onload=()=>{$('taskStage').hidden=false;fit();applyWidth();checkBody();sizeReply()};
style.onerror=()=>{$('taskStage').hidden=false};
root.append(fragment);
const endpoint=new URL(cfg.base,location.href);
const attachments=window.ApexTaskFiles?.(cfg);
const prefix='apex.tasks.v1.'+cfg.workspace+'.'+me+'.';
const esc=s=>String(s??'').replace(/[&<>"']/g,c=>({'&':'&amp;','<':'&lt;','>':'&gt;','"':'&quot;',"'":'&#39;'}[c]));
const circle='M21 12a9 9 0 1 1-18 0 9 9 0 1 1 18 0Z';
const paths={
down:'m6 9 6 6 6-6',back:'M20 12H4m7-7-7 7 7 7',prev:'m15 6-6 6 6 6',next:'m9 6 6 6-6 6',
search:'M17 10a7 7 0 1 1-14 0 7 7 0 1 1 14 0ZM15 15l6 6',
tune:'M3 7h4m5 0h9M3 17h9m5 0h4M12 7a2.5 2.5 0 1 1-5 0 2.5 2.5 0 1 1 5 0ZM17 17a2.5 2.5 0 1 1-5 0 2.5 2.5 0 1 1 5 0Z',
sort:'M8 20V4m-4 4 4-4 4 4m4-4v16m-4-4 4 4 4-4',
open:circle,progress:circle,resolved:circle+'M8 12l3 3 5-6',closed:'M6 10h12a2 2 0 0 1 2 2v7a2 2 0 0 1-2 2H6a2 2 0 0 1-2-2v-7a2 2 0 0 1 2-2ZM7 10V7a5 5 0 0 1 10 0v3M12 14v3',cancelled:circle+'M9 9l6 6m0-6-6 6',
x:'M6 6l12 12M6 18 18 6',plus:'M4 12h16M12 4v16',tick:'M4 12l5 5L20 6',play:'M7 4v16l13-8Z',
flag:'M5 21V4a8 8 0 0 1 7 0 8 8 0 0 0 7 0v10a8 8 0 0 1-7 0 8 8 0 0 0-7 0',
clock:circle+'M12 7v5l3 2',date:'M5 5h14a2 2 0 0 1 2 2v12a2 2 0 0 1-2 2H5a2 2 0 0 1-2-2V7a2 2 0 0 1 2-2ZM7 3v4M17 3v4M3 10h18',
mine:'M16 7a4 4 0 1 1-8 0 4 4 0 1 1 8 0ZM4 21v-2c0-7 16-7 16 0v2',
team:'M13 7a3.5 3.5 0 1 1-7 0 3.5 3.5 0 1 1 7 0ZM2 20v-2c0-6 15-6 15 0v2M17 4a3.5 3.5 0 0 1 0 7M19 14q3 1 3 5',
reassign:'M13 7a3.5 3.5 0 1 1-7 0 3.5 3.5 0 1 1 7 0ZM2 20v-1.5c0-3.8 5.5-5.1 10-4M14 18h8m-3-3 3 3-3 3',
assign:'M13 7a3.5 3.5 0 1 1-7 0 3.5 3.5 0 1 1 7 0ZM2 20v-1.5c0-3.8 5.5-5.1 10-4M15 17h7m-3.5-3.5v7',
send:'M21 3 3 10l7 4 4 7 7-18ZM10 14 21 3',
chat:'M5 4h14a2 2 0 0 1 2 2v10a2 2 0 0 1-2 2H9l-6 3V6a2 2 0 0 1 2-2ZM8 9h8m-8 4h5',
history:'M3 11A9 9 0 1 1 5 18M3 5v6h6M12 7v5l3 2',
building:'M3 21h18M5 21V4h10v17m0-13h4v13M8 8h4m-4 4h4m-4 4h2',
factory:'M3 21V10l6-3v4l6-3v3l3-1V4h3v17ZM7 16h1m3 0h1m3 0h1',
bell:'M5.5 10a6.5 6.5 0 0 1 13 0c0 5 1.8 5.8 2.5 7H3c.7-1.2 2.5-2 2.5-7M10 21h4M12 2v1',
panels:'M5 4h14q2 0 2 2v12q0 2-2 2H5q-2 0-2-2V6q0-2 2-2ZM10 4v16M3 9h7M3 14h7',
expand:'M9 4H4v5m11-5h5v5M4 15v5h5m11-5v5h-5',
fold:'M4 9h5V4m11 5h-5V4M4 15h5v5m11-5h-5v5',
copy:'M10 8h9q2 0 2 2v9q0 2-2 2h-9q-2 0-2-2v-9q0-2 2-2ZM15 5q0-2-2-2H5Q3 3 3 5v8q0 2 2 2',
tasks:'M9 5h11M9 12h11M9 19h11M3 5l1 1 2-2M3 12l1 1 2-2M3 19l1 1 2-2',
reset:'M3 11A9 9 0 1 1 5 18M3 5v6h6',
edit:'m13 6 5 5M3 21l5-1L21 7q1-1 0-2l-2-2q-1-1-2 0L4 16Z',
inbox:'M3 13l3-9h12l3 9v7H3ZM3 13h5l2 3h4l2-3h5',
info:circle+'M12 11v5M12 7.5v.1'
};
const icon=n=>`<svg class="i ic-${n}" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="1.85" stroke-linecap="round" stroke-linejoin="round" aria-hidden="true"><path d="${paths[n]||''}"/>${n==='progress'?'<path d="M12 6a6 6 0 0 1 0 12Z" fill="currentColor" stroke="none"/>':''}</svg>`;
all('[data-icon]').forEach(e=>e.outerHTML=icon(e.dataset.icon));
const counter=n=>`<span class="counter">${n}</span>`;
const statuses=['Open','In progress','Resolved','Closed','Cancelled'],signs=['open','progress','resolved','closed','cancelled'];
const priorityNames=['Low','Normal','High','Urgent'];
const scopeNames={mine:'My tasks',created:'Assigned by me',team:'Team tasks'};
const scopeIcons={mine:'mine',created:'send',team:'team'};
const sorts={updated:'Last updated',deadline:'Due date',priority:'Highest priority',newest:'Newest first',oldest:'Oldest first'};
const D=86400000,bizDay=(t=Date.now())=>Math.floor((t+10800000)/D), dateObj=d=>new Date(d*D+12*3600000);
const fmt=(opts,locale='en-GB')=>new Intl.DateTimeFormat(locale,{...opts,timeZone:'Asia/Riyadh'});
const md=fmt({day:'numeric',month:'short'}),mdy=fmt({day:'numeric',month:'short',year:'numeric'}),hm=fmt({hour:'numeric',minute:'2-digit',hour12:true},'en-US');
const showDate=d=>window.ApexDates.format(dateObj(d).toISOString());
const stamp=t=>`${bizDay(t)===bizDay()?'Today':bizDay(t)===bizDay()-1?'Yesterday':showDate(bizDay(t))} · ${hm.format(t)}`;
const fullStamp=t=>mdy.format(t)+' · '+hm.format(t);
const shortNames=a=>a.map(i=>fullName(i)).join(', ');
const firstPrefs=()=>({ref:true,who:true,due:true,flag:true,compact:false,width:0,size:10,sort:'updated'});
const blank=()=>({q:'',s:'',p:'',owner:'',author:'',due:'unresolved'});
const read=key=>{try{return JSON.parse(localStorage.getItem(prefix+key))}catch{return null}};
const write=(key,value)=>{try{localStorage.setItem(prefix+key,JSON.stringify(value));return true}catch{return false}};

const mobile=matchMedia('(max-width:860px)'),people={'0':['System','']};
let prefs={...firstPrefs(),...read('settings')},drafts={};
try{drafts=JSON.parse(sessionStorage.getItem(prefix+'drafts')||'{}')||{}}catch{}
if(![5,10,20,50].includes(prefs.size))prefs.size=10;
if(!Object.hasOwn(sorts,prefs.sort))prefs.sort='updated';
const cache=()=>write('settings',prefs);
const saveDrafts=()=>{try{sessionStorage.setItem(prefix+'drafts',JSON.stringify(drafts))}catch{}};
let filters=blank(),scope=cfg.tab,page=1,chosen=cfg.chosen||null,results=[],tab='chat',focused=false,showTask=!!chosen;
let totalRows=0,counts={},quickCounts={unresolved:0,late:0,all:0},selection=null;
const current=()=>selection?.id===chosen?selection:null;
const params=new URLSearchParams(location.search);
let actionScope=cfg.chosen?'':params.get('action_required')||'';
if(cfg.chosen&&cfg.quick==='all')filters.due='all';
if(!cfg.chosen){
 filters.q=params.get('q')||'';$('search').value=filters.q;
 const state=['OPEN','IN_PROGRESS','RESOLVED','CLOSED','CANCELLED'].indexOf(params.get('status'));
 filters.s=params.get('status')==='ACTION_REQUIRED'?'active':state<0?'':String(state);
 if(state>=2)filters.due='all';
 const p=['LOW','NORMAL','HIGH','URGENT'].indexOf(params.get('priority'));
 filters.p=p<0?'':String(p);
 for(const k of ['assigned_to','assigned_by'])if(params.get(k))filters[k]=params.get(k);
}
let proposed={...filters};
const fullName=i=>people[i]?.[0]||'Unknown user';
const suspended=()=>document.documentElement.hasAttribute('data-apex-suspended');
let queryVersion=0,detailVersion=0,filterVersion=0,lookupVersion=0,pending=false;
const randomToken=()=>Array.from(crypto.getRandomValues(new Uint8Array(24)),n=>n.toString(16).padStart(2,'0')).join('');
async function api(path,query={},form=null){
 const url=new URL(path||'./',endpoint);
 url.search=new URLSearchParams({_desk:'1',...query});
 const headers={'Accept':'application/json','X-Requested-With':'XMLHttpRequest'};
 if(form){
  form.set('workspace',cfg.workspace);form.set('viewer',me);
  headers['X-CSRFToken']=document.querySelector('meta[name=csrf-token]')?.content||'';
 }
 const response=await fetch(url,{method:form?'POST':'GET',headers,body:form,cache:'no-store',credentials:'same-origin'});
 if(!response.headers.get('content-type')?.includes('application/json')){
  throw new Error(response.status===403?'This task is no longer available to you.':'Please reopen Tasks and check your session.');
 }
 const result=await response.json();
 if(!response.ok||!result.ok)throw new Error(result.error||result.message||'Unable to load tasks.');
 return result
}
function query(f){
 const q={...f,tab:scope,size:prefs.size,sort:prefs.sort,page};
 if(actionScope)q.action_required=actionScope;
 return q
}
const isActive=t=>t.s<2;
const isLate=t=>isActive(t)&&t.due!==null&&t.due<bizDay();
const isToday=t=>isActive(t)&&t.due===bizDay();
const toastBox=$('toast'),popup=$('floating'),modal=$('modal'),split=$('split');
let toastTimer,viewFromToast;
function notice(text,viewId){
 clearTimeout(toastTimer);viewFromToast=viewId;toastBox.hidden=false;
 toastBox.innerHTML=icon('resolved')+`<span>${esc(text)}</span>${viewId?'<button data-do="viewToast">View task</button>':''}<button class="x" data-do="bye" aria-label="Dismiss">${icon('x')}</button>`;
 toastTimer=setTimeout(()=>toastBox.hidden=true,viewId?6400:3200);
}
function resetView(to=scope){
 scope=to;actionScope="";filters=blank();proposed={...filters};$('search').value='';chosen=null;page=1;tab='chat';showTask=false;focused=false;
 render({first:true,resetScroll:true});
}
const taskWidth=window.ApexPanelResize.bind(split,$('divider'),{
 read:()=>prefs.width,
 save:n=>{prefs.width=n;cache()},
 measure(){
  split.style.removeProperty('--left');
  if(mobile.matches||document.documentElement.dataset.apexLayout==='phone'||!split.clientWidth)return;
  return {min:326,max:Math.max(326,Math.min(645,Math.floor(split.clientWidth*.475))),
          initial:parseFloat(getComputedStyle(split).getPropertyValue('--left'))||360};
 },
 paint:n=>split.style.setProperty('--left',n+'px'),
 dragging:on=>{if(on)closeMenu();host.classList.toggle('dragging',on)},
 done:()=>{sizeReply();checkBody()}
});
function applyWidth(){taskWidth.refresh()}
const personName=(id,short=false)=>short&&id===me?'You':esc(fullName(id));
const avatar=(id,sm=false)=>`<span class="avatar av${id%7} ${sm?'sm':''}" aria-hidden="true">${esc(fullName(id).split(' ').map(x=>x[0]).join('').slice(0,2))}</span>`;
const tag=(s,interactive=false)=>interactive&&current()?.changes.length?`<button class="tag large tone${s}" data-do="menu" data-menu="status" aria-label="Change status, currently ${statuses[s]}" title="Change status" aria-expanded="false">${icon(signs[s])}${statuses[s]}${icon('down')}</button>`:`<span class="tag tone${s} ${interactive?'large':''}">${icon(signs[s])}${statuses[s]}</span>`;
const priority=(p,tiny=false)=>`<span class="${tiny?'flagOnly':'priority'} p${p}" title="${priorityNames[p]} priority" ${tiny?'aria-label="'+priorityNames[p]+' priority"':''}>${icon('flag')}${tiny?'':priorityNames[p]}</span>`;
function when(t,full=false){
 if(t.due===null)return '<span class="deadline noDate">No due date</span>';
 const d=t.due-bizDay(),cls=isLate(t)?'late':isToday(t)?'today':'',label=isLate(t)?(-d)+' day'+(d===-1?'':'s')+' overdue':isToday(t)?'Today':isActive(t)&&d===1?'Tomorrow':'';
 const dt=showDate(t.due,full&&!label);
 return full?`<div class="duePair"><span class="${cls}">${icon(cls==='late'?'clock':'date')}${label||dt}</span>${label?`<span class="dateInfo"><i class="dot"></i>${dt}</span>`:''}</div>`:`<span class="deadline ${cls}" title="Due ${showDate(t.due,true)}">${icon(cls==='late'?'clock':'date')}${label||dt}</span>`;
}
function card(t){
 const who=assignment(t),created=mdy.format(t.created);
 const sender=who.team?who.names:who.label+' '+who.names;
 const deadline=t.due==null?'—':showDate(t.due,true), late=isLate(t);
 const state=t.former?'Resolved · Reassigned':statuses[t.s];
 const draft=!!drafts[t.id]?.trim();
 const text=[t.ref,who.team?'From '+sender:sender,created,t.title,
   t.due==null?'No due date':(late?'Overdue ':'Due ')+deadline,state,priorityNames[t.p]+' priority',draft?'Draft':''].filter(Boolean).join(' · ');
 const sep='<span class="taskSep"></span>';
 return `<button type="button" class="taskCard${prefs.compact?' condensed':''}" data-do="select" data-id="${t.id}" id="card-${t.id}" aria-pressed="${chosen===t.id}" title="${esc(text)}" aria-label="${esc(text)}">
 <span class="cardHeader">
  ${prefs.ref?'<span class="ref crop">'+esc(t.ref)+'</span>'+sep:''}
  <span class="sender crop">${prefs.who?esc(sender):''}</span>
  ${prefs.who?sep:''}<time class="created">${created}</time>
 </span>
 <span class="cardFoot">
  <span class="cardStatus tone${t.s}" title="${state}">${icon(signs[t.s])}</span>
  <span class="cardTitle crop">${esc(t.title)}</span>
  ${draft?'<span class="draftMark">Draft</span>':''}${prefs.flag&&t.p>=2?priority(t.p,true):''}
  ${prefs.due?'<span class="deadline '+(late?'late':isToday(t)?'today':'')+'">'+(t.due!=null?icon(late?'clock':'date'):'')+deadline+'</span>':''}
 </span></button>`;
}
// A keyboard user can inspect the full text without expanding the two-row card.
const cardTip=$('cardTip');
function hideCardTip(){cardTip.hidden=true}
$('cards').addEventListener('focusin',e=>{
 const b=e.target.closest('.taskCard');
 hideCardTip();
 if(!b?.matches(':focus-visible')||!all('.crop',b).some(el=>el.scrollWidth>el.clientWidth))return;
 cardTip.textContent=b.title;cardTip.hidden=false;
 const rect=b.getBoundingClientRect(), room=innerWidth-cardTip.offsetWidth-8;
 cardTip.style.left=Math.max(8,Math.min(rect.left,room))+'px';
 cardTip.style.top=(rect.bottom+cardTip.offsetHeight+12<innerHeight?rect.bottom+5:Math.max(8,rect.top-cardTip.offsetHeight-5))+'px'
});
$('cards').addEventListener('focusout',hideCardTip);
$('cards').addEventListener('pointerdown',hideCardTip);
$('cards').addEventListener('scroll',hideCardTip);
window.addEventListener('resize',hideCardTip);
function paintScopes(){
 $('scopes').innerHTML=Object.keys(scopeNames).filter(k=>k in counts).map(k=>`<button id="scope-${k}" data-do="scope" data-value="${k}" aria-current="${scope===k}">${icon(scopeIcons[k])}${scopeNames[k]}${counter(counts[k])}</button>`).join('');

}
function paintTools(){
 searchHint();
 const views=[['unresolved','Unresolved'],['late','Overdue'],['all','All']];
 const nav=$('quickNav');
 nav.classList.toggle('large-counts',quickCounts.all>=1000);
 const focusKey=nav.contains(root.activeElement)?root.activeElement.dataset.value:null;
 nav.innerHTML=views.map(([key,text])=>
  `<button type="button" id="quick-${key}" data-do="due" data-value="${key}" aria-pressed="${filters.due===key}">${text}${counter(quickCounts[key])}</button>`
 ).join('');
 if(focusKey)$('quick-'+focusKey)?.focus({preventScroll:true});
 $('sortButton').title='Sort by '+sorts[prefs.sort].toLowerCase();
 const extras=['s','p','owner','author'].filter(k=>proposed[k]!=='');
 $('filterNumber').textContent=extras.length;$('filterNumber').hidden=!extras.length;
 $('filterButton').classList.toggle('on',extras.length>0);
 const fieldLabels={s:proposed.s==='active'?'Action required':statuses[proposed.s],p:priorityNames[proposed.p]+' priority',owner:'To '+people[proposed.owner]?.[0],author:'From '+people[proposed.author]?.[0]};
 $('filterTrail').innerHTML=extras.map(k=>`<button type="button" data-do="removeFilter" data-value="${k}" aria-label="Clear ${esc(fieldLabels[k])}">${esc(fieldLabels[k])}${icon('x')}</button>`).join('');
 $('filterTrail').hidden=!extras.length;
}
function empty(iconName,title,text,button=''){
 return `<div class="empty"><span class="emptyicon">${icon(iconName)}</span><strong>${title}</strong><p>${text}</p>${button}</div>`;
}
function paintCards(opts={}){
 hideCardTip();
 const list=$('cards'),y=list.scrollTop,start=(page-1)*prefs.size,n=totalRows,pages=Math.ceil(n/prefs.size)||1;
 const chunk=results;
 list.innerHTML=chunk.map(card).join('')||empty('search','No matching tasks','Try another subject or change your filters.','<button class="link" data-do="clear">Clear filters</button>');
 list.scrollTop=opts.resetScroll?0:y;
 const pg=(p,label,title)=>`<button type="button" class="iconBtn" data-do="page" data-page="${p}" title="${title}" aria-label="${title}" ${p===page?'aria-current="true"':''} ${p<1||p>pages?'disabled':''}>${label}</button>`;
 $('pager').innerHTML=`<span class="quantity">${n?`${start+1}–${start+chunk.length} of ${n}`:'0 tasks'}</span>
 <span class="inline nums">${pg(page-1,icon('prev'),'Previous page')}${[page-1,page,page+1].filter(p=>p>0&&p<=pages).map(p=>pg(p,p,'Page '+p)).join('')}${pg(page+1,icon('next'),'Next page')}</span><select id="pageSize" class="pageSelect" aria-label="Tasks per page">${[5,10,20,50].map(n=>`<option value="${n}" ${n===prefs.size?'selected':''}>${n} / page</option>`).join('')}</select>`;
 if(opts.reveal&&chosen)$('card-'+chosen)?.scrollIntoView({block:'nearest',behavior:'instant'});
}
function syncView(){
 split.classList.toggle('focused',focused&&!mobile.matches);
 split.classList.toggle('showTask',mobile.matches&&showTask&&(!!current()||$('taskFiles')?.dataset.justCreated===chosen));
}

async function render(opts={}){
 const ticket=++queryVersion;
 const old=chosen;
 if(opts.first)page=1;
 const q=query(filters);
 if(old&&!opts.first&&!opts.pageSelect)q.focus=old;
 $('cards').setAttribute('aria-busy','true');
 try{
  const data=await api('',q);
  if(ticket!==queryVersion)return;
  Object.assign(people,data.people);
  results=data.tasks;counts=data.scopes;page=data.page;totalRows=data.total;
  quickCounts=data.quick_counts;
  if(!quickCounts){
   // An already loaded tab can meet the 0357 endpoint during a cutover.
   const [all,late]=data.deadlines, [open,progress]=data.statuses;
   const unresolved=filters.s==='0'?open:filters.s==='1'?progress:
     filters.s==='active'||filters.s===''?open+progress:0;
   quickCounts={all,late,unresolved};
  }
  // Status metrics already belong to this response. The filter menu starts
  // with people on the authorized page and can look up others on Enter.
  const ids=new Set(results.flatMap(t=>[assignedBy(t),...t.owners]));
  facets={statuses:data.statuses||[0,0,0,0,0],people:memberOptions(ids)};
  const keep=(!opts.first||opts.quickView)&&!opts.pageSelect&&results.some(t=>t.id===chosen);
  if(!keep)chosen=(opts.end?results.at(-1):results[0])?.id||null;
  if(chosen!==old)tab='chat';
  if(!chosen){focused=false;showTask=false;selection=null}
  syncView();paintScopes();paintTools();paintCards(opts);
  if(chosen)await loadTask(chosen,opts.quickView&&!keep?{...opts,preserve:false}:opts);
  else paintReader();
 }catch(err){if(ticket===queryVersion)notice(err.message)}
 finally{if(ticket===queryVersion)$('cards').removeAttribute('aria-busy')}
}
async function loadTask(id,opts={}){
 const ticket=++detailVersion;
 const r=$('reader');
 r.setAttribute('aria-busy','true');
 try{
  const data=await api(id,{tab:scope,offset:opts.offset||0});
  if(ticket!==detailVersion||id!==chosen)return;
  Object.assign(people,data.people);
  const before=current();
  if(opts.offset&&before){
   data.task.history=[...before.history,...data.task.history];
   data.task.replies=[...data.task.replies,...before.replies];
  }
  selection=data.task;
  // A handoff can commit between the list and detail reads, or while the
  // tab was suspended. Reuse the selected task's fresh data without polling.
  const listed=results.find(item=>item.id===id);
  if(listed&&(listed.by!==selection.by||listed.former!==selection.former||
      listed.owners.join()!==selection.owners.join()||
      listed.assigners?.join()!==selection.assigners?.join())){
   for(const key of ['by','owners','assigners','former','s'])listed[key]=selection[key];
   const focusedCard=root.activeElement?.closest('.taskCard')?.id;
   paintCards();
   if(focusedCard)$(focusedCard)?.focus({preventScroll:true})
  }
  syncView();paintReader(opts);
 }catch(err){
  if(ticket!==detailVersion||id!==chosen)return;
  selection=null;showTask=false;focused=false;syncView();paintReader();notice(err.message)
 }finally{if(ticket===detailVersion)r.removeAttribute('aria-busy')}
}
function thread(t){
 if(tab==='chat')return `<div role="tabpanel" aria-labelledby="discussion" id="thread">${t.replies.map((m,i)=>`<article class="message ${m.by===me?'me':''}" id="message-${i}">${avatar(m.by)}<div><div class="byline"><strong>${personName(m.by)}${m.by===me?'<span class="you">(you)</span>':''}</strong><time title="${fullStamp(m.at)}">${stamp(m.at)}</time></div><p class="prose">${esc(m.text)}</p></div></article>`).join('')||'<p class="noreplies">No replies yet.</p>'}</div>`;
 const events=[...t.history,...t.replies.map(m=>({...m,kind:'reply'}))].sort((a,b)=>b.at-a.at);
 return `<ol role="tabpanel" aria-labelledby="events" id="thread" class="history">${events.map(e=>{
  let details,sign,theme='';
  if(e.kind==='new'){details='created this task and assigned it to <b>'+esc(shortNames(e.owners))+'</b>.';sign='tasks'}
  else if(e.kind==='status'){details='changed the status from '+statuses[e.from]+' to <b>'+statuses[e.to]+'</b>.';sign=signs[e.to];theme='tone'+e.to}
  else if(e.kind==='assign'){details='reassigned this task from '+esc(shortNames(e.from))+' to <b>'+esc(shortNames(e.to))+'</b>.';sign='reassign'}
  else{details='added a reply.';sign='chat'}
  if(e.added?.length)details+=' Added '+esc(shortNames(e.added))+'.';
  if(e.removed?.length)details+=' Removed '+esc(shortNames(e.removed))+'.';
  return `<li><span class="eventIcon ${theme}">${icon(sign)}</span><b>${personName(e.by)}</b> ${details}${e.reason?'<p class="reason">'+esc(e.reason)+'</p>':''}<time>${fullStamp(e.at)}</time></li>`
 }).join('')}</ol>`
}
function assignedBy(t){return people[t.by]?t.by:t.author}
// The same task can appear in multiple tabs. Keep BIGINT IDs as strings.
function assignment(t){
 const creator=t.author===me;
 const owners=[...new Set(t.owners)];
 const ownIndex=owners.indexOf(me);
 if(ownIndex>0){owners.splice(ownIndex,1);owners.unshift(me)}
 const assigners=[...new Set(t.assigners||[])];
 const team=!creator&&!assigners.length&&!t.former&&ownIndex===-1;
 // Older responses during a rolling deployment use the single viewer-specific by.
 const ids=creator?owners:assigners.length?assigners:[assignedBy(t)];
 const names=ids.map(id=>id===me?'You':fullName(id)).join(', ');
 return {creator,team,owners,ids,names,label:creator?'Assigned to':'Assigned by'}
}
function facts(t,who){
 const shared=!who.creator&&who.owners.length>1;
 const names=shared?who.owners.map(id=>`<span>${personName(id,true)}</span>`).join(', '):'';
 const value=who.ids.length===1?`${avatar(who.ids[0],true)}<span class="crop">${esc(who.names)}</span>`:esc(who.names);
 const action=t.canAssign?`<button type="button" class="mini" data-do="reassign" id="reassign">${icon('reassign')}Reassign</button>`:'';
 return `<div id="facts"${shared?' class="shared"':''}>
 <div class="fact"><div class="factLabel">${who.label}</div><div class="factValue assignmentValue"><span id="${who.creator?'assignedTo':'assignedBy'}" class="${who.ids.length===1?'person':'assignmentNames'}" title="${esc(who.names)}">${value}</span>${action}</div></div>
 <div class="fact"><div class="factLabel">Due date</div><div class="factValue">${when(t,true)}</div></div>
 <div class="fact"><div class="factLabel">Priority</div><div class="factValue">${priority(t.p)}</div></div>
 ${shared?`<div class="fact"><div class="factLabel">Assigned to</div><div id="assignedTo" class="factValue">${names}</div></div>`:''}</div>`;
}
function paintReader(opts={}){
 const t=current(),r=$('reader'),body=$('details'),old=body.scrollTop;
 $('replyForm').hidden=!t?.reply||tab!=='chat';
 r.classList.toggle('emptyReader',!t);
 if(!t){
  attachments?.close();
  $('detailTop').innerHTML='';
  body.innerHTML=empty('inbox','No task selected','Clear the filters to see your requests, or create a new task.','<button class="btn primary" data-do="new">'+icon('plus')+'New task</button>');return
 }
 const who=assignment(t);
 const idx=results.findIndex(x=>x.id===chosen)+(page-1)*prefs.size,total=totalRows;
 const step=!t.changes.length?null:t.s===0?['play','Start task',1]:t.s===1?['tick','Mark resolved',2]:['open','Reopen',0];
 $('detailTop').innerHTML=`<button type="button" id="taskBackToList" data-list-return="task" class="btn" data-do="back">${document.documentElement.lang==='ar'?'→ العودة إلى القائمة':'← Back to List'}</button><div class="barLine">
  <div class="inline"><span class="ref" id="taskRef">${esc(t.ref)}</span><button class="iconBtn copy" data-do="copy" title="Copy reference" aria-label="Copy reference">${icon('copy')}</button><span class="sep"></span>${t.former?'<span class="tag tone2 retired">Resolved — Reassigned</span>':tag(t.s,true)}</div>
  <div class="detailActions"><span class="position">${idx+1} of ${total}</span>
   <button class="iconBtn" data-do="move" data-value="-1" aria-label="Previous task" title="Previous task" ${idx===0?'disabled':''}>${icon('prev')}</button>
   <button class="iconBtn" data-do="move" data-value="1" aria-label="Next task" title="Next task" ${idx+1===total?'disabled':''}>${icon('next')}</button>
   <span class="sep"></span><button class="iconBtn" data-do="expand" id="expand" title="${focused?'Show task cards':'Full view'}" aria-label="${focused?'Show task cards':'Full view'}">${icon(focused?'fold':'expand')}</button>
  </div>
 </div>
 <div class="subjectLine"><div><h2 id="subject">${esc(t.title)}</h2><button type="button" class="link" data-do="subject" hidden id="showSubject">Full subject</button>
  <div class="requester">${who.creator||who.ids.includes(t.author)?'Created':`Requested by <b>${personName(t.author)}</b><span class="dot"></span>`}<time title="${fullStamp(t.created)}">${fullStamp(t.created)}</time></div>
 </div>${step?`<button id="advance" data-do="advance" data-value="${step[2]}" class="btn primary">${icon(step[0])}${step[1]}</button>`:''}</div>`;
 body.innerHTML=`${facts(t,who)}
   <section class="request"><h3>Request details</h3><p class="prose folded" id="fullBody">${esc(t.body)}</p><button class="link" id="toggleText" data-do="more" aria-expanded="false" hidden>Read more</button></section>
   <section id="taskFiles" aria-label="Attachments"></section>
   <div class="tabs" role="tablist" aria-label="Task updates">
   <button id="discussion" role="tab" aria-selected="${tab==='chat'}" aria-controls="thread" data-do="thread" data-value="chat">${icon('chat')}Conversation ${counter(t.replyCount)}</button>
   <button id="events" role="tab" aria-selected="${tab==='history'}" aria-controls="thread" data-do="thread" data-value="history">${icon('history')}Activity</button></div>
   ${t.more?'<button class="link more" data-do="older">Load earlier activity</button>':''}${thread(t)}`;
 syncFilePanel();
 $('reply').value=drafts[t.id]||'';
 checkBody();sizeReply();
 body.scrollTop=opts.preserve?old:0;
 if(opts.last)body.scrollTop=body.scrollHeight;
 if(opts.animate&&!matchMedia('(prefers-reduced-motion: reduce)').matches){
  r.classList.remove('newview');void r.offsetHeight;r.classList.add('newview');
 }
 $('announce').textContent=t.title+' · '+statuses[t.s];
}
function syncFilePanel(){
 const panel=$('taskFiles'),t=current();
 if(!panel||!t)return;
 if(mobile.matches&&!showTask)attachments?.close();
 else attachments?.open(panel,t)
}
mobile.addEventListener('change',syncFilePanel);
function checkBody(){
 const body=$('fullBody');
 const subject=$('subject');
 if(subject&&$('showSubject'))$('showSubject').hidden=subject.scrollHeight<=subject.clientHeight+1;
 if(body&&body.classList.contains('folded'))$('toggleText').hidden=body.scrollHeight-body.clientHeight<=2;
}
function sizeReply(){
 const el=$('reply');if($('replyForm').hidden)return;
 el.style.height='auto';el.style.height=Math.min(105,Math.max(32,el.scrollHeight))+'px';$('send').disabled=!el.value.trim()
}

function selectTask(id,{toView=true,focusCard=false}={}){
 if(!results.some(t=>t.id===id))return;
 const different=chosen!==id;chosen=id;
 if(different)tab='chat';
 if(toView)showTask=true;
 all('.taskCard').forEach(b=>b.setAttribute('aria-pressed',String(b.dataset.id===id)));
 const el=$('card-'+id);
 el?.scrollIntoView({block:'nearest',behavior:'instant'});
 if(focusCard)el?.focus({preventScroll:true});
 loadTask(id,{animate:true}).then(()=>{if(mobile.matches&&toView)$('reader').focus({preventScroll:true})});
}
function shift(delta,focusCard=false){
 const i=results.findIndex(t=>t.id===chosen);
 if(results[i+delta])return selectTask(results[i+delta].id,{toView:!focusCard,focusCard});
 if((delta<0&&page>1)||(delta>0&&page*prefs.size<totalRows)){
  page+=delta;
  render({pageSelect:true,resetScroll:true,end:delta<0,animate:true,reveal:true})
 }
}
function back(){
 showTask=false;focused=false;syncView();const card=$('card-'+chosen);card?.scrollIntoView({block:'nearest'});card?.focus({preventScroll:true});if(current())paintReader({preserve:true});
}
$('reply').addEventListener('input',e=>{
 const t=current();if(!t)return;
 const v=e.target.value;if(v)drafts[t.id]=v;else delete drafts[t.id];
 const mark=$('card-'+t.id)?.querySelector('.draftMark');
 if(!!mark!==!!v.trim())paintCards();
 sizeReply();saveDrafts()
});

let replyAttempt=null;
$('replyForm').addEventListener('submit',async e=>{
 e.preventDefault();
 const task=current(),message=$('reply').value.trim();
 if(pending||!task?.reply||!message)return;
 if(replyAttempt?.message!==message||replyAttempt?.id!==chosen)replyAttempt={id:chosen,message,token:randomToken()};
 const form=new FormData();form.set('message',message);form.set('token',replyAttempt.token);
 await mutate(task.id+'/reply',form,'Reply sent',()=>{
  if(drafts[task.id]?.trim()===message){delete drafts[task.id];saveDrafts()}
  replyAttempt=null;
 },{last:true});
 if(current()?.id===task.id)$('reply').focus();
});
function searchHint(){
 const draft=Object.keys(proposed).some(k=>k==='q'?$('search').value!==filters.q:proposed[k]!==filters[k]);
 $('taskSearchHint').textContent=draft?'Changes pending':''
}
function submitSearch(){
 closeMenu();
 // An explicit search for terminal states belongs under All.
 if(['2','3','4'].includes(proposed.s)&&proposed.s!==filters.s)proposed.due='all';
 filters={...proposed,q:$('search').value};searchHint();
 render({first:true,resetScroll:true})
}
$('search').oninput=searchHint;
// Native submit covers mobile Search/Go. A handled keydown cancels that
// default, so one keystroke has just one submission path.
$('taskSearch').onsubmit=e=>{e.preventDefault();submitSearch()};
$('personLookup').onsubmit=e=>{e.preventDefault();if(pickState)searchPeople()};
$('pager').onchange=e=>{if(e.target.id==='pageSize'){prefs.size=Number(e.target.value);cache();render({reveal:true,listOnly:true})}};
/* Compact menus */
let anchor=null,menu='';
function closeMenu(restore=false){
 if(anchor){anchor.setAttribute('aria-expanded','false');if(restore&&anchor.isConnected)anchor.focus({preventScroll:true})}
 ++filterVersion;anchor=null;menu='';popup.hidden=true;popup.replaceChildren()
}
function placeMenu(){
 if(!anchor||!anchor.isConnected)return closeMenu();
 const rect=anchor.getBoundingClientRect(),w=popup.offsetWidth,h=popup.offsetHeight;
 let left=rect.right-w,top=rect.bottom+7;
 if(menu==='status')left=rect.left;
 if(menu==='modules')left=(rect.left+rect.right-w)/2;
 if(top+h>innerHeight-10&&rect.top>h+13)top=rect.top-h-7;
 popup.style.top=Math.max(10,Math.min(innerHeight-h-10,top))+'px';popup.style.left=Math.max(12,Math.min(innerWidth-w-12,left))+'px'
}
function menuTitle(s){
 return `<div class="popTitle">${s}<button class="iconBtn" data-do="closeMenu" aria-label="Close menu">${icon('x')}</button></div>`
}
function opt(action,v,label,sign,active=false,cls=''){
 return `<button class="option ${active?'current':''} ${cls}" data-do="${action}" data-value="${v}">${sign?icon(sign):''}<span>${label}</span>${active?'<span class="trailing">'+icon('tick')+'</span>':''}</button>`
}
function options(list,currentValue){return list.map((s,i)=>`<option value="${i}" ${String(currentValue)===String(i)?'selected':''}>${esc(s)}</option>`).join('')}
function filtersUI(){

 const f=proposed,selected=facets.statuses;
 const statusButton=(id,label,ic,quantity)=>`<button class="pick ${Number.isInteger(id)?'tone'+id:''}" type="button" data-do="filterState" data-value="${id}" aria-pressed="${String(f.s)===String(id)}">${ic?icon(ic):''}${label} <small>${quantity}</small></button>`;
 const field=(key,label,names,any)=>`<label class="field"><span>${label}</span><select id="ff-${key}" data-field="${key}"><option value="">${any}</option>${key==='p'?options(names,f[key]):Object.entries(names).map(([id,v])=>'<option value="'+id+'" '+(f[key]===id?'selected':'')+'>'+esc(v[0])+'</option>').join('')}</select></label>`;

 const names=facets.people;
 return menuTitle('Filter tasks')+`<div class="fgroup"><strong>Status</strong>
 <div class="buttons">${statusButton('','All','',selected.reduce((a,b)=>a+b,0))}${statuses.map((s,i)=>statusButton(i,s,signs[i],selected[i])).join('')}${statusButton('active','Action required','tasks',selected[0]+selected[1])}</div>
 </div><div class="fgroup">${field('p','Priority',priorityNames,'All priorities')}</div>
 <div class="fgroup">
 <form id="memberLookup" data-enter-managed role="search">
  <div class="task-find"><label class="search">${icon('search')}<input type="search" id="filterPerson" enterkeyhint="search" data-enter-managed placeholder="Find people" autocomplete="off" maxlength="90" aria-label="Find people in this task list"></label><button id="filterPersonRun" class="task-go" type="submit">Search</button></div>
  <span id="memberSummary" class="note" role="status"></span>
 </form>
 <div class="twocols" id="memberChoices">${field('owner','Assigned to',names,'Anyone')}${field('author','Assigned by',names,'Anyone')}</div></div>
 <div class="popFoot"><button class="link" data-do="clearFilters">Reset filters</button><button class="btn primary" data-do="focusSearch" id="applyFilters">Done</button></div>`
}
let facets={statuses:[0,0,0,0,0],people:{}};
function memberOptions(ids){
 const options={};
 for(const id of [...ids,proposed.owner,proposed.author])if(id&&people[id])options[id]=people[id];
 return options
}
async function findMembers(){
 const version=++filterVersion;
 const input=$('filterPerson');
 try{
  const fresh=await api('',{...query(filters),_menu:'1',member_q:input.value});
  if(version!==filterVersion||menu!=='filters'||!input.isConnected)return;
  Object.assign(people,fresh.people);
  facets.people=memberOptions(Object.keys(fresh.people));
  const next=document.createElement('template');next.innerHTML=filtersUI();
  $('memberChoices').replaceChildren(...next.content.querySelector('#memberChoices').children);
  $('memberSummary').textContent=fresh.more?'First 40 matches. Refine the name.':Object.keys(fresh.people).length?'Choose a person below.':'No matching people.'
 }catch(err){if(version===filterVersion)notice(err.message)}
}
function renderMenu(){
 const t=current();let html='';
 if(menu==='sort')html='<div class="popLabel">Sort by</div>'+Object.keys(sorts).map(k=>opt('sort',k,sorts[k],k==='priority'?'flag':k==='deadline'?'date':'clock',prefs.sort===k)).join('');
 if(menu==='status'&&t)html=`<div class="popLabel">Change status</div>${t.changes.map(i=>opt('status',i,i===0&&t.s>=2?'Reopen':statuses[i],signs[i],t.s===i,'tone'+i+(i===t.s?' tinted':''))).join('')}`;
 if(menu==='settings')html=menuTitle('Card settings')+`<div class="popLabel">Show on request cards</div>${[['ref','Task reference'],['who','Assignment'],['due','Due date'],['flag','High and urgent flags'],['compact','Tighter spacing']].map(([key,label])=>`<label class="toggleRow">${label}<input type="checkbox" role="switch" data-pref="${key}" ${prefs[key]?'checked':''}></label>`).join('')}
 <div class="popFoot"><button class="link" data-do="resetCards">Reset layout</button><button class="btn primary" data-do="closeMenu">Done</button></div>`;
 if(menu==='filters')html=filtersUI();
 popup.className=menu;
 popup.innerHTML=html;popup.hidden=false;placeMenu();
 if(menu==='filters'){
  $('memberLookup').onsubmit=e=>{e.preventDefault();findMembers()};
  $('filterPerson').oninput=()=>{++filterVersion;$('memberSummary').textContent=''}
 }
}
function openMenu(el){
 if(anchor===el){closeMenu();return}
 closeMenu();anchor=el;menu=el.dataset.menu;anchor.setAttribute('aria-expanded','true');renderMenu();
 if(el.matches(':focus-visible'))popup.querySelector('.option,.pick,button,input')?.focus()
}
popup.onchange=e=>{
 const el=e.target;
 if(el.dataset.pref){prefs[el.dataset.pref]=el.checked;cache();paintCards({reveal:true})}
 if(el.dataset.field){
   proposed[el.dataset.field]=el.value;
   paintTools()
 }
};

let previousFocus=null,pickState=null,pendingTransition=null;
function showModal(kind,title,ic,html,submit,focus,danger=false){
 previousFocus=root.activeElement;
 toastBox.hidden=true;closeMenu();
 modal.className=kind;modal.innerHTML=`<div class="dialogHead">
 <div><span class="dialogIcon ${danger?'red':''}">${icon(ic)}</span><h2 id="modalTitle">${title}</h2></div>
 <button class="iconBtn" type="button" data-do="cancel" aria-label="Close dialog">${icon('x')}</button></div>
 <form id="editor" data-kind="${kind}">
 <div class="dialogBody scroll">${html}</div><div class="formFooter">
 <p class="formError" id="formError" role="alert"></p>
 ${submit?'<button type="button" class="btn" data-do="cancel">Cancel</button>':''}
 <button type="submit" id="submitEditor" class="btn ${danger?'danger':'primary'}">${submit||'Done'}</button>
 </div></form>`;
 if(kind==='create'){
  const row=document.createElement('div'),exit=document.createElement('button');
  row.className='apex-task-return';exit.type='button';exit.className='btn';
  row.append(exit);modal.prepend(row);
  window.ApexListReturn.decorate(exit,'task','newTaskBackToList');
  $('taskStage').dataset.taskEditor='create';
  exit.onclick=async()=>{
    if(pending||!modal.open)return;
    const dirty=$('taskTitle').value||$('description').value||$('newDue').value||
      $('newPriority').value!=='1'||pickState?.ids?.size||attachments?.hasDraftFiles();
    if(dirty&&!window.confirm('Discard this unsaved task and return to the list?'))return;
    if(!pending&&exit.isConnected){hideModal();back();}
  };
 }
 modal.showModal();
 if(focus)$(focus)?.focus({preventScroll:true});
 $('editor').onsubmit=submitEditor
}
function hideModal(saved=false){
 if(!saved&&pending&&modal.className==='create')return;
 ++lookupVersion;
 if(modal.className==='create'&&!saved)attachments?.discard();
 if(modal.open)modal.close();
 delete $('taskStage').dataset.taskEditor;
 modal.replaceChildren();pickState=null;pendingTransition=null;
 if(previousFocus?.isConnected)previousFocus.focus({preventScroll:true});previousFocus=null
}
modal.addEventListener('cancel',e=>{if(e.target!==modal)return;e.preventDefault();hideModal()});
function recap(t,include=false){
 return `<div class="taskRecap"><span class="ref">${esc(t.ref)}</span><b>${esc(t.title)}</b>${include?'<p class="muted">Currently assigned to <strong>'+esc(shortNames(t.owners))+'</strong></p>':''}</div>`
}
function picker(){
 return `<div class="field" id="picker"><div class="sectionLine"><label for="personSearch" id="assignLabel">Assign to</label><span id="pickedCount"></span></div>
 <div id="chosen"></div><div class="task-find"><label class="search">${icon('search')}<input id="personSearch" type="search" form="personLookup" data-enter-managed enterkeyhint="search" autocomplete="off" placeholder="Name, username or email" maxlength="90"></label><button id="personSearchRun" class="task-go" type="submit" form="personLookup">Search</button></div>
 <div id="matches" class="scroll" role="group" aria-label="Select assignees"></div>
 <p class="note" id="after" aria-live="polite" hidden></p></div>`
}
const modeName={replace:'Replace',add:'Add people',remove:'Remove'};
const modeCTA={replace:'Reassign task',add:'Add people',remove:'Remove people'};
function startReassign(){if(modal.open)return;
 const t=current();if(!t?.canAssign)return;
 pickState={id:t.id,mode:'replace',ids:new Set()};
 showModal('reassign','Reassign task','reassign',recap(t,true)+`<div class="buttons" role="group" aria-label="Assignment action">${Object.keys(modeName).map(k=>`<button type="button" class="pick" data-do="mode" data-value="${k}" aria-pressed="${k==='replace'}" ${k==='remove'&&t.owners.length===1?'disabled title="Keep at least one assignee"':''}>${modeName[k]}</button>`).join('')}</div>
 ${picker()}<div class="field"><label for="reason">Reason for change</label><input required maxlength="1000" autocomplete="off" id="reason" name="reason" placeholder="Type a reason or choose one below">
 <div class="presets">${['Shift handover','Workload balance','Specialist review'].map((s,i)=>`<button type="button" class="pick" data-do="reason" data-value="${s}">${s}</button>`).join('')}</div></div>`,'Reassign task','personSearch');
 updatePicker(true)
}
function create(){
 pickState={mode:'create',ids:new Set(),token:randomToken()};
 showModal('create','New task','plus',`
  <label class="field"><span>Request subject</span><input required id="taskTitle" name="subject" placeholder="What needs to be done?" maxlength="255" autocomplete="off"></label>
  <label class="field"><span>Request details</span><textarea required id="description" name="body" placeholder="Include the reference and the result you need." maxlength="10000" rows="3"></textarea></label>
  <section id="taskFilesNew" aria-label="Attachments"></section>
  ${picker()}
  <div class="twocols">
  <label class="field"><span>Priority</span><select name="priority" id="newPriority">${options(priorityNames,1)}</select></label>
  <label class="field"><span>Due date <small>(optional)</small></span><input id="newDue" type="date" name="due" min="1900-01-01" max="9999-12-31"></label>
  </div>`,'Create task','taskTitle');
 attachments?.draft($('taskFilesNew'));
 updatePicker(true)
}
function pickedResult(){
 const next=[...pickState.ids],m=pickState.mode,t=current();
 if(m==='add')return [...new Set([...t.owners,...next])];
 if(m==='remove')return t.owners.filter(i=>!pickState.ids.has(i));

 if(m==='replace'&&!t.manage)return [...new Set([...t.owners.filter(id=>id!==me),...next])];
 return next;
}
let matching=[],morePeople=false;
async function searchPeople(more=false){
 if(!pickState)return;
 const version=++lookupVersion;
 if(!more){matching=[];morePeople=false;pickState.applied=$('personSearch').value.trim()}
 if(pickState.mode==='remove'){updatePicker();return}
 try{
  const data=await api('users/lookup',{q:pickState.applied,skip:more?pickState.skip:0});
  if(version!==lookupVersion||!pickState)return;
  for(const row of data.results){
   people[row.id]=[row.display_name,row.username];
   if(!matching.includes(row.id))matching.push(row.id);
  }
  pickState.skip=(more?pickState.skip:0)+40;
  morePeople=data.more;
  updatePicker()
 }catch(err){if(pickState&&version===lookupVersion)$('formError').textContent=err.message}
}
function updatePicker(top=false){
 const {ids,mode}=pickState,t=current();
 const labels={replace:'New assignees',add:'People to add',remove:'People to remove',create:'Assign to'};
 $('assignLabel').textContent=labels[mode];
 $('pickedCount').textContent=ids.size?ids.size+' selected':'Select one or more';
 $('chosen').innerHTML=[...ids].map(id=>`<button type="button" class="token" data-do="person" data-id="${id}" aria-label="Deselect ${personName(id)}">${avatar(id,true)}${personName(id)}${icon('x')}</button>`).join('');

 if(top){
  ++lookupVersion;matching=[];morePeople=false;
  pickState.applied=null
 }
 const q=(pickState.applied||'').toLowerCase();
 const who=mode==='remove'?t.owners.filter(i=>(t.manage||i===me)&&people[i].join(' ').toLowerCase().includes(q)):
  matching.filter(i=>mode==='add'?!t.owners.includes(i):true);
 if(mode==='replace')who.sort((a,b)=>Number(t.owners.includes(a))-Number(t.owners.includes(b)));
 const list=$('matches'),y=list.scrollTop;
 list.innerHTML=who.map(id=>`<button type="button" class="match" id="match-${id}" data-do="person" data-id="${id}" aria-pressed="${ids.has(id)}">
 ${avatar(id,true)}<span class="who crop">${personName(id)}${id===me?' (you)':''}</span><span class="role crop">${esc(people[id][1])}</span><span class="check">${icon('tick')}</span>
 </button>`).join('')||(pickState.applied===null?'<p class="note">Find an assignee by name or email.</p>':'<p class="note">No matching people found.</p>');

 if(morePeople&&mode!=='remove')list.insertAdjacentHTML('beforeend','<button type="button" class="link" data-do="morePeople">More people</button>');
 list.scrollTop=top?0:y;
 const after=$('after'),outcome=pickedResult();
 after.hidden=mode==='create'||!ids.size;
 after.innerHTML=outcome.length?'Assigned after this change · <b>'+esc(shortNames(outcome))+'</b>':'At least one assignee must remain.';
 $('submitEditor').textContent=mode==='create'?'Create task':modeCTA[mode];$('formError').textContent='';
}
function choosePerson(id,keyboard){
 const ids=pickState.ids;
 if(ids.has(id))ids.delete(id);else ids.add(id);
 updatePicker();
 if(keyboard)($('match-'+id)||$('personSearch')).focus({preventScroll:true})
}
modal.oninput=e=>{
 if(e.target.id==='personSearch')++lookupVersion;
 if(e.target.id==='reason')all('.presets .pick').forEach(b=>b.setAttribute('aria-pressed',String(b.dataset.value===e.target.value)));
 if($('formError'))$('formError').textContent=''
};
function editStatus(s){
 const t=current();if(!t||s===t.s||!t.changes.includes(s)||!Number.isInteger(s)||!statuses[s])return;
 if(s>=3){
  pendingTransition={id:t.id,s};
  const verb=s===3?'Close':'Cancel';
  showModal('confirm',verb+' task?',signs[s],recap(t)+`<p class="confirmText">Once ${s===3?'closed':'cancelled'}, only the original requester can reopen or resolve it. The conversation and activity history will remain available.</p>`,verb+' task',null,s===4);
  if(s===4)modal.querySelector('.formFooter button[type="button"]').textContent='Keep task';
 }else saveStatus(t,s);
}

async function mutate(path,form,message,success,opts={}){
 if(pending)return;
 pending=true;
 const submit=$('submitEditor');
 if(submit)submit.disabled=true;
 const creating=path==='new';
 if(creating)modal.inert=true;
 $('send').disabled=true;
 try{
  const data=await api(path,{},form);
  if(modal.open)hideModal(creating);
  success?.(data);notice(message);
  if(!suspended())await render({preserve:true,reveal:true,...opts})
 }catch(err){
  if($('formError'))$('formError').textContent=err.message;else notice(err.message)
 }finally{
  pending=false;sizeReply();
  if(creating)modal.inert=false;
  if(submit)submit.disabled=false
 }
}
function referenceForm(t){
 const form=new FormData();
 form.set('version',t.version);form.set('stamp',t.stamp);
 return form
}
function saveStatus(t,s){
 const form=referenceForm(t);form.set('status',s);
 mutate(t.id+'/status',form,'Status changed to '+statuses[s].toLowerCase())
}
function submitEditor(e){
 e.preventDefault();
 if(pending)return;
 const kind=e.target.dataset.kind,f=new FormData(e.target);
 const fail=(text,id)=>{$('formError').textContent=text;$(id)?.focus()};
 if(kind==='reference'){hideModal();return}
 const t=current();
 if(kind==='confirm'){
  if(t&&t.id===pendingTransition?.id)saveStatus(t,pendingTransition.s);
  return
 }
 if(!pickState||!pickState.ids.size)return fail('Select at least one person.','personSearch');
 const owners=pickedResult();
 if(!owners.length)return fail('Keep at least one assignee.','personSearch');
 for(const uid of pickState.ids)f.append('assignees',uid);
 if(kind==='create'){
  f.set('token',pickState.token);
  mutate('new',f,'Task created',data=>{
   scope=owners.includes(me)?'mine':'created';chosen=data.id;tab='chat';showTask=true;
   // Keep queued files visible while the register refreshes around the new task.
   if(attachments?.hasDraftFiles()){
    selection=null;focused=false;
    $('detailTop').textContent='Task created';
    $('replyForm').hidden=true;
    $('details').innerHTML='<section class="request"><h3>Request details</h3><p class="prose folded"></p></section><section id="taskFiles" aria-label="Attachments"></section>';
    $('details').querySelector('p').textContent=f.get('body');
    $('details').scrollTop=0;
    split.classList.toggle('showTask',mobile.matches);
    attachments.created(data.id,$('taskFiles'))
   }else attachments?.discard();
   actionScope='';filters=blank();proposed={...filters};$('search').value='';
  },{animate:true});
 }else if(kind==='reassign'){
  if(t?.id!==pickState.id||!t.canAssign)return fail('Review the current assignment.');
  if(t.owners.length===owners.length&&t.owners.every(id=>owners.includes(id)))return fail('Choose different assignees.','personSearch');
  f.set('mode',pickState.mode);f.set('version',t.version);f.set('stamp',t.stamp);
  mutate(t.id+'/reassign',f,'Assignments updated')
 }
}
async function copyRef(){
 const t=current();if(!t)return;
 try{await navigator.clipboard.writeText(t.ref);notice('Reference copied')}
 catch{
  const el=document.createElement('textarea');el.value=t.ref;el.style.cssText='position:fixed;left:0;top:0;opacity:0';document.body.append(el);el.select();
  let ok=false;try{ok=document.execCommand('copy')}catch{}el.remove();
  if(ok)notice('Reference copied');else{showModal('reference','Copy reference','copy',`<input id="copyRef" aria-label="Task reference" readonly value="${esc(t.ref)}">`,'','copyRef');$('copyRef').select()}
 }
}
function clearApplied(){actionScope='';
 filters=blank();proposed={...filters};$('search').value='';page=1;render({first:true,resetScroll:true})
}
function handleClick(e){
 const button=e.target.closest('[data-do]');
 if(!button||button.disabled)return;
 const {do:a,value:v,id}=button.dataset;
 if(a==='menu'){openMenu(button);return}
 if(!['filterState','resetCards','closeMenu'].includes(a))closeMenu();
 switch(a){
 case 'scope':case 'returnScope':toastBox.hidden=true;resetView(v);break;
 case 'new':create();break;
 case 'select':selectTask(id);break;
 case 'move':shift(Number(v));break;
 case 'back':back();break;
 case 'page':if(page!==Number(button.dataset.page)){page=Number(button.dataset.page);render({pageSelect:true,resetScroll:true})}break;
 case 'sort':prefs.sort=v;cache();render({first:true,resetScroll:true});break;
 case 'due':
  if(filters.due===v)break;
  // Apply only this tab. Typed text and unsubmitted menu choices stay local.
  filters.due=v;proposed.due=v;
  paintTools();
  render({first:true,quickView:true,resetScroll:true,preserve:true});
  break;
 case 'clear':clearApplied();break;
 case 'filterState':proposed.s=proposed.s===v?'':v;all('[data-do=filterState]',popup).forEach(b=>b.setAttribute('aria-pressed',String(b.dataset.value===proposed.s)));paintTools();break;
 case 'focusSearch':$('search').focus();break;
 case 'removeFilter':proposed[v]='';paintTools();$('search').focus();break;
 case 'clearFilters':clearApplied();break;
 case 'closeMenu':closeMenu(true);break;
 case 'status':editStatus(Number(v));break;
 case 'advance':if(current())editStatus(Number(v));break;
 case 'reassign':startReassign();break;
 case 'copy':copyRef();break;
 case 'subject':showModal('reference','Request subject','tasks','<p class="prose">'+esc(current().title)+'</p>','');break;
 case 'thread':if(tab!==v){tab=v;paintReader({preserve:true});root.querySelector('.tabs')?.scrollIntoView({block:'nearest'});if(e.detail===0)$(tab==='chat'?'discussion':'events').focus({preventScroll:true})}break;
 case 'more':{
  const folded=$('fullBody').classList.toggle('folded');
  button.textContent=folded?'Read more':'Show less';button.setAttribute('aria-expanded',String(!folded));break}
 case 'mode':pickState.mode=v;pickState.ids.clear();$('personSearch').value='';all('[data-do=mode]').forEach(b=>b.setAttribute('aria-pressed',String(b.dataset.value===v)));updatePicker(true);$('personSearch').focus({preventScroll:true});break;
 case 'person':choosePerson(id,e.detail===0);break;
 case 'reason':$('reason').value=v;$('reason').dispatchEvent(new Event('input',{bubbles:true}));break;
 case 'expand':focused=!focused;syncView();if(!focused)$('card-'+chosen)?.scrollIntoView({block:'nearest'});paintReader({preserve:true});break;
 case 'resetCards':prefs={...firstPrefs(),size:prefs.size,sort:prefs.sort};applyWidth();cache();paintCards({reveal:true});renderMenu();checkBody();break;
 case 'cancel':hideModal();break;
 case 'bye':toastBox.hidden=true;break;

 case 'older':if(current())loadTask(chosen,{offset:current().offset+40,preserve:true});break;
 case 'morePeople':searchPeople(true);break;
 }
}
root.addEventListener('click',handleClick);
document.addEventListener('pointerdown',e=>{if(anchor&&!e.composedPath().includes(popup)&&!e.composedPath().includes(anchor))closeMenu()});
document.addEventListener('focusin',e=>{if(anchor&&!e.composedPath().includes(popup)&&!e.composedPath().includes(anchor))closeMenu()});
root.addEventListener('keydown',e=>{
 if(e.isComposing)return;
 if((['Enter','Search','Go'].includes(e.key)||e.keyCode===13)&&e.target.matches('input[data-enter-managed]')){
  e.preventDefault();e.stopPropagation();
  if(e.repeat)return;
  if(e.target.id==='search')submitSearch();
  else if(e.target.id==='filterPerson')findMembers();
  else if(e.target.id==='personSearch')searchPeople();
  return
 }
 if(modal.open){
  if(e.target.id==='personSearch'&&e.key==='ArrowDown'){
   e.preventDefault();const b=modal.querySelector('#matches button');
   if(b)b.focus()
  }
  return
 }
 if(e.key==='Escape'){
  hideCardTip();
  if(anchor){closeMenu(true);return}
  if(e.target.id==='search'&&e.target.value)return;
  if(focused||(showTask&&mobile.matches))back();
  else if(e.target.id==='reply')e.target.blur();
  else if(toastBox.hidden===false)toastBox.hidden=true;
  return
 }
 if(e.target.id==='reply'&&e.key==='Enter'&&(e.ctrlKey||e.metaKey)){e.preventDefault();$('replyForm').requestSubmit();return}
 if(e.target.matches('input,select,textarea,[contenteditable=true]')||e.ctrlKey||e.metaKey||e.altKey)return;
 if(anchor){
  if(['ArrowUp','ArrowDown'].includes(e.key)){
   const list=all('button:not(:disabled)',popup);if(!list.length)return;
   e.preventDefault();const idx=list.indexOf(e.target);list[(idx+(e.key==='ArrowDown'?1:-1)+list.length)%list.length].focus()
  }
  return
 }
 if(e.target.getAttribute('role')==='tab'&&['ArrowRight','ArrowLeft'].includes(e.key)){
  e.preventDefault();$(tab==='chat'?'events':'discussion').click();return
 }
 if(e.key==='/'&&!(mobile.matches&&showTask)){e.preventDefault();if(focused)back();$('search').focus();return}
 if(e.key.toLowerCase()==='n'){e.preventDefault();create();return}
 if(e.key.toLowerCase()==='r'&&(!mobile.matches||showTask)){e.preventDefault();startReassign();return}
 if(['ArrowUp','ArrowDown'].includes(e.key)&&!e.target.closest('#details')){
  e.preventDefault();shift(e.key==='ArrowDown'?1:-1,!focused&&!(mobile.matches&&showTask))
 }
});
window.addEventListener('resize',()=>{fit();syncView();applyWidth();sizeReply();checkBody();placeMenu()});
if('ResizeObserver' in window)new ResizeObserver(checkBody).observe($('details'));

if(window.ResizeObserver){
 const observer=new ResizeObserver(fit);
 for(const el of document.querySelectorAll('#apexWorkspaceTabs,header,#apexMainContent'))observer.observe(el);
}
let refreshTimer;
window.addEventListener('apex:task-update',()=>{
 if(suspended()||pending||modal.open||!host.isConnected)return;
 clearTimeout(refreshTimer);
 refreshTimer=setTimeout(()=>{
  if(!suspended()&&!pending&&!modal.open&&host.isConnected)render({preserve:true})
 },100)
});
document.addEventListener('pointerdown',e=>{if(!e.composedPath().includes(host))closeMenu()});
fit();applyWidth();
render({animate:true,reveal:true}).then(()=>{if(cfg.new)create()});
})();
