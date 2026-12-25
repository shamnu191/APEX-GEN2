(()=>{
  'use strict';
  if(window.ApexItemPickerCore){
    window.ApexReplacementSelectorCore=window.ApexItemPickerCore;
    return;
  }

  const WHOLE=/^\d+$/;
  const esc=value=>String(value??'').replace(/[&<>"']/g,char=>({'&':'&amp;','<':'&lt;','>':'&gt;','"':'&quot;',"'":'&#39;'}[char]));
  const fmt=value=>Number(value||0).toLocaleString('en-US');

  function parseWholeQuantity(raw){
    const value=String(raw??'').trim();
    if(value==='')return {kind:'blank',raw:'',value:null};
    if(!WHOLE.test(value))return {kind:'invalid',raw:value,value:null};
    const number=Number(value);
    if(!Number.isSafeInteger(number))return {kind:'invalid',raw:value,value:null};
    if(number===0)return {kind:'zero',raw:value,value:0};
    return {kind:'valid',raw:value,value:number};
  }

  function requiredQuantityMessage(inputs){
    const states=[...(inputs||[])].map(input=>parseWholeQuantity(input?.value));
    if(states.some(state=>state.kind==='invalid'))return 'Quantity must be a positive whole number.';
    if(states.some(state=>state.kind==='zero'))return 'Quantity must be greater than zero.';
    if(!states.some(state=>state.kind==='valid'))return 'Enter a quantity.';
    return '';
  }

  function bindStableQuantityInput(input,{onChange,onInvalid}={}){
    if(!input||input.dataset.apexStableQtyBound==='1')return;
    input.dataset.apexStableQtyBound='1';
    input.addEventListener('input',()=>{
      const state=parseWholeQuantity(input.value);
      input.classList.toggle('input-error',state.kind==='invalid'||state.kind==='zero');
      if((state.kind==='invalid'||state.kind==='zero')&&typeof onInvalid==='function')onInvalid(state);
      if(typeof onChange==='function')onChange(state,input);
    });
    input.addEventListener('wheel',event=>event.currentTarget.blur(),{passive:true});
  }

  function bindCommittedSupplierSelector({input,button=null,results,status,url,onSelect,onClear}={}){
    if(!input||!results||!url)return null;
    let selected=null;
    let controller=null;
    const setStatus=text=>{if(status)status.textContent=text||'';};
    const closeResults=()=>{controller?.abort();results.hidden=true;results.replaceChildren();};
    const clearSelection=({notify=true,commit=false}={})=>{
      const previous=selected;
      selected=null;
      input.dataset.supplierId='';
      if(notify&&previous&&typeof onClear==='function')onClear(previous,{commit});
    };
    const selectSupplier=(row,{notify=true}={})=>{
      const supplierId=Number(row?.supplier_id||0);
      if(!supplierId)return;
      const previous=selected;
      selected={id:supplierId,name:String(row.supplier_name||''),email:String(row.supplier_email||''),item_count:Number(row.item_count||0)};
      input.dataset.supplierId=String(supplierId);
      input.value=selected.name;
      closeResults();
      setStatus(`Selected ${selected.name}`);
      if(notify&&typeof onSelect==='function')onSelect(selected,previous);
    };
    const search=async()=>{
      const q=String(input.value||'').trim();
      if(!q){
        closeResults();
        clearSelection({commit:true});
        setStatus('All Suppliers');
        return;
      }
      if(controller)controller.abort();
      const request=controller=new AbortController();
      setStatus('Searching Suppliers…');
      results.hidden=false;
      results.innerHTML='<div class="replacement-search-loading"><span class="loading-ring"></span><span>Searching Suppliers…</span></div>';
      try{
        const target=new URL(url,document.baseURI);
        target.searchParams.set('q',q);
        const response=await fetch(target,{headers:{Accept:'application/json'},credentials:'same-origin',signal:request.signal});
        const data=await response.json().catch(()=>({}));
        if(request.signal.aborted||!input.isConnected)return;
        if(!response.ok||data.ok===false)throw new Error(data.message||data.error||`Supplier search failed (HTTP ${response.status}).`);
        results.replaceChildren();
        for(const row of data.results||[]){
          const option=document.createElement('button');
          option.type='button';
          option.className='transfer-filter-option replacement-supplier-option';
          option.innerHTML=`<strong>${esc(row.supplier_name||'')}</strong><small>${esc(row.supplier_email||'')}${Number(row.item_count||0)>0?` · ${Number(row.item_count).toLocaleString()} Item${Number(row.item_count)===1?'':'s'}`:''}</small>`;
          option.addEventListener('click',()=>selectSupplier(row,{notify:true}));
          results.appendChild(option);
        }
        if(!results.children.length)results.innerHTML='<div class="transfer-selector-empty compact"><strong>No matching Suppliers.</strong><span>Try a different committed search.</span></div>';
        results.hidden=false;
        setStatus(`${(data.results||[]).length} Supplier result${(data.results||[]).length===1?'':'s'}`);
      }catch(error){
        if(request.signal.aborted||error?.name==='AbortError')return;
        results.innerHTML=`<div class="transfer-selector-empty compact"><strong>Supplier search failed.</strong><span>${esc(error?.message||'Try again.')}</span></div>`;
        results.hidden=false;
        setStatus('Supplier search failed.');
      }
    };
    input.addEventListener('input',()=>{
      if(selected&&String(input.value||'').trim()!==selected.name)clearSelection({commit:false});
      closeResults();
      setStatus(selected?`Selected ${selected.name}`:'Press Enter to search');
    });
    input.addEventListener('keydown',event=>{
      if(event.key==='Escape'){event.preventDefault();closeResults();}
    });
    if(button)button.hidden=true;
    ApexEnter.bind(input,search);
    const anchor=input.closest('.transfer-filter-combobox')||input.closest('.supplier-lookup-anchor')||input.parentElement;
    anchor?.addEventListener('focusout',()=>{window.setTimeout(()=>{if(anchor&&!anchor.contains(document.activeElement))closeResults();},0);});
    setStatus('Press Enter to search');
    return {
      search,
      getSelected:()=>selected,
      clear:({notify=true}={})=>{clearSelection({notify,commit:true});input.value='';closeResults();setStatus('Press Enter to search');},
      select:selectSupplier,
    };
  }

  function itemTypeOptionsHtml(itemTypes,selectedId=0){
    const rows=Array.isArray(itemTypes)?itemTypes:[];
    return `<option value="">All Types</option>${rows.map(row=>{
      const id=Number(row?.id||0);
      if(!id)return '';
      const label=[row.code,row.name&&row.name!==row.code?row.name:''].filter(Boolean).join(' — ');
      return `<option value="${id}"${Number(selectedId)===id?' selected':''}>${esc(label||`Type ${id}`)}</option>`;
    }).join('')}`;
  }

  function initialItemSearchHtml({title='Search transferable inventory',body='Use Supplier, Item Type or Item Search to find eligible stock.'}={}){
    return `<div class="transfer-selector-empty compact apex-item-picker-initial"><strong>${esc(title)}</strong><span>${esc(body)}</span></div>`;
  }

  function hasCommittedItemCriteria({q='',supplierId=0,itemTypeId=0}={}){
    return Boolean(String(q||'').trim() || Number(supplierId||0)>0 || Number(itemTypeId||0)>0);
  }

  function setInitialItemSearchState({results,status,pager,prev,next,pageLabel,title='Search transferable inventory',body='Use Supplier, Item Type or Item Search to find eligible stock.'}={}){
    if(results){results.hidden=false;results.innerHTML=initialItemSearchHtml({title,body});}
    if(status)status.textContent='Press Enter to search';
    if(pager)pager.hidden=true;
    if(prev)prev.disabled=true;
    if(next)next.disabled=true;
    if(pageLabel)pageLabel.textContent='Page 1';
  }

  function renderItemPicker({attrs={},itemTypes=[],supplierPlaceholder='All Suppliers / Search Supplier',searchPlaceholder='Search Item or Code',contextActionHtml=''}={}){
    const a=name=>attrs[name]?` ${attrs[name]}`:'';
    return `<div class="apex-item-picker transfer-item-picker-shared" data-apex-item-picker>
      ${contextActionHtml?`<div class="apex-item-picker-context-action">${contextActionHtml}</div>`:''}
      <div class="apex-item-picker-row">
        <label class="apex-item-picker-field apex-item-picker-supplier"><span>Supplier</span><div class="supplier-lookup-anchor transfer-filter-combobox"><input type="search" autocomplete="off" placeholder="${esc(supplierPlaceholder)}"${a('supplier')}><div class="transfer-filter-options apex-item-picker-supplier-results" hidden${a('supplierResults')}></div></div></label>
        <label class="apex-item-picker-field apex-item-picker-type"><span>Item Type</span><select${a('itemType')}>${itemTypeOptionsHtml(itemTypes)}</select></label>
        <label class="apex-item-picker-field apex-item-picker-search"><span>Item Search</span><input type="search" autocomplete="off" placeholder="${esc(searchPlaceholder)}"${a('search')}></label>
        <div class="apex-item-picker-actions"><button type="button" class="btn btn-secondary apex-item-picker-search-submit" hidden${a('searchButton')}>Search</button><button type="button" class="btn btn-ghost apex-item-picker-clear"${a('clear')}>Clear Filters</button></div>
      </div>
      <div class="transfer-search-status"${a('status')}>Press Enter to search</div>
      <div class="transfer-column-scroll transfer-item-results apex-item-picker-results"${a('results')}>${initialItemSearchHtml()}</div>
      <div class="transfer-item-pager apex-item-picker-pager" hidden${a('pager')}><button class="btn btn-ghost" type="button" disabled${a('prev')}>Previous</button><span${a('pageLabel')}>Page 1</span><button class="btn btn-ghost" type="button" disabled${a('next')}>Next</button></div>
      ${attrs.selected?`<div class="apex-item-picker-selected" hidden${a('selected')}></div>`:''}
    </div>`;
  }

  function itemIdentifiers(item){
    if(!item || !('nupco_code' in item || 'nupco_shared_code' in item))return '';
    const shared='nupco_shared_code' in item ? `NUPCO ${esc(item.nupco_shared_code||'—')} · `:'';
    return shared+`Trade ${esc(item.nupco_code||'—')}`;
  }
  function itemResultHtml(item,{actionLabel='+'}={}){
    const code=esc(item?.item_code||'');
    const name=esc(item?.item_name||'');
    const type=esc(item?.item_type||'NA');
    const supplier=esc(item?.supplier_name||'');
    const hasAvailability=item?.available_qty!==undefined&&item?.available_qty!==null;
    const secondary=hasAvailability?`Available ${fmt(item.available_qty)} pcs · ${type}`:[supplier,type].filter(Boolean).join(' · ');
    return `<span class="transfer-threecol-item-copy apex-item-result-main"><strong>${name}${name&&code?' <span class="transfer-item-separator">·</span> ':''}<span class="mono">${code}</span></strong><em>${[itemIdentifiers(item),secondary].filter(Boolean).join(' · ')||'Eligible Item'}</em></span><span class="transfer-plus-action">${esc(actionLabel)}</span>`;
  }

  function compactItemSummaryHtml(item,{prefix=''}={}){
    if(!item)return '';
    const code=esc(item.item_code||'');
    const name=esc(item.item_name||'');
    const meta=[itemIdentifiers(item),esc(item.supplier_name||''),esc(item.item_type||'')].filter(Boolean).join(' · ');
    return `<div class="apex-item-compact-summary">${prefix?`<span>${esc(prefix)}</span>`:''}<strong><span class="mono">${code}</span>${code&&name?' — ':''}${name}</strong>${meta?`<small>${meta}</small>`:''}</div>`;
  }

  function pageCount(data={}){
    const total=Math.max(0,Number(data.total||0));
    const perPage=Math.max(1,Number(data.per_page||10));
    return Math.max(1,Math.ceil(total/perPage));
  }

  function applyPagination(data={}, {status,prev,next,pageLabel,pager,onPage,noun='Items',emptyText='No eligible items found.'}={}){
    const page=Math.max(1,Number(data.page||1));
    const total=Math.max(0,Number(data.total||0));
    if(prev)prev.disabled=!data.has_prev;
    if(next)next.disabled=!data.has_next;
    if(pageLabel)pageLabel.textContent=`Page ${page} of ${pageCount(data)}`;
    if(status)status.textContent=total?`Showing ${Number(data.start||0).toLocaleString()}–${Number(data.end||0).toLocaleString()} of ${total.toLocaleString()} ${noun}`:emptyText;
    if(pager&&onPage)window.ApexPagination.enhance(pager,{page,pages:pageCount(data),total,recordLabel:noun,label:false,onPageChange:onPage});
    return page;
  }

  const api={
    parseWholeQuantity,
    requiredQuantityMessage,
    bindStableQuantityInput,
    bindCommittedSupplierSelector,
    itemTypeOptionsHtml,
    initialItemSearchHtml,
    hasCommittedItemCriteria,
    setInitialItemSearchState,
    renderItemPicker,
    itemResultHtml,
    compactItemSummaryHtml,
    pageCount,
    applyPagination,
    escapeHtml:esc,
  };
  window.ApexItemPickerCore=api;
  window.ApexReplacementSelectorCore=api;
})();
