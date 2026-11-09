/* A small adapter for the EXISTING Layout Designer state/save/undo system.
 * No independent persistence or Inventory/Location writes. */
(() => {
  'use strict';
  window.ApexAisleEditor=Object.freeze({create(options){
    const panel=document.getElementById('warehouseAisleEditor');if(!panel)return null;
    const el=name=>panel.querySelector(`[data-aisle-${name}]`),clone=v=>JSON.parse(JSON.stringify(v));
    const isAisle=r=>r?.type==='ZONE'&&r?.settings?.zone_kind==='AISLE'&&r.active!==false;
    let selectedKey=null,gaps=[],pending=false,requestEpoch=0,keySequence=0;
    function newVisualKey(){
      // Layout object keys are visual identifiers, not authorization/idempotency tokens.
      // randomUUID requires HTTPS; getRandomValues also works on local/LAN HTTP.
      const used=new Set((options.getState()?.objects||[]).map(row=>row.key));
      let key;
      do {
        const entropy=typeof window.crypto?.randomUUID==='function'?window.crypto.randomUUID():
          typeof window.crypto?.getRandomValues==='function'?
            Array.from(window.crypto.getRandomValues(new Uint8Array(16)),value=>value.toString(16).padStart(2,'0')).join(''):
            `${Date.now().toString(36)}-${++keySequence}-${Math.random().toString(36).slice(2)}`;
        key=`ZONE:AISLE:${entropy}`;
      } while(used.has(key));
      return key;
    }
    const message=text=>el('message').textContent=text||'';
    function selected(){return options.getState()?.objects?.find(r=>r.key===selectedKey&&isAisle(r));}
    function refreshList(){const select=el('existing');const old=select.value;select.replaceChildren();let opt=document.createElement('option');opt.value='';opt.textContent='Select aisle…';select.append(opt);(options.getState()?.objects||[]).filter(isAisle).forEach(row=>{opt=document.createElement('option');opt.value=row.key;opt.textContent=row.label||row.key;select.append(opt);});select.value=selectedKey||old;}
    function sync(row){refreshList();if(pending&&row?.key===selectedKey)return;selectedKey=isAisle(row)?row.key:null;el('fields').hidden=!selectedKey;el('existing').value=selectedKey||'';if(!selectedKey){pending=false;return;}pending=false;el('name').value=row.label||'';el('category').value=row.settings?.category||'NORMAL';for(const key of ['x','z','width','depth'])el(key).value=String(row[key]);el('storage').checked=row.settings?.storage_enabled===true;el('storage').disabled=row.settings?.category!=='TEMPORARY_STORAGE_DESIGNATION';}
    el('existing').addEventListener('change',()=>{if(pending){message('Apply current aisle edits before changing selection.');el('existing').value=selectedKey||'';return;}options.select(el('existing').value);});
    for(const key of ['name','category','storage','x','z','width','depth']){el(key).addEventListener('input',()=>{pending=true;});el(key).addEventListener('change',()=>{pending=true;});}
    el('category').addEventListener('change',()=>{el('storage').disabled=el('category').value!=='TEMPORARY_STORAGE_DESIGNATION';el('storage').checked=!el('storage').disabled;});
    panel.querySelectorAll('input[type="number"]').forEach(input=>input.addEventListener('wheel',e=>{if(document.activeElement===input)e.preventDefault();},{passive:false}));
    el('find').addEventListener('click',async()=>{if(!options.getState())return;const token=++requestEpoch;el('find').disabled=true;message('Checking current rack geometry…');try{const result=await options.request(options.gapsUrl,{method:'POST',headers:{'Content-Type':'application/json'},body:JSON.stringify(options.payload())});if(token!==requestEpoch)return;gaps=result.gaps||[];el('gap').replaceChildren();gaps.forEach((row,index)=>{const option=document.createElement('option');option.value=String(index);option.textContent=`${row.label} (${row.width} × ${row.depth} m)`;el('gap').append(option);});el('add').disabled=!gaps.length;if(gaps.length){el('gap').value='0';el('add-name').value=gaps[0].label;}message(gaps.length?`${gaps.length} clear gaps found. Names are editable; racks remain unchanged.`:'No clear gaps meet the current geometry/clearance rules. No racks were changed.');}catch(error){message(error.message);}finally{el('find').disabled=false;}});
    el('gap').addEventListener('change',()=>{const gap=gaps[Number(el('gap').value)];if(gap)el('add-name').value=gap.label;});
    el('add').addEventListener('click',()=>{const gap=gaps[Number(el('gap').value)],name=el('add-name').value.trim();if(!gap||!name){message('Choose a gap and enter an aisle name.');return;}const row=clone(gap);delete row.between_labels;row.id=null;row.key=newVisualKey();row.label=name;const purpose=el('add-category')?.value||'NORMAL';if(!['NORMAL','EMERGENCY_ACCESS','TEMPORARY_STORAGE_DESIGNATION'].includes(purpose)){message('Choose a valid aisle purpose.');return;}row.settings={...row.settings,zone_kind:'AISLE',category:purpose,storage_enabled:purpose==='TEMPORARY_STORAGE_DESIGNATION',label_visible:true};row.display_order=(options.getState()?.objects?.length||0)+1000;
      pending=false;options.change(()=>options.getState().objects.push(row),row.key);options.select(row.key);gaps=[];el('gap').replaceChildren();el('add').disabled=true;message('Aisle added to the working layout. Save Layout to register it in Location Master and apply it to 3D.');});
    el('apply').addEventListener('click',async()=>{const row=selected();if(!row)return;const updated=clone(row);updated.label=el('name').value.trim();updated.settings={...updated.settings,category:el('category').value,storage_enabled:el('category').value==='TEMPORARY_STORAGE_DESIGNATION'&&el('storage').checked===true};if(!updated.label){message('Aisle name is required.');return;}for(const key of ['x','z','width','depth']){const raw=el(key).value.trim(),value=Number(raw);if(!raw||!Number.isFinite(value)||(['width','depth'].includes(key)&&(value<.1||value>500))){message('Use valid numeric positions and positive aisle dimensions.');return;}updated[key]=value;}
      const payload=options.payload();payload.objects=payload.objects.map(r=>r.key===row.key?updated:r);el('apply').disabled=true;try{
        // This endpoint validates current geometry without saving or writing stock.
        await options.request(options.gapsUrl,{method:'POST',headers:{'Content-Type':'application/json'},body:JSON.stringify(payload)});
        if(selectedKey!==row.key){message('Selection changed; apply again to the intended aisle.');return;}
        pending=false;options.change(()=>Object.assign(row,updated),row.key);sync(row);message('Aisle changes applied locally. Save Layout to sync Location Master.');
      }catch(error){message(error.message);}finally{el('apply').disabled=false;}});
    el('remove').addEventListener('click',async()=>{const row=selected();if(!row)return;const yes=await (window.erpConfirm?window.erpConfirm({title:'Remove Named Aisle?',message:'Remove this aisle and deactivate its canonical Location? Saving is blocked if stock or reservations remain.',confirmText:'Remove Aisle',cancelText:'Keep Aisle',danger:true}):Promise.resolve(window.confirm('Remove this aisle Location?')));if(!yes)return;pending=false;options.change(()=>{options.getState().objects=options.getState().objects.filter(r=>r.key!==row.key);},row.key);options.select(null);sync(null);message('Aisle removed locally. Save Layout deactivates its canonical Location only if it has no stock or commitments.');});
    return {sync,refreshList,hasPending:()=>pending};
  }});
})();
