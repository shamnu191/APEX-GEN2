/* Optional CC chips. Only the existing email composer is affected. */
(() => {
 'use strict';
 const form=document.getElementById('poEmailForm'),input=document.getElementById('erpEmailCC'),value=document.getElementById('erpEmailCCValue'),chips=document.getElementById('erpEmailCCChips'),error=document.getElementById('erpEmailCCError');
 if(!form||!input||!value||!chips)return;
 let addresses=[];
 const fail=message=>{error.textContent=message;error.hidden=!message;input.setAttribute('aria-invalid',String(Boolean(message)));};
 const valid=email=>email.length<=320&&/^[A-Za-z0-9!#$%&'*+\-/=?^_`{|}~]+(?:\.[A-Za-z0-9!#$%&'*+\-/=?^_`{|}~]+)*@[A-Za-z0-9](?:[A-Za-z0-9-]*[A-Za-z0-9])?(?:\.[A-Za-z0-9](?:[A-Za-z0-9-]*[A-Za-z0-9])?)+$/.test(email);
 function newKey(){const key=document.getElementById('erpEmailRequestKey');if(key&&crypto.randomUUID)key.value=crypto.randomUUID();}
 function render(){
  value.value=addresses.join(', ');chips.replaceChildren();
  addresses.forEach(email=>{const chip=document.createElement('span'),text=document.createElement('span'),remove=document.createElement('button');text.textContent=email;remove.type='button';remove.textContent='×';remove.setAttribute('aria-label','Remove CC '+email);remove.onclick=()=>{addresses=addresses.filter(v=>v!==email);render();newKey();};chip.append(text,remove);chips.append(chip);});
 }
 function add(raw){
  if(/[\r\n\x00]/.test(raw)){fail('Email addresses cannot contain newlines.');return false;}
  const candidates=raw.split(/[,;]/).map(v=>v.trim().toLowerCase()).filter(Boolean);
  if(candidates.some(v=>!valid(v))){fail('Enter valid email addresses separated by commas or semicolons.');return false;}
  const to=new Set((form.querySelector('[name="recipient_email"]')?.value||'').toLowerCase().split(/[,;]/).map(v=>v.trim()));
  const next=[...new Set([...addresses,...candidates])].filter(v=>!to.has(v));
  if(next.length+to.size>100){fail('A message supports up to 100 distinct recipients.');return false;}
  addresses=next;input.value='';render();fail('');return true;
 }
 add(value.value);
 input.addEventListener('keydown',event=>{if(['Enter',',',';'].includes(event.key)){event.preventDefault();if(add(input.value))newKey();}});
 input.addEventListener('blur',()=>{if(input.value.trim()&&add(input.value))newKey();});
 form.addEventListener('submit',event=>{if(!add(input.value)){event.preventDefault();event.stopImmediatePropagation();input.focus();}},true);
 form.addEventListener('change',event=>{if(event.target.id!=='erpEmailRequestKey')newKey();});
})();
