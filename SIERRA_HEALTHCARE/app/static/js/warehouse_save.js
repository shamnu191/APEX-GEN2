/* For operations with a server-side identity only. Keep the same POST bytes
   across an uncertain response. A failed navigation is never a failed save. */
(() => {
  'use strict';
  async function post(url, values) {
    const body=JSON.stringify(values);
    for(let attempt=0;attempt<2;attempt++){
      try {
        const result=await window.erpPhase4.fetchJson(url,{
          method:'POST',headers:{'Content-Type':'application/json'},body
        });
        if(result?.ok===true && result.committed===true)return result;
        // An HTML login page returned via a redirect is not confirmation.
        const error=new Error('Unable to verify the saved result. Check your session and receipt history.');
        error.status=401;
        throw error;
      } catch(error) {
        if(error.status>=400&&error.status<500){
          if(error.status===403)error.message='Access to this action was denied. Check the Healthcare workspace and your current permissions.';
          if(error.status===400&&!error.data?.message)error.message='The request was not accepted. Refresh your session before retrying.';
          throw error;
        }
        if(attempt)throw new Error('The save could not be verified. Retry the same submission to check its status.');
      }
    }
  }
  function saved(result, destination) {
    const message=result.message||'Saved successfully.';
    window.erpPhase4.toast(message);
    // Only a one-time confirmation is carried through navigation. Quantities
    // and references are always resolved from the authorized server view.
    try{window.ApexWorkspaceStorage.session.setItem('phase4Toast',
      result.refresh_failed?'Saved. Check Warehouse Receipt history for the latest details.':'Saved successfully.');}catch(_){}
    try {
      if(destination)window.location.replace(destination);
      else window.location.reload();
    } catch(_) {
      window.erpPhase4.toast('Saved. Open the register again to see the updated details.');
    }
  }
  window.ApexWarehouseSave=Object.freeze({post,saved});
})();
