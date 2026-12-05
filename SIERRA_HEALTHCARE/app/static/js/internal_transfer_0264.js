/* Internal stock destinations are existing Warehouse identities. */
(() => {
  const select=document.getElementById('internalDestinationName'),identity=document.getElementById('internalDestinationId');
  if(!select||!identity)return;
  const sync=()=>{identity.value=select.selectedOptions[0]?.dataset.warehouseId||'';};
  select.addEventListener('change',sync);sync();
})();
