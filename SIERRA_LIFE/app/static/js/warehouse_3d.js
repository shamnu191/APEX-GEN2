/* APEX Gen2 operational 3D warehouse — live rack/location selection with stock details only. */
(() => {
  'use strict';

  const root = document.getElementById('warehouseMapApp');
  if (!root) return;
  // The viewer owns its loading/error state; keep the page navigation usable
  // when WebGL or its rendering library is unavailable.
  const initialLoading = window.ApexModuleLoading?.begin({key:'warehouse-map',label:'3D Warehouse Map',host:root,essential:true,retry:()=>location.reload()});
  const viewerDeadline = setTimeout(() => fail('The 3D viewer did not finish loading. Check the connection and retry.'), 45000);

  const stage = document.getElementById('warehouse3dStage');
  const loading = document.getElementById('warehouseMapLoading');
  const fallback = document.getElementById('warehouseMapFallback');
  const fallbackText = document.getElementById('warehouseMapFallbackText');
  const hoverChip = document.getElementById('warehouseHoverChip');
  const selectedCode = document.getElementById('warehouseSelectedCode');
  const selectedStatus = document.getElementById('warehouseSelectedStatus');
  const selectedLocation = document.getElementById('warehouseSelectedLocation');
  const selectedRef = document.getElementById('warehouseSelectedRef');
  const selectedQty = document.getElementById('warehouseSelectedQty');
  const stockPanel = document.getElementById('warehouseStockPanel');
  const stockRows = document.getElementById('warehouseStockRows');
  const stockEmpty = document.getElementById('warehouseStockEmpty');
  const stockSummary = document.getElementById('warehouseStockSummary');
  const stockPagination = document.getElementById('warehouseStockPagination');
  const stockPrev = document.getElementById('warehouseStockPrev');
  const stockNext = document.getElementById('warehouseStockNext');
  const stockPage = document.getElementById('warehouseStockPage');
  const batchRows=document.getElementById('warehouseBatchRows'),batchWrap=document.getElementById('warehouseBatchTableWrap'),batchHint=document.getElementById('warehouseBatchHint'),batchSummary=document.getElementById('warehouseBatchSummary'),batchItem=document.getElementById('warehouseBatchItem'),batchTotal=document.getElementById('warehouseBatchTotal');
  const batchPagination=document.getElementById('warehouseBatchPagination'),batchPage=document.getElementById('warehouseBatchPage'),batchPrev=document.getElementById('warehouseBatchPrev'),batchNext=document.getElementById('warehouseBatchNext');
  const relocateAction = document.getElementById('warehouseRelocateAction');
  const relocateSelectedText = document.getElementById('warehouseRelocateSelectedText');
  const relocateEligibility = document.getElementById('warehouseRelocateEligibility');
  const relocateButton = document.getElementById('warehouseRelocateButton');
  const relocationModeBar = document.getElementById('warehouseRelocationMode');
  const relocationModeText = document.getElementById('warehouseRelocationModeText');
  const relocationLocationInput = document.getElementById('warehouseRelocationLocationInput');
  const relocationLocationFind = document.getElementById('warehouseRelocationLocationFind');
  const relocationLocationResults = document.getElementById('warehouseRelocationLocationResults');
  const relocationSelectedDestination = document.getElementById('warehouseRelocationSelectedDestination');
  const relocationContinue = document.getElementById('warehouseRelocationContinue');
  const cancelRelocationButton = document.getElementById('warehouseCancelRelocation');
  const relocationModal = document.getElementById('warehouseRelocationModal');
  const relocationError = document.getElementById('warehouseRelocationError');
  const relocationItem = document.getElementById('warehouseRelocationItem');
  const relocationBatch = document.getElementById('warehouseRelocationBatch');
  const relocationQty = document.getElementById('warehouseRelocationQty');
  const relocationQuantity = window.ApexRelocationQuantity?.bind({
    input: relocationQty,
    physical: document.getElementById('warehouseRelocationPhysicalQty'),
    remaining: document.getElementById('warehouseRelocationRemainingQty'),
  });
  const relocationFrom = document.getElementById('warehouseRelocationFrom');
  const relocationTo = document.getElementById('warehouseRelocationTo');
  const relocationReason = document.getElementById('warehouseRelocationReason');
  const confirmRelocationButton = document.getElementById('warehouseConfirmRelocation');
  const searchInput = document.getElementById('warehouseStockSearch');
  const searchButton = document.getElementById('warehouseSearchButton');
  const searchClear = document.getElementById('warehouseSearchClear');
  const searchState = document.getElementById('warehouseSearchState');
  const searchCount = document.getElementById('warehouseSearchCount');
  const searchPosition = document.getElementById('warehouseSearchPosition');
  const searchPrev = document.getElementById('warehouseSearchPrev');
  const searchNext = document.getElementById('warehouseSearchNext');
  const searchMessage = document.getElementById('warehouseSearchMessage');
  const lightsToggle = document.querySelector('[data-warehouse-lights-toggle]');
  const peopleToggle = document.querySelector('[data-warehouse-people-toggle]');
  const fullViewButton = document.querySelector('[data-warehouse-full-view]');
  const fullViewLabel = fullViewButton?.querySelector('[data-full-view-label]') || null;

  // One page-level viewport controller keeps the same live scene, selection and
  // renderer. Native fullscreen is optional; the viewport layout also works when
  // browser fullscreen is unavailable or declined.
  const fullViewHost = document.getElementById('apexErpContainer') || root;
  let fullViewActive = false, nativeFullView = false, fullViewRequestPending = false, nativeExitPending = false;
  let fullViewPlaceholder = null, fullViewDialogPlaceholder = null, fullViewScroll = null;
  function applyFullViewShell(enabled) {
    if (fullViewActive === enabled) return;
    const main = document.getElementById('apexMainContent');
    const inspector = root.querySelector('.warehouse-map-inspector');
    const inspectorScroll = inspector?.scrollTop || 0;
    const focused = document.activeElement;
    if (enabled) {
      fullViewScroll = {top:main?.scrollTop || 0, left:main?.scrollLeft || 0};
      if (fullViewHost !== root && root.parentElement !== fullViewHost) {
        fullViewPlaceholder = document.createComment('warehouse-full-view-origin');
        root.before(fullViewPlaceholder);
        fullViewHost.append(root);
      }
      // Relocation remains the existing authorized action in either mode. Its
      // dialog must stay within the native fullscreen subtree when opened.
      if (relocationModal && !root.contains(relocationModal)) {
        fullViewDialogPlaceholder = document.createComment('warehouse-relocation-origin');
        relocationModal.before(fullViewDialogPlaceholder);
        root.append(relocationModal);
      }
    } else {
      fullViewDialogPlaceholder?.replaceWith(relocationModal);
      fullViewDialogPlaceholder = null;
      fullViewPlaceholder?.replaceWith(root);
      fullViewPlaceholder = null;
    }
    fullViewActive = enabled;
    document.body.classList.toggle('warehouse-3d-fullview', enabled);
    root.classList.toggle('is-full-view', enabled);
    if (enabled) fullViewHost.dataset.erpFullView = 'true';
    else delete fullViewHost.dataset.erpFullView;
    fullViewButton?.setAttribute('aria-pressed', String(enabled));
    fullViewButton?.classList.toggle('is-active', enabled);
    const label = enabled ? 'Exit Full View' : 'Full View';
    if (fullViewButton) {
      fullViewButton.title = label;
      fullViewButton.setAttribute('aria-label', label);
    }
    if (fullViewLabel) fullViewLabel.textContent = label;
    if (!enabled && main && fullViewScroll) {
      main.scrollTop = fullViewScroll.top;
      main.scrollLeft = fullViewScroll.left;
      fullViewScroll = null;
    }
    if (inspector) inspector.scrollTop = inspectorScroll;
    if (focused && (root.contains(focused) || relocationModal?.contains(focused))) {
      focused.focus?.({preventScroll:true});
    }
    root.dispatchEvent(new Event('apex:warehouse-viewport-change'));
  }
  function exitNativeFullView() {
    if (nativeExitPending || document.fullscreenElement !== fullViewHost || !document.exitFullscreen) return;
    nativeExitPending = true;
    try {
      Promise.resolve(document.exitFullscreen()).catch(() => { nativeExitPending = false; });
    } catch (_) { nativeExitPending = false; }
  }
  function setFullView(enabled) {
    applyFullViewShell(Boolean(enabled));
    if (enabled && !compact() && !document.fullscreenElement && !fullViewRequestPending && !nativeExitPending && fullViewHost.requestFullscreen) {
      fullViewRequestPending = true;
      try {
        Promise.resolve(fullViewHost.requestFullscreen()).catch(() => {
          // The same immersive viewport remains available without native mode.
        }).finally(() => { fullViewRequestPending = false; });
      } catch (_) { fullViewRequestPending = false; }
    } else if (!enabled && document.fullscreenElement === fullViewHost) {
      exitNativeFullView();
    }
  }
  fullViewButton?.addEventListener('click', () => setFullView(!fullViewActive));
  document.addEventListener('fullscreenchange', () => {
    if (document.fullscreenElement === fullViewHost) {
      nativeFullView = true;
      // A fast second click may have exited the viewport while the browser's
      // initial request was pending. Complete that requested exit as well.
      if (!fullViewActive) exitNativeFullView();
    } else if (nativeFullView || nativeExitPending) {
      const requestedExit = nativeExitPending;
      nativeFullView = false;
      nativeExitPending = false;
      // Native controls close the viewport. A pending exit initiated by our
      // button must not override a subsequent click to re-enter Full View;
      // that newest intent remains in the usable viewport fallback.
      if (!requestedExit) applyFullViewShell(false);
    }
    root.dispatchEvent(new Event('apex:warehouse-viewport-change'));
  });
  document.addEventListener('keydown', event => {
    if (event.key !== 'Escape' || !fullViewActive || event.defaultPrevented) return;
    if (relocationModal?.classList.contains('open') || document.getElementById('warehouseAreaDialog')?.open) return;
    // Handle Full View before the normal viewer's Escape-to-clear-selection
    // behavior, so returning to ERP retains the current shelf and camera.
    event.preventDefault();
    event.stopImmediatePropagation();
    setFullView(false);
  }, true);
  window.addEventListener('pagehide', () => applyFullViewShell(false));
  const WAREHOUSE_LIGHTS_SESSION_KEY = 'erpWarehouseLightsV1';
  const WAREHOUSE_PEOPLE_SESSION_KEY = 'erpWarehousePeopleV1';
  const readSessionToggle = (key, fallback = true) => {
    try {
      const value = window.ApexWorkspaceStorage.session.getItem(key);
      return value == null ? fallback : value === '1';
    } catch (_) {
      return fallback;
    }
  };
  const writeSessionToggle = (key, enabled) => {
    try { window.ApexWorkspaceStorage.session.setItem(key, enabled ? '1' : '0'); } catch (_) {}
  };
  const layoutUrl = root.dataset.layoutUrl || '';
  const searchUrl = root.dataset.searchUrl || '';
  const stockUrlTemplate = root.dataset.stockUrlTemplate || '';
  const relocateUrl = root.dataset.relocateUrl || '';
  const relocationLocationLookupUrl = root.dataset.relocationLocationLookupUrl || '';
  const relocationDestinationsUrl = root.dataset.relocationDestinationsUrl || '';
  const canRelocate = root.dataset.canRelocate === '1';
  const csrfToken = document.querySelector('meta[name="csrf-token"]')?.content || '';
  const withQuery = (url, params) => `${url}${url.includes('?') ? '&' : '?'}${params}`;

  const escapeHtml = value => String(value ?? '').replace(/[&<>'"]/g, ch => ({
    '&':'&amp;', '<':'&lt;', '>':'&gt;', "'":'&#39;', '"':'&quot;'
  }[ch]));
  const qty = value => {
    const text=String(value??'0');
    if(!/^-?[0-9]+(?:[.][0-9]+)?$/.test(text))return '—';
    const [whole,part='']=text.split('.');
    const digits=part.replace(/0+$/,'');
    return BigInt(whole).toLocaleString('en-US')+(digits?'.'+digits:'');
  };
  const stockLabel = data => data.mixed_units ? 'Mixed units' : qty(data.total_qty)+' '+(data.stock_uom||'pcs');

  // Reuse the real command nodes so visibility, permissions, pressed states and
  // workspace-specific camera controls stay in sync across viewport changes.
  const compact = () => ['phone','tablet'].includes(document.documentElement.dataset.apexLayout);
  const wh = id => document.getElementById('warehouse'+id);
  const inspector = root.querySelector('.warehouse-map-inspector');
  const sheet = wh('TouchDetails'), tools = wh('TouchMenu'), toolContents = wh('TouchControls');
  const searchPrompt = searchInput.placeholder;
  const mini = wh('MiniMapWrap'), miniToggle = wh('MiniMapToggle');
  const mainContent = document.getElementById('apexMainContent');
  const fullOrigin = document.createComment('Full view control');
  fullViewButton.before(fullOrigin);
  function sheetState(open) {
    root.classList.toggle('wh-inspect',open);
    sheet.setAttribute('aria-expanded',String(open));
    sheet.querySelector('b').textContent = open ? 'Collapse' : 'Details';
    inspector.scrollTop = 0;
  }
  function touchSummary() {
    const location = selectedCode.textContent.trim();
    wh('TouchCode').textContent = location && location !== '—' ? location : 'Tap a shelf';
    wh('TouchBalance').textContent = location && location !== '—' ?
      selectedQty.textContent+' · '+selectedStatus.textContent : 'Drag to rotate · Pinch to zoom';
  }
  const summaryObserver = new MutationObserver(touchSummary);
  [selectedCode,selectedQty,selectedStatus].forEach(el=>summaryObserver.observe(el,{childList:true,characterData:true,subtree:true}));
  sheet.addEventListener('click',()=>sheetState(!root.classList.contains('wh-inspect')));
  root.addEventListener('apex:warehouse-changing',()=>{sheetState(false);setGraphicFallback(false);});
  let compactActive;
  function fitTouchPanel() {
    if (!compact() || fullViewActive || !mainContent?.clientHeight) return;
    const top = root.getBoundingClientRect().top-mainContent.getBoundingClientRect().top+mainContent.scrollTop;
    // Use measured space beneath the APEX shell, allowing for an on-screen keyboard.
    const usable = Math.max(420, Math.round(mainContent.clientHeight-top-8));
    if (Number.isFinite(usable)) root.style.setProperty('--wh-available',usable+'px');
  }
  function switchLayout() {
    const on = compact();
    if (compactActive===on) return;
    compactActive=on;
    if (on) root.querySelector('.warehouse-map-toolbar').append(fullViewButton);
    else {
      if (tools.open) tools.close();
      if (fullOrigin.nextSibling !== fullViewButton) fullOrigin.after(fullViewButton);
    }
    searchInput.placeholder = on ? 'Item, batch or location' : searchPrompt;
    if(wh('SceneHelp')) {
      wh('SceneHelp').hidden=on;
      wh('HelpToggle').setAttribute('aria-pressed',String(!on));
    }
    if(mini) {mini.hidden=on;miniToggle.setAttribute('aria-pressed',String(!on));}
    fitTouchPanel();
  }
  switchLayout();
  new MutationObserver(switchLayout).observe(document.documentElement,{attributes:true,attributeFilter:['data-apex-layout']});
  if (mainContent) new ResizeObserver(fitTouchPanel).observe(mainContent);
  root.addEventListener('apex:warehouse-viewport-change',fitTouchPanel);
  const origins = [];
  function group(title, nodes) {
    const available = Array.from(nodes).filter(el=>el&&!el.hidden);
    if (!available.length) return;
    const caption=document.createElement('strong');caption.textContent=title;toolContents.append(caption);
    for(const el of available){
      const origin=document.createComment('Warehouse tool');
      origins.push([origin,el]);el.before(origin);toolContents.append(el);
    }
  }
  wh('TouchTools').addEventListener('click',()=>{
    if (tools.open) return;
    group('Camera',root.querySelectorAll('[data-camera-view]'));
    group('View',root.querySelectorAll('.warehouse-scene-toolbar button,[data-warehouse-lights-toggle],[data-warehouse-people-toggle]'));
    group('Tools',[wh('MiniMapToggle'),wh('Snapshot'),wh('HelpToggle'),...root.querySelectorAll('[data-excel-download],[data-map-refresh]')]);
    group('Manage',document.querySelectorAll('.warehouse-map-hero-actions a'));
    tools.showModal(); tools.scrollTop=0;
  });
  tools.addEventListener('close',()=>{
    for (const [origin,el] of origins.splice(0)) origin.replaceWith(el);
    toolContents.replaceChildren();
  });
  tools.addEventListener('click',event=>{
    if (event.target===tools || event.target.closest('#warehouseTouchClose,[data-camera-view],a,[data-map-refresh],#warehouseMiniMapToggle,#warehouseWalk,#warehouseTour,#warehouseDispatch,#warehouseHelpToggle')) tools.close();
  });
  wh('TouchReset').addEventListener('click',()=>root.querySelector('[data-camera-reset]')?.click());
  const textView = wh('TextView'), textResults=wh('TextResults');
  let textVersion=0;
  function setGraphicFallback(enabled){
    root.classList.toggle('wh-fallback',enabled);
    textVersion++;textResults.replaceChildren();textView.hidden=!enabled;fallback.hidden=!enabled;
    if (enabled) {searchButton.disabled=false;searchState.hidden=true;searchMessage.hidden=true;}
  }
  wh('Retry').addEventListener('click',()=>location.reload());
  wh('Return').addEventListener('click',()=>{
    if (fullViewActive) setFullView(false);
    else if (history.length>1 && document.referrer && new URL(document.referrer).origin===location.origin) history.back();
    else location.assign(new URL('../',new URL(root.dataset.returnUrl,location.href)));
  });
  // A WebGL failure is independent of inventory availability. This read-only
  // list calls the same authorized warehouse search and location endpoints.
  async function textSearch(){
    const ticket=++textVersion;
    const q=searchInput.value.trim();
    if(!q){textResults.textContent='Enter an item, batch or location.';return;}
    textResults.textContent='Looking up locations…';
    try {
      const data=await fetchJson(withQuery(searchUrl,'q='+encodeURIComponent(q)));
      if(ticket!==textVersion)return;
      const list=data.results||[];
      textResults.textContent=list.length ? (data.truncated?'First ':'')+list.length+' matching location'+(list.length===1?'':'s') : 'No matching locations.';
      let index=0;
      const more=document.createElement('button');more.type='button';more.textContent='Show more locations';
      function next(){
        more.remove();
        for (const row of list.slice(index,index+20)) {
          const box=document.createElement('details'),summary=document.createElement('summary'),items=document.createElement('div');
          summary.textContent=[row.location_label,row.location_ref].filter(Boolean).join(' · ');
          box.append(summary,items);textResults.append(box);
          let itemTicket=0;
          async function show(view='items',item=null,page=1) {
            const serial=++itemTicket;
            items.textContent='Loading…';
            const action=(label,run)=>{const el=document.createElement('button'); el.type='button';el.textContent=label;el.onclick=run;items.append(el);};
            try {
              const url=stockUrlTemplate.replace('__LOCATION_ID__',encodeURIComponent(row.location_id));
              const params=new URLSearchParams({view,page});
              if(item)params.set('item_id',item.item_id);
              const detail=await fetchJson(withQuery(url,params.toString()));
              if(ticket!==textVersion||serial!==itemTicket)return;
              items.replaceChildren();
              if(item)action('‹ All items · '+item.item_name,()=>show());
              if(!detail.rows?.length)items.append(document.createTextNode('Empty location'));
              for (const entry of detail.rows||[]) {
                const balance=entry.mixed_units?'Mixed units':qty(entry.remaining_qty)+' '+(entry.stock_uom||detail.stock_uom||'');
                if(!item)action(entry.item_name+' · '+balance,()=>show('batches',entry));
                else {const p=document.createElement('p');p.textContent='Batch '+entry.batch+' · '+balance;items.append(p);}
              }
              if(page>1)action('Previous',()=>show(view,item,page-1));
              if(page<detail.pages)action('Next',()=>show(view,item,page+1));
            }catch(error){if(serial===itemTicket){items.textContent=error.message;action('Retry',()=>show(view,item,page));}}
          }
          box.ontoggle=()=>{if(box.open)show();else {itemTicket++;items.replaceChildren();}};
        }
        index+=20;if(index<list.length)textResults.append(more);
      }
      more.onclick=next;next();
    } catch(error){if(ticket===textVersion)textResults.textContent=error.message;}
  }
  const dismissKeyboard = () => {if(compact())searchInput.blur();};
  window.ApexEnter.bind(searchInput,()=>{dismissKeyboard();if(!textView.hidden)void textSearch();});
  searchButton.addEventListener('click',()=>{dismissKeyboard();if(!textView.hidden)void textSearch();});
  searchClear.addEventListener('click',()=>{if(!textView.hidden){textVersion++;textResults.replaceChildren();searchInput.value='';}});
  window.addEventListener('keydown',event=>{if(tools.open&&event.key==='Escape'){event.stopImmediatePropagation();tools.close();}},true);

  // A tap is a single stationary pointer from start to finish. Dragging back to
  // the start point or lifting a second finger must not fall through as a tap.
  function guardTap(canvas){
    const down=new Set();
    let start=null;
    canvas.addEventListener('pointerdown',e=>{
      down.add(e.pointerId);
      start=down.size===1&&e.button===0&&e.isPrimary?{id:e.pointerId,x:e.clientX,y:e.clientY,time:e.timeStamp}:null;
    },true);
    const check=e=>{if(start&&(start.id!==e.pointerId||Math.hypot(e.clientX-start.x,e.clientY-start.y)>5))start=null;};
    canvas.addEventListener('pointermove',check,true);
    canvas.addEventListener('pointerup',e=>{down.delete(e.pointerId);check(e);},true);
    canvas.addEventListener('pointercancel',e=>{down.delete(e.pointerId);start=null;},true);
    canvas.addEventListener('lostpointercapture',e=>{if(down.delete(e.pointerId))start=null;},true);
    canvas.addEventListener('click',e=>{
      if(!start||down.size||e.timeStamp-start.time>850||Math.hypot(e.clientX-start.x,e.clientY-start.y)>5||tools.open||!textView.hidden)e.stopImmediatePropagation();
      start=null;
    },true);
  }


  const fail = (message, empty = false, error = null) => {
    clearTimeout(viewerDeadline);
    initialLoading?.done(); setGraphicFallback(true);
    if (loading) loading.hidden = true;
    if (fallbackText && message) fallbackText.textContent = message;
    if (fallback) fallback.hidden = false;
  };

  const fetchJson = async url => {
    const response = await fetch(url, {
      credentials:'same-origin',
      cache:'no-store',
      headers:{Accept:'application/json'},
    });
    const data = await response.json().catch(() => ({}));
    if(response.redirected && /\/login(?:\?|$)/.test(response.url))throw Object.assign(new Error('Your session expired. Sign in and reopen this page.'),{status:401});
    if (!response.ok || data.ok === false) throw Object.assign(new Error(data.message || 'Request failed.'),{status:response.status});
    return data;
  };

  const postJson = async (url, payload) => {
    const response = await fetch(url, {
      method:'POST',
      credentials:'same-origin',
      cache:'no-store',
      headers:{
        Accept:'application/json',
        'Content-Type':'application/json',
        ...(csrfToken ? {'X-CSRFToken':csrfToken} : {}),
      },
      body:JSON.stringify(payload || {}),
    });
    const data = await response.json().catch(() => ({}));
    if (!response.ok || data.ok === false) throw new Error(data.message || 'Request failed.');
    return data;
  };

  const hasWebGL = () => {
    try {
      const canvas = document.createElement('canvas');
      const gl=canvas.getContext('webgl2');gl?.getExtension('WEBGL_lose_context')?.loseContext();return Boolean(gl);
    } catch (_) {
      return false;
    }
  };

  if (!stage || !hasWebGL()) {
    fail('WebGL is unavailable in this browser. The rest of the ERP remains fully operational.');
    return;
  }

  Promise.all([import('three'), import('three/addons/controls/OrbitControls.js'), import('./warehouse_rack_camera.js')])
    .then(async ([THREE, controlsModule, rackCamera]) => {
      if(initialLoading&&!initialLoading.active())return;
      let layout;
      try {
        layout = await fetchJson(layoutUrl);
      } catch (error) {
        console.error('Warehouse layout status could not be loaded:', error);
        fail('Unable to load active warehouse locations from Location Master. The rest of the ERP is unaffected.',false,error);
        return;
      }
      if(initialLoading&&!initialLoading.active())return;
      if (!layout?.positions?.length || !layout?.geometry?.row_pairs?.length) {
        fail('No active level-aware MW Locations are available. Activate/create Rack + Level records in Location Master first.', true);
        return;
      }
      initWarehouse(THREE, controlsModule.OrbitControls, layout, rackCamera);
    })
    .catch(error => {
      console.error('3D Warehouse Map failed to load:', error);
      fail('Unable to load the 3D rendering library. Check network access for this page and try again. The rest of the ERP is unaffected.');
    });

  function initWarehouse(THREE, OrbitControls, initialLayout, rackCamera) {
    const lifetime=new AbortController();
    const listen=(node,type,fn)=>node?.addEventListener(type,fn,{signal:lifetime.signal});
    const navigation=null,levelControls=wh('LevelControls');
    let viewerVisible=true;
    const geometry = initialLayout.geometry;
    const visualLayout = initialLayout.visual_layout || {objects:[], floor_width:null, floor_depth:null};
    const config = Object.freeze({
      levelsByRack: geometry.levels_by_rack || {},
      levelCodes: geometry.level_codes || [],
    });

    const scene = new THREE.Scene();
    scene.background = new THREE.Color(0xe7edf4);
    scene.fog = new THREE.Fog(0xe7edf4, 82, 190);
    const camera = new THREE.PerspectiveCamera(42, 1, 0.1, 300);

    const rackDepth = 1.75;
    const warehouse = {
      // MW physical footprint comes from the authoritative sketch-based visual
      // layout. Rack/Bay existence remains dynamic from Location Master, but the
      // old symmetrical row footprint no longer influences world dimensions.
      width: Math.max(9.5, Number(visualLayout.floor_width || 40)),
      depth: Math.max(12, Number(visualLayout.floor_depth || 70)),
      rackHeight: Math.max(7.5, Math.max(1, config.levelCodes.length) * 1.45 + 1.35),
      bayDepth: 4.15,
      rackDepth,
    };

    let renderer;
    try {
      renderer = new THREE.WebGLRenderer({antialias:!compact() || initialLayout.positions.length<1500, alpha:false, powerPreference:compact()?'default':'high-performance'});
    } catch (error) {
      console.error(error);
      fail('WebGL could not initialize on this device. The rest of the ERP is unaffected.');
      return;
    }
    renderer.setPixelRatio(Math.min(window.devicePixelRatio || 1, compact() ? (initialLayout.positions.length>600?1.15:1.45) : 1.65));
    renderer.outputColorSpace = THREE.SRGBColorSpace;
    renderer.toneMapping = THREE.ACESFilmicToneMapping;
    renderer.toneMappingExposure = 1.04;
    // Soft shadows are intentionally limited to structural uprights/cartons so
    // the scene gains depth without turning every shelf into an expensive caster.
    const allowSoftShadows = !compact() && !window.matchMedia('(max-width: 820px)').matches && (navigator.hardwareConcurrency || 4) >= 4;
    renderer.shadowMap.enabled = allowSoftShadows;
    renderer.shadowMap.type = THREE.PCFShadowMap;
    renderer.domElement.id='warehouseWebGLCanvas';
    renderer.domElement.setAttribute('aria-label','Interactive warehouse layout');
    stage.prepend(renderer.domElement);
    renderer.domElement.style.cursor = 'grab';

    const controls = new OrbitControls(camera, renderer.domElement);
    // V2 control correction: swap only which mouse button activates the existing
    // OrbitControls actions.  The PAN/ROTATE implementations and directions stay
    // untouched, as do wheel zoom and all camera limits.
    controls.mouseButtons.LEFT = THREE.MOUSE.PAN;
    controls.mouseButtons.RIGHT = THREE.MOUSE.ROTATE;
    renderer.domElement.addEventListener('contextmenu', event => event.preventDefault());
    controls.enableDamping = true;
    controls.dampingFactor = .075;
    controls.enablePan = true;
    controls.screenSpacePanning = false;
    controls.minDistance = 4.5;
    controls.maxDistance = Math.max(110, warehouse.depth * 2.2);
    controls.minPolarAngle = .05;
    controls.maxPolarAngle = Math.PI / 2 - .035;

    const hemisphereLight = new THREE.HemisphereLight(0xffffff, 0x8e9aa8, 1.55);
    scene.add(hemisphereLight);
    const ambientLight = new THREE.AmbientLight(0xffffff, .28);
    scene.add(ambientLight);
    const key = new THREE.DirectionalLight(0xfffbf2, 2.55);
    key.position.set(-28, 42, -32);
    key.castShadow = allowSoftShadows;
    key.shadow.mapSize.set(1024, 1024);
    const shadowSpan = Math.max(22, Math.max(warehouse.width, warehouse.depth) * .72);
    key.shadow.camera.left = -shadowSpan;
    key.shadow.camera.right = shadowSpan;
    key.shadow.camera.top = shadowSpan;
    key.shadow.camera.bottom = -shadowSpan;
    key.shadow.camera.near = 2;
    key.shadow.camera.far = 180;
    key.shadow.bias = -.00045;
    scene.add(key);
    const fill = new THREE.DirectionalLight(0xdde9ff, 1.18);
    fill.position.set(30, 24, 34);
    scene.add(fill);
    const backLight = new THREE.DirectionalLight(0xffead6, .52);
    backLight.position.set(-18, 16, 40);
    scene.add(backLight);

    // Warehouse lighting is visual-only UI state.  Main lights fade between the
    // existing bright scene and a dark-but-navigable safety level.  No per-rack
    // PointLights are created.
    const ceilingLightGroup = new THREE.Group();
    ceilingLightGroup.name = 'WarehouseCeilingLightStrips';
    const ceilingStripGeometry = new THREE.BoxGeometry(Math.max(3, Math.min(warehouse.width * .62, 22)), .045, .16);
    const ceilingStripMaterial = new THREE.MeshBasicMaterial({color:0xfff4d0, transparent:true, opacity:.92, depthWrite:false});
    const ceilingStripCount = Math.max(3, Math.min(8, Math.round(warehouse.depth / 7.5)));
    for (let index = 0; index < ceilingStripCount; index += 1) {
      const strip = new THREE.Mesh(ceilingStripGeometry, ceilingStripMaterial);
      const ratio = ceilingStripCount === 1 ? .5 : index / (ceilingStripCount - 1);
      strip.position.set(0, warehouse.rackHeight + 2.15, -warehouse.depth * .37 + ratio * warehouse.depth * .74);
      strip.userData.decorativeCeilingLight = true;
      ceilingLightGroup.add(strip);
    }
    scene.add(ceilingLightGroup);

    const lightingState = {
      enabled:readSessionToggle(WAREHOUSE_LIGHTS_SESSION_KEY, true),
      blend:1,
      startBlend:1,
      targetBlend:1,
      started:performance.now(),
      duration:520,
    };
    lightingState.blend = lightingState.enabled ? 1 : 0;
    lightingState.startBlend = lightingState.blend;
    lightingState.targetBlend = lightingState.blend;
    const lightSceneOn = new THREE.Color(0xe7edf4);
    const lightSceneOff = new THREE.Color(0x354252);
    const fixtureOn = new THREE.Color(0xfff4d0);
    const fixtureOff = new THREE.Color(0x56616e);
    const workingColor = new THREE.Color();
    const easeLighting = t => t * t * (3 - 2 * t);
    const syncLightsToggle = () => {
      if (!lightsToggle) return;
      lightsToggle.classList.toggle('is-active', lightingState.enabled);
      lightsToggle.classList.toggle('is-off', !lightingState.enabled);
      lightsToggle.setAttribute('aria-pressed', lightingState.enabled ? 'true' : 'false');
      const label = lightsToggle.querySelector('[data-toggle-label]');
      if (label) label.textContent = `Lights ${lightingState.enabled ? 'ON' : 'OFF'}`;
    };
    const applyLightingBlend = blend => {
      const value = THREE.MathUtils.clamp(blend, 0, 1);
      hemisphereLight.intensity = THREE.MathUtils.lerp(.30, 1.55, value);
      ambientLight.intensity = THREE.MathUtils.lerp(.10, .28, value);
      key.intensity = THREE.MathUtils.lerp(.34, 2.55, value);
      fill.intensity = THREE.MathUtils.lerp(.08, 1.18, value);
      backLight.intensity = THREE.MathUtils.lerp(.04, .52, value);
      renderer.toneMappingExposure = THREE.MathUtils.lerp(.70, 1.04, value);
      workingColor.copy(lightSceneOff).lerp(lightSceneOn, value);
      scene.background.copy(workingColor);
      if (scene.fog?.color) scene.fog.color.copy(workingColor);
      ceilingStripMaterial.color.copy(fixtureOff).lerp(fixtureOn, value);
      ceilingStripMaterial.opacity = THREE.MathUtils.lerp(.16, .92, value);
    };
    const updateWarehouseLighting = now => {
      if (lightingState.blend === lightingState.targetBlend) return;
      const progress = Math.min(1, Math.max(0, (now - lightingState.started) / lightingState.duration));
      lightingState.blend = THREE.MathUtils.lerp(lightingState.startBlend, lightingState.targetBlend, easeLighting(progress));
      if (progress >= 1) lightingState.blend = lightingState.targetBlend;
      applyLightingBlend(lightingState.blend);
    };
    const setWarehouseLights = (enabled, {immediate = false} = {}) => {
      const now = performance.now();
      updateWarehouseLighting(now);
      lightingState.enabled = Boolean(enabled);
      lightingState.startBlend = lightingState.blend;
      lightingState.targetBlend = lightingState.enabled ? 1 : 0;
      lightingState.started = now;
      writeSessionToggle(WAREHOUSE_LIGHTS_SESSION_KEY, lightingState.enabled);
      syncLightsToggle();
      if (immediate) {
        lightingState.blend = lightingState.targetBlend;
        lightingState.startBlend = lightingState.targetBlend;
        applyLightingBlend(lightingState.blend);
      }
    };
    setWarehouseLights(lightingState.enabled, {immediate:true});
    lightsToggle?.addEventListener('click', () => setWarehouseLights(!lightingState.enabled));

    const rackGroup = new THREE.Group();
    rackGroup.name = 'WarehouseRacks';
    scene.add(rackGroup);
    const cartonGroup = new THREE.Group();
    cartonGroup.name = 'SymbolicStockCartons';
    scene.add(cartonGroup);

    // Core warehouse scene materials. These belong to the rack/floor renderer,
    // not to the removed product-photo/carton-opening preview. They were
    // accidentally deleted with that preview cleanup, causing initWarehouse()
    // to throw before the first rack could be created.
    const blue = new THREE.MeshStandardMaterial({color:0x204b87, roughness:.48, metalness:.28});
    const orange = new THREE.MeshStandardMaterial({color:0xe47d22, roughness:.46, metalness:.12});
    const shelfMaterial = new THREE.MeshStandardMaterial({color:0xbfc9d3, roughness:.68, metalness:.22});
    const floorMaterial = new THREE.MeshStandardMaterial({color:0xdfe5ea, roughness:.72, metalness:.03});
    const levelMaterial = new THREE.MeshBasicMaterial({color:0x94a3b8, transparent:true, opacity:.045, depthWrite:false});
    const hoverMaterial = new THREE.MeshBasicMaterial({color:0x536dfe, transparent:true, opacity:.14, depthWrite:false});
    const relocationSourceMaterial = new THREE.MeshBasicMaterial({color:0xdc2626, transparent:true, opacity:.34, depthWrite:false});
    const relocationDestinationMaterial = new THREE.MeshBasicMaterial({color:0x16a34a, transparent:true, opacity:.46, depthWrite:false});
    const relocationCandidateMaterial = new THREE.MeshBasicMaterial({color:0x22c55e, transparent:true, opacity:.25, depthWrite:false});
    const cartonMaterial = new THREE.MeshStandardMaterial({color:0xb88958, roughness:.9, metalness:0});

    const floor = new THREE.Mesh(new THREE.PlaneGeometry(warehouse.width, warehouse.depth), floorMaterial);
    floor.rotation.x = -Math.PI / 2;
    floor.position.y = -.055;
    floor.receiveShadow = true;
    scene.add(floor);

    const floorGridSize = Math.max(warehouse.width, warehouse.depth);
    const floorGrid = new THREE.GridHelper(floorGridSize, Math.min(72, Math.max(18, Math.round(floorGridSize / 1.5))), 0xb9c4cf, 0xcdd6df);
    floorGrid.scale.set(warehouse.width / floorGridSize, 1, warehouse.depth / floorGridSize);
    floorGrid.position.y = -.035;
    floorGrid.material.transparent = true;
    floorGrid.material.opacity = .22;
    floorGrid.material.depthWrite = false;
    scene.add(floorGrid);

    const structureGroup = new THREE.Group();
    structureGroup.name = 'PublishedWarehouseStructures';
    scene.add(structureGroup);
    const managementTargets = [];
    const shell = addPublishedStructures(THREE, structureGroup, visualLayout, warehouse, managementTargets);
    root.dispatchEvent(new CustomEvent('apex:warehouse-visual-layout', {detail:visualLayout}));
    let hoveredArea = null, selectedArea = null;
    const highlightAreas = () => managementTargets.forEach(mesh => {mesh.material.opacity = mesh===hoveredArea||mesh===selectedArea ? .48 : .22;});
    root.addEventListener('apex:warehouse-area-selected', event => {
      const key=event.detail?.key;
      selectedArea=managementTargets.find(mesh=>mesh.userData.managementArea.key===key || mesh.userData.managementArea.settings?.structural_role===`${key}_area`) || null;
      highlightAreas();
    });

    const levelStep = warehouse.rackHeight / (Math.max(1, config.levelCodes.length) + .8);
    const shared = {
      upright:new THREE.BoxGeometry(.17, warehouse.rackHeight, .17),
      uprightFoot:new THREE.BoxGeometry(.36, .08, .34),
      beam:new THREE.BoxGeometry(.18, .18, warehouse.bayDepth - .10),
      shelf:new THREE.BoxGeometry(.96, .085, warehouse.bayDepth - .18),
      shelfLip:new THREE.BoxGeometry(.11, .22, warehouse.bayDepth - .14),
      crossTie:new THREE.BoxGeometry(warehouse.rackDepth + .28, .10, .10),
      levelHit:new THREE.BoxGeometry(1.03, Math.max(.44, levelStep * .50), warehouse.bayDepth - .20),
      carton:new THREE.BoxGeometry(.54, .46, .70),
    };

    const clickableLevels = [];
    const adaptiveLabels = [];
    const byCode = new Map();

    buildVisualRackLayout(
      THREE, rackGroup, visualLayout, warehouse, config, shared,
      blue, orange, shelfMaterial, levelMaterial, clickableLevels, adaptiveLabels, byCode
    );
    addOrientationSprites(THREE, scene, warehouse);

    const selectionOutline = new THREE.LineSegments(
      new THREE.EdgesGeometry(shared.levelHit),
      new THREE.LineBasicMaterial({color:0x3155d6, transparent:true, opacity:1})
    );
    selectionOutline.visible = false;
    selectionOutline.renderOrder = 6;
    rackGroup.add(selectionOutline);

    const layoutByCode = new Map((initialLayout.positions || []).map(row => [row.position_code, row]));
    byCode.forEach((mesh, code) => {
      const row = layoutByCode.get(code);
      if (!row) {
        mesh.visible = false;
        return;
      }
      Object.assign(mesh.userData, {
        active:true,
        locationId:row.location_id,
        locationRef:row.location_ref,
        locationLabel:row.location_label,
        hasStock:Boolean(row.has_stock),
      });
      mesh.material = levelMaterial;
    });

    rackGroup.updateMatrixWorld(true);
    syncSymbolicCartons(THREE, cartonGroup, byCode, shared.carton, cartonMaterial);

    const contentBounds = new THREE.Box3().setFromObject(rackGroup);
    if (structureGroup.children.length) contentBounds.union(new THREE.Box3().setFromObject(structureGroup));
    contentBounds.union(new THREE.Box3().setFromObject(floor));
    if (contentBounds.isEmpty()) {
      fail('No active rack/level geometry could be created from Location Master.');
      return;
    }
    contentBounds.expandByVector(new THREE.Vector3(1.5, 1.2, 1.5));
    // Batch only static steel and deck parts by material. Rack matrices and
    // individually raycastable levels retain their original identities.
    let syncRackInstances = () => {};
    if(compact()){
      const batches = new Map();
      const shade = document.createElement('canvas');shade.width=shade.height=96;
      const ctx=shade.getContext('2d');
      const radial=ctx.createRadialGradient(48,48,0,48,48,48);
      radial.addColorStop(0,'rgba(13,40,64,.35)');radial.addColorStop(.55,'rgba(17,36,52,.2)');radial.addColorStop(1,'rgba(15,38,63,0)');
      ctx.fillStyle=radial;ctx.fillRect(0,0,96,96);
      const shadow = new THREE.MeshBasicMaterial({transparent:true,map:new THREE.CanvasTexture(shade),depthWrite:false});
      const shadowParts=[];
      for(const rack of rackGroup.children){
        if(!rack.userData.visualRack)continue;
        const d=rack.userData.physicalDimensions;
        const mat=rack.matrixWorld.clone().multiply(new THREE.Matrix4().makeRotationX(-Math.PI/2)).scale(new THREE.Vector3(d.width*2.3,d.depth*2.1,1));
        shadowParts.push({rack,mat});
        for(const part of [...rack.children]){
          if(!part.isMesh||part.userData.type==='warehouse-level')continue;
          const g=part.geometry.parameters;if(!g?.width||!g?.height||!g?.depth)continue;
          if(!batches.has(part.material))batches.set(part.material,[]);
          batches.get(part.material).push({rack,mat:part.matrixWorld.clone().scale(new THREE.Vector3(g.width,g.height,g.depth))});
          rack.remove(part);
        }
      }
      batches.set(shadow,shadowParts);
      const unitBox=new THREE.BoxGeometry(1,1,1),panels=[];
      for(const [material,parts] of batches){
        if(!parts.length) continue;
        const view=new THREE.InstancedMesh(material===shadow?new THREE.PlaneGeometry(1,1):unitBox,material,parts.length);
        view.frustumCulled=false;scene.add(view);panels.push({view,parts});
      }
      syncRackInstances=()=>{
        for(const {view,parts} of panels){
          let i=0;
          for(const {rack,mat} of parts)if(rack.visible)view.setMatrixAt(i++,mat);
          view.count=i;view.instanceMatrix.needsUpdate=true;
        }
      };
      syncRackInstances();
    }

    const contentCenter = contentBounds.getCenter(new THREE.Vector3());
    const contentSize = contentBounds.getSize(new THREE.Vector3());

    // Decorative workers are intentionally independent of ERP employee/stock data.
    // One low-poly prototype is cloned twice and all movement runs inside the map's
    // existing render loop on a small safe-waypoint graph derived from visual geometry.
    const workerSystem = createAmbientWorkerSystem(THREE, scene, visualLayout, warehouse, {
      enabled:readSessionToggle(WAREHOUSE_PEOPLE_SESSION_KEY, true),
      defaultCount:2,
      maxCount:3,
      castShadows:allowSoftShadows,
    });
    const syncPeopleToggle = () => {
      if (!peopleToggle) return;
      peopleToggle.classList.toggle('is-active', workerSystem.enabled);
      peopleToggle.classList.toggle('is-off', !workerSystem.enabled);
      peopleToggle.setAttribute('aria-pressed', workerSystem.enabled ? 'true' : 'false');
      const label = peopleToggle.querySelector('[data-toggle-label]');
      if (label) label.textContent = `People ${workerSystem.enabled ? 'ON' : 'OFF'}`;
    };
    const setWarehousePeople = enabled => {
      workerSystem.setEnabled(Boolean(enabled));
      writeSessionToggle(WAREHOUSE_PEOPLE_SESSION_KEY, workerSystem.enabled);
      syncPeopleToggle();
    };
    syncPeopleToggle();
    peopleToggle?.addEventListener('click', () => setWarehousePeople(!workerSystem.enabled));

    // One reusable high-priority label is used for the selected shelf.
    // Its texture changes only when selection changes; no label DOM/sprite churn occurs per frame.
    const selectedFocusLabel = makeTextSprite(THREE, 'SELECTED', {
      fontSize:52,
      background:'rgba(37,74,145,.97)',
      foreground:'#ffffff',
      padding:17,
    });
    selectedFocusLabel.visible = false;
    selectedFocusLabel.renderOrder = 30;
    selectedFocusLabel.material.depthTest = false;
    rackGroup.add(selectedFocusLabel);

    const raycaster = new THREE.Raycaster();
    const pointer = new THREE.Vector2();
    let hovered = null;
    let selected = null;
    let pointerDown = null;
    let cameraTween = null;
    let selectedStockPage = 1;
    let searchResults = [];
    let appliedSearchQuery = '', searchRequestVersion = 0;
    let searchIndex = -1;
    let searchBusy = false;
    let focusLabelMode = false;
    let activePreviewQuery = '';
    let stockRequestVersion = 0;
    let selectedStock = null;
    let selectedItem=null,selectedBatchPage=1,batchRequestVersion=0;
    let relocationState = null;
    let relocationBusy = false;
    let smartFocusRowKey = null;

    const wallState = {
      mode:'fixed',
      fixedHidden:'front',
      currentHidden:'front',
      pendingHidden:'front',
      pendingSince:0,
      top:false,
    };
    let pageDisposed = false;
    let animationFrameId = 0;
    let lastFrameAt = performance.now();

    let adjustedOverview=false;
    const resize = () => {
      if (!stage.clientWidth || !stage.clientHeight) return;
      const width = Math.max(1, stage.clientWidth);
      const height = Math.max(1, stage.clientHeight);
      if(compact()&&!selected&&root.querySelector('[data-camera-view=overview].is-active')&&Math.abs(camera.aspect-width/height)>.01)adjustedOverview=true;
      renderer.setSize(width, height, false);
      camera.aspect = width / height;
      camera.updateProjectionMatrix();
    };
    const observer = new ResizeObserver(resize);
    observer.observe(stage);
    const intersectionObserver = new IntersectionObserver(entries=>{
      viewerVisible=entries.some(entry=>entry.isIntersecting);
      if(viewerVisible)resumeDrawing();else abortDrawing();
    });
    intersectionObserver.observe(stage);
    resize();

    root.addEventListener('apex:warehouse-viewport-change', () => { if (!pageDisposed) resize(); });

    const rackRowKey = mesh => String(mesh?.userData?.rowKey || mesh?.parent?.userData?.rowKey || mesh?.userData?.rackCode || '');
    const restoreRackRowVisibility = () => {
      smartFocusRowKey = null;
      rackGroup.children.forEach(child => {
        if (child?.userData?.visualRack) child.visible = true;
      });
      clickableLevels.forEach(mesh => { mesh.userData.smartFocusHidden = false; });
      cartonGroup.children.forEach(carton => { carton.visible = true; });
      syncRackInstances();
    };
    const applySmartFocus = mesh => {
      if (!mesh || relocationState) {
        restoreRackRowVisibility();
        return;
      }
      const rowKey = rackRowKey(mesh);
      if (!rowKey) {
        restoreRackRowVisibility();
        return;
      }
      restoreRackRowVisibility();
      smartFocusRowKey = rowKey;
      rackGroup.children.forEach(child => {
        if (!child?.userData?.visualRack) return;
        child.visible = String(child.userData.rowKey || child.userData.rackCode || '') === rowKey;
      });
      clickableLevels.forEach(level => {
        level.userData.smartFocusHidden = rackRowKey(level) !== rowKey;
      });
      cartonGroup.children.forEach(carton => {
        carton.visible = String(carton.userData.rowKey || '') === rowKey;
      });
      syncRackInstances();
      if (hovered && hovered.userData.smartFocusHidden) {
        if (hovered !== selected) hovered.material = levelMaterial;
        hovered = null;
        if (hoverChip) hoverChip.hidden = true;
      }
    };
    const isFocusInteractiveMesh = mesh => Boolean(
      mesh?.userData?.active &&
      !mesh.userData.smartFocusHidden &&
      mesh.parent?.visible !== false
    );
    // When relocating, approved storage aisles are normal physical Locations.
    // Keep default aisle clicks routed to their information dialog otherwise.
    const focusRaycastTargets = () => [
      ...clickableLevels.filter(isFocusInteractiveMesh),
      ...(relocationState ? managementTargets.filter(mesh => mesh.userData?.storageAisle && isFocusInteractiveMesh(mesh)) : []),
    ];

    const horizontalFov = () => 2 * Math.atan(Math.tan(THREE.MathUtils.degToRad(camera.fov) / 2) * Math.max(.2, camera.aspect));
    const fitDistance = (spanHorizontal, spanVertical, margin = 1.10) => {
      const v = THREE.MathUtils.degToRad(camera.fov);
      const h = horizontalFov();
      return Math.max(
        (Math.max(.1, spanVertical) / 2) / Math.tan(v / 2),
        (Math.max(.1, spanHorizontal) / 2) / Math.tan(h / 2),
      ) * margin;
    };

    // Center a portrait overview on real rack envelopes. Floor reserves,
    // offices and distant doors remain reachable with the other presets.
    const rackBox = new THREE.Box3();
    for(const rack of rackGroup.children){
      const d=rack.userData.physicalDimensions;
      if(!rack.userData.visualRack||!d) continue;
      const corner=new THREE.Vector3(d.width/2,d.height,d.depth/2);
      rackBox.union(new THREE.Box3(new THREE.Vector3(-corner.x,0,-corner.z),corner).applyMatrix4(rack.matrixWorld));
    }
    function rackOverview(){
      const size=rackBox.getSize(new THREE.Vector3());
      const center=rackBox.getCenter(new THREE.Vector3());
      const frontal=(size.z>size.x)===(camera.aspect<=1);
      const direction=(frontal ? new THREE.Vector3(.13,1.2,1) : new THREE.Vector3(1,1.2,.13)).normalize();
      const right=new THREE.Vector3().crossVectors(new THREE.Vector3(0,1,0),direction).normalize();
      const up=new THREE.Vector3().crossVectors(direction,right).normalize();
      const tanX=Math.tan(horizontalFov()/2),tanY=Math.tan(THREE.MathUtils.degToRad(camera.fov)/2);
      let distance=6;
      for(const x of [-1,1])for(const y of [-1,1])for(const z of [-1,1]){
        const point=new THREE.Vector3(size.x*x,size.y*y,size.z*z).multiplyScalar(.5);
        distance=Math.max(distance,point.dot(direction)+Math.max(Math.abs(point.dot(right))*1.08/tanX,Math.abs(point.dot(up))*1.2/tanY));
      }
      controls.maxDistance=Math.max(controls.maxDistance,distance*1.25);
      camera.far=Math.max(camera.far,distance+size.length()*2+20);
      camera.updateProjectionMatrix();
      return {position:center.clone().addScaledVector(direction,distance),target:center,wall:{top:false,hidden:frontal?'back':'right'}};
    }

    const getPreset = name => {
      if(compact()&&!rackBox.isEmpty()&&['overview','front-overview'].includes(name))return rackOverview();
      const center = contentCenter.clone();
      const size = contentSize.clone();
      if (name === 'front-overview') {
        // Fit all eight actual model corners in a front perspective, including
        // depth foreshortening. This works for wide and deep warehouse layouts.
        const direction=new THREE.Vector3(0,.42,-1).normalize();
        const right=new THREE.Vector3(1,0,0),up=new THREE.Vector3().crossVectors(direction,right).normalize();
        const tanH=Math.tan(horizontalFov()/2),tanV=Math.tan(THREE.MathUtils.degToRad(camera.fov)/2);
        let distance=6;
        for(const x of [-1,1])for(const y of [-1,1])for(const z of [-1,1]){
          const corner=new THREE.Vector3(x*size.x/2,y*size.y/2,z*size.z/2);
          distance=Math.max(distance,corner.dot(direction)+Math.abs(corner.dot(right))*1.12/tanH,
            corner.dot(direction)+Math.abs(corner.dot(up))*1.12/tanV);
        }
        controls.maxDistance=Math.max(controls.maxDistance,distance*1.2);
        camera.far=Math.max(camera.far,distance+size.length()*2+20);camera.updateProjectionMatrix();
        return {position:center.clone().addScaledVector(direction,distance),target:center,wall:{top:false,hidden:'front'}};
      }
      if (name === 'top') {
        const distance = fitDistance(warehouse.width + 1.2, warehouse.depth + 1.2, 1.04);
        return {
          position:new THREE.Vector3(center.x, Math.max(center.y + distance, warehouse.rackHeight + 8), center.z + .01),
          target:new THREE.Vector3(center.x, 0, center.z),
          wall:{top:true, hidden:null},
        };
      }
      if (name === 'entrance' || name === 'back') {
        const distance = fitDistance(size.x + 5, size.y + 3, 1.08) + size.z / 2;
        // The MW floor-plan uses increasing world X for physical LEFT → RIGHT.
        // A camera looking toward +Z reverses that horizontal reading on screen.
        // Approach the warehouse from +Z for the Entrance preset so the SAME
        // current geometry reads LEFT → RIGHT without mirroring/moving racks.
        // Back remains the exact complementary view from the opposite side.
        const sign = name === 'entrance' ? 1 : -1;
        return {
          position:new THREE.Vector3(center.x, center.y + Math.max(2.5, size.y * .25), center.z + sign * distance),
          target:new THREE.Vector3(center.x, center.y * .82, center.z),
          wall:{top:false, hidden:name === 'entrance' ? 'back' : 'front'},
        };
      }
      if (name === 'left' || name === 'right') {
        const distance = fitDistance(size.z + 5, size.y + 3, 1.08) + size.x / 2;
        const sign = name === 'left' ? -1 : 1;
        return {
          position:new THREE.Vector3(center.x + sign * distance, center.y + Math.max(2.8, size.y * .28), center.z),
          target:new THREE.Vector3(center.x, center.y * .82, center.z),
          wall:{top:false, hidden:name},
        };
      }
      const projectedHorizontal = (size.x + size.z) * .72;
      const projectedVertical = size.y + Math.min(size.z * .36, 18);
      const distance = fitDistance(projectedHorizontal, projectedVertical, 1.02) + Math.min(size.x, size.z) * .18;
      // View from the back-right so world -X (Office / A-B / C-D start) is
      // visually on the LEFT and the warehouse reads naturally LEFT → RIGHT.
      const direction = new THREE.Vector3(1, .72, 1).normalize();
      return {
        position:center.clone().add(direction.multiplyScalar(distance)),
        target:new THREE.Vector3(center.x, Math.max(1.5, center.y * .78), center.z),
        wall:{top:false, hidden:'back'},
      };
    };

    const activateViewButton = name => {
      document.querySelectorAll('[data-camera-view]').forEach(button => {
        button.classList.toggle('is-active', Boolean(name) && button.dataset.cameraView === name);
      });
    };

    const setWallPolicy = (hidden, top = false, mode = 'fixed') => {
      wallState.mode = mode;
      wallState.fixedHidden = hidden || null;
      wallState.top = Boolean(top);
      if (mode === 'fixed') wallState.currentHidden = hidden || null;
    };

    const setSearchNavBusy = busy => {
      searchBusy = Boolean(busy);
      if (searchPrev) searchPrev.disabled = searchBusy || searchIndex <= 0;
      if (searchNext) searchNext.disabled = searchBusy || searchIndex < 0 || searchIndex >= searchResults.length - 1;
    };

    const startCameraTween = (toPosition, toTarget, options = {}) => {
      cameraTween = {
        started:performance.now(),
        duration:matchMedia('(prefers-reduced-motion: reduce)').matches ? 1 : (compact()?Math.min(385, options.duration||385):options.duration || 620),
        fromPosition:camera.position.clone(),
        fromTarget:controls.target.clone(),
        toPosition:toPosition.clone(),
        toTarget:toTarget.clone(),
        onDone:typeof options.onDone === 'function' ? options.onDone : null,
        arc:Boolean(options.arc),
      };
      if (cameraTween.arc) {
        cameraTween.fromOrbit = new THREE.Spherical().setFromVector3(cameraTween.fromPosition.clone().sub(cameraTween.fromTarget));
        cameraTween.toOrbit = new THREE.Spherical().setFromVector3(cameraTween.toPosition.clone().sub(cameraTween.toTarget));
        const delta = cameraTween.toOrbit.theta - cameraTween.fromOrbit.theta;
        cameraTween.toOrbit.theta = cameraTween.fromOrbit.theta + Math.atan2(Math.sin(delta), Math.cos(delta));
      }
      if (options.wall) setWallPolicy(options.wall.hidden, options.wall.top, 'fixed');
      setSearchNavBusy(Boolean(options.searchTransition));
    };

    const animateCameraTo = name => {
      if (compact()&&name==='front-overview')sheetState(false);
      const view = getPreset(name);
      if (!view) return;
      // Preset navigation leaves close shelf-label focus mode. Selection data may remain,
      // but overview/preset views return to distance-based rack label LOD.
      focusLabelMode = false;
      selectedFocusLabel.visible = false;
      restoreRackRowVisibility();
      startCameraTween(view.position, view.target, {wall:view.wall});
      activateViewButton(name);
    };

    const setCameraInstant = name => {
      const view = getPreset(name);
      camera.position.copy(view.position);
      if(compact()&&scene.fog){
        const distance=view.position.distanceTo(view.target);
        scene.fog.near=Math.max(scene.fog.near,distance+contentSize.length()*.45);
        scene.fog.far=Math.max(scene.fog.far,scene.fog.near+60);
      }
      controls.target.copy(view.target);
      setWallPolicy(view.wall.hidden, view.wall.top, 'fixed');
      activateViewButton(name);
      controls.update();
    };

    // Keep one renderer per warehouse while a tab is hidden, an inspector is
    // expanded, or the browser restores graphics resources.
    let software=false;
    try {
      const gl=renderer.getContext(),info=gl.getExtension('WEBGL_debug_renderer_info');
      software=!!info&&/swiftshader|llvmpipe|software renderer/i.test(gl.getParameter(info.UNMASKED_RENDERER_WEBGL));
    } catch(_){}
    if(software&&compact()&&initialLayout.positions.length>600)renderer.setPixelRatio(.85);
    const lowPower = compact() && (initialLayout.positions.length > 600 || (navigator.hardwareConcurrency || 4) <= 4);
    let contextLost = false, tabSuspended = document.documentElement.hasAttribute('data-apex-suspended');
    const abortDrawing = () => {if(animationFrameId)cancelAnimationFrame(animationFrameId);animationFrameId=0;};
    const resumeDrawing = () => {
      if(pageDisposed||document.hidden||!viewerVisible||tabSuspended||contextLost||animationFrameId)return;
      lastFrameAt=performance.now();animationFrameId=requestAnimationFrame(animate);
    };
    listen(window,'apex:tab-activity',e=>{
      tabSuspended=!e.detail.active;
      if(tabSuspended){abortDrawing();navigation?.stopTour();}
      else {resize();resumeDrawing();}
    });
    listen(renderer.domElement,'webglcontextlost',e=>{
      e.preventDefault();contextLost=true;abortDrawing();navigation?.stop();
      fallbackText.textContent='Graphics paused. Use location lookup while the device recovers.';
      setGraphicFallback(true);
    });
    listen(renderer.domElement,'webglcontextrestored',()=>{
      if(pageDisposed)return;
      contextLost=false;setGraphicFallback(false);
      if(searchResults.length)renderSearchState();
      renderer.shadowMap.needsUpdate=true;resize();resumeDrawing();
    });
    guardTap(renderer.domElement);
    controls.touches.ONE=THREE.TOUCH.ROTATE;
    controls.touches.TWO=THREE.TOUCH.DOLLY_PAN;
    renderer.domElement.style.touchAction='none';
    // Touch zoom uses the very same target as OrbitControls.
    listen(wh('TouchDock'),'click',e=>{
      const zoom=e.target.closest('[data-zoom]');if(!zoom||contextLost)return;
      navigation?.stop();cameraTween=null;setSearchNavBusy(false);
      const delta=camera.position.clone().sub(controls.target);
      const distance=THREE.MathUtils.clamp(delta.length()*(zoom.dataset.zoom==='1'?.8:1.25), controls.minDistance,controls.maxDistance);
      camera.position.copy(controls.target).add(delta.setLength(distance));controls.update();activateViewButton(null);
    });
    // Suppress colliding labels, never the selected shelf label. Screen-space
    // cells avoid a quadratic pairwise overlap test on large rack layouts.
    const occupiedLabels=[],point=new THREE.Vector3();
    const labelRows=new Set();
    const rackLabels=adaptiveLabels.filter(label=>label.userData.labelKind!=='level').sort((a,b)=>Number(b.userData.labelKind==='face')-Number(a.userData.labelKind==='face'));
    const manageLabels=()=>{
      if(!compact()) { selectedFocusLabel.center.set(.5,.5);return; }
      camera.updateMatrixWorld();
      const height=stage.clientHeight,width=stage.clientWidth;
      occupiedLabels.length=0;labelRows.clear();
      if(selectedFocusLabel.visible){
        // Keep the badge legible when resizing a focused view without moving
        // the camera or changing the shelf anchor in warehouse coordinates.
        selectedFocusLabel.getWorldPosition(point).applyMatrix4(camera.matrixWorldInverse);
        const h=2*Math.tan(THREE.MathUtils.degToRad(camera.fov)/2)*Math.max(.01,-point.z)*28/Math.max(1,height);
        selectedFocusLabel.scale.set(h*3.8,h,1);
        point.applyMatrix4(camera.projectionMatrix);
        const x=(point.x+1)*width/2,y=(1-point.y)*height/2;
        const clamp=THREE.MathUtils.clamp;
        selectedFocusLabel.center.set(
          .5+clamp(x-clamp(x,60,width-60),-60,60)/(28*3.8),
          .5+clamp(clamp(y,20,height-20)-y,-22,22)/28
        );
      }
      for(const label of rackLabels){
        if(!label.visible)continue;
        label.getWorldPosition(point);
        const distance=camera.position.distanceTo(point);
        point.project(camera);
        const u=label.userData, row=u.rowKey||u.rackCode||label.id;
        const x=(point.x+1)*width/2,y=(1-point.y)*height/2;
        const maxLabels=Math.max(3,Math.min(18,Math.round(width*height/24500)));
        if(occupiedLabels.length>=maxLabels||labelRows.has(row)||Math.abs(point.z)>1||
           x<30||x>width-30||y<13||y>height-63||
           occupiedLabels.some(b=>Math.abs(b.x-x)<76&&Math.abs(b.y-y)<48)){
          label.visible=false;continue;
        }
        occupiedLabels.push({x,y});labelRows.add(row);
        const h=2*Math.tan(THREE.MathUtils.degToRad(camera.fov)/2)*distance*18/Math.max(1,height);
        const picture=label.material.map?.image;
        const aspect=THREE.MathUtils.clamp((picture?.width||1)/(picture?.height||1),1.8,3);
        label.scale.set(h*aspect,h,1);
      }
    };


    setCameraInstant('overview');

    document.querySelectorAll('[data-camera-view]').forEach(button => {
      button.addEventListener('click', () => animateCameraTo(button.dataset.cameraView));
    });
    document.querySelector('[data-camera-reset]')?.addEventListener('click', () => {
      clearSearchState({clearInput:true, clearSelection:true});
      animateCameraTo('front-overview');
    });

    controls.addEventListener('start', () => {
      cameraTween = null;
      setSearchNavBusy(false);
      setWallPolicy(null, false, 'dynamic');
      activateViewButton(null);
    });

    const setStatusPill = (text, kind) => {
      if (!selectedStatus) return;
      selectedStatus.textContent = text;
      selectedStatus.className = `warehouse-phase-pill is-${kind}`;
    };

    const stockCommitmentText = () => ''; // Physical relocation retains active reservation links.

    const refreshStockRowSelectionStyles = () => {
      batchRows?.querySelectorAll('tr[data-inventory-allocation-id]').forEach(tr => {
        const active = selectedStock && String(tr.dataset.inventoryAllocationId) === String(selectedStock.inventory_allocation_id);
        tr.classList.toggle('is-selected-stock', Boolean(active));
        tr.setAttribute('aria-selected', active ? 'true' : 'false');
      });
    };

    const updateRelocateAction = () => {
      if (!canRelocate || !relocateAction) return;
      relocateAction.hidden = !selectedStock || Boolean(relocationState);
      if (!selectedStock) return;
      if (relocateSelectedText) relocateSelectedText.textContent = `${selectedStock.item_code || selectedStock.item_name} · Batch ${selectedStock.batch || '—'} · ${qty(selectedStock.remaining_qty)} ${selectedStock.stock_uom||'pcs'}`;
      const commitmentMessage = stockCommitmentText(selectedStock);
      if (relocateEligibility) {
        relocateEligibility.textContent = commitmentMessage || 'Choose a partial or full physical quantity. Total On Hand stays unchanged.';
        relocateEligibility.classList.toggle('is-blocked', Boolean(commitmentMessage));
      }
      if (relocateButton) {
        relocateButton.disabled = Boolean(commitmentMessage) || relocationBusy;
        relocateButton.title = commitmentMessage || 'Relocate this exact stock to another shelf';
      }
      refreshStockRowSelectionStyles();
    };

    const setSelectedStock = row => {
      if (!canRelocate || relocationState) return;
      selectedStock = row ? {...row} : null;
      if(compact())requestAnimationFrame(()=>{
        if(relocateAction&&!relocateAction.hidden&&inspector.contains(relocateAction)){
          const dy=relocateAction.getBoundingClientRect().bottom-inspector.getBoundingClientRect().bottom;
          if(dy>0)inspector.scrollTop+=dy+12;
        }
      });
      updateRelocateAction();
    };

    const clearStockPanel = () => {
      ++stockRequestVersion;resetBatchPanel();
      selectedStock = null;
      if (stockRows) stockRows.innerHTML = '';
      if (stockPanel) stockPanel.hidden = true;
      if (stockEmpty) stockEmpty.hidden = true;
      if (stockPagination) stockPagination.hidden = true;
      if (relocateAction) relocateAction.hidden = true;
    };

    const clearSelection = () => {
      if (relocationState) return;
      sheetState(false);
      selected = null;
      wh('Refocus').disabled=true;levelControls.replaceChildren();
      selectedStock = null;
      focusLabelMode = false;
      selectionOutline.visible = false;
      selectedFocusLabel.visible = false;
      selectedStockPage = 1;
      activePreviewQuery = '';
      restoreRackRowVisibility();
      if (hovered) {
        hovered.material = levelMaterial;
        hovered = null;
      }
      if (hoverChip) hoverChip.hidden = true;
      if (selectedCode) selectedCode.textContent = '—';
      if (selectedLocation) selectedLocation.textContent = '—';
      if (selectedRef) selectedRef.textContent = '—';
      if (selectedQty) selectedQty.textContent = '—';
      setStatusPill('No selection', 'empty');
      clearStockPanel();
    };

    const resetBatchPanel = () => {
      ++batchRequestVersion; selectedItem=null; selectedBatchPage=1; selectedStock=null;
      batchRows.replaceChildren(); batchWrap.hidden=true; batchPagination.hidden=true;
      batchSummary.textContent='';batchItem.hidden=true;batchItem.textContent='';
      batchHint.hidden=false;batchHint.textContent='Select an item to view its batch details.';
      updateRelocateAction();
    };
    const batchDate = value => {
      const match=/^(\d{4})-(\d{2})-(\d{2})$/.exec(value||'');
      return match?`<span title="${match[3]}-${match[2]}-${match[1]}">${match[3]}-${match[2]}-${match[1].slice(2)}</span>`:'—';
    };
    const renderBatches = async page => {
      if(!selectedItem||!selected?.userData.locationId)return;
      const itemId=String(selectedItem.item_id),locationId=String(selected.userData.locationId);
      const ticket=++batchRequestVersion;selectedBatchPage=page;
      batchRows.replaceChildren();batchSummary.textContent='Loading…';batchItem.textContent=selectedItem.item_name;
      batchHint.hidden=false;batchHint.textContent='Loading batch details…';batchWrap.hidden=true;
      batchPagination.hidden=true;selectedStock=null;updateRelocateAction();
      const url=stockUrlTemplate.replace('__LOCATION_ID__',encodeURIComponent(locationId));
      try{
        const data=await fetchJson(withQuery(url,new URLSearchParams({view:'batches',item_id:itemId,page:String(page)}).toString()));
        if(ticket!==batchRequestVersion||String(selected?.userData.locationId)!==locationId||String(selectedItem?.item_id)!==itemId)return;
        batchRows.replaceChildren();batchItem.hidden=false;batchItem.textContent=selectedItem.item_name;
        batchSummary.textContent=`${data.total_rows} batch${Number(data.total_rows)===1?'':'es'} · ${stockLabel(data)}`;
        batchTotal.textContent=qty(data.total_qty);
        const rows=data.rows||[];
        rows.forEach(row=>{
          row={...row,inventory_allocation_id:row.allocation_id_exact||String(row.inventory_allocation_id),inventory_receipt_id:row.receipt_id_exact||String(row.inventory_receipt_id),location_id:locationId,location_label:data.location?.label||''};
          const tr=document.createElement('tr');tr.dataset.inventoryAllocationId=row.inventory_allocation_id;tr.dataset.inventoryReceiptId=row.inventory_receipt_id;
          tr.innerHTML=`<td title="${escapeHtml(row.batch||'—')}">${escapeHtml(row.batch||'—')}</td><td>${batchDate(row.mfg_iso)}</td><td>${batchDate(row.exp_iso)}</td><td>${qty(row.remaining_qty)}</td>`;
          if(canRelocate&&row.can_relocate!==false){tr.className='is-stock-selectable';tr.tabIndex=0;tr.setAttribute('role','button');tr.setAttribute('aria-label',`Select batch ${row.batch||'—'}, ${qty(row.remaining_qty)} ${row.stock_uom||'pcs'} for relocation`);tr.onclick=()=>setSelectedStock(row);tr.onkeydown=event=>{if(event.key==='Enter'||event.key===' '){event.preventDefault();setSelectedStock(row);}};}
          batchRows.append(tr);
        });
        batchHint.hidden=rows.length>0;batchHint.textContent='No current stock for this item at this location.';batchWrap.hidden=!rows.length;
        if(Number(data.pages)>1){batchPagination.hidden=false;batchPage.textContent=`Page ${data.page} of ${data.pages}`;batchPrev.disabled=data.page<=1;batchNext.disabled=data.page>=data.pages;}
      }catch(error){if(ticket!==batchRequestVersion)return;batchHint.hidden=false;batchHint.textContent='Unable to load batch details. Select the item to retry.';}
    };
    batchPrev?.addEventListener('click',()=>renderBatches(Math.max(1,selectedBatchPage-1)));
    batchNext?.addEventListener('click',()=>renderBatches(selectedBatchPage+1));
    const chooseItem = row => {
      if(relocationState)return;
      selectedItem=row;selectedStock=null;updateRelocateAction();
      stockRows.querySelectorAll('[data-item-id]').forEach(tr=>{const active=tr.dataset.itemId===String(row.item_id);tr.classList.toggle('is-selected-item',active);tr.setAttribute('aria-selected',String(active));});
      void renderBatches(1);
      if(compact()) requestAnimationFrame(()=>{
        const box=batchWrap.closest('.warehouse-item-batches');
        if(box?.isConnected && inspector.contains(box))inspector.scrollTop+=box.getBoundingClientRect().top-inspector.getBoundingClientRect().top-(sheet.offsetHeight+62);
      });
    };
    const renderStock = async (page, options = {}) => {
      if (!selected?.userData.locationId) return;
      selectedStockPage = page;
      const requestedLocationId = String(selected.userData.locationId);
      const requestVersion = ++stockRequestVersion;
      const url = stockUrlTemplate.replace('__LOCATION_ID__', encodeURIComponent(requestedLocationId));
      const previewQuery = String(options.previewQuery ?? activePreviewQuery ?? '').trim();
      const query = new URLSearchParams({view:'items',page:String(page)});
      if (previewQuery) query.set('preview_q', previewQuery);
      try {
        const data = await fetchJson(withQuery(url, query.toString()));
        if (requestVersion !== stockRequestVersion || String(selected?.userData.locationId) !== requestedLocationId) return;
        stockPanel.hidden = false;
        if (selectedQty) selectedQty.textContent = data.status === 'STOCK_EXISTS' ? `${stockLabel(data)}` : 'Empty';
        stockSummary.textContent = `${data.item_count} item${Number(data.item_count) === 1 ? '' : 's'} · ${stockLabel(data)}`;
        stockRows.replaceChildren();
        (data.rows||[]).forEach(row=>{
          const tr=document.createElement('tr');tr.dataset.itemId=String(row.item_id);tr.className='is-item-selectable';tr.tabIndex=0;tr.setAttribute('role','button');
          const active=String(selectedItem?.item_id)===String(row.item_id);tr.classList.toggle('is-selected-item',active);tr.setAttribute('aria-selected',String(active));
          tr.innerHTML=compact()?`<td><span class="warehouse-item-name">${escapeHtml(row.item_name)}</span><span class="warehouse-item-quantity">${row.mixed_units?'Mixed units':qty(row.remaining_qty)+' '+escapeHtml(row.stock_uom)} · View batches</span></td>`:`<td>${escapeHtml(row.item_name)}</td>`;tr.onclick=()=>chooseItem(row);tr.onkeydown=event=>{if(event.key==='Enter'||event.key===' '){event.preventDefault();chooseItem(row);}};stockRows.append(tr);
        });
        if (stockEmpty) {stockEmpty.hidden = Boolean(data.rows?.length);stockEmpty.textContent = 'No current stock at this exact Location.';}
        if (stockPagination) {
          stockPagination.hidden = Number(data.pages) <= 1;
          if (stockPage) stockPage.textContent = `Page ${data.page} of ${data.pages}`;
          if (stockPrev) stockPrev.disabled = data.page <= 1;
          if (stockNext) stockNext.disabled = data.page >= data.pages;
          window.ApexPagination.enhance(stockPagination,{page:data.page,pages:data.pages,label:false,onPageChange:target=>renderStock(target,{previewQuery:activePreviewQuery})});
        }
        setStatusPill(data.status === 'STOCK_EXISTS' ? 'Stock Present' : 'Empty', data.status === 'STOCK_EXISTS' ? 'stock' : 'empty');
        if(selectedItem)void renderBatches(selectedBatchPage);
      } catch (error) {
        if (requestVersion !== stockRequestVersion) return;
        stockRows.replaceChildren();resetBatchPanel();stockPanel.hidden = false;
        if(selectedQty)selectedQty.textContent='Unable to load stock';
        if (stockEmpty) {stockEmpty.hidden = false;stockEmpty.textContent = 'Unable to load live inventory. Select the shelf to retry.';}
      }
    };

    const placeSelectionOutline = mesh => {
      if (selectionOutline.userData.sourceGeometry !== mesh.geometry.uuid) {
        selectionOutline.geometry.dispose();
        selectionOutline.geometry = new THREE.EdgesGeometry(mesh.geometry);
        selectionOutline.userData.sourceGeometry = mesh.geometry.uuid;
      }
      mesh.getWorldPosition(selectionOutline.position);
      mesh.getWorldQuaternion(selectionOutline.quaternion);
      mesh.getWorldScale(selectionOutline.scale);
      selectionOutline.visible = true;
    };

    root.addEventListener('apex:warehouse-aisle-focus-stock', event => {
      const id=Number(event.detail?.location_id||0);
      const mesh=managementTargets.find(m=>m.userData?.storageAisle===true && Number(m.userData.locationId||0)===id);
      if(!mesh)return;
      // Routed through the existing exact location/batch stock selector.
      clearSearchState({clearInput:false,clearSelection:false});
      selectMesh(mesh,{previewQuery:''});
      focusCameraOnMesh(mesh,{source:'click'});
    });
    listen(wh('Refocus'),'click',()=>{if(selected)focusCameraOnMesh(selected,{source:'click',duration:1});});
    listen(wh('ClearSelection'),'click',()=>{if(!relocationState){clearSelection();animateCameraTo('front-overview');}});
    const selectMesh = (mesh, options = {}) => {
      if (!mesh?.userData?.active || !mesh.userData.locationId) return;
      clearStockPanel();
      selected = mesh;
      wh('Refocus').disabled=false;
      levelControls.replaceChildren();
      for(const level of byCode.values()){
        if(!level.userData.active || !level.userData.locationId || !mesh.userData.rackCode || level.userData.rackCode!==mesh.userData.rackCode)continue;
        const btn=document.createElement('button');btn.type='button';btn.id='warehouse-level-'+level.userData.locationId;
        btn.textContent=level.userData.levelCode;btn.setAttribute('aria-pressed',String(level===mesh));
        btn.setAttribute('aria-label','Select '+level.userData.positionCode);
        btn.onclick=()=>{if(!relocationState){selectMesh(level);focusCameraOnMesh(level,{source:'click'});}};
        levelControls.append(btn);
      }
      if(compact()) inspector.scrollTop=0;
      activePreviewQuery = String(options.previewQuery || '').trim();
      selectedStockPage = 1;
      if (!relocationState) applySmartFocus(mesh);
      placeSelectionOutline(mesh);
      const focusText = mesh.userData.storageAisle ? (mesh.userData.locationLabel || 'Storage Aisle') : `${mesh.userData.rackCode || ''} — ${mesh.userData.levelCode || ''}`.trim();
      updateTextSprite(THREE, selectedFocusLabel, focusText, {
        fontSize:52,
        background:'rgba(37,74,145,.97)',
        foreground:'#ffffff',
        padding:17,
      });
      const focusAnchor = new THREE.Vector3();
      mesh.getWorldPosition(focusAnchor);
      const focusQuat = new THREE.Quaternion();
      mesh.getWorldQuaternion(focusQuat);
      const focusNormal = new THREE.Vector3(mesh.userData.faceSide || 1, 0, 0).applyQuaternion(focusQuat).normalize();
      selectedFocusLabel.position.copy(focusAnchor)
        .add(focusNormal.multiplyScalar(1.48))
        .add(new THREE.Vector3(0, Math.max(.62, levelStep * .40), 0));
      if (selectedCode) selectedCode.textContent = mesh.userData.positionCode;
      if (selectedLocation) selectedLocation.textContent = mesh.userData.locationLabel || '—';
      if (selectedRef) selectedRef.textContent = mesh.userData.locationRef || '—';
      if (selectedQty) selectedQty.textContent = mesh.userData.hasStock ? 'Loading…' : 'Empty';
      setStatusPill(mesh.userData.hasStock ? 'Stock Present' : 'Empty', mesh.userData.hasStock ? 'stock' : 'empty');
      renderStock(1, {previewQuery:activePreviewQuery});
    };

    const setRelocationModalOpen = open => {
      if (!relocationModal) return;
      relocationModal.classList.toggle('open', Boolean(open));
      relocationModal.setAttribute('aria-hidden', open ? 'false' : 'true');
      document.body.classList.toggle('modal-open', Boolean(open));
      if (!open && relocationError) {
        relocationError.hidden = true;
        relocationError.textContent = '';
      }
    };

    const relocationLocationId = mesh => String(mesh?.userData?.locationId || '');

    const isEligibleRelocationDestination = mesh => {
      if (!relocationState || !mesh?.visible || !mesh?.userData?.active) return false;
      const locationId = relocationLocationId(mesh);
      const sourceId = relocationLocationId(relocationState.sourceMesh);
      if(relocationState.sourceStock?.raw_lot && mesh.userData.storageAisle)return false;
      return Boolean(locationId && locationId !== sourceId && relocationState.eligibleLocationIds?.has(locationId));
    };

    const relocationMaterialForMesh = mesh => {
      if (!relocationState || !mesh) return levelMaterial;
      if (mesh === relocationState.sourceMesh) return relocationSourceMaterial;
      if (mesh === relocationState.destinationMesh) return relocationDestinationMaterial;
      return isEligibleRelocationDestination(mesh) ? relocationCandidateMaterial : levelMaterial;
    };

    const paintRelocationAvailability = () => {
      [...byCode.values(),...managementTargets.filter(mesh=>mesh.userData?.storageAisle===true)].forEach(mesh => {
        if (!mesh?.visible) return;
        mesh.material = relocationMaterialForMesh(mesh);
      });
    };

    const refreshRelocationAvailability = async ({quiet = false} = {}) => {
      if (!relocationState) return;
      const sourceId = relocationLocationId(relocationState.sourceMesh);
      const free = new Set();
      // Immediate local preview uses already-loaded canonical hasStock state while
      // the compact server snapshot is fetched. The server snapshot is authoritative.
      [...byCode.values(),...managementTargets.filter(mesh=>mesh.userData?.storageAisle===true)].forEach(mesh => {
        const locationId = relocationLocationId(mesh);
        if (locationId && locationId !== sourceId && mesh.visible && mesh.userData.active && (!mesh.userData.storageAisle || mesh.userData.allocationEligible === true)) free.add(locationId);
      });
      relocationState.eligibleLocationIds = free;
      paintRelocationAvailability();
      if (!relocationDestinationsUrl) return;
      try {
        const data = await fetchJson(relocationDestinationsUrl);
        if (!relocationState) return;
        const freeIds = new Set((data.free_location_ids || []).map(String));
        const occupied = new Set((data.occupied_location_ids || []).map(String));
        const serverEligible = new Set([...freeIds,...occupied]);
        serverEligible.delete(sourceId);
        relocationState.eligibleLocationIds = serverEligible;
        byCode.forEach(mesh => {
          const id = relocationLocationId(mesh);
          if (!id) return;
          if (freeIds.has(id)) mesh.userData.hasStock = false;
          else if (occupied.has(id)) mesh.userData.hasStock = true;
        });
        if (relocationState.destinationMesh && !isEligibleRelocationDestination(relocationState.destinationMesh)) {
          relocationState.destinationMesh = null;
          if (relocationSelectedDestination) { relocationSelectedDestination.hidden = true; relocationSelectedDestination.textContent = ''; }
          if (relocationContinue) relocationContinue.hidden = true;
        }
        paintRelocationAvailability();
      } catch (error) {
        console.warn('Unable to refresh relocation destination availability:', error);
        if (!quiet) showSearchMessage('Unable to refresh destination shelves. Existing stock state is shown; retry before confirming.', 'warning');
      }
    };

    const resetRelocationDestination = () => {
      if (relocationState?.destinationMesh && relocationState.destinationMesh !== relocationState.sourceMesh) {
        relocationState.destinationMesh.material = isEligibleRelocationDestination(relocationState.destinationMesh) ? relocationCandidateMaterial : levelMaterial;
      }
      if (relocationState) relocationState.destinationMesh = null;
      if (relocationSelectedDestination) { relocationSelectedDestination.hidden = true; relocationSelectedDestination.textContent = ''; }
      if (relocationContinue) relocationContinue.hidden = true;
      if (relocationState) paintRelocationAvailability();
    };

    const clearRelocationLocationResults = () => {
      if (!relocationLocationResults) return;
      relocationLocationResults.innerHTML = '';
      relocationLocationResults.hidden = true;
    };

    const resetRelocationLocationSearch = ({clearInput = true} = {}) => {
      clearRelocationLocationResults();
      if (clearInput && relocationLocationInput) relocationLocationInput.value = '';
      if (relocationLocationFind) { relocationLocationFind.disabled = false; relocationLocationFind.textContent = 'Search'; }
    };

    const relocationControlState = new Map();
    const setRelocationControlsDisabled = disabled => {
      [searchInput, searchButton, searchClear, stockPrev, stockNext].forEach(control => {
        if (!control) return;
        if (disabled) {
          if (!relocationControlState.has(control)) relocationControlState.set(control, Boolean(control.disabled));
          control.disabled = true;
        } else if (relocationControlState.has(control)) {
          control.disabled = relocationControlState.get(control);
          relocationControlState.delete(control);
        }
      });
    };

    const exitRelocationMode = () => {
      if (!relocationState) return;
      resetRelocationDestination();
      byCode.forEach(mesh => { if (mesh?.visible) mesh.material = levelMaterial; });
      relocationState = null;
      relocationBusy = false;
      if (relocationModeBar) relocationModeBar.hidden = true;
      resetRelocationLocationSearch();
      if (relocationReason) relocationReason.value = '';
      setRelocationModalOpen(false);
      setRelocationControlsDisabled(false);
      renderer.domElement.style.cursor = 'grab';
      if (selected) applySmartFocus(selected);
      updateRelocateAction();
    };

    const beginRelocation = () => {
      if (!canRelocate || !selected || !selectedStock || relocationBusy) return;
      const commitmentMessage = stockCommitmentText(selectedStock);
      if (commitmentMessage) {
        showSearchMessage(commitmentMessage, 'warning');
        updateRelocateAction();
        return;
      }
      clearSearchState({clearInput:false, clearSelection:false});
      restoreRackRowVisibility();
      relocationState = {
        sourceMesh:selected,
        sourceStock:{...selectedStock},
        destinationMesh:null,
        eligibleLocationIds:new Set(),
      };
      selected.material = relocationSourceMaterial;
      resetRelocationLocationSearch();
      if (relocationSelectedDestination) { relocationSelectedDestination.hidden = true; relocationSelectedDestination.textContent = ''; }
      if (relocationContinue) relocationContinue.hidden = true;
      if (relocationModeText) relocationModeText.textContent = `Relocating ${selectedStock.item_code || selectedStock.item_name} / Batch ${selectedStock.batch || '—'} · ${qty(selectedStock.remaining_qty)} ${selectedStock.stock_uom||'pcs'}`;
      if (relocationModeBar) relocationModeBar.hidden = false;
      sheetState(false);
      if (relocateAction) relocateAction.hidden = true;
      setRelocationControlsDisabled(true);
      setStatusPill('Relocation Mode', 'relocating');
      animateCameraTo('overview');
      showSearchMessage('Relocation mode: SOURCE is red. Active occupied or empty destination shelves are green. Click a shelf or search an active Location Code.', 'info');
      refreshRelocationAvailability();
    };

    const applyRelocationDestination = (destinationMesh, {focus = false} = {}) => {
      if (!relocationState || !destinationMesh?.userData?.locationId) return false;
      const sourceLocationId = relocationLocationId(relocationState.sourceMesh);
      const destinationLocationId = relocationLocationId(destinationMesh);
      if (!sourceLocationId || sourceLocationId === destinationLocationId) {
        showSearchMessage('Select a different destination location.', 'warning');
        return false;
      }
      if (!isEligibleRelocationDestination(destinationMesh)) {
        showSearchMessage('Destination must be a different, active location in the same warehouse.', 'warning');
        return false;
      }
      resetRelocationDestination();
      relocationState.destinationMesh = destinationMesh;
      destinationMesh.material = relocationDestinationMaterial;
      const label = destinationMesh.userData.locationLabel || destinationMesh.userData.positionCode || 'Selected destination';
      if (relocationSelectedDestination) { relocationSelectedDestination.textContent = `Destination: ${label}`; relocationSelectedDestination.hidden = false; }
      if (relocationContinue) relocationContinue.hidden = false;
      if (focus) focusCameraOnMesh(destinationMesh, {source:'click', duration:360});
      return true;
    };

    const openRelocationConfirmation = destinationMesh => {
      if (!applyRelocationDestination(destinationMesh)) return;
      const stock = relocationState.sourceStock;
      if (relocationItem) relocationItem.textContent = `${stock.item_code || ''}${stock.item_name ? ` — ${stock.item_name}` : ''}`;
      if (relocationBatch) relocationBatch.textContent = stock.batch || '—';
      relocationQty.setAttribute('aria-label','Relocation quantity in '+(stock.stock_uom||'PCS'));
      if (!relocationQuantity) return showSearchMessage('Relocation controls need a page refresh.', 'warning');
      try { relocationQuantity.setSource(stock.remaining_qty,stock.raw_lot?stock.stock_uom:''); }
      catch (error) { return showSearchMessage(error.message, 'warning'); }
      if (relocationFrom) relocationFrom.textContent = relocationState.sourceMesh.userData.locationLabel || stock.location_label || '—';
      if (relocationTo) relocationTo.textContent = destinationMesh.userData.locationLabel || destinationMesh.userData.positionCode || '—';
      if (relocationReason) relocationReason.value = '';
      if (relocationError) { relocationError.hidden = true; relocationError.textContent = ''; }
      setRelocationModalOpen(true);
    };

    const closeRelocationConfirmation = () => {
      if (relocationBusy) return;
      setRelocationModalOpen(false);
      resetRelocationDestination();
      if (relocationState?.sourceMesh) relocationState.sourceMesh.material = relocationSourceMaterial;
    };

    const meshForLocationId = locationId => {
      let found = null;
      byCode.forEach(mesh => {
        if (!found && relocationLocationId(mesh) === String(locationId)) found = mesh;
      });
      if(!found) found=managementTargets.find(mesh=>mesh.userData?.storageAisle === true && relocationLocationId(mesh)===String(locationId)) || null;
      return found;
    };

    const selectTypedRelocationDestination = entry => {
      if (!relocationState || !entry?.id) return;
      const mesh = meshForLocationId(String(entry.id));
      if (!mesh || !mesh.visible || !mesh.userData.active) {
        clearRelocationLocationResults();
        showSearchMessage('Active ERP destination exists but is not available in this 3D layout.', 'warning');
        return;
      }
      clearRelocationLocationResults();
      if (relocationLocationInput) relocationLocationInput.value = entry.label || entry.position_code || '';
      // The committed active-location server lookup is authoritative; make the exact
      // BIGINT Location immediately eligible even if the overview snapshot is
      // still in flight. Confirmation revalidates again under row locks.
      relocationState.eligibleLocationIds?.add(String(entry.id));
      paintRelocationAvailability();
      if (applyRelocationDestination(mesh, {focus:mesh.userData.storageAisle!==true})) {
        showSearchMessage(`Destination selected: ${entry.label || mesh.userData.locationLabel || mesh.userData.positionCode}. Confirm when ready, or click another shelf to change it.`, 'info');
      }
    };

    const renderRelocationLocationResults = rows => {
      if (!relocationLocationResults) return;
      relocationLocationResults.innerHTML = '';
      (rows || []).forEach(entry => {
        const button = document.createElement('button');
        button.type = 'button';
        const label = document.createElement('strong');
        label.textContent = entry.label || entry.position_code || 'Location';
        const meta = document.createElement('small');
        meta.textContent = relocationState?.sourceStock?.raw_lot ? entry.location_ref : `${qty(entry.current_qty || 0)} pcs currently`;
        // Occupancy can span several units. Never label a mixed balance as pieces.
        if (compact() && !relocationState?.sourceStock?.raw_lot)
          meta.textContent = entry.location_ref || (Number(entry.current_qty)>0 ? 'Stock present' : 'Empty');
        button.append(label, meta);
        button.addEventListener('click', () => selectTypedRelocationDestination(entry));
        relocationLocationResults.appendChild(button);
      });
      relocationLocationResults.hidden = !(rows || []).length;
    };

    let relocationLookupEpoch = 0;
    const runRelocationLocationSearch = async (page, query) => {
      if (!relocationState || !relocationLocationLookupUrl || !relocationLocationInput) return;
      const lookupEpoch = ++relocationLookupEpoch;
      const lookupState = relocationState;
      const sourceLocationId = relocationLocationId(relocationState.sourceMesh);
      if (relocationLocationFind) { relocationLocationFind.disabled = true; relocationLocationFind.textContent = 'Finding…'; }
      clearRelocationLocationResults();
      try {
        const params = `q=${encodeURIComponent(query)}&page=${encodeURIComponent(page)}&source_location_id=${encodeURIComponent(sourceLocationId)}&relocation=1&raw=${relocationState.sourceStock?.raw_lot?1:0}`;
        const data = await fetchJson(withQuery(relocationLocationLookupUrl, params));
        if (lookupEpoch !== relocationLookupEpoch || relocationState !== lookupState || query !== relocationLocationInput.value.trim()) return;
        const rows = Array.isArray(data.results) ? data.results : [];
        if (!rows.length) {
          showSearchMessage(data.message || 'Location not found.', 'warning');
          return;
        }
        const exact = data.exact_match_id ? rows.find(row => String(row.id) === String(data.exact_match_id)) : null;
        if (exact) {
          selectTypedRelocationDestination(exact);
          return;
        }
        renderRelocationLocationResults(rows);
        window.ApexLocationPicker.pages(relocationLocationResults, data, target => runRelocationLocationSearch(target, query));
        showSearchMessage(`Select the exact destination location from ${rows.length} match${rows.length === 1 ? '' : 'es'}.`, 'info');
      } catch (error) {
        if (lookupEpoch !== relocationLookupEpoch || relocationState !== lookupState) return;
        console.error('Relocation location search failed:', error);
        showSearchMessage(error.message || 'Unable to search active warehouse locations.', 'error');
      } finally {
        if (relocationLocationFind) { relocationLocationFind.disabled = false; relocationLocationFind.textContent = 'Search'; }
      }
    };

    const refreshLocationHasStock = async locationId => {
      const mesh = meshForLocationId(locationId);
      if (!mesh) return null;
      const url = stockUrlTemplate.replace('__LOCATION_ID__', encodeURIComponent(String(locationId)));
      const data = await fetchJson(withQuery(url, 'page=1'));
      mesh.userData.hasStock = data.status === 'STOCK_EXISTS';
      return data;
    };

    const confirmRelocation = async () => {
      if (!relocationState?.sourceStock || !relocationState?.destinationMesh || relocationBusy) return;
      const reason = String(relocationReason?.value || '').trim();
      if (!reason) {
        if (relocationError) { relocationError.hidden = false; relocationError.textContent = 'Relocation Reason is required.'; }
        relocationReason?.focus();
        return;
      }
      let quantityRequest;
      try {
        if (!relocationQuantity) throw new Error('Relocation controls need a page refresh.');
        quantityRequest = relocationQuantity.request({
          allocation: String(relocationState.sourceStock.inventory_allocation_id),
          source: String(relocationState.sourceMesh.userData.locationId),
          destination: String(relocationState.destinationMesh.userData.locationId), reason,
        });
      } catch (error) {
        if (relocationError) { relocationError.hidden = false; relocationError.textContent = error.message; }
        relocationQty?.focus(); return;
      }
      relocationBusy = true;
      if (confirmRelocationButton) { confirmRelocationButton.disabled = true; confirmRelocationButton.textContent = 'Relocating…'; }
      if (relocationError) { relocationError.hidden = true; relocationError.textContent = ''; }
      const sourceMesh = relocationState.sourceMesh;
      const destinationMesh = relocationState.destinationMesh;
      const stock = relocationState.sourceStock;
      const sourceLocationId = String(sourceMesh.userData.locationId);
      const destinationLocationId = String(destinationMesh.userData.locationId);
      let committed = false;
      try {
        const data = await postJson(relocateUrl, {
          inventory_allocation_id:String(stock.inventory_allocation_id),
          source_location_id:sourceLocationId,
          destination_location_id:destinationLocationId,
          ...quantityRequest,
          reason,
        });
        committed = true;
        setRelocationModalOpen(false);
        // Source may still hold unrelated stock. Refresh only that affected shelf;
        // destination is guaranteed occupied by the committed moved stock and its
        // detailed panel is refreshed by selectMesh() below.
        await refreshLocationHasStock(sourceLocationId).catch(error => console.warn('Unable to refresh relocation source shelf immediately:', error));
        destinationMesh.userData.hasStock = true;
        syncSymbolicCartons(THREE, cartonGroup, byCode, shared.carton, cartonMaterial);
        selectedStock = null;
        exitRelocationMode();
        clearSearchState({clearInput:false, clearSelection:false});
        selectMesh(destinationMesh, {previewQuery:''});
        focusCameraOnMesh(destinationMesh, {source:'click'});
        showSearchMessage('Relocation saved. Find Current Stock will now resolve from the updated Inventory location.', 'info');
        window.erpPhase4?.toast?.(data.message || 'Stock relocated successfully.');
      } catch (error) {
        relocationBusy = false;
        if (committed) {
          setRelocationModalOpen(false);
          showSearchMessage('Relocation saved. Refresh the 3D Warehouse to update its displayed stock.', 'warning');
          return;
        }
        if (relocationError) { relocationError.hidden = false; relocationError.textContent = error.message || 'The relocation result could not be confirmed. Retry this same confirmation to safely check its result.'; }
        if (/destination location|no longer available|occupied/i.test(String(error?.message || ''))) {
          refreshRelocationAvailability({quiet:true});
        }
      } finally {
        if (confirmRelocationButton) { confirmRelocationButton.disabled = relocationBusy; confirmRelocationButton.textContent = 'Confirm Relocation'; }
      }
    };

    relocateButton?.addEventListener('click', beginRelocation);
    const findDestination=()=>{if(compact())relocationLocationInput.blur();void runRelocationLocationSearch(1, relocationLocationInput.value.trim());};
    window.ApexEnter.bind(relocationLocationInput,findDestination);
    listen(relocationLocationFind,'click',findDestination);
    relocationLocationInput?.addEventListener('input', () => {
      relocationLookupEpoch++;
      clearRelocationLocationResults();
      if (relocationState?.destinationMesh) {
        resetRelocationDestination();
        if (relocationState?.sourceMesh) relocationState.sourceMesh.material = relocationSourceMaterial;
      }
    });
    relocationContinue?.addEventListener('click', () => {
      if (relocationState?.destinationMesh) openRelocationConfirmation(relocationState.destinationMesh);
    });
    cancelRelocationButton?.addEventListener('click', () => {
      exitRelocationMode();
      showSearchMessage('Relocation cancelled. No Inventory location was changed.', 'info');
    });
    document.querySelectorAll('[data-relocation-modal-close]').forEach(button => button.addEventListener('click', closeRelocationConfirmation));
    confirmRelocationButton?.addEventListener('click', confirmRelocation);

    const wallSideFromPosition = position => {
      const offset = position.clone().sub(contentCenter);
      const horizontal = Math.hypot(offset.x, offset.z);
      if (offset.y > Math.max(warehouse.rackHeight * 1.4, horizontal * 1.15)) return null;
      if (Math.abs(offset.z) >= Math.abs(offset.x)) return offset.z < 0 ? 'front' : 'back';
      return offset.x < 0 ? 'left' : 'right';
    };

    const focusCameraOnMesh = (mesh, options = {}) => {
      if (!mesh) return;
      focusLabelMode = true;
      if (!relocationState) applySmartFocus(mesh);

      const focus = rackCamera.resolveRackFocus(THREE, {
        mesh, camera, racks:rackGroup.children, structures:structureGroup.children,
        hit:options.hit || null, minDistance:controls.minDistance,
      });
      if (!focus) return;
      const cameraPosition = focus.position, target = focus.target;
      controls.maxDistance = Math.max(controls.maxDistance, focus.distance * 1.2);
      camera.far = Math.max(camera.far, focus.distance + contentSize.length() + 20);
      camera.updateProjectionMatrix();
      // Keep the exact selected Location and its high-priority label on the
      // same resolved aisle face, including mirrored and rotated rack rows.
      const labelWorld = mesh.getWorldPosition(new THREE.Vector3())
        .addScaledVector(focus.normal, 1.48)
        .add(new THREE.Vector3(0, Math.max(.62, levelStep * .40), 0));
      selectedFocusLabel.position.copy(rackGroup.worldToLocal(labelWorld));
      const hiddenWall = wallSideFromPosition(cameraPosition);
      const fromSearch = options.source === 'search';
      startCameraTween(cameraPosition, target.clone(), {
        duration:options.duration || 560,
        wall:{hidden:hiddenWall, top:false},
        searchTransition:fromSearch,
        arc:true,
        onDone:fromSearch ? () => setSearchNavBusy(false) : null,
      });
      activateViewButton(null);
    };

    const updatePointer = event => {
      const rect = renderer.domElement.getBoundingClientRect();
      pointer.x = ((event.clientX - rect.left) / rect.width) * 2 - 1;
      pointer.y = -((event.clientY - rect.top) / rect.height) * 2 + 1;
    };

    renderer.domElement.addEventListener('pointerdown', event => {
      pointerDown = {x:event.clientX, y:event.clientY};
    });
    renderer.domElement.addEventListener('pointermove', event => {
      if (event.pointerType==='touch'||event.buttons) return;
      updatePointer(event);
      raycaster.setFromCamera(pointer, camera);
      const shelfHit = raycaster.intersectObjects(focusRaycastTargets(), false)[0];
      const areaHit = !relocationState ? raycaster.intersectObjects(managementTargets, false)[0] : null;
      hoveredArea = areaHit && (!shelfHit || areaHit.distance < shelfHit.distance) ? areaHit.object : null;
      highlightAreas();
      if (hoveredArea) {
        if (hovered && hovered !== selected) hovered.material = levelMaterial;
        hovered = null; renderer.domElement.style.cursor='pointer';
        if (hoverChip) {hoverChip.hidden=false;hoverChip.textContent=`${hoveredArea.userData.managementArea.label} · View details`;hoverChip.style.left=`${event.offsetX}px`;hoverChip.style.top=`${event.offsetY}px`;}
        return;
      }
      const hit = shelfHit?.object || null;
      if (hovered && hovered !== selected && hovered !== relocationState?.destinationMesh) hovered.material = relocationState ? relocationMaterialForMesh(hovered) : levelMaterial;
      hovered = hit;
      if (relocationState) {
        const isSource = hit && relocationLocationId(hit) === relocationLocationId(relocationState.sourceMesh);
        const isFree = hit && isEligibleRelocationDestination(hit);
        renderer.domElement.style.cursor = hit ? (isFree ? 'pointer' : 'not-allowed') : 'grab';
        if (hit && isFree && hit !== relocationState.destinationMesh) hit.material = relocationDestinationMaterial;
      } else {
        renderer.domElement.style.cursor = hit ? 'pointer' : 'grab';
        if (hit && hit !== selected) hit.material = hoverMaterial;
      }
      if (hoverChip) {
        hoverChip.hidden = !hit;
        if (hit) {
          if (relocationState) {
            const isSource = relocationLocationId(hit) === relocationLocationId(relocationState.sourceMesh);
            const isFree = isEligibleRelocationDestination(hit);
            hoverChip.textContent = isSource
              ? `${hit.userData.positionCode} · SOURCE`
              : (isFree ? `${hit.userData.positionCode} · FREE destination · Click to select` : `${hit.userData.positionCode} · Occupied / unavailable`);
          } else {
            hoverChip.textContent = `${hit.userData.positionCode} · Click to focus`;
          }
          hoverChip.style.left = `${event.offsetX}px`;
          hoverChip.style.top = `${event.offsetY}px`;
        }
      }
    });
    renderer.domElement.addEventListener('pointerleave', () => {
      hoveredArea=null;highlightAreas();
      if (hovered && hovered !== selected && hovered !== relocationState?.destinationMesh) hovered.material = relocationState ? relocationMaterialForMesh(hovered) : levelMaterial;
      hovered = null;
      renderer.domElement.style.cursor = 'grab';
      if (hoverChip) hoverChip.hidden = true;
    });
    renderer.domElement.addEventListener('click', event => {
      if (event.button !== 0 || !pointerDown || Math.hypot(event.clientX - pointerDown.x, event.clientY - pointerDown.y) > 5) return;
      updatePointer(event);
      raycaster.setFromCamera(pointer, camera);
      const hit = raycaster.intersectObjects(focusRaycastTargets(), false)[0];
      const areaHit = !relocationState ? raycaster.intersectObjects(managementTargets, false)[0] : null;
      if (areaHit && (!hit || areaHit.distance < hit.distance)) {
        root.dispatchEvent(new CustomEvent('apex:warehouse-area-select', {detail:areaHit.object.userData.managementArea}));
        return;
      }
      if (!hit) return;
      selectedArea=null;highlightAreas();
      if (relocationState) {
        const sourceLocationId = relocationLocationId(relocationState.sourceMesh);
        const destinationLocationId = relocationLocationId(hit.object);
        if (!destinationLocationId || destinationLocationId === sourceLocationId) {
          showSearchMessage('Select a different destination location.', 'warning');
          return;
        }
        if (!isEligibleRelocationDestination(hit.object)) {
          showSearchMessage('Destination location is occupied or not available for relocation.', 'warning');
          return;
        }
        openRelocationConfirmation(hit.object);
        return;
      }
      if (searchResults.length) clearSearchState({clearInput:false, clearSelection:false});
      selectMesh(hit.object, {previewQuery:''});
      // Manual click uses the exact same safe focus path as search navigation.
      focusCameraOnMesh(hit.object, {source:'click', hit});
    });

    stockPrev?.addEventListener('click', () => {
      if (selectedStockPage > 1) renderStock(selectedStockPage - 1, {previewQuery:activePreviewQuery});
    });
    stockNext?.addEventListener('click', () => renderStock(selectedStockPage + 1, {previewQuery:activePreviewQuery}));

    window.addEventListener('pagehide', event => {
      pageDisposed = true;
      if (animationFrameId) cancelAnimationFrame(animationFrameId);
      if(event.persisted)return; // Keep the same scene and camera in BFCache.
      workerSystem.dispose();
      ceilingLightGroup.removeFromParent();
      ceilingStripGeometry.dispose?.();
      ceilingStripMaterial.dispose?.();
      observer.disconnect();intersectionObserver.disconnect();lifetime.abort();
      controls.dispose?.();scene.traverse(o=>{if(o.isInstancedMesh)o.dispose?.();});
      renderer.dispose?.();
    });
    window.addEventListener('pageshow',event=>{if(event.persisted&&pageDisposed){pageDisposed=false;lastFrameAt=performance.now();resize();animate(lastFrameAt);}});

    const renderSearchState = () => {
      if (!searchState) return;
      const hasResults = searchResults.length > 0;
      searchState.hidden = !hasResults;
      if (!hasResults) return;
      if (searchCount) searchCount.textContent = `${searchResults.length} Location${searchResults.length === 1 ? '' : 's'} Found`;
      if (searchPosition) {
        const current = searchResults[searchIndex];
        searchPosition.textContent = `Result ${searchIndex + 1} of ${searchResults.length}${current ? ` · ${current.location_label}` : ''}`;
      }
      setSearchNavBusy(searchBusy);
    };

    const showSearchMessage = (message, kind = '') => {
      if (!searchMessage) return;
      searchMessage.hidden = !message;
      if (kind === 'info' && message?.startsWith('Searching ') && window.ApexModuleLoading)
        searchMessage.replaceChildren(window.ApexModuleLoading.localCard('Warehouse', true));
      else searchMessage.textContent = message || '';
      searchMessage.className = `warehouse-search-message${kind ? ` is-${kind}` : ''}`;
    };

    const focusSearchResult = index => {
      if (!searchResults.length) return;
      searchIndex = Math.max(0, Math.min(index, searchResults.length - 1));
      const result = searchResults[searchIndex];
      renderSearchState();
      // A duplicate position code may not substitute another location.
      const shelf = byCode.get(result.position_code);
      const mesh = String(shelf?.userData.locationId)===String(result.location_id) ? shelf : managementTargets.find(
        item => item.userData?.storageAisle === true && String(item.userData.locationId) === String(result.location_id)
      );
      if (!mesh || !mesh.visible || !mesh.userData.active) {
        console.warn('Active ERP location found but 3D object is unavailable.', result);
        clearSelection();showSearchMessage('Active ERP location found but its shelf is not mapped.', 'warning');
        setSearchNavBusy(false);
        return;
      }
      showSearchMessage('');
      selectMesh(mesh, {previewQuery:appliedSearchQuery});
      focusCameraOnMesh(mesh, {source:'search'});
    };

    const runSearch = async () => {
      dismissKeyboard();
      if(pageDisposed || relocationState)return;
      if(!textView.hidden)return textSearch();
      const ticket = ++searchRequestVersion;
      const query = String(searchInput?.value || '').trim();
      if (!query) {
        clearSearchState({clearInput:false, clearSelection:false});
        showSearchMessage('Enter an Item Code, NUPCO, Item Name or Batch.', 'info');
        return;
      }
      if (searchButton) searchButton.disabled = true;
      showSearchMessage('Searching this warehouse…', 'info');
      try {
        const data = await fetchJson(withQuery(searchUrl, `q=${encodeURIComponent(query)}`));
        if (ticket !== searchRequestVersion) return;
        appliedSearchQuery = query;
        searchResults = Array.isArray(data.results) ? data.results : [];
        searchIndex = searchResults.length ? 0 : -1;
        if (!searchResults.length) {
          if (searchState) searchState.hidden = true;
          showSearchMessage(`No current active warehouse inventory found for "${query}".`, 'empty');
          return;
        }
        showSearchMessage(data.truncated ? `Showing the first ${data.limit} active Location matches.` : '');
        renderSearchState();
        focusSearchResult(0);
      } catch (error) {
        if (ticket !== searchRequestVersion) return;
        console.error('Warehouse stock search failed:', error);
        searchResults = [];
        searchIndex = -1;
        if (searchState) searchState.hidden = true;
        showSearchMessage('Unable to search live Inventory right now.', 'error');
      } finally {
        if (searchButton) searchButton.disabled = false;
      }
    };

    function clearSearchState(options = {}) {
      ++searchRequestVersion; appliedSearchQuery = '';
      searchResults = [];
      searchIndex = -1;
      searchBusy = false;
      if (options.clearInput && searchInput) searchInput.value = '';
      if (searchState) searchState.hidden = true;
      showSearchMessage('');
      setSearchNavBusy(false);
      if (options.clearSelection) clearSelection();
    }

    window.ApexEnter.bind(searchInput, runSearch);
    listen(searchButton,'click',()=>{if(textView.hidden)void runSearch();});
    searchClear?.addEventListener('click', () => {clearSearchState({clearInput:true, clearSelection:true});animateCameraTo('front-overview');});
    searchPrev?.addEventListener('click', () => {
      if (!searchBusy && searchIndex > 0) focusSearchResult(searchIndex - 1);
    });
    searchNext?.addEventListener('click', () => {
      if (!searchBusy && searchIndex >= 0 && searchIndex < searchResults.length - 1) focusSearchResult(searchIndex + 1);
    });

    document.querySelector('[data-map-refresh]')?.addEventListener('click', event => {
      const button = event.currentTarget;
      button.disabled = true;
      window.location.reload();
    });

    const clampNavigation = () => {
      controls.target.x = THREE.MathUtils.clamp(controls.target.x, Math.min(-warehouse.width/2,contentBounds.min.x)-7,Math.max(warehouse.width/2,contentBounds.max.x)+7);
      controls.target.y = THREE.MathUtils.clamp(controls.target.y, 0, Math.max(warehouse.rackHeight, contentBounds.max.y) + 4);
      controls.target.z = THREE.MathUtils.clamp(controls.target.z, Math.min(-warehouse.depth/2,contentBounds.min.z)-8,Math.max(warehouse.depth/2,contentBounds.max.z)+8);
      camera.position.y = Math.max(1.15, camera.position.y);
    };

    const wallTargetOpacity = (name, now) => {
      if (wallState.top) return .54;
      const hidden = wallState.mode === 'fixed' ? wallState.fixedHidden : wallState.currentHidden;
      return hidden === name ? .045 : .62;
    };

    const updateDynamicWallDecision = now => {
      if (wallState.mode !== 'dynamic') return;
      const candidate = wallSideFromPosition(camera.position);
      if (candidate !== wallState.pendingHidden) {
        wallState.pendingHidden = candidate;
        wallState.pendingSince = now;
        return;
      }
      if (now - wallState.pendingSince >= 140 && candidate !== wallState.currentHidden) {
        wallState.currentHidden = candidate;
      }
    };

    const updateWallOpacity = now => {
      updateDynamicWallDecision(now);
      Object.entries(shell.walls).forEach(([name, wall]) => {
        const target = wallTargetOpacity(name, now);
        wall.material.opacity += (target - wall.material.opacity) * .13;
        wall.visible = wall.material.opacity > .012;
      });
    };

    const smoothstep = t => t * t * (3 - 2 * t);
    const animate = now => {
      if (pageDisposed || document.hidden || !viewerVisible || tabSuspended || contextLost) {animationFrameId=0;return;}
      animationFrameId = requestAnimationFrame(animate);
      if(software&&now-lastFrameAt<(cameraTween?90:240)&&lastFrameAt!==now)return;
      if(lowPower&&now!==lastFrameAt&&now-lastFrameAt<31&&!cameraTween)return;
      const frameDelta = Math.min(.05, Math.max(.001, (now - lastFrameAt) / 1000));
      lastFrameAt = now;
      if (cameraTween) {
        const t = Math.max(0, Math.min(1, (now - cameraTween.started) / cameraTween.duration));
        const eased = smoothstep(t);
        controls.target.lerpVectors(cameraTween.fromTarget, cameraTween.toTarget, eased);
        if (cameraTween.arc) {
          const from = cameraTween.fromOrbit, to = cameraTween.toOrbit;
          const orbit = new THREE.Spherical(
            THREE.MathUtils.lerp(from.radius, to.radius, eased),
            THREE.MathUtils.lerp(from.phi, to.phi, eased),
            THREE.MathUtils.lerp(from.theta, to.theta, eased),
          );
          camera.position.copy(controls.target).add(new THREE.Vector3().setFromSpherical(orbit));
        } else camera.position.lerpVectors(cameraTween.fromPosition, cameraTween.toPosition, eased);
        if (t >= 1) {
          const done = cameraTween.onDone;
          cameraTween = null;
          if (done) done();
        }
      }
      clampNavigation();
      controls.update();
      updateAdaptiveLabels(THREE, camera, adaptiveLabels, {
        selected,
        hovered,
        focusLabelMode,
        selectedFocusLabel,
        contentCenter,
        contentSize,
      });
      if(adjustedOverview){
        adjustedOverview=false;
        if(compact()&&!cameraTween&&!selected&&root.querySelector('[data-camera-view=overview].is-active'))setCameraInstant('overview');
      }
      manageLabels();
      updateWallOpacity(now);
      updateWarehouseLighting(now);
      workerSystem.update(now, frameDelta);
      renderer.render(scene, camera);
    };

    document.addEventListener("visibilitychange",()=>{
      if(document.hidden){cancelAnimationFrame(animationFrameId);animationFrameId=0;}
      else if(!pageDisposed&&!animationFrameId){lastFrameAt=performance.now();animationFrameId=requestAnimationFrame(animate);}
    });

    clearSelection();
    if (loading) loading.hidden = true;
    root.dataset.viewerReady='true';setGraphicFallback(false);
    animate(performance.now());
    clearTimeout(viewerDeadline);
    initialLoading?.done();
  }


  function createAmbientWorkerSystem(THREE, scene, visualLayout, warehouse, options = {}) {
    const MAX_WORKERS = 3;
    const requestedCount = Math.max(0, Math.min(MAX_WORKERS, Number(options.defaultCount || 2)));
    const group = new THREE.Group();
    group.name = 'AmbientWarehouseWorkers';
    group.userData.decorativeOnly = true;
    const existing = scene.getObjectByName(group.name);
    if (existing) existing.removeFromParent();
    scene.add(group);

    const graph = buildWorkerRouteGraph(visualLayout, warehouse);
    const spawnable = graph.nodes.filter(node => node.neighbors.length > 0);
    const workers = [];
    const now = performance.now();
    const count = spawnable.length ? Math.min(requestedCount, spawnable.length, MAX_WORKERS) : 0;
    const prototype = count ? createLowPolyWorkerPrototype(THREE, Boolean(options.castShadows)) : null;
    const vestColors = [0xf0b429, 0xe77f28, 0xd9a514];
    const helmetColors = [0xf4f5f7, 0xffd45c, 0xe8edf2];

    const randomRange = (min, max) => min + Math.random() * (max - min);
    const randomInt = (min, max) => Math.floor(randomRange(min, max + 1));
    const chooseSpawnIndex = index => {
      if (spawnable.length <= count) return index % spawnable.length;
      const stride = Math.max(1, Math.floor(spawnable.length / count));
      return Math.min(spawnable.length - 1, (index * stride + Math.floor(stride / 2)) % spawnable.length);
    };

    for (let index = 0; index < count; index += 1) {
      const object = prototype.clone(true);
      object.name = `DecorativeWarehouseWorker_${index + 1}`;
      object.userData = {decorativeWorker:true, workerIndex:index};
      object.scale.setScalar(.94 + index * .015);
      object.traverse(child => {
        child.userData = {...(child.userData || {}), decorativeWorker:true};
        child.raycast = () => {};
      });
      const vest = object.getObjectByName('WorkerVest');
      if (vest?.material) {
        vest.material = vest.material.clone();
        vest.material.color.setHex(vestColors[index % vestColors.length]);
      }
      const helmet = object.getObjectByName('WorkerHelmet');
      if (helmet?.material) {
        helmet.material = helmet.material.clone();
        helmet.material.color.setHex(helmetColors[index % helmetColors.length]);
      }
      const spawnNode = spawnable[chooseSpawnIndex(index)];
      const graphIndex = graph.nodes.indexOf(spawnNode);
      object.position.set(spawnNode.x, 0, spawnNode.z);
      object.rotation.y = index % 2 ? Math.PI : 0;
      group.add(object);
      workers.push({
        object,
        leftLeg:object.getObjectByName('WorkerLegL'),
        rightLeg:object.getObjectByName('WorkerLegR'),
        leftArm:object.getObjectByName('WorkerArmL'),
        rightArm:object.getObjectByName('WorkerArmR'),
        currentIndex:graphIndex,
        previousIndex:-1,
        targetIndex:-1,
        speed:randomRange(.68, .86),
        phase:randomRange(0, Math.PI * 2),
        pauseUntil:index === 0 ? 0 : now + randomRange(450, 1350),
        stepsUntilPause:randomInt(2, 4),
        stepsTaken:0,
      });
    }

    let enabled = Boolean(options.enabled) && workers.length > 0;
    group.visible = enabled;
    const chooseNext = state => {
      const current = graph.nodes[state.currentIndex];
      if (!current?.neighbors?.length) return false;
      let candidates = current.neighbors.filter(value => value !== state.previousIndex);
      if (!candidates.length) candidates = current.neighbors.slice();
      state.targetIndex = candidates[Math.floor(Math.random() * candidates.length)];
      return Number.isInteger(state.targetIndex);
    };
    workers.forEach(state => chooseNext(state));

    const resetPose = (state, delta) => {
      const amount = Math.min(1, delta * 5.5);
      [state.leftLeg, state.rightLeg, state.leftArm, state.rightArm].forEach(part => {
        if (part) part.rotation.x = THREE.MathUtils.lerp(part.rotation.x, 0, amount);
      });
      state.object.position.y = THREE.MathUtils.lerp(state.object.position.y, 0, Math.min(1, delta * 7));
    };
    const updateWalkPose = (state, delta) => {
      state.phase += delta * state.speed * 6.25;
      const swing = Math.sin(state.phase) * .52;
      if (state.leftLeg) state.leftLeg.rotation.x = swing;
      if (state.rightLeg) state.rightLeg.rotation.x = -swing;
      if (state.leftArm) state.leftArm.rotation.x = -swing * .64;
      if (state.rightArm) state.rightArm.rotation.x = swing * .64;
      state.object.position.y = Math.abs(Math.sin(state.phase * 2)) * .008;
    };

    const api = {
      maxCount:MAX_WORKERS,
      count:workers.length,
      get enabled() { return enabled; },
      setEnabled(value) {
        enabled = Boolean(value) && workers.length > 0;
        group.visible = enabled;
      },
      update(frameNow, delta) {
        if (!enabled || !workers.length) return;
        const safeDelta = Math.min(.05, Math.max(.001, Number(delta || 0)));
        workers.forEach(state => {
          if (frameNow < state.pauseUntil) {
            resetPose(state, safeDelta);
            return;
          }
          if (!Number.isInteger(state.targetIndex) || state.targetIndex < 0) {
            if (!chooseNext(state)) {
              resetPose(state, safeDelta);
              return;
            }
          }
          const target = graph.nodes[state.targetIndex];
          if (!target) {
            state.targetIndex = -1;
            resetPose(state, safeDelta);
            return;
          }
          const dx = target.x - state.object.position.x;
          const dz = target.z - state.object.position.z;
          const distance = Math.hypot(dx, dz);
          if (distance < .055) {
            state.object.position.x = target.x;
            state.object.position.z = target.z;
            state.previousIndex = state.currentIndex;
            state.currentIndex = state.targetIndex;
            state.targetIndex = -1;
            state.stepsTaken += 1;
            if (state.stepsTaken >= state.stepsUntilPause) {
              state.stepsTaken = 0;
              state.stepsUntilPause = randomInt(2, 4);
              state.pauseUntil = frameNow + randomRange(1000, 4000);
              resetPose(state, safeDelta);
            } else {
              chooseNext(state);
            }
            return;
          }
          const desiredYaw = Math.atan2(dx, dz);
          const yawDelta = Math.atan2(Math.sin(desiredYaw - state.object.rotation.y), Math.cos(desiredYaw - state.object.rotation.y));
          const maxTurn = 2.05 * safeDelta;
          state.object.rotation.y += THREE.MathUtils.clamp(yawDelta, -maxTurn, maxTurn);
          const travel = Math.min(distance, state.speed * safeDelta);
          state.object.position.x += (dx / distance) * travel;
          state.object.position.z += (dz / distance) * travel;
          updateWalkPose(state, safeDelta);
        });
      },
      dispose() {
        group.removeFromParent();
        const geometries = new Set();
        const materials = new Set();
        group.traverse(child => {
          if (child.geometry) geometries.add(child.geometry);
          if (Array.isArray(child.material)) child.material.forEach(material => materials.add(material));
          else if (child.material) materials.add(child.material);
        });
        geometries.forEach(geometry => geometry.dispose?.());
        materials.forEach(material => material.dispose?.());
        workers.length = 0;
      },
    };
    return api;
  }

  function createLowPolyWorkerPrototype(THREE, castShadows) {
    const root = new THREE.Group();
    root.name = 'WarehouseWorkerPrototype';
    const skin = new THREE.MeshStandardMaterial({color:0xb98163, roughness:.9, metalness:0});
    const shirt = new THREE.MeshStandardMaterial({color:0x39546f, roughness:.82, metalness:0});
    const vestMaterial = new THREE.MeshStandardMaterial({color:0xf0b429, roughness:.78, metalness:0});
    const pants = new THREE.MeshStandardMaterial({color:0x27313d, roughness:.9, metalness:0});
    const boot = new THREE.MeshStandardMaterial({color:0x161b22, roughness:.95, metalness:0});
    const helmetMaterial = new THREE.MeshStandardMaterial({color:0xf4f5f7, roughness:.7, metalness:0});
    const shadowMaterial = new THREE.MeshBasicMaterial({color:0x111827, transparent:true, opacity:.09, depthWrite:false});
    const makeMesh = (geometry, material, name = '') => {
      const mesh = new THREE.Mesh(geometry, material);
      mesh.name = name;
      mesh.receiveShadow = false;
      mesh.castShadow = Boolean(castShadows && ['WorkerTorso', 'WorkerHead'].includes(name));
      mesh.userData.decorativeWorker = true;
      mesh.raycast = () => {};
      return mesh;
    };

    const shadow = makeMesh(new THREE.CircleGeometry(.29, 16), shadowMaterial, 'WorkerSoftShadow');
    shadow.rotation.x = -Math.PI / 2;
    shadow.position.y = .006;
    shadow.scale.set(1, .55, 1);
    root.add(shadow);

    const torso = makeMesh(new THREE.BoxGeometry(.48, .68, .28), shirt, 'WorkerTorso');
    torso.position.y = 1.20;
    root.add(torso);
    const vest = makeMesh(new THREE.BoxGeometry(.51, .43, .295), vestMaterial, 'WorkerVest');
    vest.position.set(0, 1.25, -.008);
    root.add(vest);

    const head = makeMesh(new THREE.SphereGeometry(.155, 10, 7), skin, 'WorkerHead');
    head.position.y = 1.68;
    root.add(head);
    const helmet = makeMesh(new THREE.CylinderGeometry(.18, .165, .105, 10), helmetMaterial, 'WorkerHelmet');
    helmet.position.y = 1.83;
    root.add(helmet);

    const addLeg = (side, name) => {
      const pivot = new THREE.Group();
      pivot.name = name;
      pivot.position.set(side * .125, .90, 0);
      const leg = makeMesh(new THREE.BoxGeometry(.17, .63, .19), pants, `${name}_Mesh`);
      leg.position.y = -.31;
      pivot.add(leg);
      const shoe = makeMesh(new THREE.BoxGeometry(.19, .12, .30), boot, `${name}_Boot`);
      shoe.position.set(0, -.61, .05);
      pivot.add(shoe);
      root.add(pivot);
    };
    const addArm = (side, name) => {
      const pivot = new THREE.Group();
      pivot.name = name;
      pivot.position.set(side * .31, 1.47, 0);
      const arm = makeMesh(new THREE.BoxGeometry(.14, .58, .16), shirt, `${name}_Mesh`);
      arm.position.y = -.28;
      pivot.add(arm);
      const hand = makeMesh(new THREE.SphereGeometry(.075, 8, 5), skin, `${name}_Hand`);
      hand.position.y = -.59;
      pivot.add(hand);
      root.add(pivot);
    };
    addLeg(-1, 'WorkerLegL');
    addLeg(1, 'WorkerLegR');
    addArm(-1, 'WorkerArmL');
    addArm(1, 'WorkerArmR');
    root.userData.decorativeWorkerPrototype = true;
    return root;
  }

  function buildWorkerRouteGraph(visualLayout, warehouse) {
    const clearance = .72;
    const boundaryMargin = 1.15;
    const obstacleTypes = new Set(['RACK', 'OFFICE', 'COLUMN', 'WALL']);
    const obstacles = (visualLayout?.objects || [])
      .filter(row => row.active !== false && obstacleTypes.has(String(row.type || '').toUpperCase()))
      .map(row => {
        const width = Math.max(.1, Number(row.width || 1));
        const depth = Math.max(.1, Number(row.depth || 1));
        const angle = Math.abs((Number(row.rotation_y || 0) * Math.PI / 180) % Math.PI);
        const cos = Math.abs(Math.cos(angle));
        const sin = Math.abs(Math.sin(angle));
        return {
          minX:Number(row.x || 0) - (cos * width + sin * depth) / 2 - clearance,
          maxX:Number(row.x || 0) + (cos * width + sin * depth) / 2 + clearance,
          minZ:Number(row.z || 0) - (sin * width + cos * depth) / 2 - clearance,
          maxZ:Number(row.z || 0) + (sin * width + cos * depth) / 2 + clearance,
        };
      });
    const minX = -warehouse.width / 2 + boundaryMargin;
    const maxX = warehouse.width / 2 - boundaryMargin;
    const minZ = -warehouse.depth / 2 + boundaryMargin;
    const maxZ = warehouse.depth / 2 - boundaryMargin;
    const spacing = Math.max(2.25, Math.min(3.25, Math.min(warehouse.width, warehouse.depth) / 5.5));
    const makeAxis = (min, max) => {
      if (max <= min) return [(min + max) / 2];
      const values = [];
      const count = Math.max(2, Math.ceil((max - min) / spacing));
      for (let index = 0; index <= count; index += 1) values.push(min + (max - min) * (index / count));
      return values;
    };
    const xs = makeAxis(minX, maxX);
    const zs = makeAxis(minZ, maxZ);
    const insideObstacle = (x, z) => obstacles.some(box => x >= box.minX && x <= box.maxX && z >= box.minZ && z <= box.maxZ);
    const segmentClear = (a, b) => {
      const distance = Math.hypot(b.x - a.x, b.z - a.z);
      const steps = Math.max(2, Math.ceil(distance / .28));
      for (let step = 0; step <= steps; step += 1) {
        const ratio = step / steps;
        const x = a.x + (b.x - a.x) * ratio;
        const z = a.z + (b.z - a.z) * ratio;
        if (insideObstacle(x, z)) return false;
      }
      return true;
    };

    const nodes = [];
    const byGrid = new Map();
    xs.forEach((x, ix) => zs.forEach((z, iz) => {
      if (insideObstacle(x, z)) return;
      const node = {x, z, ix, iz, neighbors:[]};
      byGrid.set(`${ix}:${iz}`, nodes.length);
      nodes.push(node);
    }));
    nodes.forEach((node, index) => {
      [[1,0],[-1,0],[0,1],[0,-1]].forEach(([dx, dz]) => {
        const candidateIndex = byGrid.get(`${node.ix + dx}:${node.iz + dz}`);
        if (!Number.isInteger(candidateIndex)) return;
        if (segmentClear(node, nodes[candidateIndex])) node.neighbors.push(candidateIndex);
      });
    });

    // Sparse/custom layouts can remove most grid nodes.  A perimeter corridor is a
    // safe fallback and still uses no pathfinding/physics or database route data.
    if (nodes.filter(node => node.neighbors.length).length < 4) {
      const fallback = [
        {x:minX,z:minZ},{x:0,z:minZ},{x:maxX,z:minZ},{x:maxX,z:0},
        {x:maxX,z:maxZ},{x:0,z:maxZ},{x:minX,z:maxZ},{x:minX,z:0},
      ].filter(point => !insideObstacle(point.x, point.z));
      if (fallback.length >= 3) {
        fallback.forEach((point, index) => { point.neighbors=[]; point.ix=index; point.iz=0; });
        fallback.forEach((point, index) => {
          const next = (index + 1) % fallback.length;
          const previous = (index - 1 + fallback.length) % fallback.length;
          if (segmentClear(point, fallback[next])) point.neighbors.push(next);
          if (segmentClear(point, fallback[previous])) point.neighbors.push(previous);
        });
        if (fallback.filter(node => node.neighbors.length).length >= 3) return {nodes:fallback, obstacles};
      }
    }
    return {nodes, obstacles};
  }


  function buildVisualRackLayout(
    THREE, group, visualLayout, warehouse, config, shared, blue, orange, shelfMaterial,
    levelMaterial, clickableLevels, labels, byCode
  ) {
    const rackRows = (visualLayout?.objects || []).filter(row => row.type === 'RACK' && row.active !== false);
    const globalLevelIndex = new Map((config.levelCodes || []).map((code, index) => [code, index]));
    rackRows.forEach(row => {
      const rackCode = String(row.key || '').replace(/^RACK:/, '');
      const rowKey = String(row.settings?.row_key || row.settings?.continuous_row_key || rackCode);
      const activeLevels = config.levelsByRack[rackCode] || [];
      if (!rackCode || !activeLevels.length) return;
      const width = Math.max(.8, Number(row.width || warehouse.rackDepth || 1.75));
      const depth = Math.max(1.4, Number(row.depth || warehouse.bayDepth || 4.15));
      const height = Math.max(3, Number(row.height || warehouse.rackHeight));
      const side = Number(row.settings?.default_side || 1) < 0 ? -1 : 1;
      const rack = new THREE.Group();
      rack.name = `VisualRack_${rackCode}`;
      rack.position.set(Number(row.x || 0), Number(row.y || 0), Number(row.z || 0));
      rack.rotation.y = THREE.MathUtils.degToRad(Number(row.rotation_y || 0));
      rack.userData = {visualRack:true, rackCode, rowKey, layoutObjectId:row.id, objectKey:row.key, physicalDimensions:{width, depth, height}};
      group.add(rack);

      const uprightGeo = new THREE.BoxGeometry(.17, height, .17);
      const footGeo = new THREE.BoxGeometry(.35, .08, .34);
      const shelfGeo = new THREE.BoxGeometry(Math.max(.55, width - .18), .085, Math.max(.8, depth - .18));
      const frontBeamGeo = new THREE.BoxGeometry(Math.max(.55, width - .04), .18, .15);
      const sideBeamGeo = new THREE.BoxGeometry(.15, .18, Math.max(.8, depth - .04));
      [[-width/2,-depth/2],[-width/2,depth/2],[width/2,-depth/2],[width/2,depth/2]].forEach(([x,z]) => {
        const upright = new THREE.Mesh(uprightGeo, blue); upright.position.set(x,height/2,z); upright.castShadow=true; upright.receiveShadow=true; rack.add(upright);
        const foot = new THREE.Mesh(footGeo, blue); foot.position.set(x,.04,z); foot.receiveShadow=true; rack.add(foot);
      });
      const levelStep = height / (Math.max(1, config.levelCodes.length) + .8);
      activeLevels.forEach(levelCode => {
        const idx = globalLevelIndex.get(levelCode) ?? activeLevels.indexOf(levelCode);
        const y = (idx + 1) * levelStep;
        const shelf = new THREE.Mesh(shelfGeo, shelfMaterial); shelf.position.y=y+.055; shelf.receiveShadow=true; rack.add(shelf);
        [-depth/2,depth/2].forEach(z => { const b=new THREE.Mesh(frontBeamGeo,orange);b.position.set(0,y,z);rack.add(b); });
        [-width/2,width/2].forEach(x => { const b=new THREE.Mesh(sideBeamGeo,orange);b.position.set(x,y,0);rack.add(b); });
        const hitGeo = new THREE.BoxGeometry(Math.max(.6,width-.08), Math.max(.44,levelStep*.5), Math.max(.8,depth-.14));
        const hit = new THREE.Mesh(hitGeo, levelMaterial);
        hit.position.set(0,y+levelStep*.28,0);
        const positionCode = `${rackCode}-${levelCode}`;
        hit.userData={type:'warehouse-level',rackCode,rowKey,levelCode,positionCode,faceSide:side,faceSideExplicit:row.settings?.default_side!==undefined,shelfY:y,cartonAnchorLocal:{x:0,y:y+.31,z:0},active:true,smartFocusHidden:false};
        rack.add(hit); clickableLevels.push(hit); byCode.set(positionCode,hit);
        const levelLabel=makeTextSprite(THREE,levelCode,{fontSize:32,background:'rgba(34,52,78,.88)',foreground:'#f8fbff',padding:10});
        levelLabel.position.set(side*(width/2+.62),y+.28,-depth*.30);levelLabel.scale.set(.58,.24,1);
        levelLabel.userData={adaptive:true,labelKind:'level',levelLabel:true,rackCode,rowKey,levelCode,positionCode};rack.add(levelLabel);labels.push(levelLabel);
      });
      const bayLabel=makeTextSprite(THREE,rackCode,{fontSize:44,background:'rgba(19,36,63,.88)',foreground:'#fff',padding:14});
      bayLabel.position.set(side*(width/2+.62),.68,0);bayLabel.scale.set(1.35,.54,1);bayLabel.userData={adaptive:true,labelKind:'rack',rackCode,rowKey,edge:true};rack.add(bayLabel);labels.push(bayLabel);
    });
  }

  function addPublishedStructures(THREE, group, visualLayout, warehouse, managementTargets = []) {
    const walls = {};
    const wallMaterial = new THREE.MeshStandardMaterial({color:0xe8eef5,roughness:.88,metalness:.02,transparent:true,opacity:.66,side:THREE.DoubleSide,depthWrite:false});
    const doorMaterial = new THREE.MeshStandardMaterial({color:0x667f9e,roughness:.72});
    const loadingMaterial = new THREE.MeshStandardMaterial({color:0x526173,roughness:.78});
    const columnMaterial = new THREE.MeshStandardMaterial({color:0x7c8794,roughness:.75});
    const officeMaterial = new THREE.MeshStandardMaterial({color:0xadc7dd,roughness:.72,transparent:true,opacity:.72});
    const zoneMaterial = new THREE.MeshBasicMaterial({color:0x6c8bd2,transparent:true,opacity:.12,side:THREE.DoubleSide,depthWrite:false});
    (visualLayout?.objects || []).filter(row => row.type !== 'RACK' && row.active !== false).forEach(row => {
      let object;
      const w=Math.max(.1,Number(row.width||1)),d=Math.max(.1,Number(row.depth||1)),h=Math.max(.1,Number(row.height||1));
      const managed = row.type==='ZONE' && (['damage_area','holding_area'].includes(row.settings?.structural_role) || row.settings?.zone_kind==='AISLE');
      if(managed){
        const color=row.settings?.structural_role==='damage_area'?0xb86754:row.settings?.structural_role==='holding_area'?0x8861be:row.settings?.category==='EMERGENCY_ACCESS'?0xbb8e36:0x668ba4;
        object=new THREE.Mesh(new THREE.BoxGeometry(w,.04,d),new THREE.MeshBasicMaterial({color,transparent:true,opacity:.22,depthWrite:false}));object.position.y=.045;
      }
      else if(row.type==='ZONE'){object=new THREE.Mesh(new THREE.PlaneGeometry(w,d),zoneMaterial.clone());object.rotation.x=-Math.PI/2;object.position.y=.018;}
      else {const material=row.type==='WALL'?wallMaterial.clone():(row.type==='LOADING_DOOR'?loadingMaterial:(row.type==='DOOR'?doorMaterial:(row.type==='COLUMN'?columnMaterial:officeMaterial)));object=new THREE.Mesh(new THREE.BoxGeometry(w,h,d),material);object.position.y=Number(row.y ?? h/2);object.receiveShadow=true;}
      object.position.x=Number(row.x||0);object.position.z=Number(row.z||0);object.rotation.y += THREE.MathUtils.degToRad(Number(row.rotation_y||0));object.name=`Layout_${row.type}_${row.key}`;
      const storageAisle=row.settings?.zone_kind==='AISLE'&&row.location_active===true&&Number(row.location_id)>0;
      object.userData={layoutObject:true,objectType:row.type,objectKey:row.key,role:row.settings?.role||null,
        locationId:row.location_id||null,locationRef:row.location_ref||'',
        locationLabel:row.location_label||row.label||'',positionCode:row.label||'',active:Boolean(storageAisle),storageAisle:Boolean(storageAisle),allocationEligible:row.storage_eligible===true,
        hasStock:Boolean(row.has_stock)};
      group.add(object);
      if(managed){object.userData.managementArea=row;managementTargets.push(object);}
      if(row.type==='WALL'&&['front','back','left','right'].includes(String(row.settings?.role||''))){walls[row.settings.role]=object;}
      if(row.type==='OFFICE'){const side=String(row.settings?.door_side||'Front').toLowerCase();const door=new THREE.Mesh(new THREE.BoxGeometry(Math.min(1.2,w*.3),Math.min(2.2,h*.65),.08),doorMaterial);door.position.y=-h*.18;if(side==='front')door.position.z=-d/2-.05;else if(side==='back')door.position.z=d/2+.05;else if(side==='left'){door.rotation.y=Math.PI/2;door.position.x=-w/2-.05;}else{door.rotation.y=Math.PI/2;door.position.x=w/2+.05;}object.add(door);}
      const showStructureLabel = row.label && ['OFFICE','ZONE','DOOR','LOADING_DOOR'].includes(row.type) && !(row.type==='ZONE' && row.settings?.label_visible===false);
      if(showStructureLabel){const label=makeTextSprite(THREE,row.label,{fontSize:34,background:'rgba(24,39,62,.86)',foreground:'#fff',padding:11});label.position.set(Number(row.x||0),row.type==='ZONE'?.35:Number(row.y??h/2)+h/2+.35,Number(row.z||0));label.scale.set(1.5,.46,1);group.add(label);}
    });
    return {walls,wallHeight:Math.max(11,warehouse.rackHeight+3.5),xBoundary:warehouse.width/2,zBoundary:warehouse.depth/2};
  }

  // Old symmetrical row/shell builders were removed. MW rack world coordinates now
  // come only from visualLayout objects generated by the MW sketch row definition.

  function syncSymbolicCartons(THREE, cartonGroup, byCode, cartonGeometry, cartonMaterial) {
    cartonGroup.clear();
    byCode.forEach(mesh => {
      if (!mesh.userData.active || !mesh.userData.hasStock) return;
      const anchorData = mesh.userData.cartonAnchorLocal || mesh.userData.cartonAnchor;
      if (!anchorData) return;
      const localAnchor = new THREE.Vector3(anchorData.x, anchorData.y, anchorData.z);
      const anchor = mesh.userData.cartonAnchorLocal && mesh.parent ? mesh.parent.localToWorld(localAnchor.clone()) : localAnchor;
      const worldQuat = new THREE.Quaternion();
      mesh.getWorldQuaternion(worldQuat);
      const euler = new THREE.Euler().setFromQuaternion(worldQuat, 'YXZ');
      // Exactly one symbolic carton per occupied Rack + Level.  It represents
      // stock presence only, never product/batch/carton quantity.
      const carton = new THREE.Mesh(cartonGeometry, cartonMaterial);
      carton.position.copy(anchor);
      carton.position.x -= .025;
      carton.rotation.y = euler.y - .035;
      carton.scale.set(1.02, 1, .98);
      carton.castShadow = true;
      carton.receiveShadow = true;
      carton.userData = {symbolicStockCarton:true, positionCode:mesh.userData.positionCode, rowKey:mesh.userData.rowKey || mesh.userData.rackCode || ''};
      cartonGroup.add(carton);
    });
  }

  function addOrientationSprites(THREE, scene, warehouse) {
    const entrance = makeTextSprite(THREE, 'ENTRANCE', {
      fontSize:50,
      background:'rgba(22,37,58,.94)',
      foreground:'#fff',
      padding:18,
    });
    entrance.position.set(0, .55, -(warehouse.depth / 2 + 4.15));
    entrance.scale.set(3.2, .85, 1);
    scene.add(entrance);
    const back = makeTextSprite(THREE, 'BACK', {
      fontSize:50,
      background:'rgba(22,37,58,.94)',
      foreground:'#fff',
      padding:18,
    });
    back.position.set(0, .55, warehouse.depth / 2 + 4.15);
    back.scale.set(2.2, .85, 1);
    scene.add(back);
  }

  function createTextTexture(THREE, text, options = {}) {
    const fontSize = options.fontSize || 40;
    const padding = options.padding || 12;
    const canvas = document.createElement('canvas');
    const ctx = canvas.getContext('2d');
    ctx.font = `800 ${fontSize}px Inter, Arial, sans-serif`;
    const metrics = ctx.measureText(text || ' ');
    canvas.width = Math.max(2, Math.ceil(metrics.width + padding * 2));
    canvas.height = Math.max(2, Math.ceil(fontSize + padding * 2));
    ctx.font = `800 ${fontSize}px Inter, Arial, sans-serif`;
    ctx.textAlign = 'center';
    ctx.textBaseline = 'middle';
    const background = Object.prototype.hasOwnProperty.call(options, 'background') ? options.background : 'rgba(20,32,52,.88)';
    if (background) {
      ctx.fillStyle = background;
      roundRect(ctx, 0, 0, canvas.width, canvas.height, 12);
      ctx.fill();
    }
    ctx.fillStyle = options.foreground || '#fff';
    ctx.fillText(text || ' ', canvas.width / 2, canvas.height / 2 + 1);
    const texture = new THREE.CanvasTexture(canvas);
    texture.colorSpace = THREE.SRGBColorSpace;
    texture.minFilter = THREE.LinearFilter;
    return texture;
  }

  function makeTextSprite(THREE, text, options = {}) {
    const texture = createTextTexture(THREE, text, options);
    const material = new THREE.SpriteMaterial({map:texture, transparent:true, depthTest:false});
    const sprite = new THREE.Sprite(material);
    sprite.renderOrder = 10;
    return sprite;
  }

  function updateTextSprite(THREE, sprite, text, options = {}) {
    if (!sprite?.material) return;
    const previous = sprite.material.map;
    sprite.material.map = createTextTexture(THREE, text, options);
    sprite.material.needsUpdate = true;
    if (previous?.dispose) previous.dispose();
  }

  function roundRect(ctx, x, y, width, height, radius) {
    const r = Math.min(radius, width / 2, height / 2);
    ctx.beginPath();
    ctx.moveTo(x + r, y);
    ctx.arcTo(x + width, y, x + width, y + height, r);
    ctx.arcTo(x + width, y + height, x, y + height, r);
    ctx.arcTo(x, y + height, x, y, r);
    ctx.arcTo(x, y, x + width, y, r);
    ctx.closePath();
  }

  function updateAdaptiveLabels(THREE, camera, labels, context = {}) {
    const selected = context.selected || null;
    const hovered = context.hovered || null;
    const selectedFocusLabel = context.selectedFocusLabel || null;
    const contentCenter = context.contentCenter || new THREE.Vector3();
    const contentSize = context.contentSize || new THREE.Vector3(30, 10, 30);
    const sceneSpan = Math.max(contentSize.x || 0, contentSize.z || 0, 18);
    const centerDistance = camera.position.distanceTo(contentCenter);
    const farThreshold = Math.max(34, Math.min(72, sceneSpan * 1.15));
    const mediumRackDistance = Math.max(24, Math.min(38, sceneSpan * .62));

    let selectedDistance = Infinity;
    if (selected) {
      const selectedWorld = new THREE.Vector3();
      selected.getWorldPosition(selectedWorld);
      selectedDistance = camera.position.distanceTo(selectedWorld);
    }

    // Close focus is selection-aware. Search, Previous/Next and manual clicks all
    // share focusCameraOnMesh(), so they automatically share this same label policy.
    const closeFocus = Boolean(selected && context.focusLabelMode && selectedDistance < 22);
    const mediumFocus = Boolean(selected && context.focusLabelMode && selectedDistance < 31);
    const farView = centerDistance > farThreshold && !closeFocus;
    const hoverRack = hovered?.userData?.rackCode || null;

    if (selectedFocusLabel) {
      selectedFocusLabel.visible = closeFocus || mediumFocus;
      if (selectedFocusLabel.visible) {
        const scale = THREE.MathUtils.clamp(selectedDistance / 8.5, .92, 1.42);
        selectedFocusLabel.scale.set(2.25 * scale, .62 * scale, 1);
        selectedFocusLabel.material.opacity = 1;
      }
    }

    labels.forEach(label => {
      const kind = label.userData.labelKind || (label.userData.levelLabel ? 'level' : 'rack');
      const labelWorld = new THREE.Vector3();
      label.getWorldPosition(labelWorld);
      const labelDistance = camera.position.distanceTo(labelWorld);
      const sameRack = Boolean(selected && label.userData.rackCode === selected.userData.rackCode);
      const sameLevel = Boolean(sameRack && label.userData.levelCode === selected.userData.levelCode);

      // Selected close view: one combined C09 — L4 label wins. No background label flood.
      if (closeFocus) {
        label.visible = false;
        if (label.material) label.material.opacity = 0;
        return;
      }

      // Transitional focus stays intentionally clean: the one combined selected
      // location label has visual priority over every background rack/level marker.
      if (mediumFocus) {
        label.visible = false;
        if (label.material) label.material.opacity = 0;
        return;
      }

      // Far/overview: useful rack/bay labels only. Individual L1/L2/... labels stay hidden.
      if (farView) {
        label.visible = kind === 'rack' || kind === 'face';
        if (label.material) label.material.opacity = kind === 'rack' ? .88 : .72;
        return;
      }

      // Medium/manual-orbit LOD: nearby rack labels only. Individual level labels
      // remain hidden; the single hover chip identifies the exact Rack-Level on demand.
      if (kind === 'level') {
        label.visible = false;
        if (label.material) label.material.opacity = 0;
        return;
      }
      if (kind === 'face') {
        label.visible = centerDistance > Math.max(20, sceneSpan * .35);
        if (label.material) label.material.opacity = label.visible ? .66 : 0;
        return;
      }
      label.visible = labelDistance < mediumRackDistance;
      if (label.material) label.material.opacity = label.visible ? .88 : 0;
    });
  }

})();
