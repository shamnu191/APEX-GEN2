/* Phase 5 Warehouse Layout Designer — page-isolated visual metadata editor. */
(() => {
  'use strict';
  const root = document.getElementById('warehouseLayoutDesigner');
  if (!root) return;

  const canvasHost = document.getElementById('warehouseDesignerCanvas');
  const loading = document.getElementById('designerLoading');
  const sourcePill = document.getElementById('designerSourcePill');
  const versionText = document.getElementById('designerVersionText');
  const objectCount = document.getElementById('designerObjectCount');
  const dirtyState = document.getElementById('designerDirtyState');
  const message = document.getElementById('designerMessage');
  const csrfToken = document.querySelector('meta[name="csrf-token"]')?.content || '';

  const els = {
    floorWidth:document.getElementById('designerFloorWidth'), floorDepth:document.getElementById('designerFloorDepth'),
    snap:document.getElementById('designerSnap'), grid:document.getElementById('designerGridSize'),
    top:document.getElementById('designerTopView'), previewView:document.getElementById('designerPreviewView'), preview:document.getElementById('designerPreview'),
    undo:document.getElementById('designerUndo'), redo:document.getElementById('designerRedo'),
    reload:document.getElementById('designerReloadPublished'), rollback:document.getElementById('designerRollbackPrevious'),
    selectedTitle:document.getElementById('designerSelectedTitle'), selectedType:document.getElementById('designerSelectedType'), props:document.getElementById('designerProperties'),
    label:document.getElementById('designerPropLabel'), x:document.getElementById('designerPropX'), z:document.getElementById('designerPropZ'), rotation:document.getElementById('designerPropRotation'),
    active:document.getElementById('designerPropActive'), activeRow:document.getElementById('designerActiveRow'), sizeFields:document.getElementById('designerSizeFields'), width:document.getElementById('designerPropWidth'), depth:document.getElementById('designerPropDepth'), height:document.getElementById('designerPropHeight'),
    officeDoorRow:document.getElementById('designerOfficeDoorRow'), officeDoor:document.getElementById('designerOfficeDoor'), zoneTypeRow:document.getElementById('designerZoneTypeRow'), zoneType:document.getElementById('designerZoneType'), zoneLabelRow:document.getElementById('designerZoneLabelRow'), zoneLabelVisible:document.getElementById('designerZoneLabelVisible'),
    wallRoleRow:document.getElementById('designerWallRoleRow'), wallRole:document.getElementById('designerWallRole'),
    rotateLeft:document.getElementById('designerRotateLeft'), rotateRight:document.getElementById('designerRotateRight'), resetPosition:document.getElementById('designerResetPosition'), duplicate:document.getElementById('designerDuplicate'), delete:document.getElementById('designerDelete'), rackSafety:document.getElementById('designerRackSafety'),
    save:document.getElementById('designerSave'), publish:document.getElementById('designerPublish'), discard:document.getElementById('designerDiscard'), badge:document.getElementById('designerViewBadge'),
  };

  const urls = {state:root.dataset.stateUrl, save:root.dataset.saveUrl, publish:root.dataset.publishUrl, discard:root.dataset.discardUrl, rollback:root.dataset.rollbackUrl};
  const withQuery = (url, query) => `${url}${url.includes('?') ? '&' : '?'}${query}`;
  let state = null;
  let geometry = null;
  let source = 'DEFAULT';
  let selectedKey = null;
  let dirty = false;
  let undoStack = [];
  let redoStack = [];
  let scene, renderer, orthoCamera, perspectiveCamera, orbit, THREE;
  let activeCamera = null;
  let editMode = 'top';
  let floorMesh, gridHelper, selectionBox;
  let meshByKey = new Map();
  let pickables = [];
  let drag = null;
  let raycaster, pointer, groundPlane;

  const clone = value => JSON.parse(JSON.stringify(value));
  const snapValue = value => {
    if (!els.snap?.checked) return value;
    const step = Math.max(.05, Number(els.grid?.value || .5));
    return Math.round(value / step) * step;
  };
  const showMessage = (text, kind='') => {
    if (!message) return;
    message.hidden = !text;
    message.textContent = text || '';
    message.className = `designer-message${kind ? ` is-${kind}` : ''}`;
  };
  const api = async (url, options={}) => {
    const headers = {...(options.headers || {}), Accept:'application/json'};
    if ((options.method || 'GET').toUpperCase() !== 'GET' && csrfToken) headers['X-CSRFToken'] = csrfToken;
    const response = await fetch(url, {...options, credentials:'same-origin', cache:'no-store', headers});
    const data = await response.json().catch(() => ({}));
    if (!response.ok || data.ok === false) throw new Error(data.message || 'Request failed.');
    return data;
  };
  const setDirty = value => {
    dirty = Boolean(value);
    if (dirtyState) dirtyState.textContent = dirty ? 'Unsaved browser changes' : 'No unsaved changes';
    if (dirtyState) dirtyState.classList.toggle('is-dirty', dirty);
  };
  const updateUndoButtons = () => {
    if (els.undo) els.undo.disabled = !undoStack.length;
    if (els.redo) els.redo.disabled = !redoStack.length;
  };
  const snapshot = () => clone(state);
  const pushUndo = () => {
    if (!state) return;
    undoStack.push(snapshot());
    if (undoStack.length > 40) undoStack.shift();
    redoStack = [];
    updateUndoButtons();
  };
  const restoreSnapshot = next => {
    state = clone(next);
    selectedKey = state.objects.some(o => o.key === selectedKey) ? selectedKey : null;
    setDirty(true);
    rebuildScene();
    syncAllUi();
  };

  Promise.all([import('three'), import('three/addons/controls/OrbitControls.js')]).then(async ([Three, controls]) => {
    THREE = Three;
    initThree(controls.OrbitControls);
    await loadState('working');
    animate();
  }).catch(error => {
    console.error(error);
    if (loading) loading.innerHTML = '<strong>Layout Designer could not load the 3D library.</strong>';
  });

  function initThree(OrbitControls) {
    scene = new THREE.Scene();
    scene.background = new THREE.Color(0xe8eef5);
    renderer = new THREE.WebGLRenderer({antialias:true, powerPreference:'high-performance'});
    renderer.setPixelRatio(Math.min(devicePixelRatio || 1, 1.5));
    renderer.outputColorSpace = THREE.SRGBColorSpace;
    renderer.toneMapping = THREE.ACESFilmicToneMapping;
    renderer.toneMappingExposure = 1.05;
    canvasHost.prepend(renderer.domElement);
    raycaster = new THREE.Raycaster(); pointer = new THREE.Vector2(); groundPlane = new THREE.Plane(new THREE.Vector3(0,1,0), 0);
    orthoCamera = new THREE.OrthographicCamera(-20,20,20,-20,.1,500);
    orthoCamera.position.set(0,90,.01); orthoCamera.lookAt(0,0,0);
    perspectiveCamera = new THREE.PerspectiveCamera(45,1,.1,500);
    perspectiveCamera.position.set(35,35,-45);
    activeCamera = orthoCamera;
    orbit = new OrbitControls(perspectiveCamera, renderer.domElement);
    orbit.enableDamping = true; orbit.enabled = false; orbit.maxPolarAngle = Math.PI/2-.03;
    scene.add(new THREE.HemisphereLight(0xffffff,0x8795a8,1.45));
    const key = new THREE.DirectionalLight(0xffffff,2.0); key.position.set(-30,45,-28); scene.add(key);
    scene.add(new THREE.AmbientLight(0xffffff,.35));
    selectionBox = new THREE.BoxHelper(undefined, 0x335cff); selectionBox.visible=false; scene.add(selectionBox);
    new ResizeObserver(resize).observe(canvasHost); resize();
    renderer.domElement.addEventListener('pointerdown', onPointerDown);
    renderer.domElement.addEventListener('pointermove', onPointerMove);
    renderer.domElement.addEventListener('pointerup', onPointerUp);
    renderer.domElement.addEventListener('pointerleave', onPointerUp);
    renderer.domElement.addEventListener('wheel', event => {
      if (editMode !== 'top') return;
      event.preventDefault();
      const scale = event.deltaY > 0 ? 1.12 : .89;
      orthoCamera.zoom = Math.max(.35, Math.min(5, orthoCamera.zoom / scale));
      orthoCamera.updateProjectionMatrix();
    }, {passive:false});
  }

  async function loadState(which='working') {
    showMessage('');
    const url = which === 'published' ? withQuery(urls.state, 'source=published') : urls.state;
    const data = await api(url);
    geometry = data.geometry || {};
    source = data.source || 'DEFAULT';
    state = clone(data.layout);
    state.objects = Array.isArray(state.objects) ? state.objects : [];
    selectedKey = null; undoStack=[]; redoStack=[]; setDirty(false); updateUndoButtons();
    if (sourcePill) sourcePill.textContent = source === 'DRAFT' ? 'Saved Draft' : (source === 'PUBLISHED' ? `Published v${state.version_no}` : 'Unsaved Default Layout');
    if (versionText) versionText.textContent = data.published_version ? `Published Version ${data.published_version}` : 'Published layout not yet saved';
    rebuildScene(); syncAllUi(); fitTop();
    if (loading) loading.style.display='none';
  }

  function resize() {
    if (!renderer) return;
    const w=Math.max(1,canvasHost.clientWidth), h=Math.max(1,canvasHost.clientHeight);
    renderer.setSize(w,h,false);
    perspectiveCamera.aspect=w/h; perspectiveCamera.updateProjectionMatrix();
    const half=24; orthoCamera.left=-half*(w/h); orthoCamera.right=half*(w/h); orthoCamera.top=half; orthoCamera.bottom=-half; orthoCamera.updateProjectionMatrix();
  }

  const materials = () => ({
    rackBlue:new THREE.MeshStandardMaterial({color:0x24518f,roughness:.52,metalness:.22}), rackOrange:new THREE.MeshStandardMaterial({color:0xe77e22,roughness:.48}), shelf:new THREE.MeshStandardMaterial({color:0xbfc9d3,roughness:.7}),
    wall:new THREE.MeshStandardMaterial({color:0xdde6ef,roughness:.8,transparent:true,opacity:.72}), door:new THREE.MeshStandardMaterial({color:0x6684a8,roughness:.62}), loading:new THREE.MeshStandardMaterial({color:0x566679,roughness:.7}), column:new THREE.MeshStandardMaterial({color:0x7b8796,roughness:.72}), office:new THREE.MeshStandardMaterial({color:0xa8c4dd,roughness:.68,transparent:true,opacity:.76}), zone:new THREE.MeshBasicMaterial({color:0x6b8dd6,transparent:true,opacity:.16,side:THREE.DoubleSide}), label:new THREE.MeshBasicMaterial({color:0x3155d6}),
  });

  function disposeDesignerObject(rootObject) {
    if (!rootObject) return;
    rootObject.traverse?.(node => {
      if (node.geometry?.dispose) node.geometry.dispose();
      const disposeMaterial = material => {
        if (!material) return;
        for (const value of Object.values(material)) {
          if (value?.isTexture && value.dispose) value.dispose();
        }
        material.dispose?.();
      };
      if (Array.isArray(node.material)) node.material.forEach(disposeMaterial);
      else disposeMaterial(node.material);
    });
  }

  function clearObjectMeshes() {
    [...scene.children].forEach(child => {
      if (!child.userData?.designerGenerated) return;
      scene.remove(child);
      disposeDesignerObject(child);
    });
    meshByKey.clear(); pickables=[];
  }

  function rebuildScene() {
    if (!state || !THREE) return;
    clearObjectMeshes();
    const m = materials();
    const fw=Math.max(8,Number(state.floor_width||40)), fd=Math.max(8,Number(state.floor_depth||70));
    floorMesh=new THREE.Mesh(new THREE.PlaneGeometry(fw,fd),new THREE.MeshStandardMaterial({color:0xdce4ea,roughness:.78})); floorMesh.rotation.x=-Math.PI/2; floorMesh.position.y=-.03; floorMesh.userData.designerGenerated=true; scene.add(floorMesh);
    gridHelper=new THREE.GridHelper(Math.max(fw,fd),Math.min(100,Math.max(12,Math.round(Math.max(fw,fd)/(Number(els.grid?.value||.5)*2)))),0x9aa9b8,0xc4cdd7); gridHelper.scale.set(fw/Math.max(fw,fd),1,fd/Math.max(fw,fd)); gridHelper.position.y=.01; gridHelper.userData.designerGenerated=true; scene.add(gridHelper);
    for (const obj of state.objects) if (obj.active !== false) createObjectMesh(obj,m);
    refreshSelection();
    updateObjectCount();
  }

  function createObjectMesh(obj,m) {
    let mesh;
    if (obj.type==='RACK') mesh=createRackMesh(obj,m);
    else if (obj.type==='ZONE') { mesh=new THREE.Mesh(new THREE.PlaneGeometry(obj.width,obj.depth),m.zone.clone()); mesh.rotation.x=-Math.PI/2; mesh.position.y=.025; }
    else if (obj.type==='COLUMN') mesh=new THREE.Mesh(new THREE.BoxGeometry(obj.width,obj.height,obj.depth),m.column);
    else if (obj.type==='OFFICE') mesh=createOfficeMesh(obj,m);
    else { const mat=obj.type==='WALL'?m.wall:(obj.type==='LOADING_DOOR'?m.loading:m.door); mesh=new THREE.Mesh(new THREE.BoxGeometry(obj.width,obj.height,obj.depth),mat); }
    if (!mesh) return;
    mesh.position.x=Number(obj.x||0); mesh.position.z=Number(obj.z||0);
    if (obj.type!=='ZONE') mesh.position.y=Number(obj.y ?? obj.height/2 ?? 0);
    mesh.rotation.y=THREE.MathUtils.degToRad(Number(obj.rotation_y||0));
    mesh.userData={...(mesh.userData||{}),designerGenerated:true,objectKey:obj.key,objectType:obj.type};
    scene.add(mesh); meshByKey.set(obj.key,mesh); pickables.push(mesh);
  }

  function createRackMesh(obj,m) {
    const group=new THREE.Group();
    const w=Math.max(.8,Number(obj.width||1.75)), d=Math.max(1.2,Number(obj.depth||4.15)), h=Math.max(2,Number(obj.height||7.5));
    const postGeo=new THREE.BoxGeometry(.15,h,.15), beamGeo=new THREE.BoxGeometry(w,.14,.14), depthBeam=new THREE.BoxGeometry(.12,.14,d), shelfGeo=new THREE.BoxGeometry(Math.max(.45,w-.18),.07,Math.max(.8,d-.18));
    [[-w/2,-d/2],[-w/2,d/2],[w/2,-d/2],[w/2,d/2]].forEach(([x,z])=>{const p=new THREE.Mesh(postGeo,m.rackBlue);p.position.set(x,h/2,z);group.add(p);});
    const levels=(geometry?.levels_by_rack?.[obj.key.replace(/^RACK:/,'')]||[]); const count=Math.max(1,levels.length);
    levels.forEach((_level,index)=>{const y=(index+1)*(h/(count+.8));const shelf=new THREE.Mesh(shelfGeo,m.shelf);shelf.position.y=y;group.add(shelf);[-d/2,d/2].forEach(z=>{const b=new THREE.Mesh(beamGeo,m.rackOrange);b.position.set(0,y,z);group.add(b);});[-w/2,w/2].forEach(x=>{const b=new THREE.Mesh(depthBeam,m.rackOrange);b.position.set(x,y,0);group.add(b);});});
    group.userData={designerGenerated:true,objectKey:obj.key,objectType:'RACK'}; return group;
  }

  function createOfficeMesh(obj,m) {
    const group=new THREE.Group(), w=obj.width,d=obj.depth,h=obj.height;
    const box=new THREE.Mesh(new THREE.BoxGeometry(w,h,d),m.office);box.position.y=0;group.add(box);
    const side=String(obj.settings?.door_side||'Front').toLowerCase(); const doorMat=m.door;
    const door=new THREE.Mesh(new THREE.BoxGeometry(Math.min(1.2,w*.3),Math.min(2.2,h*.65),.08),doorMat);
    door.position.y=-h*.18;
    if(side==='front'){door.position.z=-d/2-.05;} else if(side==='back'){door.position.z=d/2+.05;} else if(side==='left'){door.rotation.y=Math.PI/2;door.position.x=-w/2-.05;} else {door.rotation.y=Math.PI/2;door.position.x=w/2+.05;}
    group.add(door); return group;
  }

  function refreshObjectMesh(obj) { rebuildScene(); selectObject(obj.key); }
  function selectedObject() { return state?.objects?.find(o=>o.key===selectedKey)||null; }
  function selectObject(key) { selectedKey=key; refreshSelection(); syncProperties(); }
  function refreshSelection() {
    const mesh=selectedKey?meshByKey.get(selectedKey):null;
    if(mesh){selectionBox.setFromObject(mesh);selectionBox.visible=true;} else selectionBox.visible=false;
  }

  function pointerFromEvent(event) { const r=renderer.domElement.getBoundingClientRect();pointer.x=((event.clientX-r.left)/r.width)*2-1;pointer.y=-((event.clientY-r.top)/r.height)*2+1; }
  function hitObject(event) { pointerFromEvent(event);raycaster.setFromCamera(pointer,activeCamera);return raycaster.intersectObjects(pickables,true).map(h=>{let n=h.object;while(n&&!n.userData?.objectKey)n=n.parent;return n;}).find(Boolean)||null; }
  function groundHit(event) { pointerFromEvent(event);raycaster.setFromCamera(pointer,activeCamera);const out=new THREE.Vector3();return raycaster.ray.intersectPlane(groundPlane,out)?out:null; }
  function onPointerDown(event) {
    if (editMode!=='top') return;
    const hit=hitObject(event); if(!hit){selectObject(null);return;}
    selectObject(hit.userData.objectKey); const obj=selectedObject(); if(!obj)return;
    const p=groundHit(event); if(!p)return;
    pushUndo(); drag={key:obj.key,offsetX:obj.x-p.x,offsetZ:obj.z-p.z,moved:false}; renderer.domElement.classList.add('is-dragging');
  }
  function onPointerMove(event) {
    if(!drag||editMode!=='top')return; const obj=state.objects.find(o=>o.key===drag.key);const p=groundHit(event);if(!obj||!p)return;
    obj.x=snapValue(p.x+drag.offsetX);obj.z=snapValue(p.z+drag.offsetZ);drag.moved=true;const mesh=meshByKey.get(obj.key);if(mesh){mesh.position.x=obj.x;mesh.position.z=obj.z;selectionBox.setFromObject(mesh);}setDirty(true);syncProperties(false);
  }
  function onPointerUp(){if(!drag)return; if(!drag.moved){undoStack.pop();updateUndoButtons();}drag=null;renderer?.domElement.classList.remove('is-dragging');}

  function fitTop() {
    if(!state||!orthoCamera)return; const w=Math.max(10,Number(state.floor_width||40)),d=Math.max(10,Number(state.floor_depth||70)); const aspect=Math.max(.3,canvasHost.clientWidth/Math.max(1,canvasHost.clientHeight)); const half=Math.max(d/2+4,(w/2+4)/aspect);orthoCamera.left=-half*aspect;orthoCamera.right=half*aspect;orthoCamera.top=half;orthoCamera.bottom=-half;orthoCamera.zoom=1;orthoCamera.position.set(0,Math.max(80,half*3),.01);orthoCamera.lookAt(0,0,0);orthoCamera.updateProjectionMatrix();
  }
  function fitPreview() {
    const box=new THREE.Box3(); pickables.forEach(m=>box.expandByObject(m)); if(box.isEmpty())return;const c=box.getCenter(new THREE.Vector3()),size=box.getSize(new THREE.Vector3());const dist=Math.max(size.x,size.z,size.y*2)*1.35+8;perspectiveCamera.position.copy(c).add(new THREE.Vector3(dist*.72,dist*.62,-dist*.8));orbit.target.copy(c);orbit.update();
  }
  function setView(mode) { editMode=mode; if(mode==='top'){activeCamera=orthoCamera;orbit.enabled=false;fitTop();els.badge.textContent='TOP EDIT';}else{activeCamera=perspectiveCamera;orbit.enabled=true;fitPreview();els.badge.textContent='3D PREVIEW';}els.top?.classList.toggle('is-active',mode==='top');els.previewView?.classList.toggle('is-active',mode==='preview'); }

  function syncAllUi(){ if(!state)return;els.floorWidth.value=Number(state.floor_width||40).toFixed(1);els.floorDepth.value=Number(state.floor_depth||70).toFixed(1);syncProperties();updateObjectCount(); }
  function updateObjectCount(){if(!objectCount||!state)return;const racks=state.objects.filter(o=>o.type==='RACK'&&o.active!==false).length,structures=state.objects.filter(o=>o.type!=='RACK'&&o.active!==false).length;objectCount.textContent=`${racks} active Racks · ${structures} structural objects`;}
  function syncProperties(writeValues=true){const obj=selectedObject();if(!obj){els.props.hidden=true;els.selectedTitle.textContent='Nothing selected';els.selectedType.textContent='Click a Rack or structural object.';return;}els.props.hidden=false;els.selectedTitle.textContent=obj.label||obj.key;els.selectedType.textContent=obj.type; if(writeValues){els.label.value=obj.label||'';els.x.value=Number(obj.x||0).toFixed(2);els.z.value=Number(obj.z||0).toFixed(2);els.rotation.value=Number(obj.rotation_y||0).toFixed(0);els.active.value=String(obj.active!==false);els.width.value=Number(obj.width||1).toFixed(2);els.depth.value=Number(obj.depth||1).toFixed(2);els.height.value=Number(obj.height||1).toFixed(2);els.officeDoor.value=obj.settings?.door_side||'Front';els.zoneType.value=obj.settings?.zone_type||'Custom';els.zoneLabelVisible.value=String(obj.settings?.label_visible!==false);els.wallRole.value=obj.settings?.role||'custom';}els.officeDoorRow.hidden=obj.type!=='OFFICE';els.zoneTypeRow.hidden=obj.type!=='ZONE';els.zoneLabelRow.hidden=obj.type!=='ZONE';els.wallRoleRow.hidden=obj.type!=='WALL';els.rackSafety.hidden=obj.type!=='RACK';els.delete.hidden=obj.type==='RACK';els.duplicate.hidden=obj.type==='RACK';if(els.sizeFields)els.sizeFields.hidden=obj.type==='RACK';if(els.activeRow)els.activeRow.hidden=obj.type==='RACK';}

  const applyProp = (mutator) => {const obj=selectedObject();if(!obj)return;pushUndo();mutator(obj);setDirty(true);refreshObjectMesh(obj);};
  [els.label,els.x,els.z,els.rotation,els.active,els.width,els.depth,els.height,els.officeDoor,els.zoneType,els.zoneLabelVisible,els.wallRole].forEach(input=>input?.addEventListener('change',()=>applyProp(obj=>{obj.label=els.label.value.trim();obj.x=snapValue(Number(els.x.value||0));obj.z=snapValue(Number(els.z.value||0));obj.rotation_y=((Number(els.rotation.value||0)%360)+360)%360;if(obj.type!=='RACK'){obj.active=els.active.value==='true';obj.width=Math.max(.1,Number(els.width.value||1));obj.depth=Math.max(.1,Number(els.depth.value||1));obj.height=Math.max(.1,Number(els.height.value||1));}else{obj.active=true;}obj.settings={...(obj.settings||{}),door_side:els.officeDoor.value,zone_type:els.zoneType.value,label_visible:els.zoneLabelVisible.value==='true',role:els.wallRole.value};})));
  els.rotateLeft?.addEventListener('click',()=>applyProp(obj=>obj.rotation_y=(Number(obj.rotation_y||0)+270)%360));els.rotateRight?.addEventListener('click',()=>applyProp(obj=>obj.rotation_y=(Number(obj.rotation_y||0)+90)%360));
  els.resetPosition?.addEventListener('click',()=>applyProp(obj=>{if(obj.type==='RACK'){obj.x=Number(obj.settings?.default_x??obj.x);obj.z=Number(obj.settings?.default_z??obj.z);obj.rotation_y=Number(obj.settings?.default_rotation??0);}else{obj.x=0;obj.z=0;obj.rotation_y=0;}}));
  els.floorWidth?.addEventListener('change',()=>{pushUndo();state.floor_width=Math.max(8,Number(els.floorWidth.value||40));setDirty(true);rebuildScene();fitTop();});els.floorDepth?.addEventListener('change',()=>{pushUndo();state.floor_depth=Math.max(8,Number(els.floorDepth.value||70));setDirty(true);rebuildScene();fitTop();});els.grid?.addEventListener('change',rebuildScene);

  document.querySelectorAll('[data-add-object]').forEach(button=>button.addEventListener('click',()=>addObject(button.dataset.addObject)));
  function addObject(type){pushUndo();const id=`${type}:${Date.now()}:${Math.random().toString(36).slice(2,7)}`;const defaults={WALL:[8,.18,4,'Wall'],DOOR:[2,.18,2.6,'Door'],LOADING_DOOR:[4,.22,4,'Loading Door'],COLUMN:[.6,.6,5,'Column'],OFFICE:[7,5,3,'Warehouse Office'],ZONE:[8,6,.1,'Zone']}[type]||[2,2,2,type];state.objects.push({id:null,type,key:id,x:0,y:type==='ZONE'?0:defaults[2]/2,z:0,rotation_y:0,width:defaults[0],depth:defaults[1],height:defaults[2],label:defaults[3],settings:type==='OFFICE'?{door_side:'Front'}:(type==='ZONE'?{zone_type:'Custom',label_visible:true}:{}),active:true,display_order:state.objects.length+1000});selectedKey=id;setDirty(true);rebuildScene();syncProperties();}
  els.duplicate?.addEventListener('click',()=>{const obj=selectedObject();if(!obj||obj.type==='RACK')return;pushUndo();const copy=clone(obj);copy.id=null;copy.key=`${obj.type}:${Date.now()}:${Math.random().toString(36).slice(2,7)}`;copy.x=Number(obj.x)+1;copy.z=Number(obj.z)+1;copy.label=`${obj.label||obj.type} Copy`;state.objects.push(copy);selectedKey=copy.key;setDirty(true);rebuildScene();syncProperties();});
  els.delete?.addEventListener('click',async()=>{const obj=selectedObject();if(!obj||obj.type==='RACK')return;if(!(await window.erpConfirm({title:'Delete Visual?',message:`Delete ${obj.type} \"${obj.label||obj.key}\" from this Draft?`,confirmText:'Delete',cancelText:'Keep',danger:true})))return;pushUndo();state.objects=state.objects.filter(o=>o.key!==obj.key);selectedKey=null;setDirty(true);rebuildScene();syncProperties();});

  els.undo?.addEventListener('click',()=>{if(!undoStack.length)return;redoStack.push(snapshot());restoreSnapshot(undoStack.pop());updateUndoButtons();});els.redo?.addEventListener('click',()=>{if(!redoStack.length)return;undoStack.push(snapshot());restoreSnapshot(redoStack.pop());updateUndoButtons();});
  els.top?.addEventListener('click',()=>setView('top'));els.previewView?.addEventListener('click',()=>setView('preview'));els.preview?.addEventListener('click',()=>setView('preview'));
  els.reload?.addEventListener('click',async()=>{if(dirty&&!(await window.erpConfirm({title:'Replace Unsaved Changes?',message:'Replace unsaved browser changes with the current Published layout?',confirmText:'Replace',cancelText:'Keep Editing',danger:true})))return;await loadState('published');showMessage('Published layout loaded into the editor. Save Draft if you want to keep new edits.','success');});
  els.save?.addEventListener('click',saveDraft);els.publish?.addEventListener('click',publishDraft);els.discard?.addEventListener('click',discardDraft);els.rollback?.addEventListener('click',rollbackPrevious);

  function payload(){return {floor_width:Number(state.floor_width),floor_depth:Number(state.floor_depth),objects:state.objects.map(o=>({...o,rack_code:o.type==='RACK'?o.key.replace(/^RACK:/,''):undefined}))};}
  async function saveDraft(){els.save.disabled=true;showMessage('Saving Draft…');try{const data=await api(urls.save,{method:'POST',headers:{'Content-Type':'application/json'},body:JSON.stringify(payload())});source='DRAFT';setDirty(false);undoStack=[];redoStack=[];updateUndoButtons();if(sourcePill)sourcePill.textContent='Saved Draft';showMessage(data.message,'success');}catch(e){showMessage(e.message,'error');}finally{els.save.disabled=false;}}
  async function publishDraft(){if(dirty){showMessage('Save the Draft before publishing.','error');return;}if(source!=='DRAFT'&&!String(sourcePill?.textContent||'').includes('Draft')){showMessage('Save a Draft before publishing.','error');return;}if(!(await window.erpConfirm({title:'Publish Warehouse Layout?',message:'Employees will begin seeing the new visual layout after refresh.',confirmText:'Publish',cancelText:'Keep Draft'})))return;els.publish.disabled=true;try{const data=await api(urls.publish,{method:'POST',headers:{'Content-Type':'application/json'},body:'{}'});source='PUBLISHED';if(sourcePill)sourcePill.textContent=`Published v${data.layout?.version_no||''}`;if(versionText)versionText.textContent=`Published Version ${data.layout?.version_no||''}`;showMessage(data.message,'success');}catch(e){showMessage(e.message,'error');}finally{els.publish.disabled=false;}}
  async function discardDraft(){if(!(await window.erpConfirm({title:'Discard Draft?',message:'The Published warehouse will remain unchanged.',confirmText:'Discard Draft',cancelText:'Keep Draft',danger:true})))return;try{const data=await api(urls.discard,{method:'DELETE'});showMessage(data.message,'success');await loadState('published');}catch(e){showMessage(e.message,'error');}}
  async function rollbackPrevious(){if(!(await window.erpConfirm({title:'Restore Previous Layout?',message:'Restore the immediately previous Published warehouse layout as the new live layout?',confirmText:'Restore',cancelText:'Keep Current',danger:true})))return;try{const data=await api(urls.rollback,{method:'POST',headers:{'Content-Type':'application/json'},body:'{}'});showMessage(data.message,'success');await loadState('published');}catch(e){showMessage(e.message,'error');}}

  function animate(){requestAnimationFrame(animate);if(!renderer||!activeCamera)return;if(orbit?.enabled)orbit.update();if(selectionBox?.visible&&selectedKey){const mesh=meshByKey.get(selectedKey);if(mesh)selectionBox.setFromObject(mesh);}renderer.render(scene,activeCamera);}
})();
