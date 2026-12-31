/* Shared review and commit handling for Healthcare stock classification and returns. */
(() => {
  'use strict';
  const root = document.querySelector('#expireApp,#hrApp');
  if (!root || root.dataset.ready) return;
  root.dataset.ready = '1';
  const $ = (s, el=root) => el.querySelector(s);
  const all = (s, el=root) => Array.from(el.querySelectorAll(s));
  const esc = value => String(value ?? '').replace(/[&<>"']/g,c=>({'&':'&amp;','<':'&lt;','>':'&gt;','"':'&quot;',"'":'&#39;'}[c]));
  const date = s => s ? s.split('-').reverse().join('-') : '—';
  const table = (headers,rows) => `<div class="er-scroll"><table class="er-table hr-positions">
    <thead><tr>${headers.map(h=>`<th>${h}</th>`).join('')}</tr></thead>
    <tbody>${rows.map(row=>`<tr>${row.map((cell,i)=>`<td data-label="${headers[i]}"><div>${cell}</div></td>`).join('')}</tr>`).join('')}</tbody>
    </table></div>`;
  const msg=$('#receivingAlert'), edit=$('#receivingEdit'), review=$('#receivingReview');
  const preview=$('#doReview'), post=$('#postReviewed'), back=$('#revise');
  const expiry=root.id==='expireApp';
  const feedback = error => {
    msg.hidden=!error;
    msg.textContent=error?.message || error || '';
    if(error) msg.focus();
  };
  const api=async (path,params,payload) => {
    const url=new URL(root.dataset.api+path,location.origin);
    if(params) url.search=new URLSearchParams(params).toString();
    const res=await fetch(url,{method:payload?'POST':'GET',credentials:'same-origin',
      cache:'no-store',redirect:'error',headers:{Accept:'application/json',...(payload?{
        'Content-Type':'application/json','X-CSRFToken':document.querySelector('meta[name="csrf-token"]')?.content||''}:{})},
      body:payload?JSON.stringify(payload):undefined});
    const data=await res.json().catch(()=>null);
    if(!res.ok||!data?.ok) throw Object.assign(new Error(data?.message||'Could not verify the result. Check your connection and session.'),{safe:data?.not_applied===true});
    return data;
  };
  const bindEnter=(node,run)=>node.addEventListener('keydown',e=>{
    if(e.key==='Enter'&&!e.isComposing){e.preventDefault();if(!e.repeat)run();}
  });
  const key=()=>crypto.randomUUID?.() || Array.from(crypto.getRandomValues(new Uint8Array(16)),v=>v.toString(16).padStart(2,'0')).join('').replace(/^(.{8})(.{4})(.{4})(.{4})(.{12})$/, '$1-$2-$3-$4-$5');
  const whole=(v,label)=>{
    if(!/^\d{1,19}$/.test(v)||BigInt(v)<=0n)throw new Error(`Enter a positive whole quantity for ${label}.`);
    return v;
  };
  let submission=null, pending=false, uncertain=false;
  const controller=expiry ? expiration() : returns();
  preview.onclick=async()=>{
    if(pending)return;
    feedback();
    try {
      const entry={request_key:key(),...controller.values()};
      edit.inert=true;pending=true;
      if(expiry)$('#expireFilters').inert=true;
      const data=await api(expiry?'/review':'/preview',null,entry);
      submission={...entry,confirmed:true,review_token:data.review_token};
      $('#reviewContent').innerHTML=controller.summary(data);
      if($('#passwordWrap'))$('#passwordWrap').hidden=!entry.transfer_id;
      edit.hidden=true;review.hidden=false;
      $('#reviewTitle').focus();
    } catch(error){feedback(error);}
    finally{edit.inert=false;pending=false;if(expiry)$('#expireFilters').inert=false;}
  };
  back.onclick=()=>{
    if(pending||uncertain)return;
    submission=null;feedback();
    if($('#returnPassword'))$('#returnPassword').value='';
    review.hidden=true;edit.hidden=false;preview.focus();
  };
  if(post)post.onclick=async()=>{
    if(!submission||pending)return;
    feedback();
    const password=$('#returnPassword');
    if(submission.transfer_id&&!password.value){feedback('Enter your password to confirm the linked return.');return;}
    pending=true;post.disabled=true;back.disabled=true;
    try {
      const data=await api(expiry?'/classify':'/confirm',null,{...submission,...(submission.transfer_id?{current_password:password.value}:{})});
      if(password)password.value='';
      location.assign(data.result.url);
    } catch(error) {
      uncertain=!error.safe;
      feedback(error.message+(uncertain?' The outcome is uncertain. Retry this same confirmation to check it.':''));
      pending=false;back.disabled=uncertain;post.disabled=false;
    }
  };

  function expiration(){
    const form=$('#expireFilters'), results=$('#expireStockRows'), pages=$('#stockPages'), state=$('#stockState');
    const shelf=$('#expireShelfLife'), error=$('#expireShelfError');
    function validLimit(){
      const raw=shelf.value.trim();
      // Keep the entered decimal intact even at the upper boundary.
      const [part, fraction='']=raw.split('.');
      const ok=!raw || (raw.length<=128 && /^(?:[0-9]+(?:\.[0-9]+)?|\.[0-9]+)$/.test(raw)
        && (Number(part)<100 || (Number(part)===100 && !/[1-9]/.test(fraction))));
      error.hidden=ok;
      error.textContent=ok?'':'Enter a number from 0 to 100 without a % sign.';
      shelf.setAttribute('aria-invalid', String(!ok));
      return ok;
    }
    shelf.addEventListener('input',()=>{if(!error.hidden)validLimit();});
    const selected=new Map();
    let page=1,version=0,filters={};
    function appliedCount(){
      form.dataset.appliedCount=String(Object.values(filters).filter(value=>value.trim()!=='').length);
      form.dispatchEvent(new Event('apex:positions-filtered'));
    }
    function count(){
      $('#stockCount').textContent=selected.size?`${selected.size} selected`:'';
      preview.disabled=!selected.size;
    }
    const fields=['Item Name','Batch','Available Qty','MFG','EXP','Warehouse / Location'];
    const base=r=>[`<strong>${esc(r.name)}</strong><small>${esc(r.code)}</small>`,
      `${esc(r.batch)}<small>${esc(r.ref)} · #${r.receipt}</small>`,`${r.available} ${esc(r.unit)}`,
      date(r.mfg),date(r.exp)+(Object.hasOwn(r, 'shelf_life') ?
        '<small class="expiry-days">'+(r.shelf_life==null?'—':esc(r.shelf_life)+'% remaining')+'</small>':''),`${esc(r.warehouse)} / ${esc(r.location)}`];
    async function search(requested){
      const own=++version;
      state.textContent='Checking available stock…';feedback();pages.hidden=true;results.replaceChildren();
      try{
        const data=await api('/positions',{...filters,page:requested});
        if(own!==version)return;
        page=data.page;appliedCount();
        state.textContent=data.total?`${data.total} available positions`:'No available stock matches these filters.';
        if(data.rows.length)results.innerHTML=table([...fields,'Select','Qty to Expire'],data.rows.map(r=>[...base(r),
          `<input type="checkbox" aria-label="Select position ${r.id}" id="choosePos${r.id}">`,
          `<input class="hr-amount" inputmode="numeric" maxlength="19" aria-label="Qty to expire at position ${r.id}" id="expireQty${r.id}" disabled>`]));
        for(const r of data.rows){
          const on=$('#choosePos'+r.id),qty=$('#expireQty'+r.id);
          const previous=selected.get(r.id);
          if(previous&&previous.snapshot!==r.snapshot){
            selected.delete(r.id);feedback(`${r.ref} · ${r.location} changed. Review and select this row again.`);
          }
          on.checked=selected.has(r.id);qty.disabled=!on.checked;qty.value=selected.get(r.id)?.quantity||'';
          on.onchange=()=>{
            qty.disabled=!on.checked;qty.value=on.checked?r.available:'';
            if(on.checked)selected.set(r.id,{...r,quantity:qty.value});else selected.delete(r.id);
            count();
          };
          qty.oninput=()=>{if(on.checked)selected.get(r.id).quantity=qty.value;};
        }
        count();pages.hidden=data.pages<=1;
        $('#pageLabel').textContent=`${page} / ${data.pages}`;
        $('#prevPage').disabled=page<=1;$('#nextPage').disabled=page>=data.pages;
      }catch(error){if(version===own){state.textContent='Search failed.';feedback(error);}}
    }
    form.onsubmit=e=>{
      e.preventDefault();
      if(pending||!review.hidden)return;
      if(!validLimit()){shelf.focus();return;}
      filters=Object.fromEntries(new FormData(form));
      selected.clear();count();search(1);
    };
    $('#clearExpire').onclick=()=>{
      version++;feedback();selected.clear();count();form.reset();filters={};validLimit();appliedCount();
      all('input',form).forEach(x=>{x.value='';x.dispatchEvent(new Event('change',{bubbles:true}));});
      state.textContent='Press Search to see available stock.';results.replaceChildren();pages.hidden=true;
    };
    $('#prevPage').onclick=()=>search(page-1);
    $('#nextPage').onclick=()=>search(page+1);
    return {
      values:()=>({lines:[...selected.values()].map(r=>{
        const quantity=whole(r.quantity,r.ref+' · '+r.location);
        if(BigInt(quantity)>BigInt(r.available))throw new Error(`${r.ref} · ${r.location} has only ${r.available} available.`);
        return {id:r.id,snapshot:r.snapshot,quantity};
      })}),
      summary:data=>table([...fields,'Qty to Expire','Available After'],data.lines.map(r=>[...base(r),
        `<strong>${r.quantity} ${esc(r.unit)}</strong>`,`${r.after} ${esc(r.unit)}`]))+
        '<p>These quantities will move to Pending to Clear. No physical stock will be removed.</p>'
    };
  }

  function returns(){
    const batches=$('#returnBatches'),add=$('#addBatch'),link=$('#linkAction'),ref=$('#linkRef');
    const today=root.dataset.today;
    let warehouses=[],transfer=null,lineID=0,locationID=0;
    const lookup=(kind,params)=>api('/lookup',{kind,...params});
    const fill=(target,rows,placeholder)=>{
      target.replaceChildren(new Option(placeholder,''),...rows.map(x=>new Option(x.label,x.id)));
    };
    function distribute(box){
      const entered=$('.returned',box).value;
      const rows=all('.hr-place',box);
      const sum=rows.reduce((n,r)=>n+(/^\d{1,19}$/.test($('.place-quantity',r).value)?BigInt($('.place-quantity',r).value):0n),0n);
      const label=$('.assigned',box);
      label.textContent=`${sum} / ${entered||'0'} ${ $('.unit',box).textContent } assigned`;
      label.classList.toggle('hr-warn',!!entered&&String(sum)!==entered);
    }
    function addPlace(box){
      const row=document.createElement('div');
      row.className='hr-place';row.id='returnLocation'+(++locationID);
      row.innerHTML=`<label>Warehouse<select class="wh" required></select></label>
        <label>Location<select class="place" required disabled><option value="">Choose warehouse first</option></select></label>
        <label>Qty<input class="place-quantity" maxlength="19" inputmode="numeric" required></label>
        <button class="btn btn-secondary remove-place" type="button">Remove</button>`;
      const wh=$('.wh',row),dest=$('.place',row);
      fill(wh,warehouses,'Select warehouse');
      let token=0;
      wh.onchange=async()=>{
        const v=++token;
        dest.disabled=true;fill(dest,[],wh.value?'Loading locations…':'Choose warehouse first');
        if(!wh.value)return;
        try {
          const {rows}=await lookup('locations',{warehouse_id:wh.value});
          if(token!==v||!row.isConnected)return;
          fill(dest,rows,rows.length?'Select location':'No eligible locations');dest.disabled=!rows.length;
        }catch(error){if(token===v){wh.value='';fill(dest,[],'Choose warehouse first');feedback(error);}}
      };
      const holders=$('.places',box);
      if(!holders.children.length)$('.place-quantity',row).value=$('.returned',box).value;
      holders.append(row);
      $('.remove-place',row).onclick=()=>{
        if(holders.children.length===1){feedback('Each batch needs at least one location.');return;}
        row.remove();distribute(box);
      };
      $('.place-quantity',row).oninput=()=>distribute(box);
      distribute(box);
    }
    function addBatch(){
      const box=document.createElement('article');
      box.id='returnBatch'+(++lineID);box.className='panel hr-batch';
      box.innerHTML=`<div class="er-heading"><strong>Batch <span class="ordinal"></span></strong>
        <button type="button" class="btn btn-secondary remove-line">Remove Batch</button></div>
        <div class="hr-entry">
        <div class="hr-product">${transfer?'':`<div class="er-actions"><label class="hr-grow">Item<input class="query" placeholder="Name or code" data-enter-managed="true"></label>
          <button type="button" class="btn btn-secondary find" data-enter-managed="true">Search</button></div>`}
          <label>${transfer?'Transfer line / original receipt':'Matching items'}<select required class="product"></select></label>
          <button type="button" class="btn btn-secondary more" hidden>More items</button>
        </div>
        <label>Batch<input class="batch" maxlength="128" required></label>
        <label>MFG<input type="date" class="mfg" required></label>
        <label>EXP<input type="date" class="exp" required></label>
        <label>Returned Qty <span class="unit"></span><input inputmode="numeric" class="returned" maxlength="19" required></label>
        <label class="hr-check"><span><input type="checkbox" class="expired"> Expired</span><small class="classification"></small></label></div>
        <div class="places"></div>
        <div class="er-actions"><button type="button" class="btn btn-secondary add-place">+ Add Location</button><strong class="assigned"></strong></div>`;
      batches.append(box);
      const item=$('.product',box),unit=$('.unit',box),exp=$('.exp',box),mfg=$('.mfg',box),
        batch=$('.batch',box),expired=$('.expired',box),qty=$('.returned',box);
      let candidates=[],personallyMarked=false;
      const classify=()=>{
        const past=!!exp.value&&exp.value<today;
        expired.checked=past||personallyMarked;expired.disabled=past;
        $('.classification',box).textContent=past?'Automatic · past EXP':expired.checked?'Manual · pending clearance':'Non-Expired';
      };
      expired.onchange=()=>{personallyMarked=expired.checked;classify();};
      exp.addEventListener('change',classify);exp.addEventListener('input',classify);classify();
      function picked(){
        const source=candidates.find(x=>x.id===item.value);
        unit.textContent=source?.unit||'';
        if(transfer){
          batch.value=source?.batch||'';mfg.value=source?.mfg_date||'';exp.value=source?.exp_date||'';
          personallyMarked=false;
          for(const node of [mfg,exp])node.dispatchEvent(new Event('change',{bubbles:true}));
        }
        distribute(box);
      }
      item.onchange=picked;
      if(transfer){
        candidates=transfer.sources.map(x=>({...x,id:x.receipt_id,label:`${x.label} · ${x.batch} · ${x.ref} (#${x.receipt_id}) · ${x.remaining} ${x.unit} returnable`}));
        fill(item,candidates,'Choose issued batch');
        for(const node of [batch,mfg,exp])node.disabled=true;
      }else{
        const query=$('.query',box),more=$('.more',box);
        let page=0,version=0;
        function reset(){
          ++version;candidates=[];more.hidden=true;page=0;
          fill(item,[],'Search to choose item');picked();
        }
        reset();query.oninput=reset;
        async function find(append){
          if(!append)reset();
          const v=++version;
          try{
            const data=await lookup('items',{q:query.value.trim(),page:page+1});
            if(v!==version||!box.isConnected)return;
            const selected=item.value;
            candidates=candidates.concat(data.rows);page++;
            fill(item,candidates,candidates.length?'Select item':'No eligible items found');
            if(selected)item.value=selected;
            else if(candidates.length===1)item.value=candidates[0].id;
            more.hidden=!data.more;picked();item.focus();
          }catch(error){if(v===version)feedback(error);}
        }
        $('.find',box).onclick=()=>find(false);more.onclick=()=>find(true);bindEnter(query,()=>find(false));
      }
      qty.oninput=()=>{
        const places=all('.place-quantity',box);
        if(places.length===1)places[0].value=qty.value;
        distribute(box);
      };
      $('.add-place',box).onclick=()=>addPlace(box);
      $('.remove-line',box).onclick=()=>{box.remove();renumber();};
      box.values=()=>{
        const selected=candidates.find(x=>x.id===item.value);
        if(!selected)throw new Error('Choose an item for each batch.');
        return {item_id:selected.item_id||selected.id,flavour_id:selected.flavour_id||'',receipt_id:selected.receipt_id||'',batch:batch.value,
          mfg_date:mfg.value,exp_date:exp.value,expired:expired.checked,received_qty:whole(qty.value,'returned stock'),
          allocations:all('.hr-place',box).map(r=>({location_id:$('.place',r).value,
            quantity:whole($('.place-quantity',r).value,'each location')}))};
      };
      addPlace(box);renumber();
    }
    function renumber(){
      all('.ordinal',batches).forEach((el,i)=>el.textContent=i+1);
      preview.disabled=!batches.children.length;
    }
    if(link){
      bindEnter(ref,()=>{if(!transfer)link.click();});
      link.onclick=async()=>{
        feedback();
        if(all('.hr-batch',batches).some(b=>['.product','.query','.batch','.mfg','.exp','.returned','.wh','.place-quantity']
           .some(k=>$(k,b)?.value))){
          feedback('Remove entered batches before changing the Transfer Out link.');return;
        }
        link.disabled=true;ref.disabled=true;edit.inert=true;
        try{
          const linked=transfer?null:(await lookup('transfer',{q:ref.value.trim()})).transfer;
          transfer=linked;ref.value=linked?.reference||'';
          link.textContent=linked?'Unlink':'Link Transfer Out';
          $('#linkInfo').textContent=linked?`${linked.destination} · ${date(linked.date)} · ${linked.sources.length} returnable receipts`:'Enter the exact reference to link a transfer.';
          if(linked&&!$('#returnHospital').value)$('#returnHospital').value=linked.destination;
          batches.replaceChildren();addBatch();
        }catch(error){feedback(error);}
        finally{link.disabled=false;ref.disabled=!!transfer;edit.inert=false;}
      };
    }
    async function init(){
      add.disabled=true;if(link)link.disabled=true;
      try{
        warehouses=(await lookup('warehouses')).rows;
        feedback();add.textContent='+ Add Batch';add.onclick=addBatch;
        if(link)link.disabled=false;
        addBatch();
      }catch(error){feedback(error);add.textContent='Retry warehouses';add.onclick=init;}
      finally{add.disabled=false;}
    }
    init();
    return {
      values:()=>{
        if(!transfer&&ref?.value.trim())throw new Error('Link the Transfer Out reference or clear it before review.');
        const invalid=all('input,select,textarea',edit).find(c=>!c.checkValidity());
        if(invalid){invalid.reportValidity();throw new Error('Complete the highlighted field before review.');}
        return {hospital:$('#returnHospital').value,area_id:$('#returnArea').value,return_date:$('#returnDate').value,
          reference:$('#returnRef').value,remarks:$('#returnNotes').value,transfer_id:transfer?.id||'',
          transfer_ref:transfer?.reference||'',lines:all('.hr-batch',batches).map(b=>b.values())};
      },
      summary:({review:r})=>{
        const rows=[],totals=new Map();
        for(const b of r.lines){
          totals.set(b.unit,(totals.get(b.unit)||0n)+BigInt(b.received_qty));
          for(const a of b.allocations)rows.push([`${esc(b.item_name)}<small>${esc(b.item_code)}</small>`,
            esc(b.batch),date(b.mfg_date),date(b.exp_date),
            b.classification==='NORMAL'?'Non-Expired':`Expired · ${b.classification==='AUTOMATIC'?'Automatic':'Manual'}`,
            `${esc(a.warehouse)} / ${esc(a.location)}`,`${a.quantity} ${esc(b.unit)}`]);
        }
        return `<p><strong>${esc(r.hospital)}</strong> · ${esc(r.area)} · ${date(r.return_date)}</p>
          <p>${[r.reference,r.transfer_ref,r.destination,r.remarks].filter(Boolean).map(esc).join(' · ')}</p>`+
          table(['Item','Batch','MFG','EXP','Classification','Warehouse / Location','Returned Qty'],rows)+
          `<p><strong>Total · ${[...totals].map(([u,q])=>q+' '+esc(u)).join(' · ')}</strong></p>
          <small>Expired lines go to Pending to Clear. Other lines enter normal inventory.</small>`;
      }
    };
  }
})();
