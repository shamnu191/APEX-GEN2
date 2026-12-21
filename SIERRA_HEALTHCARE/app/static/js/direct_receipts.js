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
      supplierPlaceholder:'All Suppliers / Search Supplier',
      searchPlaceholder:'Search Item or Code',
      attrs:{
        supplier:'id="directPickerSupplier"', supplierResults:'id="directPickerSupplierResults"',
        itemType:'id="directPickerItemType"', search:'id="directPickerSearch"',
        status:'id="directPickerStatus"', clear:'id="directPickerClear"', results:'id="directPickerResults"',
        prev:'id="directPickerPrev"', next:'id="directPickerNext"', pageLabel:'id="directPickerPageLabel"', pager:'id="directPickerPager"',
        selected:'id="directPickerSelected"',
      },
    });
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
    let selectedItem=Number(initialItem?.id||0)>0?initialItem:null;
    let page=1;

    const paintSelected=()=>{
      if(!selected) return;
      selected.hidden=!selectedItem;
      selected.innerHTML=selectedItem?core.compactItemSummaryHtml(selectedItem,{prefix:'Selected Item'}):'';
    };
    const clearItem=()=>{
      selectedItem=null;
      itemId.value='';
      paintSelected();
      refresh();
    };
    let supplierSelector=null;
    let applied=null, generation=0;
    const runSearch=async(requestedPage=1,submit=false)=>{
      const ticket=++generation;
      if(submit)applied={q:String(search.value||'').trim(),supplierId:String(supplierSelector?.getSelected()?.id||''),typeId:String(itemType.value||'')};
      if(!applied)return;
      page=Math.max(1,Number(requestedPage||1));
      const {q,supplierId,typeId}=applied;
      if(!q&&!supplierId&&!typeId){resetResultsToInitial();return;}
      status.textContent='Loading Items…';
      results.hidden=false;
      results.innerHTML=window.ApexModuleLoading?.localCard('Items',true).outerHTML || '<div class="transfer-selector-loading"><span class="loading-ring"></span><span>Loading Items…</span></div>';
      if(prev)prev.disabled=true;if(next)next.disabled=true;
      try{
        const target=new URL(form.dataset.itemLookupUrl,document.baseURI);
        target.searchParams.set('q',q);
        target.searchParams.set('page',String(page));
        if(supplierId) target.searchParams.set('supplier_id',String(supplierId));
        if(typeId) target.searchParams.set('item_type_id',String(typeId));
        const data=await fetchJson(target.toString());if(ticket!==generation)return;
        page=Math.max(1,Number(data.page||page));
        results.replaceChildren();
        for(const item of data.results||[]){
          const button=document.createElement('button');
          button.type='button';
          button.className='transfer-threecol-item apex-item-result';
          button.innerHTML=core.itemResultHtml(item,{actionLabel:'+'});
          button.addEventListener('click',()=>{
            selectedItem=item;
            itemId.value=String(item.id||item.item_id);
            results.hidden=true;
            paintSelected();
            status.textContent=`Selected ${item.item_code} — ${item.item_name}`;
            refresh();
          });
          results.appendChild(button);
        }
        if(!results.children.length)results.innerHTML='<div class="transfer-selector-empty compact"><strong>No eligible items found.</strong><span>Try changing Supplier, Item Type or search.</span></div>';
        core.applyPagination(data,{status,prev,next,pageLabel,pager:document.getElementById('directPickerPager'),onPage:target=>runSearch(target),noun:'Items',emptyText:'No eligible items found.'});
      }catch(error){if(ticket!==generation)return;
        results.innerHTML='<div class="transfer-selector-empty compact"><strong>Item search failed.</strong><span>Try again.</span></div>';
        results.hidden=false;
        status.textContent=error?.message||'Item search failed.';
        if(prev)prev.disabled=true;if(next)next.disabled=true;
      }
    };
    const resetResultsToInitial=()=>{generation++;applied=null;
      page=1;
      if(results){results.hidden=false;results.innerHTML=core.initialItemSearchHtml?core.initialItemSearchHtml():'<div class="transfer-selector-empty compact apex-item-picker-initial"><strong>Find an item</strong><span>Use Supplier, Item Type or Item Search, then press Enter.</span></div>';}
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
    else resetResultsToInitial();
  }

  [received,good,damage,missing,reason].forEach(el=>el?.addEventListener('input',refresh));
  [received,good,damage,missing].forEach(el=>el?.addEventListener('wheel',e=>e.currentTarget.blur(),{passive:true}));
  refresh();
})();
