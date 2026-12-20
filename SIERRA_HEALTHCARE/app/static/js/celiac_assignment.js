(()=>{
'use strict';
const get=id=>document.getElementById(id), mode=get('cnMode'), form=get('cnConfirm');
if(!mode)return;
function change(reset){
  const value=mode.elements.mode.value==='VALUE';
  get('cnTargetField').hidden=!value;
  get('cnTargetField').style.display=value?'':'none';
  get('cnTarget').disabled=!value;
  get('cnTarget').required=value;
  if(reset&&form){form.hidden=true;form.style.display='none';}
}
mode.oninput=()=>change(true);
change(false);
if(!form)return;
const value=form.elements.mode.value==='VALUE', variance=get('cnVariance'), button=get('cnContinue');
const money=n=>(n<0n?'-':'')+(n<0n?-n:n)/1000n+'.'+String((n<0n?-n:n)%1000n).padStart(3,'0');
const target=value?BigInt(form.elements.target.value.split('.')[0]||'0')*1000n+BigInt((form.elements.target.value.split('.')[1]||'').padEnd(3,'0')):0n;
function calc(){
  let total=0n,valid=true;
  const units=new Map();
  for(const input of form.querySelectorAll('[data-price]')){
    const q=/^\d{1,19}$/.test(input.value)?BigInt(input.value):0n;
    const error=input.validity.rangeOverflow?'Only '+input.max+' available':input.validity.valid?'':'Enter whole units';
    input.nextElementSibling.textContent=error;valid=valid&&!error;
    const u=input.dataset.uom;
    units.set(u,(units.get(u)||0n)+q);
    let line=0n,left=q;
    if(value)line=BigInt(input.dataset.price)*q;
    else for(const [avail,qty,cost] of JSON.parse(input.dataset.splits)){
      const take=left<BigInt(avail)?left:BigInt(avail);
      line+=(2n*BigInt(cost)*take+BigInt(qty))/(2n*BigInt(qty));left-=take;
    }
    total+=line;input.closest('tr').querySelector('output').textContent=money(line);
  }
  const diff=total-target, needs=value&&diff!==0n;
  get('cnSummary').textContent=Array.from(units,([u,q])=>q+' '+u).join(' · ')+' · Actual SAR '+money(total)+(value?' · Target '+money(target)+' · Difference '+(diff>0n?'+':'')+money(diff):'');
  get('cnVarianceLabel').hidden=!needs;variance.required=needs;
  const excess=total>BigInt(form.dataset.available);
  get('cnConflict').textContent=excess?'Reduce the amount to the available note value.':total===0n?'Assign a positive quantity.':'';
  form.elements.reviewed.value=String(total);
  button.disabled=!valid||total===0n||excess||(needs&&!variance.checked);
}
form.oninput=e=>{if(e.target!==variance)variance.checked=false;calc();};
form.onsubmit=async e=>{
  e.preventDefault();calc();if(button.disabled)return;
  button.disabled=true;
  try{
    const response=await fetch(form.action,{method:'POST',body:new FormData(form),headers:{Accept:'application/json'}});
    const data=await response.json();
    if(!data.ok)throw new Error(data.error||'Reopen this request to check authorization.');
    window.location.assign(data.redirect);
  }catch(err){get('cnConflict').textContent=err.message;button.disabled=false;}
};
calc();
})();
