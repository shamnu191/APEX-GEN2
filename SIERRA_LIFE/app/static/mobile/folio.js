/* Compact document views. The host owns the header, navigation and tab lifecycle.
   Keep forms and mutation handlers in the original authorized workspace. */
(() => {
'use strict';
const tag=document.currentScript, origin=tag.dataset.register;
const main=document.getElementById('apexMainContent'), html=document.documentElement;
if(!main||window.ApexFolio)return;
const phone=()=>['phone','tablet'].includes(html.dataset.apexLayout);
const live=()=>phone() && window.ApexTabActivity?.active!==false;
const life=html.dataset.workspace==='life';
const lifeDetail=life&&main.querySelector('#invoiceDetailPage[data-folio-invoice]')?.dataset;
const startURL=new URL(location.href);
const initial=startURL.searchParams;
const config=JSON.parse(document.getElementById('invoiceOperationsConfig')?.textContent||'{}');
const host=document.createElement('section');
host.id='apexFolio';host.hidden=true;
host.setAttribute('aria-label','Mobile record');
const shadow=host.attachShadow({mode:'open'});
const style=document.createElement('link');
style.rel='stylesheet';style.href=new URL('folio_panel.css',tag.src);
shadow.append(style);
const returns=document.createElement('link');
returns.rel='stylesheet';returns.href=new URL('../css/list_return.css?v=0400',tag.src);
shadow.append(returns);
if(!life&&origin==='summary'){
  const groupsCSS=document.createElement('link');
  groupsCSS.rel='stylesheet';groupsCSS.href=new URL('../css/flavour_groups.css',tag.src);
  shadow.append(groupsCSS);
}
const root=document.createElement('div');
root.id='folio';
root.innerHTML='<div class="pageBar"></div><div id="viewport" tabindex="-1"></div>';
shadow.append(root);
const page=root.lastElementChild, bar=root.firstElementChild;
const resume=document.createElement('button');
resume.type='button';resume.dataset.enterManaged='true';resume.id='folioReturn';resume.hidden=true;
main.prepend(resume);
document.body.append(host);
const views=[];
let current=null,serial=0,controller,ready=false,suspended=false;
let sourceTrigger=null,stage='closed',started=false;
const id=v=>/^[1-9]\d{0,18}$/.test(v||'');
const key='apexFolio';
const visible=()=>!host.hidden;
window.ApexFolio={select:selectCard,saved:refreshInvoice,get visible(){return visible()},get selected(){return current?.kind===origin?current.docId:null}};
// Use the visible intersection of the app, its outer APEX tab and the system
// viewport. A standalone iOS tab can keep its previous layout height after
// the keyboard is closed or the device is rotated.
let resizeFrame=0;
function outerWindow(){
  try{return window.parent!==window&&window.frameElement?window.parent:null}catch{return null}
}
function size(){
  if(!visible()||!live())return;
  const box=main.getBoundingClientRect();
  if(!box.width||!box.height)return;
  const nav=document.getElementById('apexMobileNav')?.getBoundingClientRect();
  const vv=window.visualViewport;
  let top=Math.max(0,box.top,vv?.offsetTop||0);
  let bottom=Math.min(box.bottom,nav?.height&&nav.top>top?nav.top:Infinity,
    innerHeight,(vv?.offsetTop||0)+(vv?.height||innerHeight));
  const parentView=outerWindow()?.visualViewport;
  if(parentView?.height){
    const frameTop=window.frameElement.getBoundingClientRect().top;
    top=Math.max(top,parentView.offsetTop-frameTop);
    bottom=Math.min(bottom,parentView.offsetTop+parentView.height-frameTop);
  }
  if(bottom<=top)return;
  Object.assign(host.style,{top:top+'px',left:box.left+'px',width:box.width+'px',height:(bottom-top)+'px'});
}
function queueSize(){
  if(resizeFrame||!live())return;
  resizeFrame=requestAnimationFrame(()=>{resizeFrame=0;size()});
}
function watchSize(on){
  const method=on?'addEventListener':'removeEventListener';
  for(const target of [window.visualViewport,outerWindow()?.visualViewport]){
    target?.[method]('resize',queueSize,{passive:true});
    target?.[method]('scroll',queueSize,{passive:true});
  }
  window[method]('resize',queueSize,{passive:true});
  if(on)queueSize();
  else if(resizeFrame){cancelAnimationFrame(resizeFrame);resizeFrame=0}
}

function color(){host.dataset.theme=html.dataset.theme||'light'}
new MutationObserver(color).observe(html,{attributes:true,attributeFilter:['data-theme']});color();
const geometry=new ResizeObserver(size);
function present(){
  if(!ready||!live()||stage!=='record')return;
  resume.hidden=true;
  if(visible())return;
  host.hidden=false;
  html.dataset.folioActive='';geometry.observe(main);
  watchSize(true);size();
}
function hide(){
  if(!visible())return;
  host.hidden=true;
  delete html.dataset.folioActive;
  geometry.disconnect();watchSize(false);
}
style.addEventListener('load',()=>{ready=true;present();if(current)page.scrollTop=current.scroll||0});
style.addEventListener('error',()=>{stage='closed';hide()});
function cancel(){controller?.abort();serial++;root.removeAttribute('aria-busy')}
function before(){if(current&&visible())current.scroll=page.scrollTop}
function nativeView(name){
  before();cancel();hide();stage='native';
  resume.textContent='←  '+name;
  resume.hidden=false;main.scrollTop=0;
}
function close(){
  cancel();hide();stage='closed';resume.hidden=true;views.length=0;current=null;
  const split=main.querySelector('.am-record');
  if(split)split.classList.remove('am-record');
  if(sourceTrigger?.isConnected)sourceTrigger.focus({preventScroll:true});
}
const same=url=>{const u=new URL(url,location.href);if(u.origin!==location.origin)throw Error('Invalid record link.');return u};
function follow(path,delivery=false){
  if(!path)return;
  // A real link traverses the existing unsaved changes and APEX tab guards.
  const a=document.createElement('a');a.href=same(path);a.hidden=true;
  if(delivery)a.dataset.salesRequestOrigin='';
  document.body.append(a);a.click();a.remove();
}
const formatDate=value=>{
  if(!value)return '—';
  const match=/^(\d{4})-(\d{2})-(\d{2})/.exec(value);
  return match?match[3]+'-'+match[2]+'-'+match[1]:escapeText(value);
};
const esc=x=>escapeText(x||x===0?x:'—');
const words=x=>esc(x).replaceAll('_',' ').toLowerCase().replace(/^[a-z]/,v=>v.toUpperCase());
const join=a=>a.filter(x=>x!=null&&x!==''&&x!=='—').join(' · ');
// Keep BIGINTs and fractional amounts as strings, including trailing precision.
function fmt(value,min=0){
  if(value==null||value==='')return '—';
  const [integer,fraction='']=String(value).split('.');
  if(!/^-?\d+$/.test(integer)||!/^\d*$/.test(fraction))return esc(value);
  const f=fraction.replace(/0+$/,'').padEnd(min,'0');
  return integer.replace(/\B(?=(\d{3})+(?!\d))/g,',')+(f?'.'+f:'');
}
const qty=(v,u)=>v==null?'—':fmt(v)+(u?' '+esc(u):'');
const money=(v,c)=>v==null?'—':(c?esc(c)+' ':'')+fmt(v,2);
const totals=(groups,k,small=false)=>groups.map(g=>g[k]==null?'—':fmt(g[k])+(g.unit?
    (small?'<span class="smallUnits"> '+esc(g.unit)+'</span>':' '+esc(g.unit)):'')).join(' · ')||'0';
const when=(ok,s)=>ok?s:'';
function endpoint(v){
  const u=same(v.source);
  for(const key of ['_item','_line','_receipt','_pos','_which','_jump','_p','_find','_all','_panel'])u.searchParams.delete(key);
  u.searchParams.set('_folio',v.kind);
  if(!life&&v.kind==='summary'){
    u.searchParams.delete('_folio_sources');
    if(v.chooseSource)u.searchParams.set('_folio_sources','1');
  }
  const params={_item:v.item,_receipt:v.receipt,_line:v.focus,_jump:v.jump,_which:v.which,_find:v.q,
    _all:v.all?'1':'',_p:v.page};
  for(const [k,x] of Object.entries(params))if(x)u.searchParams.set(k,x);
  return u;
}
function docSource(kind,link,docId){
  if(kind==='invoice'&&lifeDetail){
    const url=same(lifeDetail.folioRegister);
    url.searchParams.set('selected_invoice',docId);return url.href;
  }
  if(kind==='invoice'&&!life){
    const template=config.urls?.detail_template;
    return template?same(template.replace('{id}',docId)).href:same(link).href;
  }
  return same(link).href;
}
async function read(u,signal){
  const res=await fetch(same(u),{credentials:'same-origin',cache:'no-store',signal,
    headers:{Accept:'application/json','X-Requested-With':'XMLHttpRequest'}});
  const x=await res.json().catch(()=>null);
  if(!res.ok||!x||x.ok===false)throw Error(x?.error||x?.message||(res.status===403?'Access is restricted.':
      res.status===404?'The selected record is no longer available.':'Unable to load this record. Try again.'));
  return x;
}
function setView(v,push=false){
  before();
  if(push&&current)views.push(current);
  current=v;stage='record';present();
}
function record(v){
  if(!life&&v.kind==='summary'&&v.chooseSource)return;
  const u=new URL(location.href);
  if(v.kind===origin && !views.some(pre=>pre.kind!==origin)){
    if(v.docId)u.searchParams.set(origin==='order'?'po_id':life?'selected_invoice':'selected',v.docId);
    for(const [k,x] of Object.entries({_item:v.item,_receipt:v.receipt,_pos:v.pos,_p:v.page,_find:v.q,
        _which:v.which,_all:v.all?'1':'',_line:v.line,_panel:v.paymentPanel?'payment':''})){
      if(x)u.searchParams.set(k,x);else u.searchParams.delete(k);
    }
    if(v.kind==='stock'||v.kind==='summary'){
      const query=same(v.source).searchParams;
      for(const k of [...stockKeys(v),'page']){if(query.has(k))u.searchParams.set(k,query.get(k));else u.searchParams.delete(k)}
      if(!life&&v.kind==='summary'){
        for(const link of main.querySelectorAll('a[data-apex-list-report="summary"][href]')){
          const report=same(link.href);
          for(const k of stockKeys(v)){
            if(query.has(k))report.searchParams.set(k,query.get(k));else report.searchParams.delete(k);
          }
          link.href=report.href;
        }
        window.ApexAppliedReports?.commit(u);
      }
    }
  }
  try{history.replaceState({...history.state,[key]:true},'',u)}catch{}
}
async function onBack(){
  if(current?.paymentPanel){switchPanel(false);return}
  if(panel&&(views.length?views.at(-1).docId!==panel.id:!current?.line)&&!await leaveInvoice())return;
  if(stage==='native'){resume.click();return}
  cancel();
  if(views.length){
    current=views.pop();
    render(true);record(current);return;
  }
  if(current?.line){
    current={...current,line:null,history:null,value:false,scroll:0};
    render(true);record(current);return;
  }
  if(current?.receipt)return activate('batches');
  if(current?.item&&!current.data.links)return openStockList(current,false);
  if(lifeDetail)return follow(lifeDetail.folioRegister);
  const parent=sourceTrigger;
  const url=new URL(startURL);
  for(const field of ['selected','invoice_id','selected_invoice','po_id','_item','_receipt','_pos','_p','_line','_find','_which','_all','_panel'])url.searchParams.delete(field);
  close();
  if(config.detail_page){
    const back=document.querySelector('#invoiceReturnToRegister,[data-invoice-return-register]');
    if(back)back.click();else if(config.urls?.all){const target=same(config.urls.all);target.search=url.search;follow(target)}
    else history.back();
  }else{
    history.replaceState({...history.state,[key]:false},'',parent?.href?withoutSelection(parent.href):url);
  }
}
function withoutSelection(path){
  const u=same(path);
  for(const k of ['po_id','selected_invoice','selected','invoice_id','_panel','item_page','_item','_p','_line','_receipt','_pos','_find','_all','_which'])u.searchParams.delete(k);
  return u;
}
function openRegister(){
  const split=main.querySelector('.am-record');if(split)split.classList.remove('am-record');
  nativeView('Return to '+(current?.data?.ref||current?.data?.item?.name||'record'));
}
function busy(on){root.setAttribute('aria-busy',String(on))}
async function visit(v, push=false, restore=false){
  if(panel&&(v.kind!=='invoice'||String(v.docId)!==panel.id)&&!await leaveInvoice())return;
  if(!live())return;
  started=true;
  before();cancel();
  const seq=serial;
  controller=new AbortController();
  if(!visible()){
    stage='record';present();bar.innerHTML='';
    page.innerHTML='<div class="loading" role="status"><span></span>Loading…</div>';
  }
  busy(true);
  try{
    const d=await read(endpoint(v),controller.signal);
    if(seq!==serial)return;
    // An explicit View all uses bounded server pages even on a large invoice.
    // Reject a changed result set rather than mixing snapshots across pages.
    if(v.kind==='invoice'&&v.all&&d.pages>1){
      const head=JSON.stringify([d.all,d.matched]);
      const rows=d.page===1?[...d.rows]:[];
      for(let next=rows.length?2:1;next<=d.pages;next++){
        if(seq!==serial)return;
        const part=next===d.page?d:await read(endpoint({...v,page:next,focus:null}),controller.signal);
        if(seq!==serial)return;
        if(part.page!==next||JSON.stringify([part.all,part.matched])!==head)
          throw Error('Invoice changed. Refresh the selection to see the latest quantities.');
        rows.push(...part.rows);
      }
      if(rows.length!==d.total||new Set(rows.map(r=>r.id)).size!==d.total)
        throw Error('Invoice lines changed. Please retry.');
      d.page=d.pages=1;d.size=rows.length;d.rows=rows;
    }
    v.data=d;v.page=d.page||1;v.line=d.focus||null;
    if(v.pick){v.line=d.rows?.[v.pick==='end'?d.rows.length-1:0]?.id;delete v.pick}
    if(d.item)v.item=d.item.id;
    delete v.jump;delete v.focus;
    if(v.line&&v.kind==='order')await lineHistory(v,controller.signal);
    if(seq!==serial)return;
    if(!restore)v.scroll=0;
    if(!v.line&&!v.item&&d.focus==null&&d.rows?.length&&v.kind==='stock'&&v.first){
      delete v.first;
      setView(v,push);
      return visit({...v,item:d.rows[0].id,page:1,data:null},true);
    }
    setView(v,push);
    render(true);record(v);
  }catch(e){
    if(seq!==serial||e.name==='AbortError')return;
    failure(e,()=>visit(v,push,restore));
  }finally{if(seq===serial)busy(false)}
}
async function lineHistory(v,signal){
  const r=v.data.rows.find(r=>r.id===v.line);
  if(!r){v.history=null;return}
  const u=same(r.url);u.searchParams.set('history','all');
  const result=await read(u,signal);
  if(String(result.line_id)!==v.line)throw Error('This line has changed. Open it again.');
  v.history=result.documents;
}
async function itemAt(index,push=true){
  const v=current,d=v.data;
  if(!d.rows[index]){
    const atStart=index<0,next=v.page+(atStart?-1:1);
    if(next<1||next>d.pages)return;
    return visit({...v,page:next,line:null,focus:null,history:null,pick:atStart?'end':'start',value:false},false);
  }
  const line=d.rows[index].id;
  const next={...v,line,history:null,scroll:0,value:false,box:''};
  cancel();controller=new AbortController();const seq=serial;busy(true);
  try{
    if(v.kind==='order')await lineHistory(next,controller.signal);
    if(seq!==serial)return;
    setView(next,push);render(true);record(next);
  }catch(e){if(seq===serial)failure(e,()=>itemAt(index,push))}
  finally{if(seq===serial)busy(false)}
}
let retry;
function failure(e,again){
  retry=again;
  const warn=wrap('<div role="alert">'+esc(e.message)+'</div>'+duo(action('back','arrow-left','Back','secondary')+action('retry','replace','Retry'),''),'padded error');
  if(!current){bar.innerHTML='';page.innerHTML=warn}
  else{render();page.querySelector('.error')?.remove();page.insertAdjacentHTML('afterbegin',warn);page.scrollTop=0}
  renderIcons(page);
}

/* Lucide 1.8.0
ISC License

Copyright (c) 2026 Lucide Icons and Contributors

Permission to use, copy, modify, and/or distribute this software for any
purpose with or without fee is hereby granted, provided that the above
copyright notice and this permission notice appear in all copies.

THE SOFTWARE IS PROVIDED "AS IS" AND THE AUTHOR DISCLAIMS ALL WARRANTIES
WITH REGARD TO THIS SOFTWARE INCLUDING ALL IMPLIED WARRANTIES OF
MERCHANTABILITY AND FITNESS. IN NO EVENT SHALL THE AUTHOR BE LIABLE FOR
ANY SPECIAL, DIRECT, INDIRECT, OR CONSEQUENTIAL DAMAGES OR ANY DAMAGES
WHATSOEVER RESULTING FROM LOSS OF USE, DATA OR PROFITS, WHETHER IN AN
ACTION OF CONTRACT, NEGLIGENCE OR OTHER TORTIOUS ACTION, ARISING OUT OF
OR IN CONNECTION WITH THE USE OR PERFORMANCE OF THIS SOFTWARE.

---

The following Lucide icons are derived from the Feather project:

airplay, alert-circle, alert-octagon, alert-triangle, aperture, arrow-down-circle, arrow-down-left, arrow-down-right, arrow-down, arrow-left-circle, arrow-left, arrow-right-circle, arrow-right, arrow-up-circle, arrow-up-left, arrow-up-right, arrow-up, at-sign, calendar, cast, check, chevron-down, chevron-left, chevron-right, chevron-up, chevrons-down, chevrons-left, chevrons-right, chevrons-up, circle, clipboard, clock, code, columns, command, compass, corner-down-left, corner-down-right, corner-left-down, corner-left-up, corner-right-down, corner-right-up, corner-up-left, corner-up-right, crosshair, database, divide-circle, divide-square, dollar-sign, download, external-link, feather, frown, hash, headphones, help-circle, info, italic, key, layout, life-buoy, link-2, link, loader, lock, log-in, log-out, maximize, meh, minimize, minimize-2, minus-circle, minus-square, minus, monitor, moon, more-horizontal, more-vertical, move, music, navigation-2, navigation, octagon, pause-circle, percent, plus-circle, plus-square, plus, power, radio, rss, search, server, share, shopping-bag, sidebar, smartphone, smile, square, table-2, tablet, target, terminal, trash-2, trash, triangle, tv, type, upload, x-circle, x-octagon, x-square, x, zoom-in, zoom-out

The MIT License (MIT) (for the icons listed above)

Copyright (c) 2013-present Cole Bemis

Permission is hereby granted, free of charge, to any person obtaining a copy
of this software and associated documentation files (the "Software"), to deal
in the Software without restriction, including without limitation the rights
to use, copy, modify, merge, publish, distribute, sublicense, and/or sell
copies of the Software, and to permit persons to whom the Software is
furnished to do so, subject to the following conditions:

The above copyright notice and this permission notice shall be included in all
copies or substantial portions of the Software.

THE SOFTWARE IS PROVIDED "AS IS", WITHOUT WARRANTY OF ANY KIND, EXPRESS OR
IMPLIED, INCLUDING BUT NOT LIMITED TO THE WARRANTIES OF MERCHANTABILITY,
FITNESS FOR A PARTICULAR PURPOSE AND NONINFRINGEMENT. IN NO EVENT SHALL THE
AUTHORS OR COPYRIGHT HOLDERS BE LIABLE FOR ANY CLAIM, DAMAGES OR OTHER
LIABILITY, WHETHER IN AN ACTION OF CONTRACT, TORT OR OTHERWISE, ARISING FROM,
OUT OF OR IN CONNECTION WITH THE SOFTWARE OR THE USE OR OTHER DEALINGS IN THE
SOFTWARE.

*/
const renderIcons=(()=>{
const defaultAttributes = {
  xmlns: "http://www.w3.org/2000/svg",
  width: 24,
  height: 24,
  viewBox: "0 0 24 24",
  fill: "none",
  stroke: "currentColor",
  "stroke-width": 2,
  "stroke-linecap": "round",
  "stroke-linejoin": "round"
};

const createSVGElement = ([tag, attrs, children]) => {
  const element = document.createElementNS("http://www.w3.org/2000/svg", tag);
  Object.keys(attrs).forEach((name) => {
    element.setAttribute(name, String(attrs[name]));
  });
  if (children?.length) {
    children.forEach((child) => {
      const childElement = createSVGElement(child);
      element.appendChild(childElement);
    });
  }
  return element;
};
const createElement = (iconNode, customAttrs = {}) => {
  const tag = "svg";
  const attrs = {
    ...defaultAttributes,
    ...customAttrs
  };
  return createSVGElement([tag, attrs, iconNode]);
};


const iconSet={"clipboard-list":[["rect",{"width":"8","height":"4","x":"8","y":"2","rx":"1","ry":"1"}],["path",{"d":"M16 4h2a2 2 0 0 1 2 2v14a2 2 0 0 1-2 2H6a2 2 0 0 1-2-2V6a2 2 0 0 1 2-2h2"}],["path",{"d":"M12 11h4"}],["path",{"d":"M12 16h4"}],["path",{"d":"M8 11h.01"}],["path",{"d":"M8 16h.01"}]],"receipt-text":[["path",{"d":"M13 16H8"}],["path",{"d":"M14 8H8"}],["path",{"d":"M16 12H8"}],["path",{"d":"M4 3a1 1 0 0 1 1-1 1.3 1.3 0 0 1 .7.2l.933.6a1.3 1.3 0 0 0 1.4 0l.934-.6a1.3 1.3 0 0 1 1.4 0l.933.6a1.3 1.3 0 0 0 1.4 0l.933-.6a1.3 1.3 0 0 1 1.4 0l.934.6a1.3 1.3 0 0 0 1.4 0l.933-.6A1.3 1.3 0 0 1 19 2a1 1 0 0 1 1 1v18a1 1 0 0 1-1 1 1.3 1.3 0 0 1-.7-.2l-.933-.6a1.3 1.3 0 0 0-1.4 0l-.934.6a1.3 1.3 0 0 1-1.4 0l-.933-.6a1.3 1.3 0 0 0-1.4 0l-.933.6a1.3 1.3 0 0 1-1.4 0l-.934-.6a1.3 1.3 0 0 0-1.4 0l-.933.6a1.3 1.3 0 0 1-.7.2 1 1 0 0 1-1-1z"}]],"package":[["path",{"d":"M11 21.73a2 2 0 0 0 2 0l7-4A2 2 0 0 0 21 16V8a2 2 0 0 0-1-1.73l-7-4a2 2 0 0 0-2 0l-7 4A2 2 0 0 0 3 8v8a2 2 0 0 0 1 1.73z"}],["path",{"d":"M12 22V12"}],["polyline",{"points":"3.29 7 12 12 20.71 7"}],["path",{"d":"m7.5 4.27 9 5.15"}]],"chevron-right":[["path",{"d":"m9 18 6-6-6-6"}]],"info":[["circle",{"cx":"12","cy":"12","r":"10"}],["path",{"d":"M12 16v-4"}],["path",{"d":"M12 8h.01"}]],"Home":[["path",{"d":"M15 21v-8a1 1 0 0 0-1-1h-4a1 1 0 0 0-1 1v8"}],["path",{"d":"M3 10a2 2 0 0 1 .709-1.528l7-6a2 2 0 0 1 2.582 0l7 6A2 2 0 0 1 21 10v9a2 2 0 0 1-2 2H5a2 2 0 0 1-2-2z"}]],"arrow-left":[["path",{"d":"m12 19-7-7 7-7"}],["path",{"d":"M19 12H5"}]],"arrow-up-right":[["path",{"d":"M7 7h10v10"}],["path",{"d":"M7 17 17 7"}]],"search":[["path",{"d":"m21 21-4.34-4.34"}],["circle",{"cx":"11","cy":"11","r":"8"}]],"chevron-down":[["path",{"d":"m6 9 6 6 6-6"}]],"home":[["path",{"d":"M15 21v-8a1 1 0 0 0-1-1h-4a1 1 0 0 0-1 1v8"}],["path",{"d":"M3 10a2 2 0 0 1 .709-1.528l7-6a2 2 0 0 1 2.582 0l7 6A2 2 0 0 1 21 10v9a2 2 0 0 1-2 2H5a2 2 0 0 1-2-2z"}]],"ship":[["path",{"d":"M12 10.189V14"}],["path",{"d":"M12 2v3"}],["path",{"d":"M19 13V7a2 2 0 0 0-2-2H7a2 2 0 0 0-2 2v6"}],["path",{"d":"M19.38 20A11.6 11.6 0 0 0 21 14l-8.188-3.639a2 2 0 0 0-1.624 0L3 14a11.6 11.6 0 0 0 2.81 7.76"}],["path",{"d":"M2 21c.6.5 1.2 1 2.5 1 2.5 0 2.5-2 5-2 1.3 0 1.9.5 2.5 1s1.2 1 2.5 1c2.5 0 2.5-2 5-2 1.3 0 1.9.5 2.5 1"}]],"receipt":[["path",{"d":"M12 17V7"}],["path",{"d":"M16 8h-6a2 2 0 0 0 0 4h4a2 2 0 0 1 0 4H8"}],["path",{"d":"M4 3a1 1 0 0 1 1-1 1.3 1.3 0 0 1 .7.2l.933.6a1.3 1.3 0 0 0 1.4 0l.934-.6a1.3 1.3 0 0 1 1.4 0l.933.6a1.3 1.3 0 0 0 1.4 0l.933-.6a1.3 1.3 0 0 1 1.4 0l.934.6a1.3 1.3 0 0 0 1.4 0l.933-.6A1.3 1.3 0 0 1 19 2a1 1 0 0 1 1 1v18a1 1 0 0 1-1 1 1.3 1.3 0 0 1-.7-.2l-.933-.6a1.3 1.3 0 0 0-1.4 0l-.934.6a1.3 1.3 0 0 1-1.4 0l-.933-.6a1.3 1.3 0 0 0-1.4 0l-.933.6a1.3 1.3 0 0 1-1.4 0l-.934-.6a1.3 1.3 0 0 0-1.4 0l-.933.6a1.3 1.3 0 0 1-.7.2 1 1 0 0 1-1-1z"}]],"house":[["path",{"d":"M15 21v-8a1 1 0 0 0-1-1h-4a1 1 0 0 0-1 1v8"}],["path",{"d":"M3 10a2 2 0 0 1 .709-1.528l7-6a2 2 0 0 1 2.582 0l7 6A2 2 0 0 1 21 10v9a2 2 0 0 1-2 2H5a2 2 0 0 1-2-2z"}]],"Search":[["path",{"d":"m21 21-4.34-4.34"}],["circle",{"cx":"11","cy":"11","r":"8"}]],"layout-grid":[["rect",{"width":"7","height":"7","x":"3","y":"3","rx":"1"}],["rect",{"width":"7","height":"7","x":"14","y":"3","rx":"1"}],["rect",{"width":"7","height":"7","x":"14","y":"14","rx":"1"}],["rect",{"width":"7","height":"7","x":"3","y":"14","rx":"1"}]],"panels-top-left":[["rect",{"width":"18","height":"18","x":"3","y":"3","rx":"2"}],["path",{"d":"M3 9h18"}],["path",{"d":"M9 21V9"}]],"circle-user-round":[["path",{"d":"M17.925 20.056a6 6 0 0 0-11.851.001"}],["circle",{"cx":"12","cy":"11","r":"4"}],["circle",{"cx":"12","cy":"12","r":"10"}]],"chevron-left":[["path",{"d":"m15 18-6-6 6-6"}]],"filter":[["path",{"d":"M10 20a1 1 0 0 0 .553.895l2 1A1 1 0 0 0 14 21v-7a2 2 0 0 1 .517-1.341L21.74 4.67A1 1 0 0 0 21 3H3a1 1 0 0 0-.742 1.67l7.225 7.989A2 2 0 0 1 10 14z"}]],"arrow-left-right":[["path",{"d":"M8 3 4 7l4 4"}],["path",{"d":"M4 7h16"}],["path",{"d":"m16 21 4-4-4-4"}],["path",{"d":"M20 17H4"}]],"list-tree":[["path",{"d":"M8 5h13"}],["path",{"d":"M13 12h8"}],["path",{"d":"M13 19h8"}],["path",{"d":"M3 10a2 2 0 0 0 2 2h3"}],["path",{"d":"M3 5v12a2 2 0 0 0 2 2h3"}]],"truck":[["path",{"d":"M14 18V6a2 2 0 0 0-2-2H4a2 2 0 0 0-2 2v11a1 1 0 0 0 1 1h2"}],["path",{"d":"M15 18H9"}],["path",{"d":"M19 18h2a1 1 0 0 0 1-1v-3.65a1 1 0 0 0-.22-.624l-3.48-4.35A1 1 0 0 0 17.52 8H14"}],["circle",{"cx":"17","cy":"18","r":"2"}],["circle",{"cx":"7","cy":"18","r":"2"}]],"hash":[["line",{"x1":"4","x2":"20","y1":"9","y2":"9"}],["line",{"x1":"4","x2":"20","y1":"15","y2":"15"}],["line",{"x1":"10","x2":"8","y1":"3","y2":"21"}],["line",{"x1":"16","x2":"14","y1":"3","y2":"21"}]],"sliders-horizontal":[["path",{"d":"M10 5H3"}],["path",{"d":"M12 19H3"}],["path",{"d":"M14 3v4"}],["path",{"d":"M16 17v4"}],["path",{"d":"M21 12h-9"}],["path",{"d":"M21 19h-5"}],["path",{"d":"M21 5h-7"}],["path",{"d":"M8 10v4"}],["path",{"d":"M8 12H3"}]],"contact-round":[["path",{"d":"M16 2v2"}],["path",{"d":"M17.915 22a6 6 0 0 0-12 0"}],["path",{"d":"M8 2v2"}],["circle",{"cx":"12","cy":"12","r":"4"}],["rect",{"x":"3","y":"4","width":"18","height":"18","rx":"2"}]],"chart-no-axes-column":[["path",{"d":"M5 21v-6"}],["path",{"d":"M12 21V3"}],["path",{"d":"M19 21V9"}]],"list-ordered":[["path",{"d":"M11 5h10"}],["path",{"d":"M11 12h10"}],["path",{"d":"M11 19h10"}],["path",{"d":"M4 4h1v5"}],["path",{"d":"M4 9h2"}],["path",{"d":"M6.5 20H3.4c0-1 2.6-1.925 2.6-3.5a1.5 1.5 0 0 0-2.6-1.02"}]],"calendar-check":[["path",{"d":"M8 2v4"}],["path",{"d":"M16 2v4"}],["rect",{"width":"18","height":"18","x":"3","y":"4","rx":"2"}],["path",{"d":"M3 10h18"}],["path",{"d":"m9 16 2 2 4-4"}]],"clipboard-check":[["rect",{"width":"8","height":"4","x":"8","y":"2","rx":"1","ry":"1"}],["path",{"d":"M16 4h2a2 2 0 0 1 2 2v14a2 2 0 0 1-2 2H6a2 2 0 0 1-2-2V6a2 2 0 0 1 2-2h2"}],["path",{"d":"m9 14 2 2 4-4"}]],"file-check":[["path",{"d":"M6 22a2 2 0 0 1-2-2V4a2 2 0 0 1 2-2h8a2.4 2.4 0 0 1 1.704.706l3.588 3.588A2.4 2.4 0 0 1 20 8v12a2 2 0 0 1-2 2z"}],["path",{"d":"M14 2v5a1 1 0 0 0 1 1h5"}],["path",{"d":"m9 15 2 2 4-4"}]],"rows-3":[["rect",{"width":"18","height":"18","x":"3","y":"3","rx":"2"}],["path",{"d":"M21 9H3"}],["path",{"d":"M21 15H3"}]],"list":[["path",{"d":"M3 5h.01"}],["path",{"d":"M3 12h.01"}],["path",{"d":"M3 19h.01"}],["path",{"d":"M8 5h13"}],["path",{"d":"M8 12h13"}],["path",{"d":"M8 19h13"}]],"activity":[["path",{"d":"M22 12h-2.48a2 2 0 0 0-1.93 1.46l-2.35 8.36a.25.25 0 0 1-.48 0L9.24 2.18a.25.25 0 0 0-.48 0l-2.35 8.36A2 2 0 0 1 4.49 12H2"}]],"history":[["path",{"d":"M3 12a9 9 0 1 0 9-9 9.75 9.75 0 0 0-6.74 2.74L3 8"}],["path",{"d":"M3 3v5h5"}],["path",{"d":"M12 7v5l4 2"}]],"map-pin":[["path",{"d":"M20 10c0 4.993-5.539 10.193-7.399 11.799a1 1 0 0 1-1.202 0C9.539 20.193 4 14.993 4 10a8 8 0 0 1 16 0"}],["circle",{"cx":"12","cy":"10","r":"3"}]],"package-check":[["path",{"d":"M12 22V12"}],["path",{"d":"m16 17 2 2 4-4"}],["path",{"d":"M21 11.127V8a2 2 0 0 0-1-1.73l-7-4a2 2 0 0 0-2 0l-7 4A2 2 0 0 0 3 8v8a2 2 0 0 0 1 1.729l7 4a2 2 0 0 0 2 .001l1.32-.753"}],["path",{"d":"M3.29 7 12 12l8.71-5"}],["path",{"d":"m7.5 4.27 8.997 5.148"}]],"Filter":[["path",{"d":"M10 20a1 1 0 0 0 .553.895l2 1A1 1 0 0 0 14 21v-7a2 2 0 0 1 .517-1.341L21.74 4.67A1 1 0 0 0 21 3H3a1 1 0 0 0-.742 1.67l7.225 7.989A2 2 0 0 1 10 14z"}]],"Receipt":[["path",{"d":"M12 17V7"}],["path",{"d":"M16 8h-6a2 2 0 0 0 0 4h4a2 2 0 0 1 0 4H8"}],["path",{"d":"M4 3a1 1 0 0 1 1-1 1.3 1.3 0 0 1 .7.2l.933.6a1.3 1.3 0 0 0 1.4 0l.934-.6a1.3 1.3 0 0 1 1.4 0l.933.6a1.3 1.3 0 0 0 1.4 0l.933-.6a1.3 1.3 0 0 1 1.4 0l.934.6a1.3 1.3 0 0 0 1.4 0l.933-.6A1.3 1.3 0 0 1 19 2a1 1 0 0 1 1 1v18a1 1 0 0 1-1 1 1.3 1.3 0 0 1-.7-.2l-.933-.6a1.3 1.3 0 0 0-1.4 0l-.934.6a1.3 1.3 0 0 1-1.4 0l-.933-.6a1.3 1.3 0 0 0-1.4 0l-.933.6a1.3 1.3 0 0 1-1.4 0l-.934-.6a1.3 1.3 0 0 0-1.4 0l-.933.6a1.3 1.3 0 0 1-.7.2 1 1 0 0 1-1-1z"}]],"arrow-right":[["path",{"d":"M5 12h14"}],["path",{"d":"m12 5 7 7-7 7"}]],"circle-check":[["circle",{"cx":"12","cy":"12","r":"10"}],["path",{"d":"m9 12 2 2 4-4"}]],"check":[["path",{"d":"M20 6 9 17l-5-5"}]],"plus":[["path",{"d":"M5 12h14"}],["path",{"d":"M12 5v14"}]],"lock-keyhole":[["circle",{"cx":"12","cy":"16","r":"1"}],["rect",{"x":"3","y":"10","width":"18","height":"12","rx":"2"}],["path",{"d":"M7 10V7a5 5 0 0 1 10 0v3"}]],"replace":[["path",{"d":"M14 4a1 1 0 0 1 1-1"}],["path",{"d":"M15 10a1 1 0 0 1-1-1"}],["path",{"d":"M21 4a1 1 0 0 0-1-1"}],["path",{"d":"M21 9a1 1 0 0 1-1 1"}],["path",{"d":"m3 7 3 3 3-3"}],["path",{"d":"M6 10V5a2 2 0 0 1 2-2h2"}],["rect",{"x":"3","y":"14","width":"7","height":"7","rx":"1"}]],"forward":[["path",{"d":"m15 17 5-5-5-5"}],["path",{"d":"M4 18v-2a4 4 0 0 1 4-4h12"}]],"History":[["path",{"d":"M3 12a9 9 0 1 0 9-9 9.75 9.75 0 0 0-6.74 2.74L3 8"}],["path",{"d":"M3 3v5h5"}],["path",{"d":"M12 7v5l4 2"}]],"expand":[["path",{"d":"m15 15 6 6"}],["path",{"d":"m15 9 6-6"}],["path",{"d":"M21 16v5h-5"}],["path",{"d":"M21 8V3h-5"}],["path",{"d":"M3 16v5h5"}],["path",{"d":"m3 21 6-6"}],["path",{"d":"M3 8V3h5"}],["path",{"d":"M9 9 3 3"}]],"move":[["path",{"d":"M12 2v20"}],["path",{"d":"m15 19-3 3-3-3"}],["path",{"d":"m19 9 3 3-3 3"}],["path",{"d":"M2 12h20"}],["path",{"d":"m5 9-3 3 3 3"}],["path",{"d":"m9 5 3-3 3 3"}]],"warehouse":[["path",{"d":"M18 21V10a1 1 0 0 0-1-1H7a1 1 0 0 0-1 1v11"}],["path",{"d":"M22 19a2 2 0 0 1-2 2H4a2 2 0 0 1-2-2V8a2 2 0 0 1 1.132-1.803l7.95-3.974a2 2 0 0 1 1.837 0l7.948 3.974A2 2 0 0 1 22 8z"}],["path",{"d":"M6 13h12"}],["path",{"d":"M6 17h12"}]]};
return (root)=>{for(const el of root.querySelectorAll("i[data-lucide]")){
 const name=el.dataset.lucide;if(!iconSet[name])continue;
 el.replaceWith(createElement(iconSet[name],{"data-lucide":name,width:16,height:16,"aria-hidden":"true",focusable:"false"}));
}};
})();
const escapeText=t=>String(t??'').replaceAll('&','&amp;').replaceAll('<','&lt;').replaceAll('>','&gt;').replaceAll('"','&quot;').replaceAll("'",'&#39;');
const ico=g=>'<i aria-hidden="true" data-lucide="'+g+'"></i>';
const ink=t=>'style="--tone:var(--'+t+')"';
const pill=(title,t='green')=>'<span class="pill" '+ink(t)+'>'+title+'</span>';
const sym=(g,c='green')=>'<span class="sym" '+ink(c)+'>'+ico(g)+'</span>';
const token=(s,c='primary')=>'<span class="token" '+ink(c)+'>'+s+'</span>';
const chevron='<span class="arrowEnd">'+ico('chevron-right')+'</span>';
const button=(a,body,cls='',label='',extra='')=>'<button data-enter-managed type="button" class="'+cls+'" data-act="'+escapeText(a)+'" '+(label?'aria-label="'+escapeText(label)+'" ':'')+extra+'>'+body+'</button>';
const action=(a,g,t,cls='main',disabled=false)=>button(a,(g?ico(g):'')+t,cls,'',disabled?'disabled':'');
const tool=(a,g,name,on=false)=>button(a,ico(g),'miniCtl'+(on?' chosen':''),name);
const across=(a,b,cl='')=>'<div class="across '+cl+'">'+a+b+'</div>';
const duo=(a,b)=>'<div class="buttons">'+a+b+'</div>';
const wrap=(s,cl='')=>'<div class="sheet '+cl+'">'+s+'</div>';
const group=s=>'<div class="column">'+s+'</div>';
const title=(s,r='')=>'<div class="headrow"><h2>'+s+'</h2>'+r+'</div>';
const info=(s,c='blue',g='info')=>'<div class="notice" '+ink(c)+'>'+ico(g)+'<span>'+s+'</span></div>';
const empty=t=>'<div class="emptyText">'+t+'</div>';
const entry=(a,t,sub,r='',start='',cls='')=>button(a,start+'<span class="grow"><b>'+t+'</b>'+(sub?'<small>'+sub+'</small>':'')+'</span>'+r+chevron,'entry '+cls);
const side=(t,s='')=>'<span class="qtySide"><b>'+t+'</b>'+(s?'<small>'+s+'</small>':'')+'</span>';
const fact=pairs=>'<div class="factRows">'+pairs.filter(Boolean).map(([key,val])=>'<div class="fieldline"><span>'+key+'</span><b>'+val+'</b></div>').join('')+'</div>';
const selector=(a,ops,selected)=>'<div class="tabsInner">'+ops.map(([k,label])=>button(a+':'+k,label,'','','aria-pressed="'+(k===selected)+'"')).join('')+'</div>';
const finder=(ph,val='',filter='')=>'<div class="toolset"><label class="finder">'+ico('search')+'<input type="search" aria-label="'+ph+'" placeholder="'+ph+'" autocomplete="off" value="'+escapeText(val)+'" id="folioSearchText" data-query enterkeyhint="search"></label><button type="submit" id="folioSearchButton" class="main">Search</button>'+filter+'</div>';
const input=(label,key,value='',attrs='')=>'<label class="field">'+label+'<input data-field="'+key+'" value="'+escapeText(value)+'" '+attrs+'></label>';
const cardList=(content,more='')=>wrap(content+more,'slist');

const metric=parts=>'<div class="facts3">'+parts.map(([k,val,a])=>{
  const body='<small>'+k+(a?' '+ico('arrow-up-right'):'')+'</small><b>'+val+'</b>';
  return '<div>'+(a?button(a,body,'invoiceLink'):body)+'</div>';
}).join('')+'</div>';
const link=(path,label,icon,cls)=>path?action('url:'+path,icon,label,cls):'';
const headline=(t,sub,right)=>{
  bar.innerHTML=button('back',ico('arrow-left')+'Back','goBack','Back')+
    '<div class="pageName"><h2>'+t+'</h2>'+(sub?'<small>'+sub+'</small>':'')+'</div>'+(right||'');
  // Nested line, payment, batch and related-record views still use their own step Back.
  if(!views.length&&!current?.line&&!current?.receipt&&!current?.paymentPanel&&
     !(current?.item&&!current.data?.links)){
    const node=bar.querySelector('.goBack');
    if(node)window.ApexListReturn?.decorate(node,'folio','folioBackToList');
  }
};
const taxLabel=s=>'VAT'+(s.rate==null?'':' ('+fmt(s.rate)+'%)');
function status(x){
  return pill(esc(x),/not delivered|reject|fail/i.test(x)?'red':/cancel|inactive|closed/i.test(x)?'mut':
    /pending|no gr|no pod/i.test(x)?'orange':/approved|pod received/i.test(x)?'blue':'green');
}
const gr=(g,direct=false)=>status(g==='POD'?'POD Received':g==='NO'?(direct?'No POD':'No GR'):
  !direct&&g==='GR'?'GR Received':'Review');
const summary=(v,d,s,label,extra=[])=>d.money?
  '<div class="amountArea">'+button('amount','<span class="sumLabel">'+label+
    '<small>Including VAT</small></span><span class="sumValue">'+money(s.gross,d.currency)+ico('chevron-down')+'</span>',
    'totalHead','','aria-expanded="'+!!v.value+'"')+
  (v.value?'<div class="below">'+fact([...extra,['Subtotal',money(s.net,d.currency)],[taxLabel(s),money(s.vat,d.currency)]])+'</div>':'')+'</div>':'';
function amounts(v,d,r){
  if(!d.money)return fact([['Qty',qty(r.qty,r.unit)]]);
  return '<table class="priceMath"><thead><tr><th>Qty</th><th>Unit price</th><th>Total before VAT</th></tr></thead><tbody><tr><td>'+
    qty(r.qty,r.unit)+'</td><td>'+money(r.price,d.currency)+'</td><td>'+money(r.net,d.currency)+'</td></tr></tbody></table>'+
    summary(v,d,r,'Line total');
}
const disclosure=(code,title,icon,body)=>'<div class="sheet foldBox">'+
  button('fold:'+code,sym(icon,'primary')+'<span class="grow">'+title+'</span>'+
    (current.paymentPanel?'<span class="arrowEnd">'+ico('chevron-right')+'</span>':ico('chevron-down')),
    'foldHead','','aria-expanded="'+!!current[code]+'"')+(current[code]?body:'')+'</div>';
function pager(d){
  if(d.pages<=1)return '';
  const first=(d.page-1)*d.size+1;
  const range=fmt(first)+'–'+fmt(Math.min(d.total,first+d.size-1))+' of '+fmt(d.total);
  return '<div class="pagination below">'+button('prev',ico('chevron-left'),'','Previous page',d.page===1?'disabled':'')+
    button('pages',range+ico('chevron-down'),'range','Choose page, showing '+range)+
    button('next',ico('chevron-right'),'','Next page',d.page===d.pages?'disabled':'')+'</div>';
}
function pageBox(v,d){
  if(v.box==='jump')return wrap('<form data-search="jump">'+input('Go to PO line','number','','required enterkeyhint="go" maxlength="120"')+
    '<button type="submit" class="main">Go</button></form>','padded box');
  if(v.box==='pages')return wrap('<form data-search="pages">'+input('Page of '+fmt(d.pages),'page',d.page,'type="number" inputmode="numeric" required min="1" max="'+d.pages+'"')+
    '<button type="submit" class="main">Go</button></form>','padded box');
  return '';
}
const search=(ph,val,tool='')=>'<form data-search="find">'+finder(ph,val,tool)+'</form>';
function lines(v,d){
  const po=d.kind==='order',s=d.matched,c=d.currency;
  const mode=v.gross?'incl.':'excl.';
  const priceSwitch=button('vat',joinCurrency(c,mode+' VAT')+ico('arrow-left-right'),'taxMode',
      v.gross?'Show prices before VAT':'Show prices including VAT','aria-pressed="'+!!v.gross+'"');
  const head='<table class="lineTable'+(d.money?'':' restricted')+'" aria-label="'+(po?'Order lines':'Invoice items')+'">'+
    '<colgroup><col class="productCol"><col class="qtyCol">'+when(d.money,'<col class="unitCol"><col class="amountCol">')+
    '</colgroup><thead><tr><th scope="col">'+(d.money?priceSwitch:'Item')+'</th><th scope="col">Qty</th>'+
    when(d.money,'<th scope="col">Unit price</th><th scope="col">Total</th>')+'</tr></thead>';
  const body=d.rows.map((r,i)=>{
    const batches=[...new Set((r.batches||[]).map(b=>b.batch))];
    const line=po?esc(r.line):String(r.ordinal).padStart(3,'0');
    const state=!po?(r.line?'PO line '+esc(r.line):''):r.cancelled?'Cancelled':Number(r.requested)?
      fmt(r.requested)+' requested':Number(r.remaining)>0?fmt(r.remaining)+' left':'Complete';
    const bits=join([r.pack&&esc(r.pack),po||!life||!batches.length?esc(r.code):'',
      !po&&!life?'NUPCO Trade Code '+esc(r.trade||'—'):'',!po&&batches.length?'Batch '+esc(batches.join(', ')):'',
      po&&r.due?'Due '+formatDate(r.due):'',(d.all.units.length>1||!d.money)&&r.unit?esc(r.unit):'']);
    const stateClass=po?(Number(r.requested)?' requested':state==='Complete'?' done':''):'';
    const metadata='<span class="lineBits"><span class="lineNo">'+line+'</span><span class="pack">'+bits+
      '</span><span class="miniState'+stateClass+'">'+state+'</span>'+chevron+'</span>';
    return '<tbody data-open="'+i+'" data-record="'+r.id+'"><tr class="priceRow"><th scope="row">'+
      button('line:'+i,esc(r.name),'itemButton','Open '+(po?'line ':'item ')+line+' '+r.name)+'</th><td>'+fmt(r.qty)+
      '</td>'+(d.money?'<td>'+fmt(v.gross?r.inclusive:r.price,2)+'</td><td class="lineTotal">'+fmt(v.gross?r.gross:r.net,2)+'</td>':'')+
      '</tr><tr class="metaRow"><td colspan="'+(d.money?4:2)+'">'+metadata+'</td></tr></tbody>';
  }).join('');
  const filtered=!!v.q||!!v.which;
  const footer='<div class="lineTotals">'+across((filtered?'Matching':'All')+' lines ('+fmt(s.count)+')',
    '<span class="unitCount">'+totals(s.units,'qty')+'</span>','totalScope')+(d.money?across('Subtotal','<b>'+fmt(s.net,2)+'</b>')+
    across(taxLabel(s),'<b>'+fmt(s.vat,2)+'</b>')+across(filtered?'Matched total incl. VAT':'Total incl. VAT',
    '<b>'+money(s.gross,c)+'</b>','payable'):'')+'</div>';
  return wrap(head+body+'</table>'+(d.total?'':empty('No matching lines.'))+pager(d)+footer,'lineSheet');
}
function joinCurrency(c,title){return (c?esc(c)+' ':'')+title}
// One editor per selected invoice. The tab list is outside the scrolling
// viewport. Removing its slot from a page never destroys the actual form.
let panel=null, lifeDocuments;
function invoiceTabs(v,d){
  const receipt=d.status==='ACTIVE'||d.status==='Active'?gr(d.gr,d.direct):status(words(d.status));
  const customer=d.facility_name||d.hospital||d.po_type;
  headline(esc(d.ref),customer?esc(customer):'',receipt);
  const tabs=document.createElement('div');
  tabs.setAttribute('role','tablist');tabs.setAttribute('aria-label','Invoice');tabs.className='invoiceTabs';
  tabs.innerHTML=['Invoice Details',(d.direct?'POD':'GR')+' &amp; Payment Summary'].map((label,i)=>{
    const selected=!!v.paymentPanel===!!i;
    return button(i?'payment':'details',label,'invoiceTab','',
      'id="folioTab'+i+'" role="tab" aria-controls="viewport" aria-selected="'+selected+'" tabindex="'+(selected?0:-1)+'"');
  }).join('');
  bar.append(tabs);
  page.setAttribute('role','tabpanel');page.setAttribute('aria-labelledby','folioTab'+Number(!!v.paymentPanel));
}
function switchPanel(payment){
  const v=current;
  if(v?.kind!=='invoice'||!!v.paymentPanel===payment)return;
  if(payment&&origin!=='invoice'){
    // A linked sale may have no invoicing controller. Open the exact compact
    // invoice in this workspace tab, retaining the item cursor on entry.
    const u=same(v.data.record);
    u.searchParams.set('_panel','payment');
    for(const [k,x] of Object.entries({_line:v.line,_find:v.q,_p:v.page,_all:v.all?'1':''}))if(x)u.searchParams.set(k,x);
    follow(u);return;
  }
  before();cancel();
  if(payment){v.detailScroll=v.scroll;v.scroll=panel?.id===v.docId?panel.scroll:0}
  else{if(panel)panel.scroll=v.scroll;v.scroll=v.detailScroll||0}
  v.paymentPanel=payment;
  if(!payment&&v.notesLoading){v.notesOpen=false;v.notesLoading=false}
  render(true);record(v);
}
bar.addEventListener('keydown',e=>{
  if(!e.target.closest('.invoiceTabs')||!['ArrowRight','ArrowLeft','Home','End'].includes(e.key))return;
  e.preventDefault();
  switchPanel(e.key==='Home'?false:e.key==='End'?true:!current.paymentPanel);
  bar.querySelector('[aria-selected=true]')?.focus({preventScroll:true});
});
function owns(p){return panel===p&&p.slot.isConnected}
function dropPanel(discard=true){
  if(!panel)return;
  const p=panel;panel=null;
  if(life)window.ApexInvoiceDocuments?.clear();
  else window.ApexInvoicePanel?.unmount(discard);
  p.slot.remove();
}
async function leaveInvoice(){
  const p=panel;
  if(!p)return true;
  if(p.saving||p.asking)return false;
  p.asking=true;
  try{
    const ok=life?(!p.dirty||await window.erpDiscard('Leave the unsaved invoice changes?')):
      await window.ApexInvoicePanel?.leave();
    if(ok&&owns(p)){dropPanel();return true}
    return false;
  }finally{p.asking=false}
}
function preparePanel(v){
  if(panel&&panel.id!==v.docId)dropPanel();
  if(panel)return;
  const node=document.createElement('div');
  node.slot='invoice-actions';node.className='folioInvoice'+(life?' lifeSummary':' iv-workspace');
  node.dataset.amExempt='';node.setAttribute('aria-busy','true');
  node.textContent='Loading authorized actions…';host.append(node);
  const p=panel={id:v.docId,slot:node,scroll:v.scroll||0,source:v.source,reading:0};
  async function mount(){
    if(!owns(p))return;
    node.innerHTML='<div class="folioBusy" role="status">Loading invoice actions…</div>';node.setAttribute('aria-busy','true');
    try{
      if(life)await mountLife(p,v.data);
      else{
        if(!window.ApexInvoicePanel)throw Error('Invoice controls are unavailable. Reopen the invoice.');
        await window.ApexInvoicePanel.mount(p.id,node,()=>owns(p));
      }
      if(owns(p)){
        node.querySelector('.folioBusy')?.remove();
        if(current?.paymentPanel&&p.scroll)page.scrollTop=p.scroll;
      }
    }catch(e){
      if(!owns(p))return;
      node.textContent=e.message+' ';
      const again=document.createElement('button');again.className='btn btn-secondary';again.type='button';
      again.textContent='Retry';again.onclick=mount;node.append(again);
    }finally{if(owns(p))node.removeAttribute('aria-busy')}
  }
  void mount();
}
async function refreshInvoice(id,all=false){
  const p=panel;
  if(!p||p.id!==id)return;
  const seq=++p.reading;
  const open=current;
  const target={...open,source:p.source,kind:'invoice',focus:open.line};
  try{
    const fresh=await read(endpoint(target));
    if(!owns(p)||seq!==p.reading)return;
    if(String(fresh.id)!==id)throw Error('Reopen this invoice to verify its status.');
    for(const v of [...views,current]){
      if(v?.kind!=='invoice'||v.docId!==id)continue;
      for(const k of ['payment','receipt_info','gr','status','ref','header_update','header_version','direct','facility_name','po_type','date'])
        v.data[k]=fresh[k];
      if(all&&v===open&&!v.all&&(!v.line||fresh.rows.some(row=>row.id===v.line)))v.data=fresh;
      if(life){delete v.notes;delete v.events;delete v.cursor;v.notesOpen=false}
    }
    if(life)updateLifeCard(fresh);
    if(current?.kind==='invoice'&&current.docId===id){
      if(live())render();else p.repaint=true;
    }
    return fresh;
  }catch(error){
    if(!owns(p)||seq!==p.reading)return;
    const warning=document.createElement('div'),button=document.createElement('button');
    warning.className='iv-error';warning.setAttribute('role','alert');
    warning.textContent='Saved. Refresh the invoice to see its latest details. ';
    button.textContent='Refresh';button.type='button';button.className='btn btn-secondary';
    button.onclick=()=>{warning.remove();if(life)finishLifeSave(p);else refreshInvoice(id,all)};
    warning.append(button);p.slot.prepend(warning);
  }
}
function updateLifeCard(d){
  for(const a of main.querySelectorAll('.aw-index a.aw-record')){
    if(same(a.href).searchParams.get('selected_invoice')!==String(d.id))continue;
    const received=d.gr==='GR',paid=d.payment==='Paid',badge=a.querySelector('.billBadge');
    if(badge){badge.className='billBadge '+(received?'ok':'pending');badge.textContent=received?'GR received':'No GR'}
    const fields=a.querySelector('.billFields'),status=a.querySelector('.aw-badge');
    if(fields)fields.textContent=fields.textContent.replace(/ · (?:Paid|Unpaid)$/,' · '+d.payment);
    if(status){
      status.title=status.textContent='GR '+(received?'Yes':'No')+' · '+d.payment;
      status.className='aw-badge'+(!paid?' aw-danger':!received?' aw-warning':'');
    }
  }
}
async function mountLife(p,d){
  if(!window.ApexInvoiceDocuments){
    lifeDocuments??=import(new URL('../js/invoice_documents.js',tag.src).href).catch(err=>{lifeDocuments=null;throw err});
    await lifeDocuments;
  }
  if(!owns(p))return;
  p.slot.innerHTML='<section class="iv-physical-delivery"><h3 class="folioSection">Attachments</h3>'+
    '<div id="invoiceReceiptUpload"></div><div id="invoiceDocuments" data-invoice="'+p.id+'"></div>'+
    '<div id="invoiceDocumentPending"></div><div id="invoiceDocumentMessage" role="status" hidden></div>'+
    '<button type="button" class="btn btn-secondary" data-enter-managed id="doc-invoices-'+p.id+
    '" data-doc-group="invoices" data-doc-scope="other" data-doc-id="'+p.id+'" hidden>Other attachments</button></section>'+
    '<section id="lifeInvoiceUpdate"></section>';
  window.ApexInvoiceDocuments.mount(p.slot.querySelector('#invoiceDocuments'),lifeDocument(d));
  lifeEditor(p,d);
}
function lifeDocument(d){
  return {id:d.id,invoice_number:d.ref,gr_status:d.gr,fully_cancelled:d.status!=='ACTIVE'};
}
async function finishLifeSave(p){
  const d=await refreshInvoice(p.id);
  if(!d||!owns(p))return;
  window.ApexInvoiceDocuments.confirmed(lifeDocument(d));
  lifeEditor(p,d,false,'Status updated.');
}
function lifeEditor(p,d,editing=false,message=''){
  const section=p.slot.querySelector('#lifeInvoiceUpdate'),info=d.receipt_info||{};
  const input=(name,label,value,type='text')=>'<label>'+label+'<input type="'+type+'" name="'+name+'" '+
    'value="'+escapeText(value||'')+'" maxlength="160"></label>';
  const select=(name,label,on)=>'<label>'+label+'<select name="'+name+'"><option value="no">No</option>'+
    '<option value="yes"'+(on?' selected':'')+'>Yes</option></select></label>';
  const edit=d.header_update;
  section.innerHTML='<h3 class="folioSection">Status Update</h3><form id="lifeStatusForm" method="post">'+
    '<fieldset'+(editing?'':' disabled')+'>'+select('receipt','Receipt / GR',d.gr==='GR')+
    input('asn_number','ASN Number',info.asn)+input('gr_number','GR Number',info.gr_number)+input('sus_number','SUS Number',info.sus)+
    select('paid','Paid',d.payment==='Paid')+input('payment_date','Payment Date',info.paid_on,'date')+
    '<label>Remarks<textarea name="remarks" maxlength="4000">'+escapeText(info.remarks||'')+'</textarea></label>'+
    (editing?'<label>Reason for Edit<input required maxlength="4000" name="reason"></label>':'')+'</fieldset>'+
    '<div role="status" class="lifeMessage">'+escapeText(message)+'</div>'+
    (edit?'<div class="lifeButtons"><button type="button" class="btn btn-secondary" id="lifeEditStatus">'+
      (editing?'Cancel':'Edit status')+'</button>'+(editing?'<button type="submit" class="btn btn-primary">Save</button>':'')+
      '</div>':'<small>Read-only</small>')+'</form>';
  p.dirty=false;p.slot.dataset.unsavedChanges='false';
  const form=section.querySelector('form'),fields=form.elements;
  if(!editing)fields.payment_date.disabled=true;
  window.ApexBusinessDates?.mount(section);
  if(!edit)return;
  section.querySelector('#lifeEditStatus').onclick=()=>{if(!p.saving)lifeEditor(p,d,!editing)};
  form.onsubmit=async e=>{
    e.preventDefault();e.stopPropagation();
    if(!editing||p.saving||!owns(p))return;
    const data=Object.fromEntries(new FormData(form));data.header_version=d.header_version;
    const note=form.querySelector('.lifeMessage');note.textContent='';
    const buttons=[...form.querySelectorAll('button')];
    p.saving=true;buttons.forEach(b=>b.disabled=true);form.inert=true;
    window.ApexInvoiceDocuments.saving(p.id,true);
    try{
      const response=await fetch(same(edit),{method:'POST',credentials:'same-origin',cache:'no-store',
        headers:{Accept:'application/json','Content-Type':'application/json','X-CSRFToken':document.querySelector('meta[name="csrf-token"]')?.content||''},
        body:JSON.stringify(data)});
      const result=await response.json().catch(()=>null);
      if(!response.ok||!result?.ok)throw Error(result?.error||'Check the entered values and your connection.');
      if(!owns(p))return;
      p.dirty=false;p.slot.dataset.unsavedChanges='false';window.ApexWorkspaceSwitch?.markClean(form);
      form.querySelector('fieldset').disabled=true;
      await finishLifeSave(p);
    }catch(error){
      if(!owns(p))return;
      const k=/payment date/i.test(error.message)?'payment_date':/reason/i.test(error.message)?'reason':
        /asn/i.test(error.message)?'asn_number':/gr number/i.test(error.message)?'gr_number':/sus/i.test(error.message)?'sus_number':'';
      const field=k&&fields.namedItem(k);
      note.className='lifeMessage iv-error';note.textContent=error.message;
      if(field)field.closest('label').append(note);
      note.scrollIntoView({block:'nearest'});buttons.forEach(b=>b.disabled=false);
    }finally{p.saving=false;form.inert=false;window.ApexInvoiceDocuments?.saving(p.id,false)}
  };
  if(!editing)return;
  const sync=()=>{
    const on=fields.paid.value==='yes';fields.payment_date.disabled=!on;fields.payment_date.required=on;
  };
  sync();
  const snapshot=()=>JSON.stringify(Object.fromEntries(new FormData(form))),initial=snapshot();
  form.onchange=form.oninput=()=>{
    sync();p.dirty=snapshot()!==initial;p.slot.dataset.unsavedChanges=String(p.dirty);
  };
}

function paymentPage(v,d){
  const p=d.receipt_info||{},s=d.all,orders=d.orders||[],direct=d.direct;
  const pod=d.gr==='POD'||(!direct&&d.gr==='GR')?'Received':d.gr==='NO'?'Pending':'Review';
  const pay=['PENDING','UNPAID'].includes(d.payment)?'Unpaid':words(d.payment);
  const detail=d.money?wrap(across('<b>Total including VAT</b>','<strong>'+money(s.gross,d.currency)+'</strong>'),'padded receiptValue'):'';
  const values=wrap(fact([
    !d.life&&['Proof of delivery',pod],
    !direct&&['GR number',esc(p.gr_number||p.nupco_gr||(d.gr==='GR'?'—':'Pending'))],
    !direct&&p.nupco_gr&&p.gr_number&&p.nupco_gr!==p.gr_number&&['NUPCO GR',esc(p.nupco_gr)],
    !direct&&['NUPCO invoice',esc(p.sus||'Pending')],
    ['Payment status',pay],
    p.paid_on&&['Last paid',formatDate(p.paid_on)]
  ]));
  const schedules=p.asns?.length?p.asns:p.asn?[{number:p.asn,date:p.asn_date}]:[];
  const details=disclosure('invoiceFacts','References','clipboard-list',fact([
    ['Invoice date',formatDate(d.date)],
    orders.length&&['PO number',orders.map(o=>esc(o.ref)).join(' · ')],
    d.po_type&&['PO type',esc(d.po_type)],d.area&&['Area',esc(d.area)],
    ['Invoice quantity',totals(s.units,'qty')],
    ...schedules.map(x=>['ASN',join([esc(x.number),x.date&&formatDate(x.date)])]),
    p.proforma&&['Proforma number',esc(p.proforma)]
  ]));
  let content=fact([p.created&&['Created',formatDate(p.created)],p.updated&&['Last updated',formatDate(p.updated)],p.received_on&&['Receipt recorded',formatDate(p.received_on)]]);
  if(v.notesLoading)content+='<div class="note" role="status">Loading remarks and activity…</div>';
  else if(v.noteError)content+=info(esc(v.noteError),'red')+action('retryNotes','replace','Retry','secondary');
  else if(v.notesOpen){
    const notes=(v.notes||[]).map(n=>'<div class="receiptNote"><small>'+join([n.actor_name&&esc(n.actor_name),formatDate(n.created_display)])+
      '</small><div>'+esc(n.text)+'</div></div>').join('');
    const events=(v.events||[]).map(h=>'<div class="receiptNote"><b>'+words(h.action)+'</b><small>'+
      join([h.actor_name&&esc(h.actor_name),esc(h.created_display)])+'</small></div>').join('');
    content+=notes||(!events?empty('No remarks or activity recorded.'):'');
    content+=events;
    if(v.cursor)content+=action('olderEvents','history','Earlier activity','secondary');
  }
  const activity=disclosure('notesOpen','Remarks & activity','history',content);
  const poLinks=orders.map((o,i)=>action('po:'+i,'clipboard-list','Open '+esc(o.ref),'secondary')).join('');
  return group(detail+values+details+(life?activity:'')+poLinks+'<slot name="invoice-actions"></slot>');
}
async function loadNotes(v,older=false){
  if(v!==current||!live()||v.notesLoading)return;
  const p=v.data.receipt_info||{};
  const cursor=older?v.cursor:null;
  cancel();controller=new AbortController();
  const seq=serial,signal=controller.signal;
  v.notesLoading=true;v.noteError=null;render();
  try{
    const history=p.history_url?same(p.history_url):null;
    if(history&&cursor)history.searchParams.set('cursor',cursor);
    const [notes,events]=await Promise.all([
      p.remarks_url&&!older?read(p.remarks_url,signal):null,history?read(history,signal):null]);
    if(seq!==serial||current!==v)return;
    if((notes&&String(notes.invoice_id)!==String(v.docId))||(life&&events&&String(events.invoice_id)!==String(v.docId)))throw Error('Invoice changed. Please reopen it.');
    if(!older)v.notes=notes?.remarks||(p.remarks?[{text:p.remarks,created_display:p.created}]:[]);
    v.events=[...(older?v.events:[]),...(events?.history||[])];
    v.cursor=events?.next_cursor;
  }catch(e){
    if(seq===serial&&e.name!=='AbortError')v.noteError=e.message;
  }finally{
    v.notesLoading=false;
    if(seq===serial&&current===v&&visible())render();
  }
}

function documentPage(v,d){
  const po=d.kind==='order',s=d.all,orders=d.orders||[];
  const badge=po?status(d.status==='Active'?(s.units.some(g=>Number(g.remaining)>0)?'Open':'Complete'):d.status):
    (d.status==='ACTIVE'||d.status==='Active')?gr(d.gr,d.direct):status(words(d.status));
  headline(po?'Sales PO':'Invoices','',badge);
  const selectorBtn=button('choose',esc(d.ref)+ico('chevron-down'),'ref',po?'Choose Sales PO':'Choose invoice');
  const payment=['PENDING','UNPAID'].includes(d.payment)?'Unpaid':words(d.payment);
  const subject=d.facility_name||(d.hospital!=='—'&&d.hospital);
  const hero='<div class="hero '+(po?'':'invoiceHero')+'">'+across(po?selectorBtn:button('choose','Invoices '+ico('chevron-down'),'ref','Choose invoice'),
      '<small class="docDate">'+formatDate(d.date)+'</small>')+
      (po&&subject?'<div class="hosp">'+esc(subject)+'</div>':'')+
      '<div class="sub">'+join([esc(d.po_type),esc(d.area),po?'':payment])+'</div>'+
      summary(v,d,s,po?'PO total':'Invoice total',po?[]:[['Invoiced quantity',totals(s.units,'qty')]])+
      (po?metric([['Ordered',totals(s.units,'qty',true)],['Invoiced',totals(s.units,'invoiced',true),d.invoices?'invoices':''],
        ['Remaining',totals(s.units,'remaining',true)]])+duo(action('more','list-tree','Details','secondary'),
         d.delivery?action('request','truck','Request delivery','main',!d.celiac&&!s.units.some(g=>Number(g.remaining)>0)):
            link(d.full,'Full details','list')):(!d.money?fact([['Invoiced quantity',totals(s.units,'qty')]]):'')+
          (orders.length?action('orders','clipboard-list',orders.length>1?orders.length+' Sales POs':esc(orders[0].ref),'secondary linkedPO'):''))+'</div>';
  const details=v.more?group(wrap(fact([['Order reference',esc(d.identifier)],['PO type',esc(d.po_type)],
    ['Area',esc(d.area)],['Facility',esc(subject)],['Delivery',esc(d.delivery_mode)],['PO date',formatDate(d.date)],
    ['Status',esc(d.status)],['Lines',fmt(s.count)]])+
    duo(link(d.edit,'Edit PO','clipboard-list','secondary'),link(d.full,'Full details','list')),'padded')+
    cardList(entry('native','Order activity & actions','Assignment, requests and history','',sym('history')))):'';
  const orderLinks=v.box==='orders'?cardList(orders.map((x,i)=>entry('po:'+i,esc(x.ref),'Open Sales PO','',sym('clipboard-list'))).join('')):'';
  const subhead=title((po?'Order lines ':'Invoice items ')+token(fmt(s.count)),po?
    action('jump','hash','Go to line','textAction'):s.count>4?action('all',v.all?'rows-3':'list',v.all?'Page view':'View all','textAction'):'');
  return hero+details+orderLinks+subhead+pageBox(v,d)+
    search(po?'Line, item or code':'Item, batch or PO line',v.q,po?tool('filters','sliders-horizontal','Filter order lines',!!v.which||v.box==='filters'):'')+
    when(v.box==='filters',selector('which',[['','All'],['open','Eligible'],['requested','Requested'],['complete','Complete']],v.which||''))+
    lines(v,d);
}
function linePage(v,d,r,i){
  const po=d.kind==='order',idx=(d.page-1)*d.size+i;
  const controls='<div class="sideTools">'+button('previousItem',ico('chevron-left'),'miniCtl','Previous '+(po?'line':'item'),idx?'':'disabled')+
    button('nextItem',ico('chevron-right'),'miniCtl','Next '+(po?'line':'item'),idx+1<d.total?'':'disabled')+'</div>';
  headline((po?'Line ':'Item ')+(idx+1)+' of '+fmt(d.total),esc(d.ref),controls);
  const start='<h2>'+join([esc(r.name),esc(r.pack)])+'</h2><small>'+join([esc(r.code),!po&&!life?'NUPCO Trade Code '+esc(r.trade||'—'):'',po?'Line '+esc(r.line):'',
    r.due?'Due '+formatDate(r.due):''])+'</small>'+amounts(v,d,r);
  const h=v.history||{};
  if(po){
    const hero=wrap(start+metric([['Ordered',fmt(r.qty)],['Invoiced',fmt(r.invoiced)],['Requested',fmt(r.requested)],
      ['On hold',fmt(r.hold)],['Booked',fmt(r.booked)],['Remaining',fmt(r.remaining)]])+
      duo(r.stock&&!r.delivery&&!r.requests?.length?action('inventory','package','Inventory','secondary'):'',
        r.delivery?action('request','truck','Request delivery'):action('inspect','list-tree','Line details')),'hero');
    const requests=(r.requests||[]).map(x=>entry('url:'+x.url,esc(x.reference),'Active delivery request','',sym('truck'))).join('');
    const invoices=h.invoices?.map((x,i)=>entry('iv:'+i,esc(x.reference),join([qty(x.qty,r.unit),
      d.money&&x.value?money(x.value,x.currency):'',formatDate(x.date),esc(x.gr_number),
      ...x.asns.map(a=>esc(a.reference))]),gr(x.gr),sym('receipt-text','purple'))).join('');
    const history=h.bookings?.map(b=>entry('url:'+b.url,esc(b.reference),join([qty(b.qty,r.unit),formatDate(b.date)]),status(b.status))).join('');
    return hero+(requests?title('Active requests')+cardList(requests):'')+
      (h.invoices?title('Invoices',h.invoices.length?token('GR '+h.received+' of '+h.invoices.length):'')+cardList(invoices||empty('No linked invoices.')):'')+
      (h.bookings?title('ASN & booking history',h.failed?pill(h.failed+' failed','red'):'')+cardList(history||empty('No bookings.')):'')+
      (r.delivery?action('inspect','list-tree','Line details & actions','secondary endAction'):'');
  }
  const batches=(r.batches||[]).map((b,i)=>wrap(fact([['Batch',esc(b.batch)],b.other&&['Item',esc(b.name)],
    ['Manufactured',formatDate(b.mfg)],['Expiry',formatDate(b.exp)],[esc(b.source),qty(b.qty,b.unit||r.unit)]])+
    (b.url?entry('location:'+i,'Batch '+esc(b.batch)+' · View locations','Open source stock','',sym('package','blue')):''),'lotInfo')).join('');
  return group(wrap(start+action('back','arrow-up-right','Open '+esc(d.ref),'bookName'),'padded itemCalc')+
    wrap(fact([r.line&&['PO line',esc(r.line)],r.ordered&&['Ordered',qty(r.ordered,r.unit)],['Invoiced here',qty(r.qty,r.unit)]]))+
    (r.order?cardList(entry('orderline',esc(r.po_ref),'Open PO line '+esc(r.line),'',sym('clipboard-list'))):'')+
    (batches||cardList(empty('No batch linked to this invoice item.'))));
}


const allowed=k=>{
  const el=main.querySelector('table[data-layout-key="inventory.summary"] th[data-layout-column="'+k+'"]');
  return !el||(!el.hidden&&!el.style.display.includes('none')&&el.getAttribute('aria-hidden')!=='true');
};
const amountKey=life?'life_qty':'available_qty';
const available=life?'Stock quantity':'Available stock';
const plural=n=>fmt(n)+(n===1?' batch':' batches');
const countStock=(r,k=amountKey)=>totals(r,k,true);
function measures(rows,d){
  if(life)return '';
  const parts=[['On hand','total_qty','on_hand_qty'],['Booked','booked_qty','booked_qty'],['Held stock','held_stock','held_stock']];
  return metric(parts.map(([label,k,key])=>[label,(!allowed(key)||(!d.operations&&k==='booked_qty'))?'—':countStock(rows,k)]));
}
const valueBlock=rows=>'<div class="valueBig"><small>'+available+'</small><strong>'+
  (allowed(life?'life_qty':'available_qty')?totals(rows,amountKey):'—')+'</strong></div>';
function breakdown(rows,d){
  if(life||!d.operations||!allowed('on_hold_qty'))return '';
  const c=d.commitments;
  return disclosure('commit','Sales PO commitments','clipboard-list',fact([
    ['Sales PO on hold',totals(rows,'on_hold_qty')],
    allowed('held_stock')&&['Physical stock held',totals(rows,'held_stock')],
    c&&allowed('booked_qty')&&['Booked across all locations',qty(c.booked_qty.all,d.item.unit)],
    c&&allowed('booked_qty')&&['Assigned to stock',qty(c.booked_qty.assigned,d.item.unit)],
    c&&['On hold assigned to stock',qty(c.on_hold_qty.assigned,d.item.unit)]])+
    '<p class="note">Sales demand is shown separately. Available stock already reflects physical restrictions.</p>');
}
function balances(d,x){
  const unit=!life&&d.summary?x.unit:d.item.unit;
  return life?[['Stock quantity',qty(x.life_qty,unit)]]:[
    allowed('on_hand_qty')&&['On hand',qty(x.total_qty,unit)],
    d.operations&&allowed('booked_qty')&&['Booked',qty(x.booked_qty,unit)],
    allowed('held_stock')&&['Held stock',qty(x.held_stock,unit)],
    allowed('available_qty')&&['Available',qty(x.available_qty,unit)],
    d.operations&&allowed('on_hold_qty')&&['Assigned PO hold',qty(x.on_hold_qty,unit)]];
}
function stockGroup(v,d,x,detail=false){
  const grouped=!life&&d.summary;
  const unit=grouped?x.unit:d.item.unit;
  const split=(grouped?x.location_count:x.positions.length)>1;
  const name=grouped?
    '<span class="grow"><b class="lotHeading">'+esc(x.batch)+'</b><small>MFG '+formatDate(x.mfg)+' · EXP '+formatDate(x.exp)+
      '</small><small>'+fmt(x.location_count)+(split?' locations':' location')+'</small></span>':
    '<span class="grow"><b class="lotHeading">Batch '+esc(x.batch)+'</b>'+(x.variant?'<small>'+esc(x.variant)+' · '+esc(x.code)+'</small>':'')+'<small>Expires '+formatDate(x.exp)+'</small></span>';
  const right=allowed(amountKey)?side(qty(x[amountKey],unit),life?'stock quantity':split?'total available':'available'):'';
  const head=detail?'<div class="lotHead">'+name+right+'</div>':button('batch:'+x.id,name+right+chevron,'lotHead',
    grouped?'Open locations for batch '+(x.batch||'—'):'Open batch '+x.batch+', '+x.ref);
  const positions=grouped&&!detail?measures([x],d):x.positions.map(bin=>{
    const expanded=v.pos===bin.position;
    const title='<span class="grow"><b>'+esc(bin.warehouse)+'</b>'+(split?'<small>'+esc(bin.path)+'</small>':'')+'</span>';
    const amount=split?(allowed(amountKey)?side(qty(bin[amountKey],unit),life?'stock':'available'):''):
      '<span class="rackLabel">'+esc(bin.path)+'</span>';
    return button('pos:'+bin.position,sym('map-pin','blue')+title+amount+chevron,'binRow','',
       'data-position="'+bin.position+'" aria-expanded="'+expanded+'"')+
       (expanded?fact(balances(d,grouped?{...bin,unit}:bin)):'');
  }).join('');
  return '<div class="stockGroup" data-receipt="'+x.id+'">'+head+positions+'</div>';
}
const stockName=x=>join([esc(x.name),x.pack&&esc(x.pack)]);
const itemTag=x=>join([allowed('item_code')&&x.code?'Item '+esc(x.code):'',esc(current.data.warehouse||'All warehouses')]);
const related=d=>d.orders?action('related','clipboard-list','Related POs'):'';
function stockKeys(v){
  return !life&&v.kind==='summary'?['q','warehouse_id','qty_metric','qty_compare','qty_value']:['warehouse_id','q'];
}
function stockQuantity(v){
  if(life||v.kind!=='summary')return '';
  const params=same(v.source).searchParams;
  const option=(value,label,selected)=>'<option value="'+value+'"'+(selected===value?' selected':'')+'>'+label+'</option>';
  const metric=params.get('qty_metric')||'on_hand',op=params.get('qty_compare')||'eq';
  return '<div class="summaryQty">'+
    '<label class="field">Quantity<select name="qty_metric">'+option('on_hand','On Hand Qty',metric)+option('available','Available Qty',metric)+'</select></label>'+
    '<label class="field">Compare<select name="qty_compare">'+option('lt','Less Than (&lt;)',op)+option('gt','Greater Than (&gt;)',op)+option('eq','Equal To (=)',op)+'</select></label>'+
    '<input aria-label="Quantity threshold" name="qty_value" type="number" min="0" step="any" inputmode="decimal" placeholder="Any quantity" value="'+esc(params.get('qty_value')||'')+'">'+
    action('clearQuantity',null,'Clear quantity','textAction')+'</div>';
}
function stockTools(v,d){
  if(v.box!=='warehouse')return '';
  const selected=same(v.source).searchParams.get('warehouse_id');
  const options=(v.options||[]).map(w=>'<option value="'+esc(w.value)+'"'+(String(w.value)===selected?' selected':'')+'>'+esc(w.label)+'</option>').join('');
  return wrap('<form class="stockTools" data-search="warehouse"><label class="field">Warehouse<select data-wh>'+
    '<option value="">All warehouses</option>'+options+'</select></label>'+stockQuantity(v)+'<button type="submit" class="main">Apply</button></form>'+
    (origin===v.kind?duo(action('advanced','sliders-horizontal','All filters','secondary'),
        action('tools','list-tree',v.kind==='summary'?'Register tools':'Stock actions','secondary')):''),'padded panel');
}
function stockList(v,d){
  const params=same(v.source).searchParams;
  const summary=v.kind==='summary',name=summary?'Inventory Summary':'Inventory';
  headline(name,'','');
  const hero='<div class="hero inventoryHero summaryOverview">'+across('<h2>'+esc(d.warehouse||'All warehouses')+'</h2>',
    token(plural(d.batches),'blue'))+valueBlock(d.totals)+measures(d.totals,d)+'</div>';
  const rows=d.rows.map(x=>entry('select:'+x.id,allowed('item_name')?stockName(x):esc(x.code),
    join([allowed('item_code')?esc(x.code):'',plural(x.count)]),allowed(amountKey)?side(qty(x[amountKey],x.unit),life?'stock':'available'):'',
    sym('package','blue'))).join('');
  return search('Item name or code',params.get('q')||'',tool('warehouse','sliders-horizontal','Warehouse and filters',
     !!params.get('warehouse_id')||(!life&&summary&&!!params.get('qty_value'))||v.box==='warehouse'))+stockTools(v,d)+hero+
    title('Stock by item '+token(fmt(d.total)),params.has('q')?action('clear',null,'Clear','textAction'):'')+
    group(pageBox(v,d)+cardList(rows||empty('No items match these filters.'),pager(d))+breakdown(d.totals,d)+
      (origin===v.kind?duo(action('tools','list-tree',summary?'Register tools':'Stock actions','secondary'),
        action('excel','file-check','Export Excel','secondary')):''));
}
function itemPage(v,d){
  headline(v.kind==='summary'?'Inventory Summary':'Inventory','','');
  if(d.missing)return group(wrap('<h2>'+available+'</h2><p class="note">No matching stock in this view. Check the warehouse and filters.</p>','padded')+action('find','search','Find item','secondary')+
    action('warehouse','sliders-horizontal','Warehouse filter','secondary')+stockTools(v,d));
  const x=d.item;
  const hero='<div class="hero inventoryHero">'+button('find',(allowed('item_name')?stockName(x):esc(x.code))+ico('chevron-down'),'ref','Choose item')+
    '<div class="sub">'+itemTag(x)+'</div>'+valueBlock([x])+measures([x],d)+
    duo(action('find','search','Find item','secondary'),related(d))+'</div>';
  if(d.flavour_groups?.length && window.ApexFlavourGroups)
    return hero+title('Batches & locations',action('warehouse','sliders-horizontal','Filter','textAction'))+
      stockTools(v,d)+'<div data-folio-flavours></div>'+breakdown([x],d)+
      disclosure('master','Item information','package',fact([allowed('item_code')&&['Item code',esc(x.code)],allowed('supplier')&&['Supplier',esc(x.supplier)],['Unit',esc(x.unit)],!life&&x.other_stock_units&&['Excluded', 'Same-name stock in other units']]));
  return hero+title('Batches & locations',action('warehouse','sliders-horizontal','Filter','textAction'))+
    stockTools(v,d)+pageBox(v,d)+group(d.rows.map(b=>stockGroup(v,d,b)).join('')+pager(d)+breakdown([x],d)+
    disclosure('master','Item information','package',fact([allowed('item_code')&&['Item code',esc(x.code)],allowed('nupco')&&['NUPCO Trade Code',esc(x.nupco)],
      allowed('supplier')&&['Supplier',esc(x.supplier)],allowed('item_type')&&['Item type',esc(x.kind)],['Unit',esc(x.unit)],!life&&x.other_stock_units&&['Excluded', 'Same-name stock in other units']]))+
    (origin===v.kind?action('tools','list-tree',v.kind==='stock'?'Stock actions':'Register tools','secondary'):''));
}
function batchPage(v,d,x){
  headline('Batch details',esc(d.item.name),'');
  const grouped=!life&&d.summary;
  const facts=grouped?[]:[['Manufactured',formatDate(x.mfg)],['Expires',formatDate(x.exp)]];
  facts.push(['Shelf life remaining',x.shelf==null?'—':fmt(x.shelf)+'%']);
  if(!grouped)facts.push(['Receipt',esc(x.ref)],['Received',formatDate(x.received)],['SFDA',words(x.sfda)],['Stock status',words(x.flag)]);
  return group((grouped?pageBox(v,d):'')+stockGroup(v,d,x,true)+(grouped?pager(d):'')+
    wrap(fact([allowed('item_code')&&['Item code',esc((!life&&x.code)||d.item.code)],...balances(d,x),...facts]))+
    cardList(entry('batches','All batches',qty(d.item[amountKey],d.item.unit)+' in this view','',sym('package','blue'))+
      (d.inventory?entry('receipt','Receipt & stock actions',grouped?'':esc(x.ref),'',sym('file-check','blue')):'')+
      (grouped&&d.choose_source?entry('chooseSource','Receipt & stock actions','Choose a receipt in this batch','',sym('file-check','blue')):'')+
      (d.orders?entry('related','Related orders','Find this item on a Sales PO','',sym('clipboard-list')):'')));
}
async function stockFilters(){
  const v=current;
  if(v.box==='warehouse'){v.box='';render();return}
  const u=same(v.source);
  for(const k of ['_folio','_item','_receipt','_pos','_p'])u.searchParams.delete(k);
  u.searchParams.set('_facets','1');u.searchParams.set('_smart','1');u.searchParams.set('_facet_fields','warehouse_id');
  cancel();const seq=serial;controller=new AbortController();busy(true);
  try{
    const data=await read(u,controller.signal);
    if(seq!==serial||v!==current)return;
    v.options=data.options?.warehouse_id||[];
    const selected=u.searchParams.get('warehouse_id');
    if(selected&&!v.options.some(w=>String(w.value)===selected))v.options.push({value:selected,label:v.data.warehouse||selected});
    v.box='warehouse';render();
  }catch(e){if(seq===serial)failure(e,stockFilters)}
  finally{if(seq===serial)busy(false)}
}



/* The outer tab host deliberately keeps its URL clean. Keep only a short
   navigation bookmark for an explicit reload of this same workspace tab.
   Never persist a response, a quantity, a draft field or a permission. */
function reloadKey(){
  try{
    const scope=parent.ApexTabHost?.scope(window);
    return scope?'folio-return:'+scope:null;
  }catch{return null}
}
function rememberLocation(){
  try{
    const name=reloadKey(),store=window.ApexWorkspaceStorage.session;
    if(!name)return;
    if(!current||!phone()||stage!=='record'||current.kind!==origin){store.removeItem(name);return}
    const value=new URL(location.href);
    for(const k of [...value.searchParams.keys()]){
      if(!/^(?:_p|_panel|_line|_pos|_item|_find|_all|_which|_receipt|selected|selected_invoice|po_id|q|warehouse_id|supplier_id|item_type_id|batch|sfda_status|flag_status|location|qty_metric|qty_compare|qty_value|expiry_operator|expiry_from|expiry_to|sort|direction|per_page|page|legacy|line_status|po_status|sublist|queue|area|facility_name|type|po_type_id|med_rep|supervisor)$/.test(k))value.searchParams.delete(k);
    }
    store.setItem(name,JSON.stringify({origin,path:value.pathname,search:value.search,
      y:page.scrollTop,gross:!!current.gross,at:Date.now()}));
  }catch{}
}
function restored(){
  try{
    const k=reloadKey(),store=window.ApexWorkspaceStorage.session;
    if(!k||!live())return;
    const saved=store.getItem(k);
    if(!saved)return;
    store.removeItem(k);
    if(parent.performance.getEntriesByType('navigation')[0]?.type!=='reload'||
        [...initial.keys()].some(k=>!['scope','scope_id','per_page','page_size'].includes(k)))return;
    const v=JSON.parse(saved);
    if(v.origin===origin&&v.path===location.pathname&&Date.now()-v.at<60000&&
        typeof v.search==='string'&&v.search.length<8000)return v;
  }catch{}
}
window.addEventListener('pagehide',rememberLocation);


function linkedPage(v,d){
  const bills=v.kind==='bills';
  headline(bills?'Linked invoices':'Related POs',esc(v.title),token(fmt(d.total)));
  const list=d.rows.map((x,i)=>entry('relatedDoc:'+i,esc(x.ref),join([formatDate(x.date),
    bills?'':esc(x.title),bills?'':fmt(x.count)+(x.count===1?' line':' lines')]),
    bills?(x.status==='ACTIVE'?gr(x.gr):status(words(x.status))):'',sym(bills?'receipt-text':'clipboard-list',bills?'purple':'green'))).join('');
  return pageBox(v,d)+cardList(list||empty(bills?'No linked invoices.':'No related orders.'),pager(d));
}
function render(restore=false){
  const v=current;
  if(!v?.data)return;
  const d=v.data,scroll=restore?v.scroll||0:page.scrollTop;
  root.dataset.mod=v.kind==='order'||v.kind==='related'?'po':v.kind==='invoice'||v.kind==='bills'?'iv':'st';
  let body;
  if(v.paymentPanel&&v.kind==='invoice')body=paymentPage(v,d);
  else if(d.links)body=linkedPage(v,d);
  else if(!life&&d.summary&&d.choosing){
    headline('Choose a receipt',esc(d.item.name),'');
    body=pageBox(v,d)+cardList(d.rows.map(r=>entry('url:'+r.url,
      allowed('item_code')?esc(r.code):'Receipt',esc(r.received),
      allowed('on_hand_qty')?side(qty(r.total_qty,r.unit),'on hand'):'' )).join('')||
      empty('No matching stock remains in this batch.'),pager(d));
  }else if(v.line){
    const idx=d.rows.findIndex(r=>r.id===v.line);
    if(idx<0)throw Error('The requested line is no longer available.');
    body=linePage(v,d,d.rows[idx],idx);
  }else if(d.kind)body=documentPage(v,d);
  else if(v.receipt&&!d.missing){
    const row=d.rows.find(x=>x.id===v.receipt);
    body=row?batchPage(v,d,row):empty(!life&&d.summary?'No matching stock remains in this batch.':'No stock remains in the selected receipt.');
  }else body=v.item?itemPage(v,d):stockList(v,d);
  if(v.kind==='invoice'){
    if(v.line&&!v.paymentPanel){
      const tools=bar.querySelector('.sideTools');
      if(tools)body=across('<b>'+bar.querySelector('h2').textContent+'</b>',tools.outerHTML,'itemPager')+body;
    }
    invoiceTabs(v,d);
    if(v.paymentPanel)preparePanel(v);
  }else{
    page.removeAttribute('role');page.removeAttribute('aria-labelledby');
  }
  page.innerHTML='<div class="'+(restore?'deckIn':'')+'">'+body+'</div>';
  const flavourHost=page.querySelector('[data-folio-flavours]');
  if(flavourHost)window.ApexFlavourGroups(flavourHost,d,controller?.signal);
  if(v.draft!=null){
    const query=page.querySelector('form[data-search="find"] input');
    if(query)query.value=v.draft;
  }
  renderIcons(root);if(v.kind==='invoice')root.scrollTop=0;page.scrollTop=scroll;
  if(restore){
    if(!matchMedia('(pointer:coarse)').matches)page.focus({preventScroll:true});
    // WebKit can initially report zero height while a standalone tab resumes.
    if(scroll&&page.scrollTop===0)requestAnimationFrame(()=>{if(v===current&&visible()&&!page.scrollTop)page.scrollTop=scroll});
  }
}
function nativeActions(type){
  const v=current;
  if(v.kind!==origin)return;
  const params=same(v.source).searchParams;
  // A stock filter applied in the compact register may be newer than
  // the server-rendered advanced controls. Keep their native option IDs.
  for(const form of main.querySelectorAll('form.inventory-search-toolbar,form[data-inventory-summary-filter],form:has(select[name=warehouse_id])')){
    const q=form.querySelector('input[name=q]'),wh=form.querySelector('select[name=warehouse_id]');
    if(q)q.value=params.get('q')||'';
    if(!life&&v.kind==='summary'){
      for(const [k,def] of Object.entries({qty_metric:'on_hand',qty_compare:'eq',qty_value:''})){
        const control=form.elements.namedItem(k);
        if(control)control.value=params.get(k)||def;
      }
    }
    if(wh){
      const value=params.get('warehouse_id')||'';
      if(value&&![...wh.options].some(x=>x.value===value)){
        const w=(v.options||[]).find(s=>String(s.value)===value);
        wh.add(new Option(w?.label||v.data.warehouse||value,value));
      }
      wh.value=value;
    }
  }
  nativeView(type==='advanced'?'Return to stock':'Back to '+(v.data.ref||v.data.item?.name||'stock'));
  main.querySelector('.am-record')?.classList.remove('am-record');
  if(type==='advanced'){
    const panel=document.getElementById('apex-section-filters');
    if(panel){
      panel.open=true;
      panel.dispatchEvent(new Event('toggle'));
      panel.scrollIntoView({block:'nearest'});
    }
  }
}
function originalRecord(){
  const v=current;
  if(v.kind!=='order')return;
  const panel=main.querySelector('[data-preview-record="'+v.data.id+'"]');
  if(origin!==v.kind||!panel){
    const u=same(v.source);u.searchParams.set('_native','1');follow(u);return;
  }
  nativeView('Back to '+v.data.ref);
  window.ApexPocket?.open(panel);
  panel.scrollIntoView({block:'start'});
}
function inspect(type){
  const v=current,receipt=type==='receipt';
  const modal=document.getElementById(receipt?'inventoryDetailsModal':'opsDetailModal');
  const ident=receipt?v.receipt:v.line;
  if(!modal||receipt&&!main.querySelector('.inventory-details-trigger')){
    const u=same(receipt?v.data.inventory:v.source);
    u.searchParams.set(receipt?'open_inventory':'open_line',ident);u.searchParams.set('_native','1');
    follow(u);return;
  }
  before();hide();stage='modal';
  const watch=new MutationObserver(()=>{
    if(modal.classList.contains('open')||modal.getAttribute('aria-hidden')==='false')return;
    watch.disconnect();
    if(current!==v||!live())return;
    stage='record';present();
    visit({...v,focus:v.line},false,true);
  });
  watch.observe(modal,{attributes:true,attributeFilter:['class','aria-hidden']});
  document.dispatchEvent(new CustomEvent('apex:inspect-'+type,{detail:{id:ident}}));
  if(!modal.classList.contains('open')&&modal.getAttribute('aria-hidden')!=='false'){
    watch.disconnect();stage='record';present();
  }
}
function prices(v){
  return v.kind==='invoice'||v.kind==='order';
}
function pickRecord(kind,path,docId,push=false){
  const u=same(path),p=u.searchParams;
  const v={source:docSource(kind,path,docId),kind,docId,page:1};
  if(kind==='order'){
    v.focus=p.get('_line');v.source=u.href;
  }
  if(kind==='invoice'){v.focus=p.get('_line');v.paymentPanel=p.get('_panel')==='payment'}
  visit(v,push);
}
function stockLink(path){
  const u=same(path),p=u.searchParams;
  visit({kind:'stock',source:u.href,item:p.get('_item'),receipt:p.get('_receipt'),pos:p.get('_pos'),page:1},true);
}
function exportExcel(v){
  const target=main.querySelector('a[data-apex-list-report][href]');
  if(!target)return nativeActions('tools');
  const u=same(target.href);
  const args=same(v.source).searchParams;
  for(const k of stockKeys(v)){
    if(args.has(k))u.searchParams.set(k,args.get(k));else u.searchParams.delete(k);
  }
  for(const k of ['_folio','_item','_receipt','_p','_pos','page'])u.searchParams.delete(k);
  follow(u);
}
function filters(v,params){
  const u=same(v.source);
  for(const [k,x] of Object.entries(params))if(x)u.searchParams.set(k,x);else u.searchParams.delete(k);
  u.searchParams.delete('page');
  visit({...v,source:u.href,page:1,box:'',first:false});
}
function showPage(next){
  visit({...current,line:null,box:'',history:null,page:next});
}
function openStockList(v,push=true){
  if(views.length&&views.at(-1).kind===v.kind&&!views.at(-1).item&&views.at(-1).source===v.source){
    onBack();return;
  }
  const source=same(v.source);
  for(const k of ['_item','_receipt','_pos','open_inventory'])source.searchParams.delete(k);
  visit({kind:v.kind,source:source.href,page:1},push);
}
async function activate(act){
  if(act==='back')return onBack();
  if(act==='retry')return retry?.();
  const v=current;if(!v)return;
  const d=v.data,[a,k]=act.split(':'),line=d.rows?.find(r=>r.id===v.line);
  switch(a){
    case 'url':return follow(act.slice(4));
    case 'payment':return switchPanel(true);
    case 'details':return switchPanel(false);
    case 'olderEvents':return loadNotes(v,true);
    case 'retryNotes':return loadNotes(v,!!v.cursor);
    case 'amount':v.value=!v.value;break;
    case 'vat':v.gross=!v.gross;break;
    case 'more':v.more=!v.more;break;
    case 'fold':
      v[k]=!v[k];
      if(k==='notesOpen'&&v.notesOpen&&!v.notes&&!v.notesLoading)return loadNotes(v);
      break;
    case 'jump':case 'pages':case 'filters':
      v.box=v.box===a?'':a;render();
      page.querySelector('.box input')?.focus();return;
    case 'which':return visit({...v,which:k,page:1,box:''});
    case 'prev':case 'next':return showPage(d.page+(a==='prev'?-1:1));
    case 'all':return visit({...v,all:!v.all,page:1,box:''});
    case 'line':return itemAt(Number(k));
    case 'nextItem':case 'previousItem':return itemAt(d.rows.indexOf(line)+(a==='nextItem'?1:-1),false);
    case 'inspect':return inspect('line');
    case 'receipt':return inspect('receipt');
    case 'chooseSource':
      if(!life&&d.summary&&d.choose_source)return visit({...v,chooseSource:true,page:1,box:''},true);
      return;
    case 'native':return originalRecord();
    case 'tools':case 'advanced':return nativeActions(a);
    case 'excel':return exportExcel(v);
    case 'clearQuantity':return filters(v,{qty_metric:'',qty_compare:'',qty_value:''});
    case 'clear':return filters({...v,draft:null},{q:''});
    case 'choose':
      if(panel&&!await leaveInvoice())return;
      if(origin!==v.kind||config.detail_page||lifeDetail)return follow(v.data.register);
      return openRegister();
    case 'request':return follow(line?line.delivery:d.delivery,true);
    case 'invoices':return visit({kind:'bills',source:d.invoices,page:1,title:d.ref},true);
    case 'relatedDoc':{
      const r=d.rows[k];
      return pickRecord(v.kind==='bills'?'invoice':'order',r.url,r.id,true);
    }
    case 'orders':
      if(d.orders.length===1)return activate('po:0');
      v.box=v.box==='orders'?'':'orders';break;
    case 'po':return pickRecord('order',d.orders[k].url,d.orders[k].id,true);
    case 'orderline':return pickRecord('order',line.order,line.po_id,true);
    case 'iv':{
      const item=v.history.invoices[k];
      return item.api?pickRecord('invoice',item.api,item.id,true):follow(item.url);
    }
    case 'inventory':if(line?.stock&&!line.delivery&&!line.requests?.length)return stockLink(line.stock);return;
    case 'location':return stockLink(line.batches[k].url);
    case 'related':return visit({kind:'related',source:d.orders,page:1,item:d.item.id,title:d.item.name},true);
    case 'warehouse':return stockFilters();
    case 'find':return openStockList(v);
    case 'select':return visit({...v,page:1,box:'',item:k},true);
    case 'batch':
      if(!life&&d.summary)return visit({...v,receipt:k,pos:null,page:1,box:''},true);
      setView({...v,receipt:k,scroll:0,box:''},true);render(true);record(current);return;
    case 'batches':
      if(views.at(-1)?.item===v.item&&views.at(-1)?.kind===v.kind)return onBack();
      return visit({...v,receipt:null,pos:null,page:1});
    case 'pos':v.pos=v.pos===k?null:k;record(v);break;
  }
  const focused=shadow.activeElement?.dataset?.act;
  render();
  if(focused)root.querySelector('[data-act="'+CSS.escape(focused)+'"]')?.focus({preventScroll:true});
}
root.addEventListener('click',event=>{
  const t=event.target.closest('[data-act],[data-open]');if(!t)return;
  event.preventDefault();
  if(t.disabled)return;
  activate(t.dataset.act||'line:'+t.dataset.open);
});
root.addEventListener('focusin',e=>{
  if(!e.target.matches('input,select'))return;
  const input=e.target;
  requestAnimationFrame(()=>{if(input.isConnected)input.scrollIntoView({block:'nearest'})});
});
root.addEventListener('input',e=>{
  if(e.target.hasAttribute('data-query'))current.draft=e.target.value;
});
root.addEventListener('submit',event=>{
  event.preventDefault();event.stopPropagation();
  const form=event.target,v=current,mode=form.dataset.search;
  if(!mode)return;
  const val=form.querySelector('input,select')?.value.trim();
  if(mode==='jump'&&!val)return;
  if(mode==='jump')return visit({...v,jump:val,box:'',q:'',draft:null,which:'',value:false},true);
  if(mode==='pages')return showPage(Number(val));
  if(mode==='warehouse'){
    const values={warehouse_id:val};
    if(!life&&v.kind==='summary'&&form.elements.qty_value){
      const qty=form.elements.qty_value.value.trim();
      values.qty_value=qty;
      values.qty_metric=qty?form.elements.qty_metric.value:'';
      values.qty_compare=qty?form.elements.qty_compare.value:'';
    }
    return filters(v,values);
  }
  if(mode==='find'){
    if(root.getAttribute('aria-busy')==='true')return;
    if(prices(v))return visit({...v,q:val,page:1,box:'',draft:null});
    return filters({...v,draft:null},{q:val});
  }
});
function lookupTrigger(target){
  const card=target.closest('.aw-index a.aw-record,.iv-record[data-invoice-id],button[data-invoice-full-id],.ar-queue .ar-record');
  if(!card||card.disabled||!main.contains(card))return;
  const inner=target.closest('button,a,input,select');
  if(inner&&inner!==card||target.closest('[data-quick-action],.sc-actions,.sc-quick-actions'))return;
  if(origin==='invoice'){
    const docId=card.dataset.invoiceId||card.dataset.invoiceFullId||(card.href&&same(card.href).searchParams.get('selected_invoice'));
    if(id(docId))return ()=>pickRecord('invoice',card.href||location.href,docId);
  }
  if(origin==='order'){
    const value=same(card.href).searchParams.get('po_id');
    if(id(value))return ()=>pickRecord('order',card.href,value);
  }
  if(origin==='stock'||origin==='summary'){
    const row=window.ApexSideCards?.registerRecord?.(card)?.row;
    const index=[...main.querySelectorAll('.ar-queue .ar-record')].indexOf(card);
    const tr=row||main.querySelectorAll(origin==='stock'?'tr[data-inventory-row]':'tr[data-summary-item]')[index];
    const key=tr?.dataset.summaryItem||tr?.dataset.mobileItem;
    if(!id(key))return;
    return ()=>visit({kind:origin,source:location.href,page:1,item:key});
  }
}
function selectCard(event){
  if(event.defaultPrevented||!live()||visible()||event.button||event.metaKey||event.ctrlKey||event.altKey||event.shiftKey)return;
  const init=lookupTrigger(event.target);
  if(!init)return;
  event.preventDefault();event.stopImmediatePropagation();
  sourceTrigger=event.target.closest('.aw-record,.iv-record,button[data-invoice-full-id],.ar-record');
  views.length=0;current=null;
  init();return true;
}
window.addEventListener('click',selectCard,true);
resume.addEventListener('click',()=>{
  if(!current)return;
  stage='record';present();render(true);
  record(current);
  if(current.kind==='invoice')visit({...current,focus:current.line},false,true);
});
function initialView(){
  if(!live()||initial.has('_native')||initial.has('open_inventory')||initial.has('open_line'))return;
  const previous=restored();
  if(previous){
    startURL.search=previous.search;
    history.replaceState(history.state,'',startURL);
  }
  const v={kind:origin,source:startURL.href,page:Number(initial.get('_p')||1),scroll:previous?.y,gross:previous?.gross};
  if(!prices(v)&&!initial.has('_p'))v.page=Number(initial.get('page')||1);
  if(prices(v)){
    const docId=origin==='invoice'?lifeDetail?.folioInvoice||config.selected_id||initial.get('selected_invoice')||initial.get('selected')||initial.get('invoice_id'):initial.get('po_id');
    if(!id(docId))return;
    v.docId=String(docId);v.source=docSource(origin,v.source,docId);
    if(origin==='invoice'&&initial.get('_panel')==='payment')v.paymentPanel=true;
    Object.assign(v,{focus:initial.get('_line'),which:initial.get('_which'),q:initial.get('_find')||'',all:initial.get('_all')==='1'});
  }else{
    Object.assign(v,{item:initial.get('_item'),receipt:initial.get('_receipt'),pos:initial.get('_pos')});
    if(origin==='stock'&&!v.item&&!v.receipt&&!initial.get('q')){
      const first=main.querySelector('tr[data-inventory-row][data-mobile-item]')?.dataset.mobileItem;
      if(id(first)){v.item=first;v.page=1}
      else v.first=true;
    }
  }
  visit(v,false,!!previous);
}
window.addEventListener('apex:layout',()=>{
  if(!phone()){
    before();hide();resume.hidden=true;
    if(panel&&!life)dropPanel(false);
    if(origin==='invoice'&&stage==='record')document.dispatchEvent(new Event('apex:invoice-standard'));
    return;
  }
  if(current&&stage==='record'){if(!visible()){present();render(true)}else size()}
  else if(current&&stage==='native')resume.hidden=false;
  else if(!started&&stage==='closed'&&!suspended)initialView();
});
window.addEventListener('apex:tab-activity',e=>{
  suspended=!e.detail.active;
  if(!suspended&&stage==='record'&&phone()){present();size();if(panel?.repaint){panel.repaint=false;render()}}
  else if(!suspended&&!started&&stage==='closed'&&phone())initialView();
});
window.addEventListener('pageshow',()=>{if(live()&&stage==='record'){present();size()}});
window.addEventListener('popstate',()=>{if(visible())onBack()});
window.addEventListener('keydown',e=>{
  if(visible()&&e.key==='Escape'&&!document.querySelector('dialog[open]')){e.preventDefault();e.stopPropagation();onBack()}
},true);
initialView();
})();

