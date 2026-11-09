(() => {
  const panel=document.getElementById('procurementCancellationReviewPage');
  if(!panel||!window.erpPhase4)return;
  const {fetchJson,money}=window.erpPhase4;
  const decision=document.getElementById('procurementReviewDecision');
  const remarks=document.getElementById('procurementReviewRemarks');
  const submit=document.getElementById('submitProcurementCancellationReview');
  const error=document.getElementById('procurementCancellationReviewError');
  const warning=document.getElementById('procurementReviewDecisionWarning');
  const inputs=[...panel.querySelectorAll('.procurement-line-approved-qty')];
  const rows=[...panel.querySelectorAll('.procurement-line-approval-row')];

  const showError=(message)=>{error.textContent=message||'Unable to save cancellation decision.';error.hidden=false;};
  const clearError=()=>{error.textContent='';error.hidden=true;};
  const currentDecision=()=>decision?.value||'APPROVE_FULL';
  const hasFullAvailability=()=>inputs.every(input=>Number(input.dataset.requested||0)<=Number(input.dataset.available||0));

  function sync(){
    clearError();
    const mode=currentDecision();
    const partial=mode==='APPROVE_PARTIAL';
    rows.forEach(row=>row.hidden=!partial);
    let valid=Boolean(remarks.value.trim());
    let totalApproved=0;
    let allRequested=true;
    if(mode==='APPROVE_FULL'){
      valid=valid&&hasFullAvailability();
      warning.hidden=hasFullAvailability();
    }else{
      warning.hidden=true;
    }
    inputs.forEach(input=>{
      input.value=input.value.replace(/[^0-9]/g,'');
      const requested=Number(input.dataset.requested||0),available=Number(input.dataset.available||0),max=Math.min(requested,available);
      const approved=partial?Number(input.value||0):(mode==='APPROVE_FULL'?requested:0);
      if(partial&&(approved<0||approved>max))valid=false;
      totalApproved+=approved;
      if(approved!==requested)allRequested=false;
      const card=input.closest('.procurement-line-approval-card');
      card?.classList.toggle('invalid',partial&&approved>max);
      const helper=card?.querySelector('small');
      if(helper)helper.textContent=`Maximum ${money(max)}`;
    });
    if(partial&&(totalApproved<=0||allRequested))valid=false;
    submit.disabled=!valid;
  }

  decision?.addEventListener('change',sync);
  remarks?.addEventListener('input',sync);
  inputs.forEach(input=>{input.addEventListener('input',sync);input.addEventListener('wheel',()=>input.blur(),{passive:true});});

  submit?.addEventListener('click',async()=>{
    clearError();
    sync();
    if(submit.disabled){
      if(!remarks.value.trim())showError('Procurement Remarks are required.');
      else if(currentDecision()==='APPROVE_FULL'&&!hasFullAvailability())showError('Current availability changed. Use Approve Partial or Cannot Cancel.');
      else showError('Review the approved quantities before confirming.');
      return;
    }
    const mode=currentDecision();
    const lines=inputs.map(input=>({
      purchase_order_line_id:Number(input.dataset.lineId),
      approved_qty:mode==='APPROVE_PARTIAL'?input.value:(mode==='APPROVE_FULL'?input.dataset.requested:'0'),
    }));
    const original=submit.textContent;submit.disabled=true;submit.textContent='Confirming…';
    try{
      const data=await fetchJson(panel.dataset.submitUrl,{method:'POST',headers:{'Content-Type':'application/json'},body:JSON.stringify({decision:mode,lines,approved_qty:lines[0]?.approved_qty||'',remarks:remarks.value})});
      window.ApexWorkspaceStorage.session.setItem('phase4Toast',data.message||'Cancellation decision saved successfully.');
      location.assign(panel.dataset.returnUrl);
    }catch(e){showError(e.message);submit.disabled=false;submit.textContent=original;}
  });

  sync();
})();
