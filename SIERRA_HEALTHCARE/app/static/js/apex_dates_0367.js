/* Civil dates at the presentation boundary. The original input remains the
   only named field. Modules, filters and form capture continue to receive ISO. */
(() => {
  'use strict';
  if (window.ApexDates) return;
  const pad=n=>String(n).padStart(2,'0');
  const months='jan feb mar apr may jun jul aug sep oct nov dec'.split(' ');
  const civil=(y,m,d)=>{
    y=Number(y);m=Number(m);d=Number(d);
    if(!Number.isInteger(y)||y<1||y>9999||!Number.isInteger(m)||m<1||m>12||!Number.isInteger(d)||d<1)return '';
    const leap=y%4===0&&(y%100!==0||y%400===0);
    return d<=[31,leap?29:28,31,30,31,30,31,31,30,31,30,31][m-1]?
      String(y).padStart(4,'0')+'-'+pad(m)+'-'+pad(d):'';
  };
  function parse(value) {
    const match=/^(\d{2})-(\d{2})-(\d{4})$/.exec(String(value??'').trim());
    return match?civil(match[3],match[2],match[1]):'';
  }
  function format(value) {
    const match=/^(\d{4})-(\d{2})-(\d{2})(?:T.*)?$/.exec(String(value??''));
    return match&&civil(match[1],match[2],match[3])?match[3]+'-'+match[2]+'-'+match[1]:'';
  }
  // Server timestamps are already in business time. Never construct a Date
  // from a date-only value for display or parse a numeric US date as day first.
  const monthName='(Jan(?:uary)?|Feb(?:ruary)?|Mar(?:ch)?|Apr(?:il)?|May|Jun(?:e)?|Jul(?:y)?|Aug(?:ust)?|Sep(?:t(?:ember)?)?|Oct(?:ober)?|Nov(?:ember)?|Dec(?:ember)?)';
  const english=new RegExp('\\b(\\d{1,2})[ -]'+monthName+'[ ,\\-]+(\\d{4}|\\d{2})\\b','gi');
  const american=new RegExp('\\b'+monthName+' (\\d{1,2}),? (\\d{4})\\b','gi');
  const named=(s,d,m,y)=>format(civil(y.length===2?'20'+y:y,months.indexOf(m.toLowerCase().slice(0,3))+1,d))||s;
  function display(value){
    if(!/\d\d/.test(value))return value;
    return value.replace(/(?<![\w-])(\d{4})-(\d\d)-(\d\d)(?![\w-])/g,
        (s,y,m,d)=>format(civil(y,m,d))||s)
      .replace(/\b(\d{4}-\d\d-\d\d)T(?=\d\d:\d\d)/g,(s,v)=>format(v)?format(v)+' ':s)
      .replace(/(?<![\w/])(\d{1,2})[/.](\d{1,2})[/.](\d{4})(?![\w/])/g,(s,d,m,y)=>format(civil(y,m,d))||s)
      .replace(english,named).replace(american,(s,m,d,y)=>named(s,d,m,y));
  }
  const fields=new WeakMap(),owners=new WeakMap();
  const selector='input[type="date"],input[type="datetime-local"],input[type="text"][placeholder="DD-MM-YYYY"]';
  const nativeValue=Object.getOwnPropertyDescriptor(HTMLInputElement.prototype,'value');
  const notify=(el,type)=>el.dispatchEvent(new Event(type,{bubbles:true}));
  const rules='Enter a valid date in DD-MM-YYYY format.';
  function mount(input){
    if(fields.has(input)){fields.get(input).sync();return;}
    if(input.closest('.apex-date-range,[data-date-raw]')||!input.matches(selector))return;
    // Existing invoice and batch-correction text inputs already post day-first
    // strings. Retain their original payload shape, including restored filters.
    const dayFirst=input.type==='text';
    const readDay=()=>dayFirst?parse(input.value)||input.value:input.value;
    const timed=input.type==='datetime-local',host=document.createElement('apex-date-field');
    const root=host.attachShadow({mode:'open'});
    root.innerHTML='<style>:host{min-width:0;box-sizing:border-box;max-width:100%;display:inline-flex;align-items:center;direction:ltr;background:var(--surface,#fff);color:var(--text,#17344a);border:1px solid var(--border,#d3dfe7);border-radius:8px;min-height:34px;vertical-align:middle}:host(:focus-within){outline:2px solid #0f998d85;outline-offset:1px}:host([data-error]){border-color:#c84954}:host([disabled]){opacity:.62}input,button{color:inherit;background:transparent;font:inherit;font-weight:400;line-height:1.3;border:0;outline:none;min-width:0;box-sizing:border-box}input{width:100%;flex:1 1 11ch;min-height:30px;padding:4px 2px 4px 8px;font-variant-numeric:tabular-nums}input[type=time]{flex:1 0 auto;width:auto;padding:0 2px}button{display:grid;place-items:center;flex:none;width:26px;padding:3px 6px 3px 2px;cursor:pointer}button:disabled{cursor:default}button:focus-visible{outline:2px solid #0f998d}input::placeholder{color:currentColor;opacity:.6;font-size:.92em}</style>'+
      '<input type="text" placeholder="DD-MM-YYYY" inputmode="numeric" autocomplete="off" dir="ltr">'+
      (timed?'<input type="time" aria-label="Time">':'')+
      '<button type="button" aria-label="Choose date" aria-haspopup="dialog"><svg width="16" height="16" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="1.65" stroke-linecap="round"><rect x="3" y="5" width="18" height="16" rx="3"/><path d="M7 3v4m10-4v4M3 10h18"/></svg></button>';
    const field=root.querySelector('input'),clock=root.querySelector('input[type=time]'),button=root.querySelector('button');
    const oldTab=input.getAttribute('tabindex'),oldHidden=input.getAttribute('aria-hidden');
    const controller=new AbortController(),listen=(type,fn)=>input.addEventListener(type,fn,{signal:controller.signal});
    let writing=false,partial=false,editing=false;
    function paint(){
      if(writing)return;
      if(partial)input.setCustomValidity('');
      partial=false;editing=false;
      field.value=format(readDay())||(dayFirst?input.value:'');
      if(dayFirst&&field.value&&!parse(field.value)){partial=true;input.setCustomValidity(rules);}
      if(clock)clock.value=input.value.split('T')[1]||'';
      validity();
    }
    function validity(){
      const error=partial?rules:input.validity.valid?'':input.validationMessage;
      host.toggleAttribute('data-error',!!error&&(partial||!!input.value));
      field.setAttribute('aria-invalid',String(!!error));field.setCustomValidity(error);
      field.title=error||'DD-MM-YYYY';
    }
    function write(type){
      if(dayFirst&&type==='change'&&/^\d\d-\d\d-\d\d$/.test(field.value)){
        field.value=field.value.slice(0,6)+'20'+field.value.slice(6);
      }
      const raw=field.value.trim(),iso=parse(raw);
      const missing=!!clock&&!!raw!==!!clock.value;
      const valid=(!raw||iso)&&!missing;
      writing=true;
      try{
        if(partial)input.setCustomValidity('');
        partial=!valid;
        nativeValue.set.call(input,dayFirst?raw:valid&&iso?iso+(clock?'T'+clock.value:''):'');
        notify(input,type);
        if(partial)input.setCustomValidity(rules);
        validity();
      }finally{writing=false;}
    }
    function check(){
      if(partial||!input.validity.valid){validity();field.reportValidity();return false;}
      return true;
    }
    function sync(){
      if(!input.matches(selector)||dayFirst!==(input.type==='text')||timed!==(input.type==='datetime-local')||input.closest('.apex-date-range')){
        controller.abort();host.remove();fields.delete(input);delete input.value;
        delete input.dataset.apexIso;
        if(partial)input.setCustomValidity('');
        for(const [k,v] of [['tabindex',oldTab],['aria-hidden',oldHidden]])v===null?input.removeAttribute(k):input.setAttribute(k,v);
        if(input.matches(selector)&&!input.closest('.apex-date-range'))mount(input);
        return;
      }
      if(input.nextSibling!==host)input.after(host);
      host.hidden=input.hidden||input.style.display==='none'||input.classList.contains('d-none');
      const disabled=input.matches(':disabled');
      field.disabled=disabled;field.readOnly=input.readOnly;
      field.required=input.required;
      field.setAttribute('aria-label',input.getAttribute('aria-label')||input.labels?.[0]?.innerText?.trim()||input.name||'Date');
      button.disabled=disabled||input.readOnly;host.toggleAttribute('disabled',disabled);
      if(clock){clock.disabled=disabled;clock.readOnly=input.readOnly;clock.step=input.step||'60';}
      if(!editing&&!writing&&field.value!==format(readDay()))paint();
      validity();
    }
    fields.set(input,{sync,paint,host,check});owners.set(host,input);
    host.dataset.field=input.id||input.name||'';
    if(timed)host.setAttribute('data-timed','');
    if(input.style.width)host.style.width=input.style.width;
    input.dataset.apexIso='';input.tabIndex=-1;input.setAttribute('aria-hidden','true');
    Object.defineProperty(input,'value',{configurable:true,get(){return nativeValue.get.call(this);},
      set(v){nativeValue.set.call(this,v);paint();}});
    listen('input',paint);listen('change',paint);
    listen('focus',()=>field.focus());
    listen('invalid',e=>{e.preventDefault();check();});
    for(const control of [field,clock].filter(Boolean)){
      control.addEventListener('input',e=>{
        e.stopPropagation();editing=true;
        if(control===field&&e.inputType==='insertText'&&/^\d{3,8}$/.test(field.value.replace(/-/g,''))&&field.selectionStart===field.value.length){
          const digits=field.value.replace(/-/g,'');field.value=digits.slice(0,2)+'-'+digits.slice(2,4)+(digits.length>4?'-'+digits.slice(4):'');
        }
        write('input');
      });
      control.addEventListener('change',e=>{e.stopPropagation();write('change');if(partial)check();else editing=false;});
      control.addEventListener('keydown',e=>{
        if(e.key==='Enter'&&!check()){e.stopPropagation();e.preventDefault();}
        if(e.key==='ArrowDown'&&e.altKey){e.preventDefault();button.click();}
      });
    }
    button.onclick=e=>{
      e.preventDefault();
      window.apexDateRanges?.pick(input,iso=>{
        field.value=format(iso);
        if(clock)clock.value=iso?(clock.value||'00:00'):'';
        write('input');write('change');editing=false;field.focus();
      });
    };
    sync();paint();
  }
  function text(node){
    const s=node.nodeValue;
    if(!s||s.length<6||!/\d{2}/.test(s))return;
    const result=display(s);
    if(result!==s&&!node.parentElement?.closest('script,style,code,pre,textarea,[contenteditable],[data-date-raw],option:not([value])'))node.nodeValue=result;
  }
  function scan(node){
    if(node.nodeType===3){text(node);return;}
    if(node.nodeType!==1||node.matches('style,script,textarea,pre,code,[contenteditable],[data-date-raw]'))return;
    if(node.matches(selector))mount(node);
    for(const input of node.querySelectorAll(selector))mount(input);
    const walk=document.createTreeWalker(node,NodeFilter.SHOW_TEXT);
    while(walk.nextNode())text(walk.currentNode);
    for(const el of [node,...node.querySelectorAll('[title],[aria-label]')]){
      for(const attr of ['title','aria-label']){
        const s=el.getAttribute(attr);if(s&&/\d{2}/.test(s)){const v=display(s);if(s!==v)el.setAttribute(attr,v);}
      }
    }
  }
  function start(){
    scan(document.body);
    new MutationObserver(records=>{
      const added=new Set(),changed=new Set();
      for(const record of records){
        if(record.type==='attributes'){if(record.target.tagName==='INPUT')changed.add(record.target);
          else if(record.target.tagName==='FIELDSET'&&record.attributeName==='disabled'){
            record.target.querySelectorAll(selector).forEach(input=>changed.add(input));
          }continue;}
        if(record.type==='characterData'){text(record.target);continue;}
        for(const el of record.removedNodes){
          if(el.nodeType===1&&fields.has(el)&&!el.isConnected)fields.get(el).host.remove();
        }
        for(const el of record.addedNodes)if(el.isConnected)added.add(el);
      }
      for(const el of added){
        if(el.nodeName==='APEX-DATE-FIELD'&&!owners.has(el)){el.remove();continue;}
        if(!added.has(el.parentNode))scan(el);
      }
      for(const el of changed)if(el.isConnected&&(fields.has(el)||el.matches(selector)))mount(el);
    }).observe(document.body,{childList:true,subtree:true,characterData:true,attributes:true,
      attributeFilter:['value','type','placeholder','disabled','readonly','hidden','min','max','step','required']});
    document.addEventListener('reset',e=>queueMicrotask(()=>{for(const input of e.target.elements)fields.get(input)?.paint();}),true);
    document.addEventListener('submit',e=>{
      for(const input of e.target.elements||[])if(fields.has(input)&&input.willValidate&&!input.validity.valid){
        e.preventDefault();e.stopImmediatePropagation();fields.get(input).check();return;
      }
    },true);
  }
  window.ApexDates=Object.freeze({parse,format,display});
  document.addEventListener('DOMContentLoaded',start,{once:true});
})();
