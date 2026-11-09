(() => {
  const panel=document.getElementById('procurementDirectCancellationPanel');
  if(!panel||!window.erpPhase4)return;
  const {fetchJson}=window.erpPhase4;
  const error=document.getElementById('procurementDirectCancelError');
  const submit=document.getElementById('submitProcurementDirectCancellation');
  const rows=[...panel.querySelectorAll('.cancel-product-row')];

  const fields=row=>({
    check:row.querySelector('.cancel-product-check'),
    qty:row.querySelector('.cancel-product-qty'),
    reason:panel.querySelector(`[data-cancel-reason-row="${row.dataset.cancelLine}"] .cancel-product-reason`),
    remaining:row.querySelector('.cancel-remaining'),
    available:Number(row.dataset.available||0),
  });

  const sync=()=>{
    let selectedRow=null;
    rows.forEach(row=>{if(fields(row).check.checked)selectedRow=row;});
    let valid=false;
    rows.forEach(row=>{
      const {check,qty,reason,remaining,available}=fields(row);
      const active=row===selectedRow&&check.checked;
      qty.disabled=!active;reason.disabled=!active;
      if(!active){
        if(check.checked&&row!==selectedRow)check.checked=false;
        qty.value='';reason.value='';remaining.textContent=available.toLocaleString();remaining.classList.remove('negative-quantity');
        return;
      }
      qty.value=qty.value.replace(/[^0-9]/g,'');
      const entered=Number(qty.value||0),balance=available-entered;
      remaining.textContent=balance.toLocaleString();remaining.classList.toggle('negative-quantity',balance<0);
      valid=entered>0&&entered<=available&&Boolean(reason.value.trim());
    });
    submit.disabled=!valid;
  };

  rows.forEach(row=>{
    const {check,qty,reason}=fields(row);
    check.addEventListener('change',()=>{
      if(check.checked){rows.forEach(other=>{if(other!==row)fields(other).check.checked=false;});}
      sync();
    });
    qty.addEventListener('input',sync);
    qty.addEventListener('wheel',e=>e.currentTarget.blur(),{passive:true});
    reason.addEventListener('input',sync);
  });

  submit.addEventListener('click',async()=>{
    error.hidden=true;
    const row=rows.find(candidate=>fields(candidate).check.checked);
    if(!row){error.textContent='Select one Product to cancel.';error.hidden=false;return;}
    const {qty,reason,available}=fields(row),entered=Number(qty.value||0);
    if(!(entered>0&&entered<=available&&reason.value.trim())){sync();return;}
    submit.disabled=true;
    try{
      const data=await fetchJson(panel.dataset.submitUrl,{method:'POST',headers:{'Content-Type':'application/json'},body:JSON.stringify({
        purchase_order_line_id:Number(row.dataset.cancelLine),
        cancellation_type:entered===available?'FULL':'PARTIAL',
        cancellation_qty:entered,
        remarks:reason.value.trim(),
      })});
      window.ApexWorkspaceStorage.session.setItem('phase4Toast',data.message||'Procurement cancellation saved.');
      location.assign(data.redirect_url||panel.dataset.returnUrl);
    }catch(e){error.textContent=e.message;error.hidden=false;sync();}
  });
  sync();
})();
