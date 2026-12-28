/* Adapt the actual register and selected-record controls. Never own a second
 * copy of a business field. The mobile back action changes only pane visibility. */
(()=>{
  'use strict';
  if(window.ApexPocket)return;
  const start=()=>{
    const main=document.getElementById('apexMainContent');
    if(!main)return;
    const phone=()=>document.documentElement.dataset.apexLayout==='phone';
    const active=()=>window.ApexTabActivity?.active!==false && document.documentElement.dataset.apexLayout!=='desktop';
    const ar=(document.documentElement.lang==='ar'||document.documentElement.dir==='rtl');
    // Only the query and viewport travel with this APEX tab visit. Server
    // authorization and filters still run on each return to All requests.
    function adjustmentNavigation(panel){
      const register=panel.dataset.view==='register';
      const back=panel.querySelector('#sa-back-list'),all=panel.querySelector('a#sa-register');
      const bulk=panel.querySelector('#sa-bulk-back');
      const key='list-visit-stock-adjustment',store=window.ApexWorkspaceStorage?.session;
      const query=source=>{
        const data=new URLSearchParams(source),saved=new URLSearchParams();
        for(const k of ['q','status','page','action_required'])if(data.has(k))saved.set(k,data.get(k));
        return saved.toString();
      };
      const scroller=()=>panel.querySelector('#sa-register.wf-table')?.parentElement;
      let remembered;
      try{remembered=JSON.parse(store?.getItem(key)||'null')}catch{}
      const valid=remembered&&Date.now()-remembered.at<86400000;
      if(register){
        const params=query(location.search);
        if(valid&&remembered.restore&&remembered.params===params){
          let restored=false;
          const restore=()=>{
            if(restored||!active()||!main.clientHeight)return;
            restored=true;
            main.scrollTop=remembered.top;
            panel.scrollTop=remembered.inner;
            const t=scroller();
            if(t){t.scrollTop=remembered.list;t.scrollLeft=remembered.left}
            window.scrollTo(0,remembered.window);
            try{store.removeItem(key)}catch{}
          };
          const afterLayout=()=>requestAnimationFrame(()=>requestAnimationFrame(restore));
          window.addEventListener('apex:tab-activity',afterLayout);
          window.addEventListener('load',afterLayout,{once:true});
          afterLayout();
        }
        panel.addEventListener('click',e=>{
          if(!active()||!e.target.closest('#sa-new,table#sa-register a[href]')||e.ctrlKey||e.metaKey)return;
          const t=scroller();
          try{store.setItem(key,JSON.stringify({at:Date.now(),params,top:main.scrollTop,inner:panel.scrollTop,
            list:t?.scrollTop||0,left:t?.scrollLeft||0,window:window.scrollY}))}catch{}
        },true);
      }
      if(back&&all){
        const url=new URL(all.href);
        if(valid)url.search=query(remembered.params);
        else if(location.search.includes('action_required='))url.searchParams.set('action_required','stock_adjustment.approval');
        back.href=url.href;
        back.addEventListener('click',e=>{
          if(!active()||e.ctrlKey||e.metaKey||e.shiftKey)return;
          if(valid)try{store.setItem(key,JSON.stringify({...remembered,restore:true}))}catch{}
          // The shared navigation guard checks real edits, including reverted
          // fields. Use the same guard on platforms without Navigation API.
          if(window.ApexJumpNavigate){
            e.preventDefault();e.stopPropagation();
            window.ApexJumpNavigate(back.href,()=>active()&&back.isConnected);
          }
        });
      }
      if(bulk)bulk.addEventListener('click',()=>{
        const cancel=panel.querySelector('#sa-bulk-cancel');
        if(cancel&&!cancel.disabled)panel.querySelector('#sa-bulk').close();
      });
      const update=()=>{
        const mobile=['phone','tablet'].includes(document.documentElement.dataset.apexLayout);
        if(back)back.hidden=!mobile;
        if(bulk)bulk.hidden=!mobile;
      };
      window.addEventListener('apex:layout',update);update();
    }
    const adjustment=main.querySelector('#inventory-stock-adjustment');
    if(adjustment)adjustmentNavigation(adjustment);
    const splitSel='.aw-split,.ar-split,.iv-split,.wf-grid,.osh-list-layout';
    const masterSel='.aw-index,.ar-queue,.iv-index,.wf-queue-frame,.osh-queue,#dispatched-index,#ship-po-index';
    const cardSel='.ar-record,.aw-record,.iv-record,.wf-card,.sc-native-card,[aria-controls$="Preview"],[data-entry-key],[data-osh-preview],[data-delivery-note-id]';
    const states=new WeakMap(), tables=new Set(), sections=new Set();
    let focused,raised,scheduled=false,pending=false;
    const button=label=>{
      const n=document.createElement('button');n.type='button';n.textContent=label;
      n.dataset.enterManaged='true';return n
    };
    function closePane(split,pop=false) {
      const s=states.get(split);
      if(!s)return;
      split.classList.remove('am-record');
      focused=null;
      if(!pop&&history.state?.amPane===s.visit)history.back();
      const scroll=s.scroll??0;
      if(s.trigger?.isConnected)s.trigger.focus({preventScroll:true});
      main.scrollTop=scroll;
      requestAnimationFrame(()=>{if(!focused)main.scrollTop=scroll});
    }
    function show(split,el,recordHistory=true) {
      const s=states.get(split);
      if(!s||!phone())return;
      if(!split.classList.contains('am-record'))s.scroll=main.scrollTop;
      if(el)s.trigger=el;
      if(recordHistory && !history.state?.amPane && !split.closest('[data-invoice-detail-page=true]')){
        try{history.pushState({...history.state,amPane:s.visit},'',location.href)}catch{}
      }
      split.classList.add('am-record');
      focused=split;
      requestAnimationFrame(()=>{
        if(focused!==split||!split.isConnected||!phone())return;
        main.scrollTop+=split.getBoundingClientRect().top-main.getBoundingClientRect().top-6;
        if(el)s.back.focus({preventScroll:true});
      });
    }
    function register(split){
      const master=[...split.children].find(c=>c.matches(masterSel));
      if(!master)return;
      const detail=[...split.children].find(c=>c.matches('.aw-detail,.ar-detail,.iv-detail,.osh-preview,#icPreview,#asnPreview,#glPreview,#commitmentPreview,#dispatched-preview,#ship-po-preview,#entryListPreview,.entry-list-preview'));
      if(!detail)return;
      const previous=states.get(split);
      if(previous?.master===master && previous?.detail===detail&&previous.back.isConnected)return;
      master.classList.add('am-master');detail.classList.add('am-detail');split.classList.add('am-split');
      const back=previous?.back||button(ar?'العودة إلى القائمة':'Back to list');
      back.className='am-back';
      if(!previous)back.addEventListener('click',()=>closePane(split));
      if(!back.isConnected)split.insertBefore(back,master);
      const state={visit:previous?.visit||Math.random().toString(36).slice(2),back,master,detail,scroll:previous?.scroll||0,trigger:previous?.trigger};
      states.set(split,state);
      const q=new URLSearchParams(location.search);
      const direct=split.dataset.recordPreview && q.has(split.dataset.recordPreview)||
        ['po_id','selected_invoice','selected_delivery_note','selected','order_id','load_id','request_id','selected_id','selected_request','selected_item'].some(k=>q.has(k));
      if((!previous&&(direct||pending||split.closest('[data-invoice-detail-page=true]')))||focused===split){
        pending=false;show(split,null,false)
      }
    }
    function foldFilters(form){
      if(form.closest('details')||window.ApexModuleSections){
        if(form.dataset.amFilter){
          if(form.previousElementSibling?.matches('.am-launch-filters'))form.previousElementSibling.remove();
          form.classList.remove('am-folded');
          delete form.dataset.amFilter;
        }
        return;
      }
      if(form.dataset.amFilter || form.closest('dialog,.erp-modal,[hidden],.aw-disclosure,.iv-tool-panel,details')||
         form.method!=='get'||!form.querySelector('button[type=submit],input[type=submit]')||form.querySelectorAll('input:not([type=hidden]),select').length<2)return;
      const b=button(ar?'تصفية':'Filters');
      b.className='am-launch-filters';
      const flip=open=>{form.classList.toggle('am-folded',!open);b.setAttribute('aria-expanded',String(open));b.textContent=(ar?'تصفية':'Filters')+(open?'  −':'  +')};
      b.onclick=()=>flip(form.classList.contains('am-folded'));
      form.dataset.amFilter='1';
      form.before(b);flip(!!form.querySelector('[aria-invalid=true],.is-invalid'));
      form.addEventListener('invalid',()=>flip(true),true);
    }
    // Keep grid navigation, sort controls and complex financial matrices as
    // tables. On short registers each cell receives its real column caption.
    function labelRegister(t) {
      if(!t?.tHead||t.tHead.rows.length!==1||!t.tBodies.length||t.closest('dialog,.erp-modal,.am-adjustments,[hidden],[data-record-source],#warehouse3dStage,.apex-layout-editor')||
         !t.matches('.item-table,.master-table,.commercial-table,.ff-table,.supplier-table,.location-table,.warehouse-table,.users-table,.category-table,.hospital-table,.factory-table,.task-table,.issue-table,.entries-table,[data-layout-key^="operations.approval"],[data-layout-key^="factory.dispatch"],[data-layout-key^="warehouse.holdings"],[data-layout-key="inventory.pending_allocation"],[data-layout-key="inventory.summary"]')||
         t.matches('#salesPoItems,#invoiceStatusTable,.ar-table,.delivery-request-po-lines,[data-layout-key*="preview"],[data-layout-key*="import"],[data-layout-key*="booking"]'))return;
      const heads=[...t.tHead.rows[0].cells];
      if(heads.length<2||heads.length>12||t.rows.length>150||t.tHead.querySelector('input,button,select,a,[tabindex],[aria-sort],[colspan],[rowspan]')||t.tFoot||
         t.querySelector('tbody [rowspan],tbody [contenteditable],tbody td input:not([type=hidden],[type=checkbox],[type=radio])')){
        t.classList.remove('am-register');return;
      }
      const names=heads.map(h=>h.textContent.trim());
      if(names.some(n=>!n||n.length>66))return;
      const keyed=new Map(heads.map((h,i)=>[h.dataset.layoutColumn,names[i]]));
      for(const section of t.tBodies)for(const row of section.rows)for(const cell of row.cells){
        if(cell.colSpan!==1)continue;
        const key=cell.dataset.layoutColumn;
        const name=key&&keyed.get(key)||names[cell.cellIndex];
        if(!name)continue;
        cell.dataset.amCaption=name;
        if(/^(?:item|product|supplier|customer|raw material|hospital|facility)(?: name)?$|^(?:description|address|reason|subject|remarks|notes|actions?|options|details|permissions|assigned to)$/i.test(name) || cell.querySelector('button,a.btn'))cell.dataset.amSpan='full';
        if(/^(?:actions?|options)$/i.test(name))cell.dataset.amAction='';
      }
      t.classList.add('am-register');
    }
    function fitTable(t){
      if(window.ApexFolio?.visible && t.matches('#salesPoItems,#invoiceItems table,[data-layout-key^="inventory."]'))return;
      labelRegister(t);
      const parent=t.parentElement;
      if(!parent||t.closest('#apexMobileHome,[data-am-exempt],.sc-card')||parent.closest('table'))return;
      if(t.closest('#inventory-stock-adjustment') && t.matches('.wf-table') && t.tHead?.rows.length===1){
        const labels=[...t.tHead.rows[0].cells].map(c=>c.innerText.trim()||c.textContent.trim());
        for(const body of t.tBodies)for(const row of body.rows){
          for(const cell of row.cells)if(cell.colSpan===1)cell.dataset.amField=labels[cell.cellIndex]||'';
        }
        t.classList.add('am-adjustments');
      }
      // Keep the DOM hierarchy for modules delegating events or replacing rows.
      if(!parent.matches('form,fieldset,.wf-page,.panel,.aw-workspace,.ar-workspace,.iv-workspace,#apexMainContent,.ff-page')&&
         (parent.childElementCount===1||parent.matches('[class*=scroll],[class*=table],.aw-items,.iv-full'))){
        parent.classList.add('am-table-zone');
        if(!parent.hasAttribute('tabindex')){parent.tabIndex=0;parent.dataset.amTab='1'}
        if(t.tHead?.rows[0]?.cells.length>=5 && !t.querySelector('thead [colspan],tr>:first-child input:not([type=checkbox])') && !t.matches('[class*=layout],.data-table-customized')){
          t.classList.add('am-frozen');
        }
      }else t.classList.add('am-standalone-table');
    }
    // One filter form. The mobile rail calls the same GET submitter and
    // Clear command as the original register. Nested pickers keep their portals.
    function filterActions(panel,toggle){
      if(!panel||!phone())return;
      const form=panel.querySelector('form')||panel.closest('form');
      if(!form||form.method!=='get')return;
      const submit=form.querySelector('button[type=submit][data-enter-action],input[type=submit][data-enter-action]');
      const clear=document.getElementById(panel.id==='invoiceFiltersPanel'?'invoiceClearFilters':'apex-section-filters-clear');
      let actions=panel.querySelector('.am-filter-actions');
      if(!actions){actions=document.createElement('div');actions.className='am-filter-actions';panel.append(actions)}
      const close=button(ar?'إغلاق':'Close');
      close.onclick=()=>{
        if(panel.matches('details'))panel.open=false;
        else if(!panel.hidden)toggle.click();
        toggle.focus({preventScroll:true});
      };
      actions.replaceChildren(close);
      if(clear&&!clear.disabled&&!clear.hidden){
        const reset=button(ar?'مسح':'Clear');
        reset.onclick=()=>clear.click();
        actions.append(reset);
      }
      if(submit&&!submit.disabled){
        const apply=button(ar?'تطبيق':'Apply');
        apply.className='am-apply';
        apply.onclick=()=>{if(submit.isConnected&&!submit.disabled)form.requestSubmit(submit)};
        actions.append(apply);
      }
    }
    main.addEventListener('click',event=>{
      if(!phone())return;
      const toggle=event.target.closest('#apex-section-filters-toggle,#invoiceFiltersToggle');
      if(!toggle)return;
      requestAnimationFrame(()=>{
        const panel=document.getElementById(toggle.getAttribute('aria-controls'));
        if(!panel||!panel.getClientRects().length||panel.matches('details:not([open])'))return;
        filterActions(panel,toggle);
        panel.scrollTop=0;
      });
    });
    document.addEventListener('apex:results-updated',()=>{
      const open=main.querySelector('#apex-section-filters[open]:has(.am-filter-actions)');
      if(open)open.open=false;
    });
    const filterSel='form.gl-filters,form.osh-filters,form.wf-filters,form.filter-form,form.ff-filters,form.aw-filters,form.filters-form,form[data-register-form]';
    const all=splitSel+',table,'+filterSel;
    // The Life register reports physical stock. It has no Healthcare ATP column.
    // Read only the visible register's own fields and preserve customized queues.
    function lifePosition(card){
      if(!card||card.dataset.amStock)return;
      const rec=window.ApexSideCards?.registerRecord?.(card);
      if(!rec?.row?.hasAttribute('data-inventory-row')||!rec.fields?.life_qty)return;
      const panel=card.querySelector('.sc-asn-info');
      if(!panel||Array.from(panel.children,f=>f.dataset.cardField).join()!=='inventory_id,item,available')return;
      const stock=rec.row.dataset.stockUnit||'';
      const label=rec.val('inventory_id')||rec.fields.inventory_id?.node?.querySelector('.cell-secondary')?.textContent;
      const empty=panel.querySelector('[data-card-field=available]');
      if(!empty||empty.textContent.trim()!=='—')return;
      const make=(key,title,value,wide=false)=>{
        if(!value||value==='—')return;
        const field=document.createElement('span'),content=document.createElement('span');
        field.className='am-lot-readout';
        field.dataset.amLabel=title;
        if(wide)field.dataset.amWide='';
        field.dataset.cardKind=key;
        field.title=title+': '+value;
        content.textContent=value;
        field.append(content);panel.append(field);
      };
      const orig=panel.querySelector('[data-card-field=inventory_id]');
      if(!rec.val('inventory_id')&&label&&orig){
        orig.classList.add('am-lot-empty');
        make('reference',ar?'السجل':'Record',label.replace(/^Record\s+/,''));
      }
      empty.classList.add('am-lot-empty');
      make('text',ar?'التشغيلة':'Batch',rec.val('batch'));
      const qty=rec.val('life_qty');
      if(qty)make('number',ar?'الكمية':'Quantity',[qty,stock].filter(Boolean).join(' '));
      make('text',ar?'الموقع':'Location',rec.val('locations'),true);
      card.dataset.amStock='1';
    }

    function labelCards(root){
      if(!root.querySelector)return;
      for(const field of root.querySelectorAll('.sc-asn-field[title]:not([data-am-label])')){
        if(field.dataset.cardField==='available')lifePosition(field.closest('.sc-record'));
        const i=field.title.indexOf(': ');
        if(i>0){
          field.dataset.amLabel=field.title.slice(0,i);
          if(field.title.slice(i+2).length>22||/^(products?|item( name)?|subject|hospital|facility|supplier( name)?|remarks|customer|request details)$/i.test(field.dataset.amLabel))field.dataset.amWide='';
        }
      }
    }
    function compactActions(rail) {
      if(!rail||rail.querySelector('.am-more-tools')||!rail.querySelector(':scope > :is(#apex-section-filters-control,#invoiceFiltersToggle,#ff-filters-toggle)'))return;
      if(rail.children.length<=2)return;
      const more=button('•••');
      more.className='am-more-tools';
      more.id=rail.matches('.iv-tools-bar')?'apexInvoiceMoreActions':rail.closest('#ff')?'apexFactoryMoreActions':'apexRegisterMoreActions';
      if(document.getElementById(more.id))more.removeAttribute('id');
      more.setAttribute('aria-label',ar?'المزيد من الأدوات':'More page tools');
      more.setAttribute('aria-expanded','false');
      more.addEventListener('click',()=>{
        const open=rail.classList.toggle('am-more-open');
        more.setAttribute('aria-expanded',String(open));
      });
      rail.prepend(more);
    }

    const rails='.apex-section-controls,.iv-tools-bar';
    function collect(root){
      if(root.nodeType===1){
        if(root.matches(rails))compactActions(root);
        if(root===main||root.matches('.apex-section-strip,.iv-tools,.ar-workspace,.iv-workspace,.aurora-workspace'))root.querySelectorAll(rails).forEach(compactActions);
        if(root.parentElement?.matches(rails))compactActions(root.parentElement);
      }
      if(root.nodeType!==1)return;
      if(root.matches('svg,path,option,td,th,button,input,span,small,label')){
        if(root.matches('.sc-fields-viewport,.sc-record,.sc-asn-info'))labelCards(root);
        return;
      }
      labelCards(root);
      if(root.matches('tbody,tr')){const table=root.closest('table');if(table)tables.add(table)}
      if(root.matches('table'))tables.add(root);
      else if(root.matches(splitSel+','+filterSel))sections.add(root);
      for(const el of root.querySelectorAll(all)) (el.tagName==='TABLE'?tables:sections).add(el);
      if(root.parentElement?.matches(splitSel))sections.add(root.parentElement);
    }
    function flush(){
      scheduled=false;
      if(!active()){sections.clear();tables.clear();return}
      for(const el of sections)if(el.isConnected)el.tagName==='FORM'?foldFilters(el):register(el);
      for(const el of tables)if(el.isConnected)fitTable(el);
      sections.clear();tables.clear();
    }
    const observer=new MutationObserver(records=>{
      for(const change of records) for(const root of change.addedNodes)collect(root);
      if(!scheduled&&(sections.size||tables.size)){scheduled=true;queueMicrotask(flush)}
    });
    function refresh(){
      observer.disconnect();
      if(!active()){
        const desk=document.getElementById('apexTaskDesk');if(desk)delete desk.dataset.compact;
        main.querySelectorAll('[data-am-tab]').forEach(n=>{n.removeAttribute('tabindex');delete n.dataset.amTab});return
      }
      collect(main);flush();
      const desk=document.getElementById('apexTaskDesk');
      if(desk)desk.dataset.compact=document.documentElement.dataset.apexLayout;
      for(const tab of main.querySelectorAll('.master-tabs .master-tab.active,.iv-navigation [aria-current=page]')){
        const rail=tab.closest('.master-tabs,.iv-navigation');
        if(rail&&!rail.dataset.amPositioned&&rail.clientWidth){
          rail.dataset.amPositioned='true';
          rail.scrollLeft+=tab.getBoundingClientRect().left-rail.getBoundingClientRect().left-9;
        }
      }
      if(phone())for(const t of main.querySelectorAll('#apex-section-filters-toggle,#invoiceFiltersToggle')){
        const panel=document.getElementById(t.getAttribute('aria-controls'));
        if(panel&&!panel.hidden&&!panel.matches('details:not([open])'))filterActions(panel,t);
      }
      observer.observe(main,{childList:true,subtree:true});
      main.querySelectorAll('.am-split').forEach(split=>{
        if(!phone())return;
        const selected=split.querySelector('.am-master :is([aria-pressed=true],.is-selected,.iv-record.active)');
        if(selected&&selected===document.activeElement)show(split,selected,false);
      });
    }
    main.addEventListener('click',event=>{
      if(!phone()||!active()||event.button||event.altKey||event.ctrlKey||event.metaKey||event.shiftKey)return;
      const target=event.target;
      if(target.closest('input,select,textarea,label,[data-quick-action],.sc-quick-actions,.sc-actions,.am-back'))return;
      const card=target.closest(cardSel);
      if(!card||card.disabled||!card.closest(masterSel))return;
      if(target.closest('button,a')&&target.closest('button,a')!==card&&!target.closest('button,a').contains(card))return;
      const split=card.closest(splitSel);
      if(!split)return;
      if(!states.has(split))register(split);
      if(!states.has(split))return;
      // Open even for a second tap on the auto-selected row. Keep all native
      // click handlers (including the permission-aware record loaders) intact.
      queueMicrotask(()=>{
        if(split.isConnected)show(split,card,!card.matches('a[href]')||event.defaultPrevented);
        else {pending=true;collect(main);flush()}
      })
    },true);
    addEventListener('popstate',e=>{
      if(!active()||!phone())return;
      if(focused&&!e.state?.amPane)closePane(focused,true);
      else if(e.state?.amPane)for(const split of main.querySelectorAll('.am-split'))
        if(states.get(split)?.visit===e.state.amPane)show(split,null,false)
    });
    addEventListener('apex:layout',refresh);
    addEventListener('apex:tab-activity',e=>{if(e.detail.active)refresh();else observer.disconnect()});
    function field(){
      const node=document.activeElement;
      if(!active()||!node?.matches('input,textarea,select,[contenteditable=true]'))return;
      requestAnimationFrame(()=>{
        const rect=node.getBoundingClientRect();
        if(rect.bottom>innerHeight-90||rect.top<68)node.scrollIntoView({block:'center',inline:'nearest',behavior:'instant'});
      });
    }
    document.addEventListener('focusin',field);
    window.visualViewport?.addEventListener('resize',field);
    // Keep the original file input, limits, upload handler, record identity and
    // verification. Only a direct choice can ask the OS for the rear camera.
    const choosing=new WeakSet();
    function pickPhoto(event){
      const input=event.target;
      if(!active()||!input.matches?.('input[type=file]:is(.ds-file,[data-ev-file])')||
        input.disabled||choosing.has(input)||event.defaultPrevented||!navigator.maxTouchPoints)return;
      const allowed=input.accept.split(',').map(x=>x.trim().toLowerCase());
      const jpeg=allowed.includes('.jpeg')||allowed.includes('.jpg'),png=allowed.includes('.png');
      if((!jpeg&&!png)||typeof HTMLDialogElement==='undefined')return;
      event.preventDefault();
      const dialog=document.createElement('dialog');
      dialog.className='am-source';dialog.setAttribute('aria-label',ar?'المرفق':'Add attachment');
      const original=input.accept;
      function pick(label,kind){
        const opt=button(label);
        opt.onclick=()=>{
          dialog.close();
          if(!input.isConnected||input.disabled||kind==='cancel')return;
          if(kind==='camera'){input.accept='image/jpeg';input.setAttribute('capture','environment')}
          else if(kind==='gallery')input.accept=[jpeg&&'image/jpeg',png&&'image/png'].filter(Boolean).join(',');
          choosing.add(input);
          try{input.click()}finally{
            choosing.delete(input);
            input.accept=original;input.removeAttribute('capture');
          }
        };
        dialog.append(opt);
      }
      if(jpeg&&'capture' in input)pick(ar?'الكاميرا':'Camera','camera');
      pick(ar?'الصور':'Gallery','gallery');
      pick(ar?'اختيار ملف':'Choose File','file');
      pick(ar?'إلغاء':'Cancel','cancel');
      dialog.onclose=()=>dialog.remove();
      document.body.append(dialog);dialog.showModal();
    }
    document.addEventListener('click',pickPhoto,true);
    function connection(){
      if(!active()||navigator.onLine){raised?.remove();raised=null;return}
      if(raised)return;
      raised=button(ar?'غير متصل. تحقق من آخر عملية قبل إعادة المحاولة.':'Offline. Keep this page open and check the last save before retrying. ×');
      raised.className='am-disconnected';raised.setAttribute('role','status');raised.onclick=()=>raised.remove();document.body.append(raised);
    }
    // Avoid replacing an unsubmitted server form with the browser's network
    // error page. Do not attempt an automatic retry of any transaction.
    document.addEventListener('submit',e=>{
      if(!active()||navigator.onLine||e.defaultPrevented||e.target.method!=='post'||e.target.action.endsWith('/logout'))return;
      e.preventDefault();e.stopImmediatePropagation();if(!raised?.isConnected)raised=null;connection();
    },true);
    addEventListener('apex:tab-activity',e=>{if(e.detail.active)connection()});
    addEventListener('offline',connection);addEventListener('online',connection);addEventListener('apex:layout',connection);
    window.ApexPocket={open:node=>{const sp=node?.closest(splitSel);if(sp)show(sp,node)},refresh};
    refresh();connection();
  };
  if(document.readyState==='loading')document.addEventListener('DOMContentLoaded',start,{once:true});else start();
})();
