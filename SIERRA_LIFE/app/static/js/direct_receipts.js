(() => {
  'use strict';
  const form=document.getElementById('directReceiptForm');
  if(!form || !window.erpPhase4 || !(window.ApexItemPickerCore||window.ApexReplacementSelectorCore)) return;
  const {fetchJson}=window.erpPhase4;
  const core=window.ApexItemPickerCore||window.ApexReplacementSelectorCore;
  const itemId=document.getElementById('directItemId');
  const pickerHost=document.getElementById('directItemPicker');
  const received=document.getElementById('directReceivedQty'), good=document.getElementById('directGoodQty'), damage=document.getElementById('directDamageQty'), missing=document.getElementById('directMissingQty'), reason=document.getElementById('directDamageRemarks'), reasonWrap=document.getElementById('directDamageReasonWrap');
  const submit=document.getElementById('directReceiptSubmit'), message=document.getElementById('directPhysicalMessage'), remainingCard=document.getElementById('directRemainingCard');
  const whole=v=>/^\d+$/.test(String(v??'').trim())?Number(v):NaN;
  const optionalWhole=v=>String(v??'').trim()===''?0:whole(v);
  const fmt=v=>Number(v||0).toLocaleString('en-US');

  const by=id=>document.getElementById(id);
  const tr=(en,ar)=>form.dataset.rtl==='1'?ar:en;
  const raw=by('directRawFields'),ordinary=by('directStandardFields'),feedback=by('directRawMessage');
  const unit=by('directRawUnit'),warehouse=by('directRawWarehouse'),location=by('directRawLocation');
  const searchLoc=by('directRawSearch');
  const report=(text,error=false)=>{feedback.textContent=text;feedback.dataset.error=error?'1':'0'};
  const rawPager=by('directRawPager'),rawSize=by('directRawSize');
  let locationPage=1, locationRevision=0, locationTerm='',rawMode=false,locationSize=10;
  const clearLocation=()=>{
    locationRevision++;
    location.replaceChildren(new Option('—',''));
    rawPager.hidden=true;
  };
  const loadLocations=async (page=1)=>{
    const wh=warehouse.value;
    if(!wh || !rawMode)return;
    clearLocation();
    const version=locationRevision;
    const target=new URL(form.dataset.locationUrl,document.baseURI);
    const size=locationSize;
    for(const [key,value] of Object.entries({q:locationTerm,page,size,warehouse_id:wh}))
      target.searchParams.set(key,String(value));
    try{
      const data=await fetchJson(target.toString());
      if(version!==locationRevision)return;
      for(const row of data.results)location.add(new Option(row.ref+' · '+row.name,row.id));
      if(data.total===1)location.selectedIndex=1;
      rawPager.hidden=data.total<=10 && size===10;
      locationPage=data.page;
      by('directRawPage').textContent=String(data.page)+' / '+Math.max(1,Math.ceil(data.total/size));
      by('directRawPrev').disabled=data.page<=1;
      by('directRawNext').disabled=data.page*size>=data.total;
      report(data.total?'':tr('No physical locations match.','لا توجد مواقع مطابقة.'),!data.total);
    }catch(e){if(version===locationRevision)report(e.message,true);}
  };
  const findLocation=()=>{locationTerm=searchLoc.value.trim();loadLocations()};
  warehouse.addEventListener('change',()=>{clearLocation();searchLoc.value='';locationTerm='';});
  ApexEnter.bind(warehouse,findLocation);
  by('directRawFind').addEventListener('click',findLocation);
  ApexEnter.bind(searchLoc,findLocation);
  rawSize.addEventListener('keydown',e=>{if(e.key==='Enter'){e.preventDefault();locationSize=Math.min(100,Math.max(1,Math.floor(Number(rawSize.value)||10)));rawSize.value=String(locationSize);loadLocations()}});
  by('directRawPrev').addEventListener('click',()=>loadLocations(locationPage-1));
  by('directRawNext').addEventListener('click',()=>loadLocations(locationPage+1));
  const resetLot=()=>{
    for(const field of raw.querySelectorAll('input:not([type=hidden]),select')){
      if(field.type==='checkbox')field.checked=false;
      else if(field.tagName==='SELECT')field.selectedIndex=0;
      else field.value=field.defaultValue;
    }
    clearLocation();
  };
  function selectMode(item){
    rawMode=Array.isArray(item?.raw_units);
    raw.hidden=!rawMode;
    ordinary.hidden=rawMode||!item?.id;
    ordinary.disabled=ordinary.hidden;
    if(submit)submit.hidden=!item?.id;
    raw.disabled=!rawMode||raw.dataset.allowed!=='1';
    report('');
    resetLot();
    if(submit)submit.value=rawMode?tr('Record stock','تسجيل المخزون'):tr('Confirm Direct Receipt','تأكيد الاستلام المباشر');
    if(rawMode){
      unit.replaceChildren();
      for(const option of item.raw_units)unit.add(new Option(option.unit,option.id));
      if(raw.disabled)report(tr('Direct Inventory Entry edit access is required.','يلزم إذن تعديل إدخال المخزون المباشر.'),true);
      else if(!unit.options.length)report(tr('Check the material stock unit.','تحقق من وحدة المخزون.'),true);
    }
  }
  form.addEventListener('submit',async e=>{
    if(!rawMode)return;
    e.preventDefault();
    if(!submit||submit.disabled||form.dataset.posting==='1')return;
    const data=new FormData(form);
    form.dataset.posting='1';
    const outer=by('directReceiptFields');
    outer.disabled=true;
    try{
      const response=await fetch(form.action,{method:'POST',body:data,credentials:'same-origin',
          headers:{Accept:'application/json'},cache:'no-store'});
      if(response.status===403)throw new Error(tr('You do not have permission to record this stock.','ليس لديك إذن لتسجيل هذا المخزون.'));
      const result=await response.json().catch(()=>null);
      if(!result)throw new Error(tr('Posting could not be verified. Check Inventory history before retrying.','لم يتم تأكيد التسجيل. تحقق من سجل المخزون قبل المحاولة مرة أخرى.'));
      if(!response.ok||!result.ok)throw new Error(result.message||tr('Receipt failed.','تعذر تسجيل الاستلام.'));
      by('directRawKey').value=result.key;
      resetLot();
      report(result.reference+' · '+tr('Stock recorded','تم تسجيل المخزون'));
      window.dispatchEvent(new CustomEvent('apex:inventory-updated',{detail:{receiptId:String(result.inventory_id||''),itemId:String(itemId.value)}}));
    }catch(err){report(err.message,true);}
    finally{outer.disabled=false;delete form.dataset.posting;refresh();}
  });

  const refresh=()=>{
    if(rawMode){
      if(submit)submit.disabled=raw.disabled||!unit.options.length||!itemId.value;
      return;
    }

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
    if(submit) submit.disabled=!(qtyValid&&reasonValid&&itemValid);
    if(!Number.isFinite(r)||!Number.isFinite(g)||!Number.isFinite(d)||!Number.isFinite(m)) message.textContent='Expected/Received, Good, Damage and Missing quantities must be whole numbers.';
    else if(remaining!==0) message.textContent=`Expected / Received Quantity must equal Good Quantity + Damage Quantity + Missing Quantity. Remaining: ${fmt(remaining)}.`;
    else if(damaged&&!reason.value.trim()) message.textContent='Damage Reason is required when Damage Quantity is greater than 0.';
    else message.textContent='Physical quantities balance. Good Quantity moves to Pending Allocation; Damage and Missing remain separate history only.';
  };

  if(pickerHost){
    let itemTypes=[];
    let initialItem={};
    try{ itemTypes=JSON.parse(form.dataset.itemTypes||'[]'); }catch{ itemTypes=[]; }
    try{ initialItem=JSON.parse(pickerHost.dataset.selectedItem||'{}'); }catch{ initialItem={}; }
    pickerHost.innerHTML=core.renderItemPicker({
      itemTypes,
      supplierPlaceholder:tr('All Suppliers / Search Supplier','كل الموردين / البحث عن مورّد'),
      searchPlaceholder:tr('Search Item or Code','البحث بالاسم أو الرمز'),
      attrs:{
        searchButton:'id="directPickerSearchButton"', supplier:'id="directPickerSupplier"', supplierResults:'id="directPickerSupplierResults"',
        itemType:'id="directPickerItemType"', search:'id="directPickerSearch"',
        status:'id="directPickerStatus"', clear:'id="directPickerClear"', results:'id="directPickerResults"',
        prev:'id="directPickerPrev"', next:'id="directPickerNext"', pageLabel:'id="directPickerPageLabel"', pager:'id="directPickerPager"',
        selected:'id="directPickerSelected"',
      },
    });
    if(form.dataset.rtl==='1'){
      const set=(selector,value)=>{const el=pickerHost.querySelector(selector);if(el)el.textContent=value;};
      set('.apex-item-picker-supplier > span','المورّد');
      set('.apex-item-picker-type > span','نوع الصنف');
      set('.apex-item-picker-search > span','البحث عن صنف');
      set('#directPickerItemType option','كل الأنواع');
      set('#directPickerSearchButton','بحث');
      set('#directPickerClear','مسح عوامل التصفية');
    }
    const supplier=document.getElementById('directPickerSupplier');
    const supplierResults=document.getElementById('directPickerSupplierResults');
    const itemType=document.getElementById('directPickerItemType');
    const search=document.getElementById('directPickerSearch');
    const status=document.getElementById('directPickerStatus');
    const clear=document.getElementById('directPickerClear');
    const results=document.getElementById('directPickerResults');
    const prev=document.getElementById('directPickerPrev');
    const next=document.getElementById('directPickerNext');
    const pageLabel=document.getElementById('directPickerPageLabel');
    const selected=document.getElementById('directPickerSelected');
    const searchButton=pickerHost.querySelector('.apex-item-picker-search-submit');
    let selectedItem=initialItem?.id?initialItem:null;
    let searchVersion=0;
    let page=1,itemSize=10,applied=null,pendingSearch='';
    const pager=by('directPickerPager');
    const sizeLabel=document.createElement('label');
    sizeLabel.htmlFor='directPickerSize';
    sizeLabel.textContent=tr('Rows','صفوف');
    const sizeField=document.createElement('input');
    Object.assign(sizeField,{id:'directPickerSize',type:'number',min:'1',max:'100',value:'10'});
    sizeLabel.append(sizeField);
    sizeField.addEventListener('keydown',e=>{
      if(e.key!=='Enter')return;
      e.preventDefault();
      itemSize=Math.min(100,Math.max(1,Math.floor(Number(sizeField.value)||10)));
      sizeField.value=String(itemSize);
      runSearch(1);
    });

    const paintSelected=()=>{
      selectMode(selectedItem);
      if(!selected) return;
      selected.hidden=!selectedItem;
      selected.innerHTML=selectedItem?core.compactItemSummaryHtml(selectedItem,{prefix:tr('Selected Item','الصنف المحدد')}):'';
    };
    const clearItem=()=>{
      selectedItem=null;
      itemId.value='';
      paintSelected();
      refresh();
    };
    let supplierSelector=null;
    const runSearch=async(requestedPage=1,submit=false)=>{
      if(submit)applied={q:String(search.value||'').trim(),supplierId:String(supplierSelector?.getSelected()?.id||''),typeId:String(itemType.value||'')};
      if(!applied)return;
      page=Math.max(1,Number(requestedPage||1));
      const {q,supplierId,typeId}=applied;
      if(!q&&!supplierId&&!typeId){resetResultsToInitial();return;}
      const key=JSON.stringify([q,supplierId,typeId,page,itemSize]);
      if(pendingSearch===key)return;
      pendingSearch=key;
      const version=++searchVersion;
      pager.hidden=true;
      status.textContent=tr('Loading Items…','تحميل الأصناف…');
      results.hidden=false;
      results.innerHTML=window.ApexModuleLoading?.localCard('Items',true).outerHTML || '<div class="transfer-selector-loading"><span class="loading-ring"></span><span>Loading Items…</span></div>';
      if(prev)prev.disabled=true;if(next)next.disabled=true;
      try{
        const target=new URL(form.dataset.itemLookupUrl,document.baseURI);
        target.searchParams.set('q',q);
        target.searchParams.set('page',String(page));
        target.searchParams.set('size',String(itemSize));
        if(supplierId) target.searchParams.set('supplier_id',String(supplierId));
        if(typeId) target.searchParams.set('item_type_id',String(typeId));
        const data=await fetchJson(target.toString());
        if(searchVersion!==version)return;
        page=Math.max(1,Number(data.page||page));
        results.replaceChildren();
        for(const item of data.results||[]){
          const button=document.createElement('button');
          button.type='button';button.id='directPickerItem-'+item.id;
          button.className='transfer-threecol-item apex-item-result';
          button.innerHTML=core.itemResultHtml(item,{actionLabel:'+'});
          button.addEventListener('click',()=>{
            selectedItem=item;searchVersion++;
            itemId.value=String(item.id||item.item_id);
            results.hidden=true;by('directPickerPager').hidden=true;
            paintSelected();
            status.textContent='';
            refresh();
          });
          results.appendChild(button);
        }
        if(!results.children.length)results.innerHTML='<div class="transfer-selector-empty compact"><strong>No eligible items found.</strong><span>Try changing Supplier, Item Type or search.</span></div>';
        core.applyPagination(data,{status,prev,next,pageLabel,pager,onPage:target=>runSearch(target),noun:'Items',emptyText:'No eligible items found.'});
        pager.append(sizeLabel);
        pager.hidden=!data.total;
        pager.querySelectorAll('button[data-page-boundary],button[data-page-number]').forEach(b=>b.id='directPickerPage-'+(b.dataset.pageBoundary||b.dataset.pageNumber));
      }catch(error){
        if(searchVersion!==version)return;
        results.innerHTML='<div class="transfer-selector-empty compact"><strong>Item search failed.</strong><span>Try again.</span></div>';
        results.hidden=false;
        status.textContent=error?.message||'Item search failed.';
        if(prev)prev.disabled=true;if(next)next.disabled=true;
      }finally{if(version===searchVersion)pendingSearch='';}
    };
    const resetResultsToInitial=()=>{
      searchVersion++;pendingSearch='';applied=null;
      page=1;
      if(results){results.hidden=true;results.replaceChildren();}
      if(status)status.textContent='Use the filters or search above to find an item.';
      if(prev)prev.disabled=true;if(next)next.disabled=true;
      const pager=document.getElementById('directPickerPager');if(pager)pager.hidden=true;
      if(pageLabel)pageLabel.textContent='';
    };
    supplierSelector=core.bindCommittedSupplierSelector({
      input:supplier,
      results:supplierResults,
      url:form.dataset.supplierLookupUrl,
      onSelect:()=>{clearItem();resetResultsToInitial();if(status)status.textContent='Supplier selected. Press Enter to load matching Items.';},
      onClear:()=>{clearItem();resetResultsToInitial();},
    });
    search.addEventListener('input',()=>{status.textContent='Press Enter to apply Item search.';});
    search.addEventListener('keydown',event=>{if(event.key==='Enter'){event.preventDefault();runSearch(1,true);}else if(event.key==='Escape'){results.hidden=true;}});
    searchButton?.addEventListener('click',()=>runSearch(1,true));
    ApexEnter.bind(itemType,()=>runSearch(1,true));itemType.addEventListener('change',()=>{clearItem();resetResultsToInitial();if(status)status.textContent=itemType.value?'Item Type selected. Press Enter to load matching Items.':'Use the filters or search above to find an item.';});
    clear.addEventListener('click',()=>{
      supplierSelector?.clear({notify:false});
      itemType.value='';
      search.value='';
      clearItem();
      resetResultsToInitial();
    });
    prev?.addEventListener('click',()=>{if(page>1)runSearch(page-1);});
    next?.addEventListener('click',()=>runSearch(page+1));
    if(selectedItem){itemId.value=String(selectedItem.id||selectedItem.item_id);paintSelected();}
    else {resetResultsToInitial();paintSelected();}
  }

  [received,good,damage,missing,reason].forEach(el=>el?.addEventListener('input',refresh));
  [received,good,damage,missing].forEach(el=>el?.addEventListener('wheel',e=>e.currentTarget.blur(),{passive:true}));
  refresh();
})();
