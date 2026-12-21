/* All record IDs stay strings. Search is committed with Enter. */
(() => {
  'use strict';
  const initialize = area => {
    const el = id => area.querySelector('#ff-'+CSS.escape(id));
    const text = (en, ar) => document.querySelector('#ff[dir="rtl"]') ? ar : en;
    const form = el('item-save');
    const describe = error => error.message || text('Unable to save. Try again.', 'تعذر الحفظ. حاول مجدداً.');
    async function json(url, options={}) {
      const response = await fetch(url, {...options, erpSkipLoading:true, headers:{'Accept':'application/json','X-Requested-With':'XMLHttpRequest'}});
      if(!(response.headers.get('content-type') || '').includes('application/json')) {
        throw new Error(text('Refresh this page and check access.', 'حدّث الصفحة وتحقق من الصلاحيات.'));
      }
      const data = await response.json();
      if(!response.ok) throw new Error(data.error || data.message || text('Check access.', 'تحقق من الصلاحيات.'));
      return data;
    }
    function dirty() {
      if(el('approve')) {
        el('approve').disabled = true;
        el('approve-message').textContent = text('Save or reload your edits before approving.', 'احفظ التغييرات أو أعد التحميل قبل الاعتماد.');
      }
    }
    function canonical(id){
      const entered=el('qty-'+id), select=el('unit-'+id), result=el('canonical-'+id);
      const qty=entered.value.trim(), factor=select.selectedOptions[0]?.dataset.factor;
      result.textContent='';
      entered.setCustomValidity('');
      if(!qty || !factor)return;
      // Keep all preview arithmetic in exact decimal integers. The server
      // independently reloads the current material and approved conversion.
      const scaled = v=>{
        if(!/^(?:[0-9]+(?:[.][0-9]*)?|[.][0-9]+)$/.test(v)||v.length>30)return null;
        const [integer,fraction='']=v.split('.');
        if(fraction.slice(9).replaceAll('0',''))return null;
        return BigInt((integer||'0')+fraction.slice(0,9).padEnd(9,'0'));
      };
      const left=scaled(qty), right=scaled(factor);
      if(!left || !right || left>=10n**22n || left*right%1000000000n || left*right/1000000000n>=10n**22n){
        const error=text('Check quantity and precision.','تحقق من الكمية وعدد المنازل العشرية.');
        entered.setCustomValidity(error);
        result.textContent=error;
        return;
      }
      if(select.value!==select.options[0].value || factor!=='1'){
        const digits=String(left*right/1000000000n).padStart(10,'0');
        result.textContent=(digits.slice(0,-9)+'.'+digits.slice(-9)).replace(/0+$/,'').replace(/[.]$/,'')+' '+select.dataset.stock;
      }
    }
    el('add-material')?.addEventListener('click',e=>{
      const panel=el('material-search');
      panel.hidden=!panel.hidden;
      e.currentTarget.setAttribute('aria-expanded',String(!panel.hidden));
      if(!panel.hidden)el('search-materials').focus();
    });
    function updateUnit(box) {
      const key=box.dataset.unitSelector;
      el('catalog-'+key).hidden=box.value!=='search';
      el('custom-wrapper-'+key).hidden=box.value!=='custom';
      const input=el('custom-'+key);
      input.disabled=box.value!=='custom';
      input.required=!input.disabled;
      box.setCustomValidity(box.value==='search'?text('Choose a catalog unit.','اختر وحدة من الدليل.'):'');
      if(!input.disabled) input.focus();
      if(box.value==='search')el('search-'+key).focus();
    }
    area.querySelectorAll('[data-unit-selector]').forEach(box=>{
      box.addEventListener('change',()=>updateUnit(box));
      updateUnit(box);
    });
    // Personal table widths use inline styles. Keep each cell's contents
    // together when phone screens switch the row to a two-column layout.
    function prepareRecipeRow(row) {
      for (const cell of row.cells) {
        const wrap=document.createElement('div');
        wrap.className='ff-bom-value';
        if(cell.querySelector('[data-qty]')) wrap.dataset.caption=text('Qty per piece','الكمية للقطعة');
        if(cell.querySelector('small[id^="ff-canonical-"]')) wrap.dataset.caption=text('UOM','الوحدة');
        wrap.append(...cell.childNodes);
        cell.append(wrap);
      }
    }
    for (const row of el('recipe')?.rows || []) prepareRecipeRow(row);
    function add(row) {
      if(el('entry-'+row.id)) {
        el('qty-'+row.id).focus();
        return;
      }
      const recipe = el('recipe');
      const tr = recipe.insertRow();
      tr.id = 'ff-entry-'+row.id;
      function input(name, type, value='') {
        const field = document.createElement('input');
        field.name = name;
        field.id = 'ff-'+name+(name==='material'?'-'+row.id:'');
        field.value = value;
        field.type = type;
        return field;
      }
      const code = tr.insertCell();
      code.textContent = row.code;
      code.append(input('material','hidden',row.id));
      const name=tr.insertCell();
      const label=document.createElement('bdi');
      label.textContent=row.label;
      name.append(label);
      const qty = input('qty-'+row.id,'text');
      qty.inputMode = 'decimal';
      qty.required = true;
      qty.maxLength=30;
      qty.dataset.qty=row.id;
      qty.className = 'ff-q';
      qty.setAttribute('aria-label',text('Quantity per piece','الكمية لكل قطعة'));
      tr.insertCell().append(qty);
      const unitCell = tr.insertCell();
      const select=document.createElement('select');
      select.id='ff-unit-'+row.id;
      select.name='unit-'+row.id;
      select.dataset.source=row.id;
      select.dataset.stock=row.unit;
      select.required=true;
      select.setAttribute('aria-label',text('Quantity unit','وحدة الكمية'));
      row.units.forEach(rate=>{
        const option=new Option(rate.unit,rate.id);
        option.dataset.factor=rate.factor;
        select.append(option);
      });
      const result=document.createElement('small');
      result.dir='auto';
      result.id='ff-canonical-'+row.id;
      result.className='ff-muted';
      unitCell.append(select,result);
      const remove = document.createElement('button');
      remove.id = 'ff-remove-'+row.id;
      remove.type = 'button';
      remove.className = 'ff-secondary';
      remove.dataset.remove = row.id;
      remove.textContent = text('Remove','حذف');
      tr.insertCell().append(remove);
      prepareRecipeRow(tr);
      el('empty-bom').hidden = true;
      qty.focus();
      dirty();
    }
    function choose(resource, row) {
      if(resource==='materials') add(row);
      else {
        const field=el('value-'+resource);
        if(field.dataset.unitSelector){
          if(!Array.from(field.options).some(opt=>opt.value===row.id)){
            field.add(new Option(row.label,row.id),1);
          }
          field.value=row.id;
          updateUnit(field);
        }else{
          field.value=row.id;
          el('label-'+resource).textContent = row.label;
        }
        if(form.contains(el('value-'+resource))) dirty();
      }
      el('results-'+resource).replaceChildren();
      el('search-'+resource).value = '';
    }
    area.querySelectorAll('[data-resource]').forEach(box => {
      const resource = box.dataset.resource;
      const search = el('search-'+resource);
      if(!search) return;
      const results = el('results-'+resource);
      const button = el('find-'+resource);
      let lookupVersion = 0;
      const run = async () => {
        const version = ++lookupVersion;
        results.replaceChildren(window.ApexModuleLoading?.localCard() || text('Searching…','جارٍ البحث…'));
        try {
          const data = await json(box.dataset.search+'?q='+encodeURIComponent(search.value.trim()));
          if(version !== lookupVersion || !box.isConnected) return;
          results.replaceChildren();
          data.results.forEach(row=>{
            const b = document.createElement('button');
            b.type='button';
            b.id='ff-'+resource+'-result-'+row.id;
            b.className = 'ff-secondary';
            b.textContent = row.code && row.unit ? row.code+' · '+row.label+' · '+row.unit : row.label;
            b.addEventListener('click',()=>choose(resource,row));
            results.append(b);
          });
          if(!data.results.length) results.textContent=text('No results. Check the exact code or name.', 'لا نتائج. تحقق من الرمز أو الاسم.');
          else if(data.more) results.append(text('Refine the search for more results.', 'حدد البحث لمزيد من النتائج.'));
        } catch(error) { if(version === lookupVersion) results.textContent=describe(error); }
      };
      button.hidden=true;
      search.placeholder=text('Press Enter to search','اضغط إدخال للبحث');
      search.addEventListener('input',()=>{++lookupVersion;results.replaceChildren();});
      window.ApexEnter.bind(search,run);
    });
    el('recipe')?.addEventListener('click',e=>{
      const id=e.target.dataset.remove;
      if(id) {
        el('entry-'+id).remove();
        el('empty-bom').hidden = el('recipe').rows.length > 0;
        dirty();
      }
    });
    form?.addEventListener('change',e=>{
      if(e.target.dataset.source)canonical(e.target.dataset.source);
      if(e.target.name)dirty();
    });
    form?.addEventListener('input',e=>{
      if(e.target.dataset.qty)canonical(e.target.dataset.qty);
      if(e.target.name)dirty();
    });
    form?.addEventListener('submit',e=>{
      for(const key of ['units','suppliers']) {
        const input=el('value-'+key);
        if(input && form.contains(input) && !input.value) {
          e.preventDefault();
          el('results-'+key).textContent=text('Select an option from the search results.', 'اختر من نتائج البحث.');
          el('search-'+key).focus();
          return;
        }
      }
      if(el('active')&&!el('active').checked) window.erpReviewSubmit(e,text('Deactivate ','إلغاء تنشيط ')+el('name').value+'?',text('Deactivate','إلغاء التنشيط'));
    });
    el('approve-bom')?.addEventListener('submit',e=>{
      if(el('approve').disabled){e.preventDefault();return;}
      window.erpReviewSubmit(e,e.currentTarget.querySelector('h3').textContent+'?\n'+el('approve-message').textContent);
    });
    const upload = el('master-upload');
    if(!upload) return;
    let token='', rows=[], page=1, size=10;
    const view=el('preview'), summary=el('import-summary'), confirm=el('file-confirm'), check=el('file-check');
    el('toggle-import').addEventListener('click', e=>{
      const wrapper=el('file-wrapper');
      wrapper.hidden=!wrapper.hidden;
      e.target.setAttribute('aria-expanded',String(!wrapper.hidden));
    });
    function permit(enabled){
      confirm.hidden = el('import-notes').hidden = !enabled;
      el('file-reason').required=enabled;
    }
    function reset(){
      token='';rows=[];page=1;
      view.hidden=true;
      permit(false);
      summary.textContent='';
    }
    function show(){
      const body=el('preview-rows');
      body.replaceChildren();
      const filtered = el('bad-only').checked ? rows.filter(r=>r.errors.length) : rows;
      const pages=Math.max(1,Math.ceil(filtered.length/size));
      page=Math.min(pages, Math.max(1,page));
      for (const r of filtered.slice((page-1)*size,page*size)) {
        const row=body.insertRow();
        row.id='ff-preview-'+(r.sheet==='BOM'?'bom':'item')+'-'+r.row;
        [r.sheet,r.row,r.values.join(' · '),r.operation].forEach(v=>row.insertCell().textContent=v);
        const status=row.insertCell();
        status.className = r.errors.length?'ff-error':r.warnings.length?'ff-warn':'ff-ok';
        const actions={Create:'إنشاء',Update:'تحديث',Classify:'تصنيف','Draft BOM':'مسودة قائمة المواد'};
        row.cells[3].textContent=text(r.operation,actions[r.operation]||r.operation);
        status.textContent=[...r.errors,...r.warnings].join(' · ')||text('Ready','جاهز');
      }
      el('file-page').textContent=page+' / '+pages;
      el('next').disabled=page===pages;
      el('prev').disabled=page===1;
    }
    el('master-file').addEventListener('change',reset);
    el('bad-only').addEventListener('change',()=>{page=1;show();});
    el('file-size').addEventListener('keydown',e=>{
      if(e.key==='Enter'){
        e.preventDefault();
        if(e.target.reportValidity()){
          size=Math.min(100,Math.max(1,Math.trunc(e.target.valueAsNumber)||10));page=1;show();
        }
      }
    });
    el('next').addEventListener('click',()=>{page++;show();});
    el('prev').addEventListener('click',()=>{page--;show();});
    check.formNoValidate=true;
    upload.addEventListener('submit',async e=>{
      e.preventDefault();
      const final = e.submitter===confirm && !!token;
      if(!el('master-file').reportValidity()) return;
      if(final&&!(await window.erpConfirm({title:"Apply Changes",message:text('Apply the reviewed raw material changes?', 'تطبيق تعديلات المواد الخام المراجعة؟'),confirmText:"Apply Changes"})))return;
      const data = new FormData(upload);
      if(final) data.set('preview', token);
      reset();
      summary.textContent=final?text('Importing…','جارٍ الاستيراد…'):text('Validating…','جارٍ التحقق…');
      check.disabled=confirm.disabled=el('master-file').disabled=true;
      try {
        const result = await json(upload.action, {method:'POST',body:data});
        if(final) {
          upload.reset();
          summary.textContent=result.message;
          document.dispatchEvent(new Event('ff:master-imported'));
        } else {
          rows=result.rows;
          token=result.preview;
          view.hidden=false;
          el('bad-only').checked=!!result.invalid;
          summary.textContent=rows.length+text(' rows · ', ' صف · ')+result.invalid+text(' with errors · ', ' بأخطاء · ')+result.warnings+text(' with warnings', ' بتحذيرات');
          permit(!!token);
          show();
        }
      } catch(error){ summary.textContent=describe(error); }
      finally { check.disabled=confirm.disabled=el('master-file').disabled=false; }
    });
  };
  initialize(document.getElementById('ff'));
  document.addEventListener('ff:master-loaded',event=>initialize(event.detail));
})();
