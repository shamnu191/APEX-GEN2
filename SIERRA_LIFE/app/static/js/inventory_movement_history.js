(()=>{
  'use strict';
  const modal=document.getElementById('inventoryMovementModal');
  if(!modal)return;
  const loading=document.getElementById('movementModalLoading');
  const content=document.getElementById('movementModalContent');
  const error=document.getElementById('movementModalError');
  let controller=null;
  const byId=id=>document.getElementById(id);
  const text=(id,value,{empty=false}={})=>{const node=byId(id);if(node)node.textContent=(value===null||value===undefined||value==='')?(empty?'':'—'):String(value);};
  const fmt=value=>(value===null||value===undefined||value==='')?'':String(value).replace(/^([-+]?\d+)/, whole => BigInt(whole).toLocaleString('en-US'));
  const close=()=>{controller?.abort();controller=null;modal.classList.remove('open');modal.setAttribute('aria-hidden','true');document.body.classList.remove('modal-open');if(content)content.hidden=true;if(loading)loading.hidden=true;if(error)error.hidden=true;};
  async function open(button){
    modal.classList.add('open');modal.setAttribute('aria-hidden','false');document.body.classList.add('modal-open');if(content)content.hidden=true;if(error){error.hidden=true;error.textContent='';}if(loading)loading.hidden=false;
    controller?.abort();controller=new AbortController();
    try{
      const response=await fetch(button.dataset.detailsUrl,{headers:{Accept:'application/json'},credentials:'same-origin',cache:'no-store',signal:controller.signal});
      const data=await response.json().catch(()=>({}));if(!response.ok||!data.ok||!data.movement)throw new Error(data.message||`Unable to load movement (HTTP ${response.status}).`);
      const m=data.movement;
      text('movementActivityRef',m.activity_ref);text('movementInventoryRef',m.inventory_ref);text('movementPoRef',m.po,{empty:true});text('movementItemCode',m.item_code);text('movementNupco',m.nupco,{empty:true});text('movementItemName',[m.item_name,m.stock_uom].filter(Boolean).join(' · '));text('movementBatch',m.batch);text('movementType',m.movement_type);text('movementCurrentState',m.current_state);text('movementDate',m.date);text('movementFrom',m.from);text('movementTo',m.to);const moveQtyWrap=byId('movementMoveQtyWrap');if(moveQtyWrap)moveQtyWrap.hidden=!(m.move_qty!==null&&m.move_qty!==undefined&&m.move_qty!=='');text('movementMoveQty',fmt(m.move_qty),{empty:true});text('movementQtyIn',fmt(m.qty_in),{empty:true});text('movementQtyOut',fmt(m.qty_out),{empty:true});text('movementReference',m.reference);const relatedTroWrap=byId('movementRelatedTroWrap');const relatedTro=String(m.transfer_ref||'').trim();if(relatedTroWrap)relatedTroWrap.hidden=!relatedTro;text('movementRelatedTro',relatedTro,{empty:true});const replacementWrap=byId('movementReplacementForWrap');const replacementName=String(m.replacement_for_item||'').trim();const replacementCode=String(m.replacement_for_item_code||'').trim();const replacementQty=m.replacement_for_qty;const replacementLabel=replacementName?`${replacementCode?replacementCode+' · ':''}${replacementName}${replacementQty?` · ${fmt(replacementQty)} pcs`:''}`:'';if(replacementWrap)replacementWrap.hidden=!replacementLabel;text('movementReplacementFor',replacementLabel,{empty:true});text('movementDoneBy',m.done_by);text('movementRemark',m.remark);
      if(content)content.hidden=false;
    }catch(e){if(e.name!=='AbortError'&&error){error.textContent=e.message||'Unable to load movement.';error.hidden=false;}}
    finally{if(loading)loading.hidden=true;}
  }
  if(new URLSearchParams(location.search).get('open_activity')){const button=document.querySelector('.movement-details-trigger');if(button)open(button);}
  document.addEventListener('click',event=>{const button=event.target.closest('.movement-details-trigger');if(button)open(button);});
  modal.querySelectorAll('[data-movement-close]').forEach(node=>node.addEventListener('click',close));
  document.addEventListener('keydown',event=>{if(event.key==='Escape'&&modal.classList.contains('open'))close();});
})();
