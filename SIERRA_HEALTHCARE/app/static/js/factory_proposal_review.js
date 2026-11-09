(() => {
  'use strict';
  const sameOrigin = value => { const url=new URL(value,window.location.origin);if(url.origin!==window.location.origin)throw Error('Invalid navigation target.');return url.href; };
  window.apexFactoryProposalReview = {
    render(payload,target) {
      if(!target)return;target.replaceChildren();target.hidden=true;
      const value=payload?.factory_proposal_review;if(!value?.pending_count)return;
      const box=document.createElement('div');box.className='factory-review-notice';
      const text=document.createElement('p');text.textContent=`${value.pending_count} Factory quantity proposal(s) awaiting the original requester's decision.`;
      const link=document.createElement('a');link.className='btn btn-primary';link.textContent=value.can_decide?'Review Factory Proposal':'View Factory Proposal';
      try{link.href=sameOrigin(value.url);}catch(_){return;}
      box.append(text,link);target.append(box);target.hidden=false;
    }
  };
  const host=document.getElementById('factoryProposalReview');if(!host)return;
  const message=document.getElementById('factoryProposalMessage'),remarks=document.getElementById('factoryProposalRemarks');
  let busy=false;const buttons=[...host.querySelectorAll('[data-proposal-decision]')];
  for(const button of buttons)button.addEventListener('click',async()=>{
    if(busy)return;const decision=button.dataset.proposalDecision,note=remarks?.value||'';
    message.hidden=false;message.className='inline-message';
    if(decision!=='APPROVE'&&!note.trim()){message.textContent='Enter remarks before Reject or Request Changes.';message.classList.add('is-error');remarks?.focus();return;}
    busy=true;buttons.forEach(value=>value.disabled=true);message.textContent='Saving requester decision…';
    try{
      const response=await fetch(sameOrigin(host.dataset.decisionUrl),{method:'POST',credentials:'same-origin',
        headers:{'Content-Type':'application/json','X-CSRFToken':document.querySelector('meta[name="csrf-token"]')?.content||''},
        body:JSON.stringify({decision,remarks:note,request_key:host.dataset.requestKey,state_token:host.dataset.stateToken})});
      let data;try{data=await response.json();}catch(_){throw Error(`The decision could not be saved (HTTP ${response.status}). Reopen the proposal.`);}
      if(!response.ok||!data.ok)throw Error(data.message||'The requester decision could not be saved.');
      message.textContent=data.message;message.classList.add('is-success');window.location.assign(sameOrigin(data.redirect_url));
    }catch(error){message.textContent=error.message;message.classList.add('is-error');busy=false;buttons.forEach(value=>value.disabled=false);}
  });
})();
