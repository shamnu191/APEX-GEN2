(() => {
  const form=document.getElementById('directReceiptForm');
  if(!form || !window.erpPhase4) return;
  const {fetchJson,debounce,escapeHtml}=window.erpPhase4;
  const itemId=document.getElementById('directItemId'), search=document.getElementById('directItemSearch'), name=document.getElementById('directItemName'), results=document.getElementById('directItemResults');
  const received=document.getElementById('directReceivedQty'), good=document.getElementById('directGoodQty'), damage=document.getElementById('directDamageQty'), missing=document.getElementById('directMissingQty'), reason=document.getElementById('directDamageRemarks'), reasonWrap=document.getElementById('directDamageReasonWrap');
  const submit=document.getElementById('directReceiptSubmit'), message=document.getElementById('directPhysicalMessage'), remainingCard=document.getElementById('directRemainingCard');
  const whole=v=>/^\d+$/.test(String(v??'').trim())?Number(v):NaN;
  const optionalWhole=v=>String(v??'').trim()===''?0:whole(v);
  const fmt=v=>Number(v||0).toLocaleString('en-US');

  const refresh=()=>{
    const r=whole(received.value), g=whole(good.value), d=optionalWhole(damage.value), m=optionalWhole(missing.value);
    const rv=Number.isFinite(r)?r:0, gv=Number.isFinite(g)?g:0, dv=Number.isFinite(d)?d:0, mv=Number.isFinite(m)?m:0;
    const remaining=rv-gv-dv-mv;
    document.getElementById('directReceivedSummary').textContent=fmt(rv);
    document.getElementById('directGoodSummary').textContent=fmt(gv);
    document.getElementById('directDamageSummary').textContent=fmt(dv);
    document.getElementById('directMissingSummary').textContent=fmt(mv);
    document.getElementById('directRemainingSummary').textContent=fmt(remaining);
    remainingCard.classList.toggle('quantity-negative', remaining<0);
    document.getElementById('directRemainingSummary').classList.toggle('quantity-negative-text', remaining<0);
    const damaged=dv>0;
    reason.disabled=!damaged;
    reasonWrap.classList.toggle('is-disabled',!damaged);
    if(!damaged) reason.value='';
    const qtyValid=Number.isFinite(r)&&r>0&&Number.isFinite(g)&&g>=0&&Number.isFinite(d)&&d>=0&&Number.isFinite(m)&&m>=0&&remaining===0;
    const reasonValid=!damaged||Boolean(reason.value.trim());
    const itemValid=Boolean(itemId.value);
    submit.disabled=!(qtyValid&&reasonValid&&itemValid);
    if(!Number.isFinite(r)||!Number.isFinite(g)||!Number.isFinite(d)||!Number.isFinite(m)) message.textContent='Expected/Received, Good, Damage and Missing quantities must be whole numbers.';
    else if(remaining!==0) message.textContent=`Expected / Received Qty must equal Good Qty + Damage Qty + Missing Qty. Remaining: ${fmt(remaining)}.`;
    else if(damaged&&!reason.value.trim()) message.textContent='Damage Reason is required when Damage Qty is greater than 0.';
    else message.textContent='Physical quantities balance. Good Qty moves to Pending Allocation; Damage and Missing remain separate history only.';
  };

  const lookup=debounce(async()=>{
    itemId.value=''; name.value=''; refresh();
    const q=search.value.trim(); if(!q){results.hidden=true;results.innerHTML='';return;}
    try{
      const data=await fetchJson(`${form.dataset.itemLookupUrl}?q=${encodeURIComponent(q)}`); results.innerHTML='';
      (data.results||[]).forEach(item=>{const b=document.createElement('button');b.type='button';b.className='lookup-option';b.innerHTML=`<strong>${escapeHtml(item.item_code)}</strong><span>${escapeHtml(item.item_name)}</span>`;b.addEventListener('click',()=>{itemId.value=item.id;search.value=item.item_code;name.value=item.item_name;results.hidden=true;refresh();});results.append(b);});
      results.hidden=!results.children.length;
    }catch{results.hidden=true;}
  });
  search.addEventListener('input',lookup);
  [received,good,damage,missing,reason].forEach(el=>el?.addEventListener('input',refresh));
  [received,good,damage,missing].forEach(el=>el?.addEventListener('wheel',e=>e.currentTarget.blur(),{passive:true}));
  refresh();
})();
