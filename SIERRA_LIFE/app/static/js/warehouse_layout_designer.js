/* APEX Gen2 ultra-simple Warehouse Layout Designer.
 * Visual/configuration only. Mouse interactions stay local until Save Layout.
 */
(() => {
  'use strict';
  const root = document.getElementById('warehouseLayoutDesigner');
  if (!root) return;
  const initialLoading=window.ApexModuleLoading?.begin({key:'warehouse-layout-designer',label:'Warehouse Layout Designer',essential:true,retry:()=>location.reload()});

  const canvasHost = document.getElementById('warehouseDesignerCanvas');
  const loading = document.getElementById('designerLoading');
  const sourcePill = document.getElementById('designerSourcePill');
  const versionText = document.getElementById('designerVersionText');
  const objectCount = document.getElementById('designerObjectCount');
  const dirtyState = document.getElementById('designerDirtyState');
  const message = document.getElementById('designerMessage');
  const marqueeEl = document.getElementById('designerMarquee');
  const csrfToken = document.querySelector('meta[name="csrf-token"]')?.content || '';

  const els = {
    floorWidth: document.getElementById('designerFloorWidth'),
    floorDepth: document.getElementById('designerFloorDepth'),
    floorSizeRow: document.getElementById('designerFloorSizeRow'),
    floorLengthQuick: document.getElementById('designerFloorLengthQuick'),
    floorWidthQuick: document.getElementById('designerFloorWidthQuick'),
    applyFloorSize: document.getElementById('designerApplyFloorSize'),
    snap: document.getElementById('designerSnap'),
    grid: document.getElementById('designerGridSize'),
    top: document.getElementById('designerTopView'),
    previewView: document.getElementById('designerPreviewView'),
    preview: document.getElementById('designerPreview'),
    undo: document.getElementById('designerUndo'),
    redo: document.getElementById('designerRedo'),
    addRack: document.getElementById('designerAddRack'),
    reload: document.getElementById('designerReloadPublished'),
    rollback: document.getElementById('designerRollbackPrevious'),
    save: document.getElementById('designerSave'),
    reconcile: document.getElementById('designerReconcileAisles'),
    publish: document.getElementById('designerPublish'),
    discard: document.getElementById('designerDiscard'),
    badge: document.getElementById('designerViewBadge'),
    selectionCount: document.getElementById('designerSelectionCount'),
    toolbar: document.getElementById('designerFloatingToolbar'),
    selectedTitle: document.getElementById('designerSelectedTitle'),
    selectedType: document.getElementById('designerSelectedType'),
    lengthRow: document.getElementById('designerLengthRow'),
    length: document.getElementById('designerLength'),
    applyLength: document.getElementById('designerApplyLength'),
    rotate90: document.getElementById('designerRotate90'),
    resetPosition: document.getElementById('designerResetPosition'),
    delete: document.getElementById('designerDelete'),
    selectionHint: document.getElementById('designerSelectionHint'),
    unsavedModal: document.getElementById('designerUnsavedModal'),
    continueEditing: document.getElementById('designerContinueEditing'),
    discardExit: document.getElementById('designerDiscardExit'),
    saveExit: document.getElementById('designerSaveExit'),
  };

  const urls = {
    state: root.dataset.stateUrl,
    save: root.dataset.saveUrl,
    reconcile: root.dataset.reconcileUrl,
    publish: root.dataset.publishUrl,
    layout: root.dataset.layoutUrl,
    discard: root.dataset.discardUrl,
    rollback: root.dataset.rollbackUrl,
    viewer: root.dataset.viewerUrl,
  };
  const withQuery = (url, query) => `${url}${url.includes('?') ? '&' : '?'}${query}`;

  let aisleEditor = null;
  let state = null;
  let savedBaseline = null;
  let geometry = null;
  let source = 'DEFAULT';
  let dirty = false;
  let dirtyKeys = new Set();
  let undoStack = [];
  let redoStack = [];

  let THREE, scene, renderer, orthoCamera, perspectiveCamera, orbit, activeCamera;
  let raycaster, pointer, groundPlane, floorMesh, gridHelper;
  let editMode = 'top';
  let meshByKey = new Map();
  let pickables = [];
  let selectionHelpers = new Map();
  let groupHelper = null;
  let groupBox = null;
  let handlePickables = [];

  const selectedKeys = new Set();
  let primaryKey = null;
  let floorSelected = false;
  let interaction = null;
  let pendingExitUrl = null;

  const clone = value => JSON.parse(JSON.stringify(value));
  const activeObject = key => state?.objects?.find(obj => obj.key === key && obj.active !== false) || null;
  const selectedObjects = () => [...selectedKeys].map(activeObject).filter(Boolean);
  const selectedRacks = () => selectedObjects().filter(obj => obj.type === 'RACK');
  const selectedObject = () => primaryKey ? activeObject(primaryKey) : null;

  const showMessage = (text, kind = '') => {
    if (!message) return;
    message.hidden = !text;
    message.textContent = text || '';
    if (text && compact() && kind==='error') message.scrollIntoView({block:'nearest'});
    message.className = `designer-message${kind ? ` is-${kind}` : ''}`;
  };

  const api = async (url, options = {}) => {
    const headers = {...(options.headers || {}), Accept: 'application/json'};
    if ((options.method || 'GET').toUpperCase() !== 'GET' && csrfToken) headers['X-CSRFToken'] = csrfToken;
    const response = await fetch(url, {...options, credentials: 'same-origin', cache: 'no-store', headers});
    const data = await response.json().catch(() => ({}));
    if(response.redirected && /\/login(?:\?|$)/.test(response.url))throw Object.assign(new Error('Your session expired. Sign in and reopen this page.'),{status:401});
    if (!response.ok || data.ok === false) throw Object.assign(new Error(data.message || 'Request failed.'),{status:response.status});
    return data;
  };

  const setDirty = value => {
    dirty = Boolean(value);
    if (dirtyState) {
      dirtyState.textContent = dirty ? `${dirtyKeys.size || 'Layout'} unsaved change${dirtyKeys.size === 1 ? '' : 's'}` : 'No unsaved changes';
      dirtyState.classList.toggle('is-dirty', dirty);
    }
  };
  const markDirty = keys => {
    (Array.isArray(keys) ? keys : [keys]).filter(Boolean).forEach(key => dirtyKeys.add(key));
    setDirty(true);
  };
  const recomputeDirty = () => {
    dirtyKeys.clear();
    if (!state || !savedBaseline) { setDirty(Boolean(state)); return; }
    const baseByKey = new Map((savedBaseline.objects || []).map(obj => [obj.key, obj]));
    const currentByKey = new Map((state.objects || []).map(obj => [obj.key, obj]));
    for (const [key, obj] of currentByKey) {
      if (!baseByKey.has(key) || JSON.stringify(obj) !== JSON.stringify(baseByKey.get(key))) dirtyKeys.add(key);
    }
    for (const key of baseByKey.keys()) if (!currentByKey.has(key)) dirtyKeys.add(key);
    if (Number(state.floor_width) !== Number(savedBaseline.floor_width) || Number(state.floor_depth) !== Number(savedBaseline.floor_depth)) dirtyKeys.add('FLOOR');
    setDirty(dirtyKeys.size > 0);
  };

  const updateUndoButtons = () => {
    if (els.undo) els.undo.disabled = !undoStack.length;
    if (els.redo) els.redo.disabled = !redoStack.length;
  };
  const snapshot = () => clone(state);
  const pushUndo = () => {
    if (!state) return;
    undoStack.push(snapshot());
    if (undoStack.length > 50) undoStack.shift();
    redoStack = [];
    updateUndoButtons();
  };
  const restoreSnapshot = next => {
    state = clone(next);
    for (const key of [...selectedKeys]) if (!activeObject(key)) selectedKeys.delete(key);
    if (!activeObject(primaryKey)) primaryKey = selectedKeys.values().next().value || null;
    recomputeDirty();
    rebuildScene();
    syncAllUi();
  };

  const snapNumber = (value, event = null) => {
    if (!els.snap?.checked || event?.shiftKey) return value;
    const step = Math.max(.05, Number(els.grid?.value || .5));
    return Math.round(value / step) * step;
  };
  const snapLength = (value, event = null) => Math.max(.5, snapNumber(value, event));


  // Handheld Top Edit shares the desktop scene, undo stack and draft.
  const compact = () => ['phone','tablet'].includes(document.documentElement.dataset.apexLayout);
  const multi = document.getElementById('designerMulti');
  const tools = document.getElementById('designerTools');
  const fingers = new Map();
  let touchStart, pinch, restoreAccess, canvasSuspended = false;
  const touchCanvas = () => renderer?.domElement;
  function syncMode(){
    const mobile = compact();
    const destination = mobile ? canvasHost.parentElement : canvasHost;
    if (destination !== els.toolbar.parentElement) {
      if(mobile) canvasHost.after(els.toolbar);
      else destination.append(els.toolbar);
    }
    if (!mobile) {
      multi.setAttribute('aria-pressed','false');
      root.removeAttribute('data-show-tools');
      tools.setAttribute('aria-expanded','false');
    }
    if (renderer) resize();
  }
  root.querySelector('.designer-commandbar').inert=true;
  root.querySelector('.designer-mini-panel').inert=true;
  syncMode();
  window.addEventListener('apex:layout',syncMode);
  multi.addEventListener('click',()=>{
    multi.setAttribute('aria-pressed',String(multi.getAttribute('aria-pressed') !== 'true'));
  });
  tools.addEventListener('click',()=>{
    tools.setAttribute('aria-expanded',String(root.toggleAttribute('data-show-tools')));
  });
  document.getElementById('designerFit').addEventListener('click',()=>{
    if (!state) return;
    if(editMode === 'top') fitTop(); else fitPreview();
    requestRender();
  });
  document.getElementById('designerClear').addEventListener('click',()=>{
    if(aisleEditor?.hasPending()){showMessage('Apply the current aisle changes first.', 'error');return;}
    clearSelection(); requestRender();
  });
  const reveal = (target)=>target?.scrollIntoView({block:'start',behavior:'instant'});
  document.getElementById('designerAisles').onclick=()=>reveal(document.getElementById('warehouseAisleEditor'));
  document.getElementById('designerBackToPlan').onclick=()=>reveal(root);
  document.getElementById('designerObjects').onclick=()=>{
    const group=root.querySelector('.designer-more-structures');
    group.open=true;
    reveal(group);
  };
  document.getElementById('designerFocus').onclick=()=>{
    if(!selectedKeys.size || editMode!=='top') return;
    const box=selectionWorldBox();
    if(box.isEmpty())return;
    const center=box.getCenter(new THREE.Vector3()), size=box.getSize(new THREE.Vector3());
    const half=Math.max(2.5,size.z,(size.x*canvasHost.clientHeight)/Math.max(1,canvasHost.clientWidth));
    orthoCamera.position.set(center.x,orthoCamera.position.y,center.z+.01);
    orthoCamera.zoom=Math.max(.3,Math.min(30,orthoCamera.top/half));
    orthoCamera.updateProjectionMatrix();orthoCamera.updateMatrixWorld();
    scaleHandles(); requestRender();reveal(canvasHost);
  };
  for(const button of root.querySelectorAll('[data-nudge]')){
    button.onclick=()=>{
      const objects=selectedObjects();
      if(!objects.length || editMode!=='top')return;
      if(aisleEditor?.hasPending()){showMessage('Apply the current aisle changes first.', 'error');return;}
      const step=Number(els.grid.value)||.5;
      const [dx,dz]={left:[-step,0],right:[step,0],up:[0,-step],down:[0,step]}[button.dataset.nudge];
      pushUndo();
      objects.forEach(obj=>{
        obj.x=Number(obj.x||0)+dx;
        obj.z=Number(obj.z||0)+dz;
        markRackDesignerOverride(obj);
      });
      markDirty(objects.map(obj=>obj.key));
      rebuildScene();
      syncSelectionUi();
    };
  }
  function zoom(factor) {
    if(!state) return;
    if(editMode==='top'){
      orthoCamera.zoom = Math.max(.3,Math.min(30,orthoCamera.zoom*factor));
      orthoCamera.updateProjectionMatrix();
      scaleHandles();
    }else{
      const v = perspectiveCamera.position.clone().sub(orbit.target);
      v.setLength(Math.max(2,Math.min(3000,v.length()/factor)));
      perspectiveCamera.position.copy(orbit.target).add(v);
      orbit.update();
    }
    requestRender();
  }
  document.getElementById('designerZoomIn').onclick = ()=>zoom(1.35);
  document.getElementById('designerZoomOut').onclick = ()=>zoom(1/1.35);
  function scaleHandles(){
    if(!orthoCamera || !renderer) return;
    const pixel = (orthoCamera.top-orthoCamera.bottom)/(orthoCamera.zoom*Math.max(1,canvasHost.clientHeight));
    for(const handle of handlePickables){
      handle.scale.setScalar(compact()? 15*pixel/.62:1);
      handle.renderOrder=compact()?5:0;
      handle.material.depthTest = !compact();
      handle.material.depthWrite = !compact();
    }
  }
  function nearHandle(e){
    if(!compact()) return null;
    const r=touchCanvas().getBoundingClientRect();
    let best=21, match=null;
    for(const handle of handlePickables){
      const v=handle.position.clone().project(orthoCamera);
      const distance=Math.hypot((v.x+1)*r.width/2+r.left-e.clientX,(1-v.y)*r.height/2+r.top-e.clientY);
      if(distance<best){best=distance;match=handle;}
    }
    if(match?.userData.handleType==='resize-single'){
      const obj=activeObject(match.userData.objectKey);
      const center=new THREE.Vector3(obj.x,0,obj.z).project(orthoCamera);
      const d=Math.hypot((center.x+1)*r.width/2+r.left-e.clientX,(1-center.y)*r.height/2+r.top-e.clientY);
      if(d<best && d<12) return null;
    }
    return match;
  }
  function cancelTouch(){
    if(interaction){
      cancelInteraction();
      if(touchStart?.history){
        undoStack = touchStart.history.undo;
        redoStack = touchStart.history.redo;
        updateUndoButtons();
      }
      recomputeDirty(); syncAllUi();
    }
    touchStart = pinch = null;
    requestRender();
  }
  function pinchState(){
    const [a,b]=fingers.values();
    return {clientX:(a.clientX+b.clientX)/2,clientY:(a.clientY+b.clientY)/2,
      distance:Math.max(8, Math.hypot(a.clientX-b.clientX,a.clientY-b.clientY))};
  }
  function touchDown(e){
    if(e.pointerType!=='touch') return onPointerDown(e);
    if(!state || editMode!=='top' || canvasSuspended || (interaction && !fingers.size)) return;
    touchCanvas().setPointerCapture(e.pointerId);
    fingers.set(e.pointerId,e);
    if (fingers.size>1){
      cancelTouch();pinch=pinchState();return;
    }
    if(aisleEditor?.hasPending()){
      showMessage('Apply the current aisle changes before editing the floor.', 'error');return;
    }
    let hit=hitObject(e);
    if(!hit && selectedKeys.size){
      const id=tappedRack(e);
      if(selectedKeys.has(id)) hit=meshByKey.get(id);
    }
    touchStart={event:e,handle:nearHandle(e),hit,moved:false};
  }
  function touchMove(e){
    if(e.pointerType!=='touch') return onPointerMove(e);
    if(!fingers.has(e.pointerId) || editMode!=='top') return;
    fingers.set(e.pointerId,e);
    if(fingers.size>1){
      const next=pinchState();
      if(pinch){
        const anchor=groundHit(pinch);
        zoom(next.distance/pinch.distance);
        const aim=groundHit(next);
        if(anchor && aim){
          orthoCamera.position.add(anchor.sub(aim));
          orthoCamera.updateMatrixWorld();
        }
      }
      pinch=next;return;
    }
    if(!touchStart) return;
    const {event,hit,handle}=touchStart;
    if(!touchStart.moved){
      if(Math.hypot(e.clientX-event.clientX,e.clientY-event.clientY)<7) return;
      touchStart.moved=true;
      touchStart.history={undo:undoStack.slice(),redo:redoStack.slice()};
      if(handle) {
        if (handle.userData.handleType==='resize-group') beginGroupResize(event);
        else if(handle.userData.handleType==='resize-floor') beginFloorResize(event,handle);
        else beginSingleResize(event,handle);
      } else if(hit){
        const key=hit.userData.objectKey;
        // Tap to select first. A stray drag over other racks must not move them.
        if(selectedKeys.has(key)) beginMove(event,key);
      } else {
        beginMarquee(event);
        interaction.additive=multi.getAttribute('aria-pressed')==='true';
      }
    }
    if (interaction) onPointerMove(e);
  }
  // Empty spaces between the rack beams are still part of that rack.
  // Consult only projected physical footprints, and only on a completed tap.
  function tappedRack(e){
    const point=groundHit(e);
    if(!point) return;
    const pixel=(orthoCamera.top-orthoCamera.bottom)/(orthoCamera.zoom*Math.max(1,canvasHost.clientHeight));
    let nearest=4*pixel,key=null;
    for(const obj of state.objects){
      if(obj.type!=='RACK'||obj.active===false)continue;
      const b=objectFootprint(obj);
      const d=Math.hypot(Math.max(0,b.minX-point.x,point.x-b.maxX),
                         Math.max(0,b.minZ-point.z,point.z-b.maxZ));
      if(d<nearest){nearest=d;key=obj.key;}
    }
    return key;
  }
  function touchEnd(e){
    if(e.pointerType!=='touch') {
      if(e.type==='pointercancel') return cancelTouch();
      return onPointerUp(e);
    }
    if(!fingers.delete(e.pointerId)) return;
    if(e.type!=='pointerup'||editMode!=='top') cancelTouch();
    if(fingers.size>=2) pinch=pinchState();
    if(fingers.size) return;
    if(touchStart){
      const {hit,moved,handle}=touchStart;
      if(moved && interaction) onPointerUp(e);
      else if(!moved){
        const key=hit?.userData.objectKey || tappedRack(e);
        if(multi.getAttribute('aria-pressed')==='true' && key && activeObject(key)?.type==='RACK') toggleRackSelection(key);
        else if(key) setSelection([key],key);
        else if(!handle && multi.getAttribute('aria-pressed')!=='true') selectFloor();
      }
    }
    touchStart=pinch=null;
    requestRender();
  }


  Promise.all([import('three'), import('three/addons/controls/OrbitControls.js')]).then(async ([Three, controls]) => {
    if(initialLoading&&!initialLoading.active())return;
    THREE = Three;
    initThree(controls.OrbitControls);
    await loadState('working');
    if(initialLoading&&!initialLoading.active())return;
    requestRender();
    initialLoading?.done();
  }).catch(error => {
    initialLoading?.fail(error);
    console.error(error);
    if(loading){
      loading.innerHTML='<strong>Designer is unavailable.</strong><button type="button" class="btn btn-ghost">Retry</button><a class="btn btn-primary">Return to map</a>';
      loading.querySelector('button').onclick=()=>location.reload();
      loading.querySelector('a').href=root.dataset.viewerUrl;
    }
  });

  function initThree(OrbitControls) {
    scene = new THREE.Scene();
    scene.background = new THREE.Color(0xe8eef5);
    renderer = new THREE.WebGLRenderer({antialias: true, powerPreference: 'high-performance'});
    renderer.setPixelRatio(Math.min(devicePixelRatio || 1, compact() && navigator.deviceMemory<=4 ? 1 : 1.5));
    renderer.outputColorSpace = THREE.SRGBColorSpace;
    renderer.toneMapping = THREE.ACESFilmicToneMapping;
    renderer.toneMappingExposure = 1.05;
    canvasHost.prepend(renderer.domElement);

    raycaster = new THREE.Raycaster();
    pointer = new THREE.Vector2();
    groundPlane = new THREE.Plane(new THREE.Vector3(0, 1, 0), 0);

    orthoCamera = new THREE.OrthographicCamera(-20, 20, 20, -20, .1, 500);
    orthoCamera.position.set(0, 90, .01);
    orthoCamera.lookAt(0, 0, 0);
    perspectiveCamera = new THREE.PerspectiveCamera(45, 1, .1, 500);
    perspectiveCamera.position.set(35, 35, -45);
    activeCamera = orthoCamera;

    orbit = new OrbitControls(perspectiveCamera, renderer.domElement);
    orbit.enableDamping = true;
    orbit.addEventListener('change', requestRender);
    // Browsers may return null from getExtension after the context has already been lost.
    restoreAccess=renderer.getContext().getExtension('WEBGL_lose_context');
    renderer.domElement.addEventListener('webglcontextlost',graphicsLost);
    renderer.domElement.addEventListener('webglcontextrestored',graphicsRestored);
    orbit.enabled = false;
    orbit.maxPolarAngle = Math.PI / 2 - .03;

    scene.add(new THREE.HemisphereLight(0xffffff, 0x8795a8, 1.45));
    const keyLight = new THREE.DirectionalLight(0xffffff, 2.0);
    keyLight.position.set(-30, 45, -28);
    scene.add(keyLight);
    scene.add(new THREE.AmbientLight(0xffffff, .35));

    new ResizeObserver(resize).observe(canvasHost);
    resize();
    renderer.domElement.addEventListener('pointerdown', e=>{touchDown(e);requestRender();});
    renderer.domElement.addEventListener('pointermove', e=>{touchMove(e);requestRender();});
    renderer.domElement.addEventListener('pointerup', e=>{touchEnd(e);requestRender();});
    renderer.domElement.addEventListener('pointercancel', e=>{touchEnd(e);requestRender();});
    renderer.domElement.addEventListener('lostpointercapture',event=>{if(fingers.has(event.pointerId)) touchEnd(event);});
    renderer.domElement.addEventListener('wheel', event => {
      if (editMode !== 'top') return;
      event.preventDefault();
      const scale = event.deltaY > 0 ? 1.12 : .89;
      orthoCamera.zoom = Math.max(.35, Math.min(5, orthoCamera.zoom / scale));
      orthoCamera.updateProjectionMatrix();
      scaleHandles();requestRender();
    }, {passive: false});
    document.addEventListener('keydown', onKeyDown);
  }

  async function loadState(which = 'working') {
    showMessage('');
    const url = which === 'published' ? withQuery(urls.state, 'source=published') : urls.state;
    const data = await api(url);
    geometry = data.geometry || {};
    source = data.source || 'DEFAULT';
    state = clone(data.layout);
    state.warehouse_id = String(data.warehouse_id);
    state.objects = Array.isArray(state.objects) ? state.objects : [];
    savedBaseline = clone(state);
    clearSelection(false);
    dirtyKeys.clear();
    undoStack = [];
    redoStack = [];
    setDirty(false);
    updateUndoButtons();
    if (sourcePill) sourcePill.textContent = source === 'DRAFT' ? 'Saved Draft' : (source === 'PUBLISHED' ? `Published v${state.version_no}` : 'Unsaved Default Layout');
    if (els.reconcile) els.reconcile.hidden = Number(data.unlinked_published_aisle_count || 0) === 0;
    if (versionText) versionText.textContent = data.published_version ? `Published Version ${data.published_version}` : 'Published layout not yet saved';
    rebuildScene();
    syncAllUi();
    fitTop();
    if (loading) loading.style.display = 'none';
    root.querySelector('.designer-commandbar').inert=false;
    root.querySelector('.designer-mini-panel').inert=false;
  }

  function resize() {
    if (!renderer) return;
    const w = canvasHost.clientWidth, h = canvasHost.clientHeight;
    if(!w || !h) return;
    renderer.setSize(w, h, false);
    perspectiveCamera.aspect = w / h;
    perspectiveCamera.updateProjectionMatrix();
    const half = state ? Math.max((Number(state.floor_depth)||70)/2+4, ((Number(state.floor_width)||40)/2+4)/(w/h)) : 24;
    orthoCamera.left = -half * (w / h);
    orthoCamera.right = half * (w / h);
    orthoCamera.top = half;
    orthoCamera.bottom = -half;
    orthoCamera.updateProjectionMatrix();
    scaleHandles(); requestRender();
  }

  const materials = () => ({
    rackBlue: new THREE.MeshStandardMaterial({color: 0x24518f, roughness: .52, metalness: .22}),
    rackOrange: new THREE.MeshStandardMaterial({color: 0xe77e22, roughness: .48}),
    shelf: new THREE.MeshStandardMaterial({color: 0xbfc9d3, roughness: .7}),
    wall: new THREE.MeshStandardMaterial({color: 0xdde6ef, roughness: .8, transparent: true, opacity: .72}),
    door: new THREE.MeshStandardMaterial({color: 0x6684a8, roughness: .62}),
    loading: new THREE.MeshStandardMaterial({color: 0x566679, roughness: .7}),
    column: new THREE.MeshStandardMaterial({color: 0x7b8796, roughness: .72}),
    office: new THREE.MeshStandardMaterial({color: 0xa8c4dd, roughness: .68, transparent: true, opacity: .76}),
    zone: new THREE.MeshBasicMaterial({color: 0x6b8dd6, transparent: true, opacity: .16, side: THREE.DoubleSide}),
  });

  function disposeObject(rootObject) {
    if (!rootObject) return;
    rootObject.traverse?.(node => {
      node.geometry?.dispose?.();
      const disposeMaterial = material => {
        if (!material) return;
        for (const value of Object.values(material)) if (value?.isTexture) value.dispose?.();
        material.dispose?.();
      };
      if (Array.isArray(node.material)) node.material.forEach(disposeMaterial);
      else disposeMaterial(node.material);
    });
  }

  function clearObjectMeshes() {
    [...scene.children].forEach(child => {
      if (!child.userData?.designerObject) return;
      scene.remove(child);
      disposeObject(child);
    });
    meshByKey.clear();
    pickables = [];
  }

  function clearSelectionVisuals() {
    requestRender();
    selectionHelpers.forEach(helper => { scene.remove(helper); helper.geometry?.dispose?.(); helper.material?.dispose?.(); });
    selectionHelpers.clear();
    if (groupHelper) { scene.remove(groupHelper); groupHelper.geometry?.dispose?.(); groupHelper.material?.dispose?.(); groupHelper = null; }
    groupBox = null;
    handlePickables.forEach(handle => { scene.remove(handle); disposeObject(handle); });
    handlePickables = [];
  }

  function rebuildScene() {
    requestRender();
    if (!state || !THREE) return;
    clearObjectMeshes();
    clearSelectionVisuals();
    const m = materials();
    const fw = Math.max(8, Number(state.floor_width || 40)), fd = Math.max(8, Number(state.floor_depth || 70));
    floorMesh = new THREE.Mesh(new THREE.PlaneGeometry(fw, fd), new THREE.MeshStandardMaterial({color: 0xdce4ea, roughness: .78}));
    floorMesh.rotation.x = -Math.PI / 2;
    floorMesh.position.y = -.03;
    floorMesh.userData.designerObject = true;
    scene.add(floorMesh);
    gridHelper = new THREE.GridHelper(Math.max(fw, fd), Math.min(120, Math.max(12, Math.round(Math.max(fw, fd) / (Number(els.grid?.value || .5) * 2)))), 0x9aa9b8, 0xc4cdd7);
    gridHelper.scale.set(fw / Math.max(fw, fd), 1, fd / Math.max(fw, fd));
    gridHelper.position.y = .01;
    gridHelper.userData.designerObject = true;
    scene.add(gridHelper);
    for (const obj of state.objects) if (obj.active !== false) createObjectMesh(obj, m);
    addInvalidFloorVisuals();
    refreshSelectionVisuals();
    updateObjectCount();
  }

  function createObjectMesh(obj, m) {
    let mesh;
    if (obj.type === 'RACK') mesh = createRackMesh(obj, m);
    else if (obj.type === 'ZONE') {
      const managed = obj.settings?.zone_kind==='AISLE' || ['damage_area','holding_area'].includes(obj.settings?.structural_role);
      mesh = new THREE.Mesh(managed ? new THREE.BoxGeometry(obj.width,.04,obj.depth) : new THREE.PlaneGeometry(obj.width,obj.depth), m.zone.clone());
      if(!managed) mesh.rotation.x = -Math.PI / 2;
      if(managed){mesh.material.opacity=.35;mesh.material.color.setHex(obj.settings?.structural_role==='damage_area'?0xb86754:obj.settings?.structural_role==='holding_area'?0x8861be:obj.settings?.category==='EMERGENCY_ACCESS'?0xbb8e36:0x668ba4);}
      mesh.position.y = .045;
    } else if (obj.type === 'COLUMN') mesh = new THREE.Mesh(new THREE.BoxGeometry(obj.width, obj.height, obj.depth), m.column);
    else if (obj.type === 'OFFICE') mesh = createOfficeMesh(obj, m);
    else {
      const mat = obj.type === 'WALL' ? m.wall : (obj.type === 'LOADING_DOOR' ? m.loading : m.door);
      mesh = new THREE.Mesh(new THREE.BoxGeometry(obj.width, obj.height, obj.depth), mat);
    }
    if (!mesh) return;
    mesh.position.x = Number(obj.x || 0);
    mesh.position.z = Number(obj.z || 0);
    if (obj.type !== 'ZONE') mesh.position.y = Number(obj.y ?? obj.height / 2 ?? 0);
    mesh.rotation.y = THREE.MathUtils.degToRad(Number(obj.rotation_y || 0));
    mesh.userData = {...(mesh.userData || {}), designerObject: true, objectKey: obj.key, objectType: obj.type};
    scene.add(mesh);
    meshByKey.set(obj.key, mesh);
    pickables.push(mesh);
  }

  function createRackMesh(obj, m) {
    const group = new THREE.Group();
    const w = Math.max(.8, Number(obj.width || 1.75)), d = Math.max(.5, Number(obj.depth || 4.15)), h = Math.max(2, Number(obj.height || 7.5));
    const postGeo = new THREE.BoxGeometry(.15, h, .15), beamGeo = new THREE.BoxGeometry(w, .14, .14), depthBeam = new THREE.BoxGeometry(.12, .14, d), shelfGeo = new THREE.BoxGeometry(Math.max(.45, w - .18), .07, Math.max(.45, d - .18));
    [[-w / 2, -d / 2], [-w / 2, d / 2], [w / 2, -d / 2], [w / 2, d / 2]].forEach(([x, z]) => { const p = new THREE.Mesh(postGeo, m.rackBlue); p.position.set(x, h / 2, z); group.add(p); });
    const levels = geometry?.levels_by_rack?.[obj.key.replace(/^RACK:/, '')] || [];
    const count = Math.max(1, levels.length);
    const renderedLevels = levels.length ? levels : ['L1'];
    renderedLevels.forEach((_level, index) => {
      const y = (index + 1) * (h / (count + .8));
      const shelf = new THREE.Mesh(shelfGeo, m.shelf); shelf.position.y = y; group.add(shelf);
      [-d / 2, d / 2].forEach(z => { const b = new THREE.Mesh(beamGeo, m.rackOrange); b.position.set(0, y, z); group.add(b); });
      [-w / 2, w / 2].forEach(x => { const b = new THREE.Mesh(depthBeam, m.rackOrange); b.position.set(x, y, 0); group.add(b); });
    });
    group.userData = {designerObject: true, objectKey: obj.key, objectType: 'RACK'};
    return group;
  }

  function createOfficeMesh(obj, m) {
    const group = new THREE.Group(), w = obj.width, d = obj.depth, h = obj.height;
    const box = new THREE.Mesh(new THREE.BoxGeometry(w, h, d), m.office); group.add(box);
    const side = String(obj.settings?.door_side || 'Front').toLowerCase();
    const door = new THREE.Mesh(new THREE.BoxGeometry(Math.min(1.2, w * .3), Math.min(2.2, h * .65), .08), m.door);
    door.position.y = -h * .18;
    if (side === 'front') door.position.z = -d / 2 - .05;
    else if (side === 'back') door.position.z = d / 2 + .05;
    else if (side === 'left') { door.rotation.y = Math.PI / 2; door.position.x = -w / 2 - .05; }
    else { door.rotation.y = Math.PI / 2; door.position.x = w / 2 + .05; }
    group.add(door);
    return group;
  }

  function primaryDimension(obj) {
    if (obj?.type === 'RACK') {
      if (obj.settings?.generic_warehouse_layout) return 'width';
      if (String(obj.settings?.layout_profile || '').startsWith('mw-sketch-')) return 'depth';
    }
    return Number(obj?.width || 1) >= Number(obj?.depth || 1) ? 'width' : 'depth';
  }
  function objectLength(obj) { return Number(obj?.[primaryDimension(obj)] || 1); }
  function lengthAxis(obj) {
    const angle = THREE.MathUtils.degToRad(Number(obj.rotation_y || 0));
    return primaryDimension(obj) === 'width'
      ? new THREE.Vector3(Math.cos(angle), 0, -Math.sin(angle)).normalize()
      : new THREE.Vector3(Math.sin(angle), 0, Math.cos(angle)).normalize();
  }

  function setObjectLength(obj, value) { obj[primaryDimension(obj)] = Math.max(.5, Number(value || .5)); }
  function markRackDesignerOverride(obj) { if (obj?.type === 'RACK') obj.settings = {...(obj.settings || {}), designer_geometry_override: true}; }

  function setSelection(keys, primary = null) {
    floorSelected = false;
    selectedKeys.clear();
    (keys || []).forEach(key => { if (activeObject(key)) selectedKeys.add(key); });
    primaryKey = primary && selectedKeys.has(primary) ? primary : (selectedKeys.values().next().value || null);
    refreshSelectionVisuals();
    syncSelectionUi();
  }
  function clearSelection(updateUi = true) {
    selectedKeys.clear();
    primaryKey = null;
    floorSelected = false;
    clearSelectionVisuals();
    if (updateUi) syncSelectionUi();
  }
  function toggleRackSelection(key) {
    floorSelected = false;
    const obj = activeObject(key);
    if (selectedObjects().some(row=>row.type!=='RACK')) selectedKeys.clear();
    if (!obj || obj.type !== 'RACK') { setSelection(key ? [key] : [], key); return; }
    if (selectedKeys.has(key)) selectedKeys.delete(key); else selectedKeys.add(key);
    primaryKey = selectedKeys.has(key) ? key : (selectedKeys.values().next().value || null);
    refreshSelectionVisuals();
    syncSelectionUi();
  }

  function objectFootprint(obj) {
    const angle = THREE.MathUtils.degToRad(Number(obj.rotation_y || 0));
    const width = Math.max(.01, Number(obj.width || 0));
    const depth = Math.max(.01, Number(obj.depth || 0));
    const halfX = (Math.abs(Math.cos(angle)) * width + Math.abs(Math.sin(angle)) * depth) / 2;
    const halfZ = (Math.abs(Math.sin(angle)) * width + Math.abs(Math.cos(angle)) * depth) / 2;
    return {minX:Number(obj.x || 0)-halfX, maxX:Number(obj.x || 0)+halfX, minZ:Number(obj.z || 0)-halfZ, maxZ:Number(obj.z || 0)+halfZ};
  }
  function objectInsideFloor(obj, tolerance = .35) {
    if (!state || !obj || obj.active === false) return true;
    const box = objectFootprint(obj), halfW = Number(state.floor_width || 40) / 2, halfD = Number(state.floor_depth || 70) / 2;
    return box.minX >= -halfW - tolerance && box.maxX <= halfW + tolerance && box.minZ >= -halfD - tolerance && box.maxZ <= halfD + tolerance;
  }
  function outsideFloorObjects() { return (state?.objects || []).filter(obj => obj.active !== false && !objectInsideFloor(obj)); }
  function addInvalidFloorVisuals() {
    outsideFloorObjects().forEach(obj => {
      const mesh = meshByKey.get(obj.key); if (!mesh) return;
      const helper = new THREE.BoxHelper(mesh, 0xdc2626);
      helper.userData = {designerObject:true, designerInvalid:true};
      scene.add(helper);
    });
  }
  function addFloorResizeHandles() {
    if (!floorSelected || !state || editMode !== 'top') return;
    const halfW = Number(state.floor_width || 40) / 2, halfD = Number(state.floor_depth || 70) / 2;
    const box = new THREE.Box3(new THREE.Vector3(-halfW, -.02, -halfD), new THREE.Vector3(halfW, .08, halfD));
    groupHelper = new THREE.Box3Helper(box, 0x2448c8); groupHelper.userData.designerUi = true; scene.add(groupHelper);
    const defs = [
      [-halfW,0,['left']], [halfW,0,['right']], [0,-halfD,['front']], [0,halfD,['back']],
      [-halfW,-halfD,['left','front']], [halfW,-halfD,['right','front']], [-halfW,halfD,['left','back']], [halfW,halfD,['right','back']],
    ];
    defs.forEach(([x,z,edges]) => createHandle(new THREE.Vector3(x,.24,z), {handleType:'resize-floor', edges}));
  }
  function selectFloor() {
    selectedKeys.clear(); primaryKey = null; floorSelected = true;
    refreshSelectionVisuals(); syncSelectionUi();
  }

  function refreshSelectionVisuals() {
    requestRender();
    if (!scene || !THREE) return;
    clearSelectionVisuals();
    if (floorSelected) { addFloorResizeHandles(); return; }
    const selected = selectedObjects();
    selected.forEach(obj => {
      const mesh = meshByKey.get(obj.key);
      if (!mesh) return;
      const helper = new THREE.BoxHelper(mesh, obj.key === primaryKey ? 0x2448c8 : 0x5574de);
      helper.userData.designerUi = true;
      scene.add(helper);
      selectionHelpers.set(obj.key, helper);
    });
    if (!selected.length || editMode !== 'top') return;
    if (selected.length > 1 && selected.every(obj => obj.type === 'RACK')) {
      groupBox = selectionWorldBox();
      groupHelper = new THREE.Box3Helper(groupBox, 0x2448c8);
      groupHelper.userData.designerUi = true;
      scene.add(groupHelper);
      addGroupResizeHandle();
    } else if (selected.length === 1 && (selected[0].type === 'RACK' || selected[0].type === 'WALL')) {
      addSingleResizeHandles(selected[0]);
    }
  }

  function selectionWorldBox() {
    const box = new THREE.Box3();
    selectedObjects().forEach(obj => { const mesh = meshByKey.get(obj.key); if (mesh) box.expandByObject(mesh); });
    return box;
  }

  function createHandle(position, data) {
    const handle = new THREE.Mesh(new THREE.BoxGeometry(.62, .28, .62), new THREE.MeshStandardMaterial({color: 0x2448c8, roughness: .4, metalness: .05}));
    handle.position.copy(position);
    handle.position.y = .24;
    handle.userData = {designerUi: true, ...data};
    scene.add(handle);
    handlePickables.push(handle);scaleHandles();
    return handle;
  }

  function addSingleResizeHandles(obj) {
    const axis = lengthAxis(obj), half = objectLength(obj) / 2;
    const center = new THREE.Vector3(Number(obj.x || 0), .24, Number(obj.z || 0));
    createHandle(center.clone().add(axis.clone().multiplyScalar(-half)), {handleType: 'resize-single', objectKey: obj.key, sign: -1});
    createHandle(center.clone().add(axis.clone().multiplyScalar(half)), {handleType: 'resize-single', objectKey: obj.key, sign: 1});
  }

  function addGroupResizeHandle() {
    if (!groupBox || groupBox.isEmpty()) return;
    createHandle(new THREE.Vector3(groupBox.max.x + .55, .24, (groupBox.min.z + groupBox.max.z) / 2), {handleType: 'resize-group'});
  }

  function updateSelectionGeometry() {
    requestRender();
    selectionHelpers.forEach((helper, key) => { const mesh = meshByKey.get(key); if (mesh) helper.setFromObject(mesh); });
    if (groupHelper && groupBox) {
      const next = selectionWorldBox();
      groupBox.copy(next);
      groupHelper.box.copy(next);
    }
    if (!handlePickables.length) return;
    const selected = selectedObjects();
    if (selected.length === 1 && handlePickables.length === 2) {
      const obj = selected[0], axis = lengthAxis(obj), half = objectLength(obj) / 2;
      const center = new THREE.Vector3(Number(obj.x || 0), .24, Number(obj.z || 0));
      handlePickables[0].position.copy(center.clone().add(axis.clone().multiplyScalar(-half)));
      handlePickables[1].position.copy(center.clone().add(axis.clone().multiplyScalar(half)));
      handlePickables.forEach(h => h.position.y = .24);
    } else if (selected.length > 1 && handlePickables.length === 1) {
      const box = selectionWorldBox();
      handlePickables[0].position.set(box.max.x + .55, .24, (box.min.z + box.max.z) / 2);
    }
  }

  function pointerFromEvent(event) {
    const r = renderer.domElement.getBoundingClientRect();
    pointer.x = ((event.clientX - r.left) / r.width) * 2 - 1;
    pointer.y = -((event.clientY - r.top) / r.height) * 2 + 1;
  }
  function hitHandle(event) {
    if (!handlePickables.length) return null;
    pointerFromEvent(event); raycaster.setFromCamera(pointer, activeCamera);
    return raycaster.intersectObjects(handlePickables, false)[0]?.object || null;
  }
  function hitObject(event) {
    pointerFromEvent(event); raycaster.setFromCamera(pointer, activeCamera);
    return raycaster.intersectObjects(pickables, true).map(hit => { let node = hit.object; while (node && !node.userData?.objectKey) node = node.parent; return node; }).find(Boolean) || null;
  }
  function groundHit(event) {
    pointerFromEvent(event); raycaster.setFromCamera(pointer, activeCamera);
    const out = new THREE.Vector3();
    return raycaster.ray.intersectPlane(groundPlane, out) ? out : null;
  }

  function beginMove(event, key) {
    const p = groundHit(event); if (!p) return;
    pushUndo();
    const keys = selectedKeys.has(key) ? [...selectedKeys] : [key];
    const base = new Map(keys.map(k => { const obj = activeObject(k); return [k, {x: Number(obj.x || 0), z: Number(obj.z || 0)}]; }));
    interaction = {kind: 'move', startPoint: p.clone(), keys, base, moved: false, before: undoStack[undoStack.length - 1]};
    renderer.domElement.classList.add('is-dragging');
  }

  function beginSingleResize(event, handle) {
    const obj = activeObject(handle.userData.objectKey), p = groundHit(event); if (!obj || !p) return;
    pushUndo();
    const axis = lengthAxis(obj), sign = Number(handle.userData.sign || 1), length = objectLength(obj);
    const center = new THREE.Vector3(Number(obj.x || 0), 0, Number(obj.z || 0));
    const fixed = center.clone().add(axis.clone().multiplyScalar(-sign * length / 2));
    interaction = {kind: 'resize-single', key: obj.key, dim: primaryDimension(obj), axis, sign, fixed, baseLength: length, moved: false, before: undoStack[undoStack.length - 1]};
    renderer.domElement.classList.add('is-dragging');
  }

  function beginGroupResize(event) {
    const p = groundHit(event); if (!p) return;
    const racks = selectedRacks(); if (racks.length < 2) return;
    pushUndo();
    interaction = {
      kind: 'resize-group', startPoint: p.clone(), moved: false, before: undoStack[undoStack.length - 1],
      rows: racks.map(obj => ({key: obj.key, dim: primaryDimension(obj), length: objectLength(obj)})),
    };
    renderer.domElement.classList.add('is-dragging');
  }

  function beginFloorResize(event, handle) {
    const p = groundHit(event); if (!p || !state) return;
    pushUndo();
    interaction = {
      kind:'resize-floor', edges:[...(handle.userData.edges || [])], startPoint:p.clone(),
      baseWidth:Number(state.floor_width || 40), baseDepth:Number(state.floor_depth || 70), moved:false,
      before:undoStack[undoStack.length - 1],
    };
    renderer.domElement.classList.add('is-dragging');
  }
  function updateFloorLive() {
    if (!floorMesh || !state) return;
    const width = Number(state.floor_width || 40), depth = Number(state.floor_depth || 70);
    const geometry = floorMesh.geometry?.parameters || {};
    const baseWidth = Number(geometry.width || width), baseDepth = Number(geometry.height || depth);
    floorMesh.scale.x = width / Math.max(.001, baseWidth);
    floorMesh.scale.y = depth / Math.max(.001, baseDepth);
    if (gridHelper) {
      const span = Math.max(width, depth);
      gridHelper.scale.set(width / span, 1, depth / span);
    }
    if (floorSelected) {
      const halfW=width/2, halfD=depth/2;
      const coords=[[-halfW,0],[halfW,0],[0,-halfD],[0,halfD],[-halfW,-halfD],[halfW,-halfD],[-halfW,halfD],[halfW,halfD]];
      handlePickables.forEach((handle,index)=>{if(handle.userData.handleType==='resize-floor'&&coords[index]){handle.position.x=coords[index][0];handle.position.z=coords[index][1];}});
      if (groupHelper?.box) groupHelper.box.set(new THREE.Vector3(-halfW,-.02,-halfD),new THREE.Vector3(halfW,.08,halfD));
    }
    if (els.floorWidth) els.floorWidth.value=width.toFixed(1);
    if (els.floorDepth) els.floorDepth.value=depth.toFixed(1);
    if (els.floorLengthQuick) els.floorLengthQuick.value=width.toFixed(1);
    if (els.floorWidthQuick) els.floorWidthQuick.value=depth.toFixed(1);
  }

  function beginMarquee(event) {
    const r = renderer.domElement.getBoundingClientRect();
    const x = event.clientX - r.left, y = event.clientY - r.top;
    interaction = {kind: 'marquee', startX: x, startY: y, x, y, moved: false, additive: event.ctrlKey || event.metaKey};
    marqueeEl.hidden = true;
  }

  function onPointerDown(event) {
    if (!state || fingers.size || canvasSuspended) return;
    if (editMode !== 'top' || event.button !== 0) return;
    renderer.domElement.setPointerCapture?.(event.pointerId);
    const handle = hitHandle(event);
    if (handle) {
      if (handle.userData.handleType === 'resize-group') beginGroupResize(event);
      else if (handle.userData.handleType === 'resize-floor') beginFloorResize(event, handle);
      else beginSingleResize(event, handle);
      return;
    }
    const hit = hitObject(event);
    if (!hit) { beginMarquee(event); return; }
    const key = hit.userData.objectKey, obj = activeObject(key); if (!obj) return;
    if ((event.ctrlKey || event.metaKey || multi.getAttribute('aria-pressed')==='true') && obj.type === 'RACK') { toggleRackSelection(key); return; }
    if (!selectedKeys.has(key)) setSelection([key], key); else { primaryKey = key; syncSelectionUi(); }
    beginMove(event, key);
  }

  function onPointerMove(event) {
    if (!interaction || editMode !== 'top') return;
    if (interaction.kind === 'marquee') {
      const r = renderer.domElement.getBoundingClientRect();
      interaction.x = Math.max(0, Math.min(r.width, event.clientX - r.left));
      interaction.y = Math.max(0, Math.min(r.height, event.clientY - r.top));
      if (Math.hypot(interaction.x - interaction.startX, interaction.y - interaction.startY) > 5) interaction.moved = true;
      if (interaction.moved) drawMarquee(interaction);
      return;
    }
    const p = groundHit(event); if (!p) return;
    if (interaction.kind === 'resize-floor') {
      const edges = interaction.edges || [];
      let nextWidth = interaction.baseWidth, nextDepth = interaction.baseDepth;
      if (edges.includes('left') || edges.includes('right')) nextWidth = Math.max(8, Math.min(500, snapNumber(Math.abs(p.x) * 2, event)));
      if (edges.includes('front') || edges.includes('back')) nextDepth = Math.max(8, Math.min(800, snapNumber(Math.abs(p.z) * 2, event)));
      state.floor_width = nextWidth; state.floor_depth = nextDepth;
      interaction.moved = interaction.moved || Math.abs(nextWidth-interaction.baseWidth)>.001 || Math.abs(nextDepth-interaction.baseDepth)>.001;
      if (interaction.moved) { markDirty('FLOOR'); updateFloorLive(); }
    } else if (interaction.kind === 'move') {
      let dx = p.x - interaction.startPoint.x, dz = p.z - interaction.startPoint.z;
      if (els.snap?.checked && !event.shiftKey) { const step = Math.max(.05, Number(els.grid?.value || .5)); dx = Math.round(dx / step) * step; dz = Math.round(dz / step) * step; }
      for (const key of interaction.keys) {
        const obj = activeObject(key), base = interaction.base.get(key); if (!obj || !base) continue;
        obj.x = base.x + dx; obj.z = base.z + dz; markRackDesignerOverride(obj);
        const mesh = meshByKey.get(key); if (mesh) { mesh.position.x = obj.x; mesh.position.z = obj.z; }
      }
      interaction.moved = interaction.moved || Math.abs(dx) > .001 || Math.abs(dz) > .001;
      if (interaction.moved) { markDirty(interaction.keys); updateSelectionGeometry(); }
    } else if (interaction.kind === 'resize-single') {
      const obj = activeObject(interaction.key); if (!obj) return;
      const signed = p.clone().sub(interaction.fixed).dot(interaction.axis) * interaction.sign;
      const nextLength = snapLength(signed, event);
      const center = interaction.fixed.clone().add(interaction.axis.clone().multiplyScalar(interaction.sign * nextLength / 2));
      obj.x = center.x; obj.z = center.z; obj[interaction.dim] = nextLength; markRackDesignerOverride(obj);
      applyLiveLengthScale(obj, interaction.dim, interaction.baseLength, nextLength);
      const mesh = meshByKey.get(obj.key); if (mesh) { mesh.position.x = obj.x; mesh.position.z = obj.z; }
      interaction.moved = true; markDirty(obj.key); updateSelectionGeometry();
    } else if (interaction.kind === 'resize-group') {
      let delta = p.x - interaction.startPoint.x;
      if (els.snap?.checked && !event.shiftKey) { const step = Math.max(.05, Number(els.grid?.value || .5)); delta = Math.round(delta / step) * step; }
      interaction.rows.forEach(row => {
        const obj = activeObject(row.key); if (!obj) return;
        const nextLength = Math.max(.5, row.length + delta);
        obj[row.dim] = nextLength; markRackDesignerOverride(obj);
        applyLiveLengthScale(obj, row.dim, row.length, nextLength);
      });
      interaction.moved = Math.abs(delta) > .001;
      if (interaction.moved) { markDirty(interaction.rows.map(row => row.key)); updateSelectionGeometry(); }
    }
  }

  function onPointerUp(event) {
    if (event?.pointerId != null && renderer?.domElement?.hasPointerCapture?.(event.pointerId)) renderer.domElement.releasePointerCapture(event.pointerId);
    if (!interaction) return;
    const done = interaction;
    interaction = null;
    renderer?.domElement.classList.remove('is-dragging');
    if (done.kind === 'marquee') {
      marqueeEl.hidden = true;
      if (!done.moved) { if (!done.additive) selectFloor(); return; }
      floorSelected = false;
      const keys = racksInScreenRect(done);
      if (done.additive) keys.forEach(key => selectedKeys.add(key)); else setSelection(keys, keys[0] || null);
      if (done.additive) { primaryKey = keys[keys.length - 1] || primaryKey; refreshSelectionVisuals(); syncSelectionUi(); }
      return;
    }
    if (!done.moved) { undoStack.pop(); updateUndoButtons(); }
    else {
      if (done.kind.startsWith('resize')) rebuildScene();
      refreshSelectionVisuals(); syncSelectionUi();
    }
  }

  function cancelInteraction() {
    if (!interaction) return;
    const current = interaction;
    interaction = null;
    renderer?.domElement.classList.remove('is-dragging');
    marqueeEl.hidden = true;
    if (current.before) { state = clone(current.before); undoStack.pop(); updateUndoButtons(); rebuildScene(); }
  }

  function drawMarquee(row) {
    const left = Math.min(row.startX, row.x), top = Math.min(row.startY, row.y), width = Math.abs(row.x - row.startX), height = Math.abs(row.y - row.startY);
    marqueeEl.hidden = false;
    Object.assign(marqueeEl.style, {left: `${left}px`, top: `${top}px`, width: `${width}px`, height: `${height}px`});
  }

  function racksInScreenRect(row) {
    const rect = {left: Math.min(row.startX, row.x), right: Math.max(row.startX, row.x), top: Math.min(row.startY, row.y), bottom: Math.max(row.startY, row.y)};
    return state.objects.filter(obj => obj.type === 'RACK' && obj.active !== false).filter(obj => {
      const mesh = meshByKey.get(obj.key); if (!mesh) return false;
      const r = projectedRect(mesh);
      return r && !(r.right < rect.left || r.left > rect.right || r.bottom < rect.top || r.top > rect.bottom);
    }).map(obj => obj.key);
  }

  function projectedRect(mesh) {
    const box = new THREE.Box3().setFromObject(mesh); if (box.isEmpty()) return null;
    const r = renderer.domElement.getBoundingClientRect();
    const xs = [], ys = [];
    for (const x of [box.min.x, box.max.x]) for (const y of [box.min.y, box.max.y]) for (const z of [box.min.z, box.max.z]) {
      const v = new THREE.Vector3(x, y, z).project(activeCamera);
      xs.push((v.x + 1) * .5 * r.width); ys.push((1 - v.y) * .5 * r.height);
    }
    return {left: Math.min(...xs), right: Math.max(...xs), top: Math.min(...ys), bottom: Math.max(...ys)};
  }

  function applyLiveLengthScale(obj, dim, baseLength, nextLength) {
    const mesh = meshByKey.get(obj.key); if (!mesh || !baseLength) return;
    const ratio = nextLength / baseLength;
    if (dim === 'width') mesh.scale.x = ratio; else mesh.scale.z = ratio;
  }

  function onKeyDown(event) {
    if (event.key !== 'Escape') return;
    requestRender();
    if (interaction) cancelInteraction();
    clearSelection();
  }

  function fitTop() {
    if (!state || !orthoCamera) return;
    const w = Math.max(10, Number(state.floor_width || 40)), d = Math.max(10, Number(state.floor_depth || 70));
    const aspect = Math.max(.3, canvasHost.clientWidth / Math.max(1, canvasHost.clientHeight));
    const half = Math.max(d / 2 + 4, (w / 2 + 4) / aspect);
    orthoCamera.left = -half * aspect; orthoCamera.right = half * aspect; orthoCamera.top = half; orthoCamera.bottom = -half; orthoCamera.zoom = 1;
    orthoCamera.far = Math.max(500,half*5);
    orthoCamera.position.set(0, Math.max(80, half * 3), .01); orthoCamera.lookAt(0, 0, 0); orthoCamera.updateProjectionMatrix();scaleHandles(); requestRender();
  }
  function fitPreview() {
    const box = new THREE.Box3(); pickables.forEach(mesh => box.expandByObject(mesh)); if (box.isEmpty()) return;
    const center = box.getCenter(new THREE.Vector3()), size = box.getSize(new THREE.Vector3());
    const dist = (Math.max(size.x,size.z,size.y*2)*1.35 + 8) / (compact()? Math.min(1,Math.max(.32,perspectiveCamera.aspect)):1);
    perspectiveCamera.far=Math.max(500,dist*4);
    perspectiveCamera.updateProjectionMatrix();
    perspectiveCamera.position.copy(center).add(new THREE.Vector3(dist * .72, dist * .62, -dist * .8)); orbit.target.copy(center); orbit.update();
  }
  function setView(mode) {
    if(!state) return;
    if(fingers.size){cancelTouch();fingers.clear();}
    root.dataset.view=mode;
    multi.disabled=mode!=='top';
    editMode = mode;
    if (mode === 'top') { activeCamera = orthoCamera; orbit.enabled = false; fitTop(); els.badge.textContent = 'TOP EDIT'; }
    else { activeCamera = perspectiveCamera; orbit.enabled = true; fitPreview(); els.badge.textContent = '3D PREVIEW'; }
    els.top?.classList.toggle('is-active', mode === 'top'); els.previewView?.classList.toggle('is-active', mode === 'preview');
    clearSelectionVisuals(); if (mode === 'top') refreshSelectionVisuals(); requestRender();
  }

  function syncAllUi() {
    if (!state) return;
    els.floorWidth.value = Number(state.floor_width || 40).toFixed(1);
    els.floorDepth.value = Number(state.floor_depth || 70).toFixed(1);
    if (els.floorLengthQuick) els.floorLengthQuick.value = Number(state.floor_width || 40).toFixed(1);
    if (els.floorWidthQuick) els.floorWidthQuick.value = Number(state.floor_depth || 70).toFixed(1);
    syncSelectionUi(); updateObjectCount();
  }
  function updateObjectCount() {
    if (!objectCount || !state) return;
    const racks = state.objects.filter(obj => obj.type === 'RACK' && obj.active !== false).length;
    const structures = state.objects.filter(obj => obj.type !== 'RACK' && obj.active !== false).length;
    objectCount.textContent = `${racks} active Racks · ${structures} structural objects`;
  }
  function syncSelectionUi(writeLength = true) {
    document.getElementById('designerPosition').hidden=floorSelected;
    aisleEditor?.sync(floorSelected ? null : selectedObject());
    const selected = selectedObjects(), count = selected.length;
    if (floorSelected) {
      if (els.selectionCount) els.selectionCount.textContent = 'Floor Selected';
      if (els.toolbar) els.toolbar.hidden = false;
      if (els.selectedTitle) els.selectedTitle.textContent = 'Warehouse Floor';
      if (els.selectedType) els.selectedType.textContent = 'FLOOR';
      if (els.lengthRow) els.lengthRow.hidden = true;
      if (els.floorSizeRow) els.floorSizeRow.hidden = false;
      if (els.floorLengthQuick) els.floorLengthQuick.value = Number(state.floor_width || 40).toFixed(1);
      if (els.floorWidthQuick) els.floorWidthQuick.value = Number(state.floor_depth || 70).toFixed(1);
      if (els.rotate90) els.rotate90.hidden = true;
      if (els.resetPosition) els.resetPosition.hidden = true;
      if (els.delete) els.delete.hidden = true;
      if (els.selectionHint) els.selectionHint.textContent = 'Drag an edge or corner handle to crop/resize the visual floor. Racks, Locations and Inventory are never deleted.';
      return;
    }
    if (els.floorSizeRow) els.floorSizeRow.hidden = true;
    if (els.rotate90) els.rotate90.hidden = false;
    if (els.selectionCount) els.selectionCount.textContent = count ? (count === 1 ? `${selected[0].label || selected[0].key} Selected` : `${count} Racks Selected`) : 'Nothing selected';
    if (!count) { if (els.toolbar) els.toolbar.hidden = true; return; }
    els.toolbar.hidden = false;
    if (count === 1) {
      const obj = selected[0];
      els.selectedTitle.textContent = obj.label || obj.key;
      els.selectedType.textContent = obj.type;
      els.lengthRow.hidden = !['RACK', 'WALL'].includes(obj.type);
      if (writeLength && !els.lengthRow.hidden) els.length.value = objectLength(obj).toFixed(2);
      els.applyLength.textContent = 'Set';
      els.resetPosition.hidden = false;
      els.delete.hidden = obj.type === 'RACK';
      els.selectionHint.textContent = obj.type === 'RACK' ? 'Drag the rack body to move. Drag a square end handle to resize. Rack identity and Levels stay unchanged.' : (obj.type === 'WALL' ? 'Drag the wall body to move. Drag either end handle to change wall length.' : 'Drag the object body to move.');
    } else {
      els.selectedTitle.textContent = `${count} Racks Selected`;
      els.selectedType.textContent = 'GROUP';
      els.lengthRow.hidden = false;
      if (writeLength) { els.length.value = ''; els.length.placeholder = 'Set same length'; }
      els.applyLength.textContent = 'Apply to Selected';
      els.resetPosition.hidden = true;
      els.delete.hidden = true;
      els.selectionHint.textContent = 'Drag any selected rack to move the group. Drag the group handle to add the same length delta to every rack. Existing size differences are preserved.';
    }
  }

  function rotateSelection90() {
    const selected = selectedObjects(); if (!selected.length) return;
    pushUndo();
    if (selected.length > 1) {
      const box = selectionWorldBox();
      const center3 = box.getCenter(new THREE.Vector3());
      const center = {x: center3.x, z: center3.z};
      selected.forEach(obj => {
        const dx = Number(obj.x || 0) - center.x, dz = Number(obj.z || 0) - center.z;
        obj.x = snapNumber(center.x - dz); obj.z = snapNumber(center.z + dx); obj.rotation_y = (Number(obj.rotation_y || 0) + 90) % 360; markRackDesignerOverride(obj);
      });
    } else { selected[0].rotation_y = (Number(selected[0].rotation_y || 0) + 90) % 360; markRackDesignerOverride(selected[0]); }
    markDirty(selected.map(obj => obj.key)); rebuildScene(); syncSelectionUi();
  }

  function applyPreciseLength() {
    const selected = selectedObjects(); if (!selected.length) return;
    const value = Number(els.length.value);
    if (!Number.isFinite(value) || value < .5 || value > 500) { showMessage('Enter a length between 0.5 m and 500 m.', 'error'); return; }
    pushUndo(); selected.forEach(obj => { setObjectLength(obj, value); markRackDesignerOverride(obj); }); markDirty(selected.map(obj => obj.key)); rebuildScene(); syncSelectionUi(); showMessage(selected.length > 1 ? `Applied ${value.toFixed(2)} m to ${selected.length} selected racks.` : 'Length updated in the local layout.', 'success');
  }

  function applyPreciseFloorSize() {
    if (!floorSelected) return;
    const width = Number(els.floorLengthQuick?.value), depth = Number(els.floorWidthQuick?.value);
    if (!Number.isFinite(width) || width < 8 || width > 500 || !Number.isFinite(depth) || depth < 8 || depth > 800) {
      showMessage('Floor Length must be 8–500 m and Width must be 8–800 m.', 'error'); return;
    }
    pushUndo(); state.floor_width = width; state.floor_depth = depth; markDirty('FLOOR'); rebuildScene(); fitTop(); syncSelectionUi();
  }

  function resetSelection() {
    const obj = selectedObject(); if (!obj) return;
    pushUndo();
    if (obj.type === 'RACK') { obj.x = Number(obj.settings?.default_x ?? obj.x); obj.z = Number(obj.settings?.default_z ?? obj.z); obj.rotation_y = Number(obj.settings?.default_rotation ?? 0); obj.settings = {...(obj.settings || {})}; delete obj.settings.designer_geometry_override; }
    else { obj.x = 0; obj.z = 0; obj.rotation_y = 0; }
    markDirty(obj.key); rebuildScene(); syncSelectionUi();
  }

  async function deleteSelectedVisual() {
    const obj = selectedObject(); if (!obj) return;
    if (obj.type === 'RACK') { showMessage('Rack visual deletion is blocked because this rack belongs to canonical Location Master locations.', 'error'); return; }
    if (!(await window.erpConfirm({title: 'Delete Visual Object?', message: `Delete ${obj.type} "${obj.label || obj.key}" from this layout Draft? Inventory and Location Master are not affected.`, confirmText: 'Delete', cancelText: 'Keep', danger: true}))) return;
    pushUndo(); state.objects = state.objects.filter(row => row.key !== obj.key); markDirty(obj.key); clearSelection(false); rebuildScene(); syncSelectionUi();
  }

  function addObject(type) {
    pushUndo();
    const id = `${type}:${Date.now()}:${Math.random().toString(36).slice(2, 7)}`;
    const defaults = {WALL: [8, .18, 4, 'Wall'], DOOR: [2, .18, 2.6, 'Door'], LOADING_DOOR: [4, .22, 4, 'Loading Door'], COLUMN: [.6, .6, 5, 'Column'], OFFICE: [7, 5, 3, 'Warehouse Office'], ZONE: [8, 6, .1, 'Zone']}[type] || [2, 2, 2, type];
    state.objects.push({id: null, type, key: id, x: 0, y: type === 'ZONE' ? 0 : defaults[2] / 2, z: 0, rotation_y: 0, width: defaults[0], depth: defaults[1], height: defaults[2], label: defaults[3], settings: type === 'OFFICE' ? {door_side: 'Front'} : (type === 'ZONE' ? {zone_type: 'Custom', label_visible: true} : {}), active: true, display_order: state.objects.length + 1000});
    markDirty(id); setSelection([id], id); rebuildScene(); syncSelectionUi();
  }

  function addCanonicalRack() {
    const codes = Object.keys(geometry?.levels_by_rack || {}).sort();
    const present = new Set(state.objects.filter(obj => obj.type === 'RACK').map(obj => obj.key.replace(/^RACK:/, '')));
    const code = codes.find(candidate => !present.has(candidate));
    if (!code) { showMessage('All active Location Master racks are already represented. Add a business rack in Location Master first; Layout Designer never creates warehouse locations.', 'error'); return; }
    pushUndo();
    const key = `RACK:${code}`;
    state.objects.push({id: null, type: 'RACK', key, rack_code: code, x: 0, y: 0, z: 0, rotation_y: 90, width: 1.75, depth: 3, height: 7.5, label: code, settings: {default_x: 0, default_z: 0, default_rotation: 90, designer_geometry_override: true}, active: true, display_order: state.objects.length + 500});
    markDirty(key); rebuildScene(); setSelection([key], key); showMessage(`Rack ${code} added to the visual layout using its existing Location Master identity.`, 'success');
  }

  els.undo?.addEventListener('click', () => { if (!undoStack.length) return; redoStack.push(snapshot()); restoreSnapshot(undoStack.pop()); updateUndoButtons(); });
  els.redo?.addEventListener('click', () => { if (!redoStack.length) return; undoStack.push(snapshot()); restoreSnapshot(redoStack.pop()); updateUndoButtons(); });
  els.rotate90?.addEventListener('click', rotateSelection90);
  els.applyLength?.addEventListener('click', applyPreciseLength);
  els.applyFloorSize?.addEventListener('click', applyPreciseFloorSize);
  els.length?.addEventListener('keydown', event => { if (event.key === 'Enter') { event.preventDefault(); applyPreciseLength(); } });
  els.resetPosition?.addEventListener('click', resetSelection);
  els.delete?.addEventListener('click', deleteSelectedVisual);
  els.addRack?.addEventListener('click', addCanonicalRack);
  document.querySelectorAll('[data-add-object]').forEach(button => button.addEventListener('click', () => addObject(button.dataset.addObject)));

  els.floorWidth?.addEventListener('change', () => { pushUndo(); state.floor_width = Math.max(8, Number(els.floorWidth.value || 40)); markDirty('FLOOR'); floorSelected = true; rebuildScene(); fitTop(); syncSelectionUi(); });
  els.floorDepth?.addEventListener('change', () => { pushUndo(); state.floor_depth = Math.max(8, Number(els.floorDepth.value || 70)); markDirty('FLOOR'); floorSelected = true; rebuildScene(); fitTop(); syncSelectionUi(); });
  els.grid?.addEventListener('change', rebuildScene);
  els.top?.addEventListener('click', () => setView('top'));
  els.previewView?.addEventListener('click', () => setView('preview'));
  els.preview?.addEventListener('click', () => setView('preview'));

  aisleEditor = window.ApexAisleEditor?.create({
    root, getState:()=>state, payload, request:api, gapsUrl:root.dataset.gapsUrl,
    select:key=>{floorSelected=false;setSelection(key?[key]:[],key||null);syncSelectionUi();},
    change:(mutate,key)=>{pushUndo();mutate();markDirty(key);rebuildScene();syncSelectionUi();}
  }) || null;

  els.reload?.addEventListener('click', async () => {
    if (dirty && !(await window.erpConfirm({title: 'Replace Unsaved Changes?', message: 'Replace unsaved browser changes with the current Published layout?', confirmText: 'Replace', cancelText: 'Keep Editing', danger: true}))) return;
    await loadState('published'); showMessage('Published layout loaded into the Designer.', 'success');
  });
  // Existing layouts saved before the 0093 Location link can be repaired by
  // an explicit authorized POST, without redrawing aisles or altering stock.
  els.reconcile?.addEventListener('click', async () => {
    if (dirty || aisleEditor?.hasPending()) {
      showMessage('Save or discard pending layout changes before syncing existing aisles.', 'error');
      return;
    }
    if (!urls.reconcile) return;
    els.reconcile.disabled = true;
    showMessage('Checking saved aisle Locations…');
    try {
      const result = await api(urls.reconcile, {method:'POST', headers:{'Content-Type':'application/json'}, body:'{}'});
      // No success on POST alone: verify the published links through the server.
      const checked = await api(withQuery(urls.state, 'source=published'));
      if (checked.unlinked_published_aisle_count > 0) throw new Error('Some saved aisle Locations are still unlinked. Review them before allocating stock.');
      await loadState('published');
      els.reconcile.hidden = true;
      showMessage(result.message || 'Saved aisle Locations synchronized.', 'success');
    } catch (error) { showMessage(error.message || 'The reconciliation failed.', 'error'); }
    finally { els.reconcile.disabled = false; }
  });
  els.save?.addEventListener('click', saveDraft);
  els.publish?.addEventListener('click', publishDraft);
  els.discard?.addEventListener('click', discardDraft);
  els.rollback?.addEventListener('click', rollbackPrevious);

  function payload() {
    return {warehouse_id: state.warehouse_id, expected_layout_id: savedBaseline?.id ?? null, expected_layout_updated_at: savedBaseline?.updated_at ?? null, floor_width: Number(state.floor_width), floor_depth: Number(state.floor_depth), objects: state.objects.map(obj => ({...obj, rack_code: obj.type === 'RACK' ? obj.key.replace(/^RACK:/, '') : undefined}))};
  }
  function aisleSignature(layout) {
    // Compare persisted visual identity, geometry and names, not regenerated DB
    // IDs. Number normalization matches the existing server's four decimals.
    return JSON.stringify((layout?.objects || []).filter(obj => obj.type === 'ZONE' && obj.settings?.zone_kind === 'AISLE').map(obj => ({
      key: obj.key, label: String(obj.label || '').trim(), active: obj.active !== false,
      x: Number(Number(obj.x || 0).toFixed(4)), y: Number(Number(obj.y || 0).toFixed(4)), z: Number(Number(obj.z || 0).toFixed(4)),
      width: Number(Number(obj.width).toFixed(4)), depth: Number(Number(obj.depth).toFixed(4)), height: Number(Number(obj.height).toFixed(4)),
      rotation_y: ((Number(Number(obj.rotation_y || 0).toFixed(4)) % 360) + 360) % 360,
      category: obj.settings?.category, storage_enabled: obj.settings?.storage_enabled===true, between_racks: obj.settings?.between_racks,
    })).sort((a,b) => a.key.localeCompare(b.key)));
  }
  async function saveDraft() {
    if(aisleEditor?.hasPending()){showMessage('Apply Aisle Changes before saving the layout.', 'error');return false;}
    const outside = outsideFloorObjects();
    if (outside.length) {
      const names = outside.slice(0, 5).map(obj => obj.label || obj.key).join(', ');
      showMessage(`Move objects inside the floor before Save. Outside: ${names}${outside.length > 5 ? ` +${outside.length - 5} more` : ''}.`, 'error');
      return false;
    }
    els.save.disabled = true; showMessage('Saving Layout…');
    try {
      const submitted = payload();
      const data = await api(urls.save, {method: 'POST', headers: {'Content-Type': 'application/json'}, body: JSON.stringify(submitted)});
      // A successful POST alone previously marked browser memory as saved.
      // Read back through the SAME endpoint used after leaving/reopening.
      if (data.operational_applied !== true || data.layout?.status !== 'PUBLISHED') {
        throw new Error('The server did not confirm an applied layout. Your edits remain on screen.');
      }
      const publishedStateUrl = new URL(urls.state, location.origin);
      publishedStateUrl.searchParams.set('source', 'published');
      const reloaded = await api(publishedStateUrl.pathname + publishedStateUrl.search);
      if (reloaded.source !== 'PUBLISHED' || !urls.layout) {
        throw new Error('The saved layout could not be verified in operational 3D. Your edits remain on screen.');
      }
      const operational = await api(urls.layout);
      if (String(reloaded.warehouse_id) !== String(submitted.warehouse_id)
          || !data.layout?.id || String(reloaded.layout?.id) !== String(data.layout.id)
          || aisleSignature(submitted) !== aisleSignature(reloaded.layout)
          || String(operational.warehouse_id) !== String(submitted.warehouse_id)
          || String(operational.layout_id) !== String(data.layout.id)
          || operational.layout_source !== 'PUBLISHED'
          || aisleSignature(submitted) !== aisleSignature(operational.visual_layout)) {
        throw new Error('The server saved a layout, but its warehouse/aisle reload did not match. Your edits remain on screen; reload and verify before leaving.');
      }
      // Do not lose edits made while the request was in flight.
      if (JSON.stringify(payload()) !== JSON.stringify(submitted)) {
        savedBaseline = clone(reloaded.layout); savedBaseline.warehouse_id = String(reloaded.warehouse_id);
        source = 'PUBLISHED'; recomputeDirty();
        showMessage('The submitted layout was saved. Newer on-screen edits still need Save Layout.', 'warning');
        return false;
      }
      state = clone(reloaded.layout); state.warehouse_id = String(reloaded.warehouse_id);
      source = 'PUBLISHED'; savedBaseline = clone(state); dirtyKeys.clear(); setDirty(false); undoStack = []; redoStack = []; updateUndoButtons();
      rebuildScene(); syncAllUi();
      if (sourcePill) sourcePill.textContent = `Published v${state.version_no}`;
      if (versionText) versionText.textContent = `Published Version ${state.version_no}`;
      if (els.reconcile) els.reconcile.hidden = true;
      showMessage('Layout saved, Locations synchronized and operational 3D verified. Exit Designer to view it.', 'success'); return true;
    } catch (error) { showMessage(error.message, 'error'); return false; }
    finally { els.save.disabled = false; }
  }
  async function publishDraft() {
    if (!dirty && source === 'PUBLISHED') { showMessage('This saved layout is already applied to operational 3D.', 'success'); return; }
    if (dirty) { showMessage('Save Layout before publishing.', 'error'); return; }
    if (source !== 'DRAFT' && !String(sourcePill?.textContent || '').includes('Draft')) { showMessage('Save Layout before publishing.', 'error'); return; }
    if (!(await window.erpConfirm({title: 'Publish Warehouse Layout?', message: 'Employees will begin seeing the new visual layout after refresh.', confirmText: 'Publish', cancelText: 'Keep Draft'}))) return;
    els.publish.disabled = true;
    try { const data = await api(urls.publish, {method: 'POST', headers: {'Content-Type': 'application/json'}, body: '{}'}); source = 'PUBLISHED'; if (sourcePill) sourcePill.textContent = `Published v${data.layout?.version_no || ''}`; if (versionText) versionText.textContent = `Published Version ${data.layout?.version_no || ''}`; showMessage(data.message, 'success'); }
    catch (error) { showMessage(error.message, 'error'); }
    finally { els.publish.disabled = false; }
  }
  async function discardDraft() {
    if (!(await window.erpConfirm({title: 'Discard Draft?', message: 'The Published warehouse will remain unchanged.', confirmText: 'Discard Draft', cancelText: 'Keep Draft', danger: true}))) return;
    try { const data = await api(urls.discard, {method: 'DELETE'}); showMessage(data.message, 'success'); await loadState('published'); }
    catch (error) { showMessage(error.message, 'error'); }
  }
  async function rollbackPrevious() {
    if (!(await window.erpConfirm({title: 'Restore Previous Layout?', message: 'Restore the immediately previous Published warehouse layout as the new live layout?', confirmText: 'Restore', cancelText: 'Keep Current', danger: true}))) return;
    try { const data = await api(urls.rollback, {method: 'POST', headers: {'Content-Type': 'application/json'}, body: '{}'}); showMessage(data.message, 'success'); await loadState('published'); }
    catch (error) { showMessage(error.message, 'error'); }
  }

  function openUnsavedModal(url) { pendingExitUrl = url; if (els.unsavedModal) { els.unsavedModal.classList.add('open'); els.unsavedModal.setAttribute('aria-hidden', 'false'); } }
  function closeUnsavedModal() { pendingExitUrl = null; if (els.unsavedModal) { els.unsavedModal.classList.remove('open'); els.unsavedModal.setAttribute('aria-hidden', 'true'); } }
  els.continueEditing?.addEventListener('click', closeUnsavedModal);
  els.discardExit?.addEventListener('click', () => { const target = pendingExitUrl; closeUnsavedModal(); if (target) location.assign(target); });
  els.saveExit?.addEventListener('click', async () => { const target = pendingExitUrl; if (await saveDraft()) { closeUnsavedModal(); if (target) location.assign(target); } });
  document.addEventListener('click', event => {
    if (!dirty && !aisleEditor?.hasPending()) return;
    const link = event.target.closest('a[href]'); if (!link || link.target === '_blank' || link.hasAttribute('download')) return;
    const href = link.href; if (!href || href.startsWith('javascript:') || href === location.href || link.closest('#designerUnsavedModal')) return;
    event.preventDefault(); event.stopPropagation(); openUnsavedModal(href);
  }, true);


  // Static editing frames render on demand. Orbit damping reschedules only while changing.
  let pendingFrame=0, pageAway=false, onScreen=true;
  function pauseFrames(){
    cancelAnimationFrame(pendingFrame);
    pendingFrame=0;
  }
  function requestRender(){
    if(pendingFrame || !renderer || !activeCamera || !onScreen || pageAway || document.hidden ||
       window.ApexTabActivity?.active===false || canvasSuspended) return;
    pendingFrame=requestAnimationFrame(()=>{
      pendingFrame=0;
      if(orbit?.enabled) orbit.update();
      selectionHelpers.forEach((helper,key)=>{
        const mesh=meshByKey.get(key);if(mesh) helper.setFromObject(mesh);
      });
      renderer.render(scene,activeCamera);
    });
  }
  function activity(){
    if(pageAway||document.hidden||window.ApexTabActivity?.active===false||!onScreen){
      if(fingers.size){ cancelTouch(); fingers.clear(); }
      pauseFrames();
    } else if(renderer){ resize(); requestRender(); }
  }
  document.addEventListener('visibilitychange',activity);
  window.addEventListener('apex:tab-activity',activity);
  window.addEventListener('pagehide',()=>{pageAway=true;activity();});
  window.addEventListener('pageshow',()=>{pageAway=false;activity();});
  if(window.IntersectionObserver){
    new IntersectionObserver(([entry])=>{
      onScreen=entry.isIntersecting; activity();
    }).observe(canvasHost);
  }
  root.addEventListener('click',requestRender,true);
  root.addEventListener('change',requestRender,true);
  function graphicsLost(e){
    e.preventDefault();
    canvasSuspended=true;
    cancelTouch();fingers.clear();pauseFrames();
    loading.replaceChildren();
    const notice=document.createElement('strong');
    notice.textContent='Graphics paused. Your edits are still here.';
    const retry=document.createElement('button');
    retry.type='button'; retry.className='btn btn-ghost';
    retry.textContent='Retry';
    retry.onclick=()=>{
      const context=renderer.getContext();
      if(context.isContextLost()) {
        if(restoreAccess) restoreAccess.restoreContext();
        notice.textContent='Waiting for graphics to recover. Keep this tab open to preserve your changes.';
      }
      else graphicsRestored();
    };
    loading.append(notice,retry);
    loading.style.display='flex';
  }
  function graphicsRestored(){
    restoreAccess=renderer.getContext().getExtension('WEBGL_lose_context');
    canvasSuspended=false;loading.style.display='none';
    resize();requestRender();
  }
})();

