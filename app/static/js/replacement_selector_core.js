(()=>{
  'use strict';
  if(window.ApexReplacementSelectorCore)return;

  const WHOLE=/^\d+$/;
  function parseWholeQuantity(raw){
    const value=String(raw??'').trim();
    if(value==='')return {kind:'blank',raw:'',value:null};
    if(!WHOLE.test(value))return {kind:'invalid',raw:value,value:null};
    const number=Number(value);
    if(!Number.isSafeInteger(number))return {kind:'invalid',raw:value,value:null};
    if(number===0)return {kind:'zero',raw:value,value:0};
    return {kind:'valid',raw:value,value:number};
  }

  function requiredQuantityMessage(inputs){
    const states=[...(inputs||[])].map(input=>parseWholeQuantity(input?.value));
    if(states.some(state=>state.kind==='invalid'))return 'Quantity must be a positive whole number.';
    if(states.some(state=>state.kind==='zero'))return 'Quantity must be greater than zero.';
    if(!states.some(state=>state.kind==='valid'))return 'Enter a quantity.';
    return '';
  }

  function bindStableQuantityInput(input,{onChange,onInvalid}={}){
    if(!input||input.dataset.apexStableQtyBound==='1')return;
    input.dataset.apexStableQtyBound='1';
    input.addEventListener('input',()=>{
      const state=parseWholeQuantity(input.value);
      input.classList.toggle('input-error',state.kind==='invalid'||state.kind==='zero');
      if((state.kind==='invalid'||state.kind==='zero')&&typeof onInvalid==='function')onInvalid(state);
      if(typeof onChange==='function')onChange(state,input);
    });
    input.addEventListener('wheel',event=>event.currentTarget.blur(),{passive:true});
  }

  window.ApexReplacementSelectorCore={parseWholeQuantity,requiredQuantityMessage,bindStableQuantityInput};
})();
