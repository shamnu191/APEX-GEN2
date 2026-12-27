/* APEX warehouse material renderer.
 * Operational hit meshes and location identities are supplied by warehouse_3d.
 * This module creates decorative geometry only; it never fetches stock, changes
 * ERP records, interprets quantity as a package count, or creates a location.
 */
export function decorateWarehouse(THREE, options) {
  const {scene, renderer, visualLayout, warehouse, rackGroup, structureGroup,
    cartonGroup, byCode, floor, allowSoftShadows = false} = options;
  let softwareRenderer=false;
  try {
    const gl=renderer.getContext(), debug=gl.getExtension('WEBGL_debug_renderer_info');
    const label=debug?String(gl.getParameter(debug.UNMASKED_RENDERER_WEBGL)):'';
    softwareRenderer=/swiftshader|llvmpipe|software rasterizer|software renderer/i.test(label);
  } catch (_) {}
  const shadowsEnabled=Boolean(allowSoftShadows&&!softwareRenderer);
  if(softwareRenderer){renderer.setPixelRatio(Math.min(renderer.getPixelRatio(),1));renderer.shadowMap.enabled=false;}
  const resource = {geometry:new Set(), material:new Set(), texture:new Set()};
  const retired = {geometry:new Set(), material:new Set()};
  const pending = [];
  const loader = new THREE.TextureLoader();
  // Rack/stock shadows are static between visual changes. Re-rendering their
  // shadow map for every camera frame wastes GPU time, especially on laptops.
  const originalShadowAutoUpdate=renderer.shadowMap.autoUpdate;
  renderer.shadowMap.autoUpdate=false;
  const refreshShadows=()=>{renderer.shadowMap.needsUpdate=true;};
  refreshShadows();
  let disposed = false, stockVisible = true, roofVisible = false, interiorVisible = false;
  let cutawayRequested = false;
  let lastStockSignature = null;
  const stats = {rackInstances:0, stockInstances:0, stockLocations:0, environmentInstances:0,
    rackDrawCalls:0, stockDrawCalls:0, textureBytes:684226,graphicsMode:softwareRenderer?"software-compatible":"hardware"};
  const group = new THREE.Group();
  group.name = 'WarehouseMaterialFinishes';
  group.userData.decorativeOnly = true;
  scene.add(group);
  const rackFinishes = new THREE.Group(), roofGroup = new THREE.Group(), servicesGroup = new THREE.Group();
  rackFinishes.name = 'InstancedRackSteel'; roofGroup.name = 'WarehouseRoof';
  servicesGroup.name = 'WarehouseOverheadServices';
  group.add(rackFinishes, roofGroup, servicesGroup);
  roofGroup.visible = false;
  cartonGroup.name = 'StockPresencePackages';
  cartonGroup.userData.decorativeOnly = true;
  cartonGroup.userData.stockPresenceOnly = true;

  const texture = (name, {normal = false, repeat = null} = {}) => {
    if(softwareRenderer&&normal)return null;
    let resolve;
    pending.push(new Promise(done => { resolve = done; }));
    const map = loader.load(new URL(`../textures/warehouse_0283/${name}.jpg`, import.meta.url).href,
      () => { if(disposed)map.dispose(); resolve(true); }, undefined, () => resolve(false));
    map.wrapS = map.wrapT = THREE.RepeatWrapping;
    map.colorSpace = normal ? THREE.NoColorSpace : THREE.SRGBColorSpace;
    map.anisotropy = Math.min(4, renderer.capabilities.getMaxAnisotropy());
    if(repeat)map.repeat.set(...repeat);
    resource.texture.add(map);
    return map;
  };
  const concrete = texture('concrete', {repeat:[warehouse.width / 4, warehouse.depth / 4]});
  const concreteNormal = texture('concrete_normal', {normal:true, repeat:[warehouse.width / 4, warehouse.depth / 4]});
  const wallMap = texture('wall_panels');
  const timberMap = texture('timber');
  const timberNormal = texture('timber_normal', {normal:true});
  const cartonMap = texture('kraft');
  const cartonNormal = texture('carton_normal', {normal:true});
  const metalMap = texture('powder_coat');
  const metalNormal = texture('powder_normal', {normal:true});
  const material = values => {
    let result;
    if(softwareRenderer) {
      // A CPU rasterizer has no hardware fragment throughput. Keep the exact
      // supplied colour textures and real geometry with inexpensive diffuse
      // lighting; hardware devices retain the full physically based material.
      const {normalMap,normalScale,roughness,metalness,...diffuse}=values;
      result=new THREE.MeshLambertMaterial(diffuse);
    } else result=new THREE.MeshStandardMaterial(values);
    resource.material.add(result); return result;
  };
  const mat = {
    blue:material({color:0x194988, map:metalMap, normalMap:metalNormal, normalScale:new THREE.Vector2(.16,.16), roughness:.42, metalness:.22}),
    orange:material({color:0xe66619, map:metalMap, normalMap:metalNormal, normalScale:new THREE.Vector2(.13,.13), roughness:.4, metalness:.17}),
    steel:material({color:0x939ca4, roughness:.48, metalness:.54}),
    dark:material({color:0x273749, roughness:.64, metalness:.18}),
    safety:material({color:0xf2bd35, roughness:.55, metalness:.15}),
    wood:material({color:0xead1aa, map:timberMap, normalMap:timberNormal, normalScale:new THREE.Vector2(.22,.22), roughness:.86, metalness:0}),
    label:material({color:0xf1f1e8, roughness:.84, metalness:0}),
    pipe:material({color:0xa53932, roughness:.6, metalness:.30}),
    light:material({color:0xf7fbff, emissive:0xf4f9ff, emissiveIntensity:.95, roughness:.35, metalness:.08}),
  };
  const ownGeometry = value => {resource.geometry.add(value); return value;};
  // Bake small-scale details into shared material maps. Each carton remains
  // one box, including its folded lid, tape, seams and paper handling slip.
  const finishes=[];
  function paintedMap(width,height,paint) {
    const surface=document.createElement('canvas');
    surface.width=width;surface.height=height;
    const map=new THREE.CanvasTexture(surface);
    map.colorSpace=THREE.SRGBColorSpace;
    map.anisotropy=Math.min(4,renderer.capabilities.getMaxAnisotropy());
    resource.texture.add(map);
    const refresh=()=>{
      const ctx=surface.getContext('2d');
      ctx.save();paint(ctx,width,height);ctx.restore();map.needsUpdate=true;
    };
    refresh();finishes.push(refresh);
    return map;
  }
  function paperSurface(white) {
    return paintedMap(1024,512,ctx=>{
      const source=cartonMap;
      for(let tile=0;tile<2;tile++){
        ctx.save();ctx.translate(512*tile,0);
        ctx.fillStyle=white?'#f1f0eb':'#caa36e';ctx.fillRect(0,0,512,512);
        if(source.image)ctx.drawImage(source.image,0,0,512,512);
        ctx.fillStyle=white?'rgba(249,252,255,.93)':'rgba(109,71,35,.09)';
        ctx.fillRect(0,0,512,512);
        // Creased edges and a shallow self-shadow at each box contact.
        for(let i=0;i<4;i++){
          const edge=ctx.createLinearGradient(0,0,0,i===2?30:17);
          edge.addColorStop(0,'rgba(29,21,13,.55)');edge.addColorStop(.09,'rgba(60,47,34,.23)');
          edge.addColorStop(.21,'rgba(255,247,216,.16)');edge.addColorStop(1,'rgba(54,39,22,0)');
          ctx.fillStyle=edge;ctx.fillRect(0,0,512,32);ctx.translate(512,0);ctx.rotate(Math.PI/2);
        }
        const tint=ctx.createLinearGradient(0,0,0,512);
        tint.addColorStop(0,'rgba(51,42,19,.15)');tint.addColorStop(.19,'rgba(59,48,29,0)');
        tint.addColorStop(.87,'rgba(57,41,18,.03)');tint.addColorStop(1,'rgba(38,27,14,.19)');
        ctx.fillStyle=tint;ctx.fillRect(0,0,512,512);
        const tapeH=tile===1?512:96;
        ctx.fillStyle=white?'rgba(177,164,137,.24)':'rgba(188,142,75,.65)';
        ctx.fillRect(229,2,54,tapeH);
        ctx.fillStyle='rgba(255,255,255,.36)';ctx.fillRect(231,3,3,tapeH);ctx.fillRect(278,3,2,tapeH);
        ctx.fillStyle='rgba(57,42,26,.38)';ctx.fillRect(255,2,2,tapeH);
        if(!tile){
          const px=43, py=87;
          ctx.fillStyle='rgba(42,39,23,.25)';ctx.fillRect(px+2,py+3,174,103);
          ctx.fillStyle='#fcfbf3';ctx.fillRect(px,py,174,103);
          ctx.fillStyle=white?'#485769':'#676456';ctx.fillRect(px+10,py+12,88,6);
          for(let line=0;line<4;line++)ctx.fillRect(px+10,py+28+line*11,105-(line%3)*13,3);
          ctx.fillStyle='#899399';ctx.fillRect(px+10,py+84,151,3);
          ctx.strokeStyle='#596069';ctx.lineWidth=3;ctx.strokeRect(px+123,py+13,37,58);
          for(const ix of [134,149]){
            ctx.beginPath();ctx.moveTo(px+ix,py+60);ctx.lineTo(px+ix,py+27);
            ctx.moveTo(px+ix-5,py+34);ctx.lineTo(px+ix,py+26);ctx.lineTo(px+ix+5,py+34);ctx.stroke();
          }
          // Handling marks only, deliberately no made-up text or barcodes.
          const bx=401;
          ctx.strokeStyle='rgba(47,52,52,.60)';ctx.lineWidth=3;
          for(const ix of [bx+14,bx+36]) {
            ctx.beginPath();ctx.moveTo(ix,462);ctx.lineTo(ix,423);ctx.moveTo(ix-8,435);
            ctx.lineTo(ix,422);ctx.lineTo(ix+8,435);ctx.stroke();
          }
          ctx.fillStyle='rgba(47,52,52,.5)';ctx.fillRect(bx,467,50,4);
        }
        ctx.restore();
      }
    });
  }
  const steelSlots=paintedMap(32,512,(ctx,w,h)=>{
    ctx.fillStyle='#f9fbff';ctx.fillRect(0,0,w,h);
    ctx.fillStyle='#bbc6d3';ctx.fillRect(0,0,2,h);ctx.fillRect(w-2,0,2,h);
    for(let y=16;y<h;y+=32) {
      ctx.fillStyle='#e2f2ff';ctx.fillRect(12,y-6,9,16);
      ctx.fillStyle='#132331';ctx.fillRect(11,y-7,9,14);ctx.fillRect(10,y-7,11,6);
    }
  });
  const cartonGeo=ownGeometry(new THREE.BoxGeometry(1,1,1));
  const cartonUV=cartonGeo.attributes.uv;
  for(let n=0;n<cartonUV.count;n++){
    // Local X always points down the rack's short axis. Only the aisle
    // faces carry the shipping slip. Top, bottom and sides use the lid tile.
    const face=Math.floor(n/4);
    const u=cartonUV.getX(n),v=cartonUV.getY(n);
    cartonUV.setXY(n,(face<2?0:.5)+.003+u*.494,.006+v*.988);
  }
  // One taped carton model, with exactly two finishes driven by the ERP.
  const cartonMaterial = expired => {
    const paper=material({
      color:expired ? 0xffffff : 0xedd4ad, map:paperSurface(expired),
      normalMap:cartonNormal, normalScale:new THREE.Vector2(.13,.13), roughness:.83, metalness:0,
    });
    paper.name=expired ? 'ExpiredCarton' : 'NonExpiredCarton';
    return paper;
  };
  const whiteCarton=cartonMaterial(true), brownCarton=cartonMaterial(false);
  const postSteel = material({color:0x2456a0,map:steelSlots,roughness:.39,metalness:.16});
  const beamLip = material({color:0xff9441,map:metalMap,roughness:.44,metalness:.13});
  const runner = material({color:0xb09068,map:timberMap,roughness:.91,metalness:0});
  const deck = material({color:0x85909a,map:metalMap,roughness:.74,metalness:.16});
  const signBacking = material({color:0x30394a,roughness:.56,metalness:.28});

  const unitBox = ownGeometry(new THREE.BoxGeometry(1,1,1));
  const unitCylinder = ownGeometry(new THREE.CylinderGeometry(1,1,1,8,1));
  const transform = new THREE.Object3D(), world = new THREE.Matrix4(), hiddenMatrix = new THREE.Matrix4().makeScale(0,0,0);
  const whiteColor = new THREE.Color(0xffffff), direction = new THREE.Vector3(), up = new THREE.Vector3(0,1,0);
  const rackBatches = new Map(), stockBatches = new Map(), environmentBatches = new Map();
  let stockParentMatrix = null;
  let rackInstances = [], stockInstances = [], environmentInstances = [], lastVisibility = '';
  const add = (batches, geometry, surface, position, size, owner = null, rotation = null, color = null, parentMatrix = null) => {
    transform.position.set(...position);transform.scale.set(...size);
    if(rotation?.isQuaternion)transform.quaternion.copy(rotation);
    else transform.rotation.set(...(rotation || [0,0,0]));
    transform.updateMatrix();
    world.copy(parentMatrix || (batches===stockBatches ? stockParentMatrix : null) || owner?.matrixWorld || new THREE.Matrix4()).multiply(transform.matrix);
    const key=`${geometry.uuid}:${surface.uuid}`;
    if(!batches.has(key))batches.set(key,{geometry,material:surface,entries:[]});
    batches.get(key).entries.push({matrix:world.clone(),owner,color});
  };
  const box = (batches, surface, position, size, owner = null, rotation = null, color = null, parentMatrix = null) =>
    add(batches,unitBox,surface,position,size,owner,rotation,color,parentMatrix);
  const rod = (batches, surface, a, b, radius, owner = null) => {
    direction.set(b[0]-a[0],b[1]-a[1],b[2]-a[2]);
    const length=direction.length();if(length<.001)return;
    const q=new THREE.Quaternion().setFromUnitVectors(up,direction.normalize());
    add(batches,unitCylinder,surface,[(a[0]+b[0])/2,(a[1]+b[1])/2,(a[2]+b[2])/2],
      [radius,length,radius],owner,q);
  };
  const finish = (batches, parent, kind) => {
    const result=[];
    for(const batch of batches.values()) {
      if(!batch.entries.length)continue;
      const mesh=new THREE.InstancedMesh(batch.geometry,batch.material,batch.entries.length);
      mesh.name=`${kind}_${batch.material.uuid.slice(0,8)}`;
      mesh.instanceMatrix.setUsage(THREE.DynamicDrawUsage);
      const hasColor=batch.entries.some(entry=>entry.color);
      batch.entries.forEach((entry,index)=>{
        mesh.setMatrixAt(index,entry.matrix);
        if(hasColor)mesh.setColorAt(index,entry.color || whiteColor);
      });
      mesh.castShadow=Boolean(shadowsEnabled && kind!=='Roof' && kind!=='Services' && !batch.material.transparent && batch.material!==mat.label);
      mesh.receiveShadow=!batch.material.transparent;
      mesh.frustumCulled=true;
      mesh.computeBoundingSphere();mesh.computeBoundingBox();
      mesh.userData={decorativeOnly:true,stockPresenceOnly:kind==='Stock',warehouseMaterialBatch:true};
      mesh.raycast=()=>{}; // Only the unchanged real Location hit meshes are selectable.
      parent.add(mesh);result.push({...batch,mesh});
    }
    return result;
  };
  const removeInstances = list => {
    list.forEach(batch=>{batch.mesh.removeFromParent();batch.mesh.dispose();});
  };
  // All structural offsets below are local to each published rack. The frame
  // normalises wide bays and rotated bays without changing the editable layout.
  const rackList=rackGroup.children.filter(rack=>rack.userData.visualRack);
  rackGroup.updateMatrixWorld(true);
  // Keep all uprights, beams, shelf planes, tickets and physical hit targets.
  // Avoid subpixel bolt heads and folded flanges on constrained touch GPUs.
  const lean = ['phone','tablet'].includes(document.documentElement.dataset.apexLayout) &&
    (softwareRenderer || rackList.length >= 150 || (navigator.hardwareConcurrency||4)<5);
  const frames=new Map(), signs=[];
  const quarterTurn=new THREE.Matrix4().makeRotationY(Math.PI/2);
  const lookup=new Map();
  const gridSize=4;
  for (const rack of rackList) {
    const {width:w,depth:d,height}=rack.userData.physicalDimensions;
    if (!(w>0&&d>0&&height>0))continue;
    const wide=w>d, frame=rack.matrixWorld.clone();
    if(wide)frame.multiply(quarterTurn);
    const width=Math.min(w,d),depth=Math.max(w,d);
    const data={width,depth,height,frame,wide,inverse:frame.clone().invert()};
    frames.set(rack,data);
    // Spatial bins limit end-of-run checks to adjacent bays.
    const centre=new THREE.Vector3().setFromMatrixPosition(frame);
    const span=Math.hypot(width,depth)*.5;
    for(let x=Math.floor((centre.x-span)/gridSize);x<=Math.floor((centre.x+span)/gridSize);x++){
      for(let z=Math.floor((centre.z-span)/gridSize);z<=Math.floor((centre.z+span)/gridSize);z++){
        const key=x+','+z;
        if(!lookup.has(key))lookup.set(key,[]);
        lookup.get(key).push(data);
      }
    }
  }
  const exposedEnd=(data,side)=>{
    const p=new THREE.Vector3(0,data.height*.5,side*(data.depth*.5+.39)).applyMatrix4(data.frame);
    const nearby=lookup.get(Math.floor(p.x/gridSize)+','+Math.floor(p.z/gridSize))||[];
    return !nearby.some(other=>{
      if(other===data)return false;
      const q=p.clone().applyMatrix4(other.inverse);
      return Math.abs(q.x)<other.width/2+.04 && Math.abs(q.z)<other.depth/2+.04 && q.y>0 && q.y<other.height;
    });
  };
  for(const [rack,data] of frames) {
    const {width,depth,height,frame,wide}=data;
    const levels=rack.children.filter(mesh=>mesh.userData.type==='warehouse-level' &&
      mesh.userData.active && mesh.userData.locationId && byCode.get(mesh.userData.positionCode)===mesh);
    // Leave every ERP hit mesh and the original transforms in place.
    for(const child of [...rack.children])if(child.isMesh && child.userData.type!=='warehouse-level') {
      retired.geometry.add(child.geometry);
      if(Array.isArray(child.material))child.material.forEach(m=>retired.material.add(m));else retired.material.add(child.material);
      rack.remove(child);
    }
    const step=levels.length ? Math.min(...levels.map(l=>l.geometry.parameters.height/.54)) : height;
    const detail=Math.min(1,width/.84,depth/1.45,height/3,step/.82);
    data.detail=detail;
    const steel=(surface,position,size,rotation=null,color=null)=>box(rackBatches,surface,position,size,rack,rotation,color,frame);
    const post=.105*detail;
    for(const sx of [-1,1])for(const sz of [-1,1]) {
      const x=sx*width/2,z=sz*depth/2;
      // Folded perforated uprights, floor anchors and short impact guards.
      if(lean){
        steel(mat.blue,[x,height*.5,z],[post,height,post]);
        steel(mat.safety,[x,.18*detail,z],[post*1.28,.36*detail,post*1.28]);
        continue;
      }
      const runs=Math.max(1,Math.ceil(height/3.4));
      for(let n=0;n<runs;n++)steel(postSteel,[x,height*(n+.5)/runs,z],[post*.66,height/runs,post]);
      for(const dz of [-1,1])steel(mat.blue,[x-sx*post*.4,height*.5,z+dz*post*.43],[post*.8,height,post*.15]);
      steel(mat.steel,[x,.014*detail,z],[post*2.1,.04*detail,post*2.15]);
      steel(mat.safety,[x+sx*.022*detail,.204*detail,z],[post*1.28,.345*detail,post*1.28]);
      steel(mat.dark,[x+sx*.022*detail,.303*detail,z],[post*1.3,.05*detail,post*1.30]);
      for(const dz of [-1,1])steel(mat.dark,[x+sx*post*.78,.04*detail,z+dz*post*.72],[post*.22,.024*detail,post*.22]);
    }
    // Diagonal braces stay at the short ends, never across the picking face.
    const sections=lean?2:Math.max(2,Math.min(10,Math.ceil(height/(1.85*detail))));
    for(const sz of [-1,1])for(let i=0;i<sections;i++) {
      const bottom=.32*detail+(height-.55*detail)*i/sections;
      const top=.32*detail+(height-.55*detail)*(i+1)/sections;
      const dx=width-.09*detail, dy=top-bottom;
      for(const side of [-1,1]){
        steel(mat.blue,[0,(bottom+top)/2,sz*(depth/2+side*.015*detail)],
          [Math.hypot(dx,dy),.048*detail,.029*detail],[0,0,side*Math.atan2(dy,dx)]);
      }
    }
    const beamHeight=.194*detail, plateHeight=.164*detail;
    for (const level of levels) {
      const y=Number(level.userData.shelfY);
      if(!Number.isFinite(y))continue;
      const code=String(level.userData.positionCode||'');
      const reference=String(level.userData.locationRef||'');
      const ticketWidth=Math.min(depth*.82,detail*Math.max(.86,Math.min(1.85,.61+.043*code.length+.019*reference.length)));
      const faces=[];
      for(const sx of [-1,1]) {
        const x=sx*width/2;
        steel(mat.orange,[x,y,0],[.103*detail,beamHeight,depth-.076*detail]);
        if(!lean){
          steel(beamLip,[x+sx*.042*detail,y+.081*detail,0],[.032*detail,.024*detail,depth-.084*detail]);
          steel(mat.orange,[x+sx*.044*detail,y-.081*detail,0],[.023*detail,.024*detail,depth-.084*detail],null,new THREE.Color(.62,.52,.45));
          for(const sz of [-1,1]) {
            steel(mat.orange,[x+sx*.048*detail,y,sz*(depth/2-.046*detail)],[.034*detail,.25*detail,.113*detail]);
            steel(mat.steel,[x+sx*.069*detail,y+.038*detail,sz*(depth/2-.025*detail)],[.012*detail,.026*detail,.025*detail]);
          }
        }
        // Both picking faces show ONLY this bay's mapped level. On paired
        // runs the other rack has its own frame, signs and location IDs.
        if (code) {
          steel(signBacking,[x+sx*.059*detail,y,0],[.019*detail,plateHeight+.012*detail,ticketWidth+.014*detail]);
          faces.push({center:new THREE.Vector3(x+sx*.071*detail,y,0),normal:new THREE.Vector3(sx,0,0),
            localNormal:wide?new THREE.Vector3(0,0,-sx):new THREE.Vector3(sx,0,0)});
        }
      }
      if(faces.length)signs.push({rack,level,frame,code,reference,width:ticketWidth,height:plateHeight,faces});
      // Recessed steel deck, under-shelf ties and folded end channels.
      steel(deck,[0,y+.061*detail,0],[width-.1*detail,.05*detail,depth-.075*detail]);
      if(!lean)for(const z of [-.47,0,.47])steel(mat.steel,[0,y+.002*detail,z*depth],[width-.06*detail,.078*detail,.064*detail]);
      for(const sz of [-1,1])steel(mat.orange,[0,y,sz*depth/2],[width-.10*detail,.09*detail,.048*detail]);
    }
    if(!levels.length)continue;
    const faces=[];
    const endWidth=Math.min(width*.72,.90*detail),endHeight=endWidth*.43;
    const signY=Math.min(height-endHeight*.65,Math.max(height*.75,height-step*.64));
    for(const side of [-1,1])if(exposedEnd(data,side)) {
      steel(signBacking,[0,signY,side*(depth/2+.047*detail)],[endWidth+.025*detail,endHeight+.027*detail,.036*detail]);
      faces.push({center:new THREE.Vector3(0,signY,side*(depth/2+.067*detail)),normal:new THREE.Vector3(0,0,side)});
    }
    if(faces.length)signs.push({rack,frame,code:rack.userData.rackCode,end:true,width:endWidth,height:endHeight,faces});
  }
  const signage=createRackSigns(THREE,renderer,rackFinishes,resource,signs);
  stats.printedLocations=signs.filter(sign=>sign.level).length;
  stats.rackEndSigns=signs.filter(sign=>sign.end).reduce((n,sign)=>n+sign.faces.length,0);
  stats.signDrawCalls=signage.pages;
  rackInstances=finish(rackBatches,rackFinishes,'Rack');
  stats.rackInstances=rackInstances.reduce((n,b)=>n+b.entries.length,0);
  stats.rackDrawCalls=rackInstances.length+signage.pages;

  const pallet=(rack, z, pw, pd, scale, tone)=>{
    // Local positions are relative to the top of the rack deck. The pallet
    // openings run towards the loading face, with dark runners behind slats.
    const plank=(surface,x,y,dz,w,h,d,color)=>box(stockBatches,surface,[x,y*scale,z+dz],[w,h*scale,d],rack,null,color);
    for (const t of [-.40,0,.40]){
      plank(runner,0,.016,t*pd,pw,.032,pd*.14);
      for (const s of [-.409,0,.409])plank(runner,s*pw,.073,t*pd,pw*.134,.084,pd*.13);
    }
    for (const t of [-.41,0,.41])plank(mat.wood,t*pw,.117,0,pw*.15,.023,pd,tone);
    for(let i=0;i<5;i++)plank(mat.wood,0,.142,(i-2)*pd*.201,pw,.028,pd*.174,tone);
  };
  const updateStock = current => {
    const isOccupied=mesh=>mesh?.userData?.type==='warehouse-level' && mesh.userData.active &&
      mesh.userData.locationId && mesh.userData.hasStock && frames.has(mesh.parent);
    const sources=[...current.values()].filter(isOccupied);
    const signature=JSON.stringify(sources.map(mesh=>[mesh.userData.locationId,mesh.userData.positionCode,mesh.userData.cartonState]));
    if(signature===lastStockSignature)return;
    lastStockSignature=signature;
    const compact=softwareRenderer||sources.length>300;
    stats.detailMode=compact?'balanced':'detailed';
    removeInstances(stockInstances);stockInstances=[];stockBatches.clear();
    for(const child of [...cartonGroup.children])if(!child.userData.warehouseMaterialBatch) {
      if(child.geometry)retired.geometry.add(child.geometry);
      if(child.material)retired.material.add(child.material);
      cartonGroup.remove(child);
    }
    let occupied=0;
    for(const mesh of sources) {
      const rack=mesh.parent;
      const {width,depth,height,frame,detail}=frames.get(rack);
      const y=Number(mesh.userData.shelfY);
      const next=rack.children.reduce((limit,shelf)=>{
        if(shelf.userData.type!=='warehouse-level')return limit;
        const sy=Number(shelf.userData.shelfY);
        return sy>y&&sy<limit?sy:limit;
      },height);
      const room=next-y-.21*detail;
      if(!(room>0))continue;
      stockParentMatrix=frame.clone().multiply(new THREE.Matrix4().makeTranslation(0,y+.089*detail,0));
      const usableDepth=depth-.24*detail;
      const count=THREE.MathUtils.clamp(Math.floor(usableDepth/1.05),1,compact?2:3);
      const pw=Math.min(width-.25*detail,1.55);
      const pd=Math.min(usableDepth/count-.045*detail,1.31);
      const size=Math.min(detail,pw/.88,pd/.86,room/.72);
      const {cartonState}=mesh.userData;
      const shade=.74+.22*y/height;
      const woodTint=new THREE.Color(shade,shade*.96,shade*.91);
      const fromDeck=.158*size;
      const loadHeight=Math.min(1.12*size,room-fromDeck);
      const layers=THREE.MathUtils.clamp(Math.round(loadHeight/(.37*size)),1,3);
      const ch=loadHeight/layers, cw=pw*.482, cd=pd*.48;
      occupied++;
      for(let index=0;index<count;index++) {
        const z=(index-(count-1)*.5)*(usableDepth/count);
        pallet(rack,z,pw,pd,size,woodTint);
        // Split across the width of the picking face, never front-to-back.
        // Even a single pallet shows both finishes from either aisle and above.
        // Carton counts are symbolic. Quantities stay in Live Inventory.
        for(let col=0;col<2;col++) {
          const expired=cartonState==='expired' ||
            (cartonState==='mixed' && index*2+col>=count);
          const paper=expired ? whiteCarton : brownCarton;
          for(let layer=0;layer<layers;layer++){
            const value=(expired ? .96 : shade)*(layer===layers-1 ? 1 : .92);
            const tint=new THREE.Color(value,value,value);
            for(let side=0;side<2;side++) {
              const center=[(side-.5)*pw*.49,fromDeck+ch*(layer+.5),z+(col-.5)*pd*.49];
              add(stockBatches,cartonGeo,paper,center,[cw,ch*.989,cd],rack,null,tint);
            }
          }
        }
      }
    }
    stockParentMatrix=null;
    stockInstances=finish(stockBatches,cartonGroup,'Stock');
    stats.stockLocations=occupied;
    stats.stockInstances=stockInstances.reduce((n,b)=>n+b.entries.length,0);
    stats.stockDrawCalls=stockInstances.length;
    cartonGroup.visible=stockVisible;
    lastVisibility='';syncVisibility();
  };

  // Paint the large-scale contact shadows and slab joints once in floor UV
  // space. Keep the original repeating concrete for close-up grain. This is
  // also available on low-power machines without real-time shadow mapping.
  if(floor) {
    const pixels=Math.min(2048,renderer.capabilities.maxTextureSize);
    const {width,depth}=warehouse;
    const density=pixels/Math.max(width,depth);
    const canvas=document.createElement('canvas');
    canvas.width=Math.max(1,Math.round(width*density));
    canvas.height=Math.max(1,Math.round(depth*density));
    const c=canvas.getContext('2d');
    c.scale(canvas.width/width,canvas.height/depth);
    c.translate(width/2,depth/2);
    const rect=(x,z,w,d,color)=>{c.fillStyle=color;c.fillRect(x-w*.5,z-d*.5,w,d);};
    // Diffuse edge falloff at wall bases, pillars, offices and rack feet.
    for(const item of [...rackList,...structureGroup.children]){
      const type=item.userData.objectType;
      const storage=item.userData.visualRack;
      if(!storage&&!['COLUMN','WALL','OFFICE','DOOR','LOADING_DOOR'].includes(type))continue;
      const dims=item.userData.physicalDimensions||item.geometry?.parameters;
      if(!dims?.width||!dims?.depth)continue;
      const {width:w,depth:d}=dims;
      c.save();c.translate(item.position.x,item.position.z);c.rotate(-item.rotation.y);
      // Layered penumbra avoids costly per-rack post-processing passes.
      for(let i=14;i>=0;i--) {
        const pad=i*(storage ? .094 : .073);
        rect(0,0,w+pad,d+pad,storage?'rgba(22,29,37,.038)':'rgba(24,28,32,.053)');
      }
      if(storage) {
        for(const x of [-w/2,w/2])for(const z of [-d/2,d/2]){
          const shade=c.createRadialGradient(x,z,.04,x,z,.48);
          shade.addColorStop(0,'rgba(27,30,32,.34)');shade.addColorStop(.5,'rgba(29,31,35,.105)');shade.addColorStop(1,'rgba(30,35,36,0)');
          rect(x,z,1,1,shade);
        }
        const data=frames.get(item);
        if(data){
          if(data.wide)c.rotate(-Math.PI/2);
          for(const side of [-1,1])if(exposedEnd(data,side)){
            const z=side*(data.depth*.5+.17);
            rect(0,z,data.width+.22,.076,'rgba(233,173,46,.9)');
            for(const x of [-1,1])rect(x*(data.width/2+.074),z-side*.245,.076,.52,'rgba(233,173,46,.86)');
          }
        }
      }
      c.restore();
    }
    for(let x=-width*.5+6;x<width*.5;x+=6)rect(x,0,.02,depth,'rgba(38,48,54,.44)');
    for(let z=-depth*.5+6;z<depth*.5;z+=6)rect(0,z,width,.02,'rgba(38,48,54,.44)');
    const shade=new THREE.CanvasTexture(canvas);
    shade.colorSpace=THREE.SRGBColorSpace;
    shade.anisotropy=Math.min(4,renderer.capabilities.getMaxAnisotropy());
    const shadeMaterial=new THREE.MeshBasicMaterial({map:shade,transparent:true,depthWrite:false,
      polygonOffset:true,polygonOffsetFactor:-1,polygonOffsetUnits:-1,toneMapped:false});
    const shadePlane=new THREE.Mesh(floor.geometry,shadeMaterial);
    shadePlane.position.copy(floor.position);shadePlane.position.y+=.002;shadePlane.rotation.copy(floor.rotation);
    shadePlane.name='WarehouseFloorContacts';shadePlane.userData.decorativeOnly=true;
    shadePlane.raycast=()=>{};shadePlane.renderOrder=-1;
    group.add(shadePlane);
    resource.material.add(shadeMaterial);resource.texture.add(shade);
    retired.material.add(floor.material);
    floor.material=material({color:0xdddeda,map:concrete,normalMap:concreteNormal,
      normalScale:new THREE.Vector2(.23,.23),roughness:.52,metalness:.02});
    floor.receiveShadow=true;
  }
  scene.children.filter(child=>child.isGridHelper).forEach(grid=>{grid.visible=false;});

  // These maps dress existing meshes only. All openings and room boundaries
  // retain their published locations and the viewer's original wall fading.
  const wallSurface=paintedMap(512,512,(ctx,w,h)=>{
    ctx.fillStyle='#eeece6';ctx.fillRect(0,0,w,h);
    if(wallMap.image)ctx.drawImage(wallMap.image,0,0,w,h);
    for(let x=0;x<w;x+=64){
      ctx.fillStyle='#53637033';ctx.fillRect(x,0,2,h);
      ctx.fillStyle='#ffffffbb';ctx.fillRect(x+2,0,2,h);
      for(let y=0;y<h;y+=64){ctx.fillStyle='#72808b55';ctx.fillRect(x+4,y+15,2,2);}
    }
    const occlusion=ctx.createLinearGradient(0,0,0,h);
    occlusion.addColorStop(0,'rgba(72,87,95,.22)');occlusion.addColorStop(.21,'rgba(92,112,123,0)');
    occlusion.addColorStop(.68,'rgba(90,110,123,.04)');occlusion.addColorStop(.96,'rgba(39,51,65,.35)');
    ctx.fillStyle=occlusion;ctx.fillRect(0,0,w,h);ctx.fillStyle='#6a737b';ctx.fillRect(0,h-18,w,18);
    ctx.fillStyle='#909b9d';ctx.fillRect(0,h-21,w,3);
  });
  wallSurface.wrapS=THREE.RepeatWrapping;
  const shutter=paintedMap(512,512,(ctx,w,h)=>{
    ctx.fillStyle='#728392';ctx.fillRect(0,0,w,h);
    for(let y=0;y<h;y+=16){
      ctx.fillStyle='#9aa7af';ctx.fillRect(0,y,w,2);
      ctx.fillStyle='#485860';ctx.fillRect(0,y+13,w,3);
    }
    for(const x of [0,w-15]){ctx.fillStyle='#364552';ctx.fillRect(x,0,15,h);}
    ctx.fillStyle='#243344';ctx.fillRect(0,h-19,w,19);
    ctx.fillStyle='#d0d9da';ctx.fillRect(0,h-22,w,3);
  });
  const roomWall=paintedMap(512,512,(ctx,w,h)=>{
    ctx.fillStyle='#e4e8e8';ctx.fillRect(0,0,w,h);
    ctx.fillStyle='#526677';ctx.fillRect(0,h-28,w,28);
    ctx.fillStyle='#b5bfc5';ctx.fillRect(0,0,w,15);
    ctx.fillStyle='#b0babc';ctx.fillRect(0,0,4,h);
    ctx.fillStyle='#284969';ctx.fillRect(0,64,w,16);
  });
  const wallMaps=new Map();
  for (const object of structureGroup.children) {
    const type=object.userData.objectType;
    if(!object.isMesh||!['WALL','OFFICE','DOOR','LOADING_DOOR','COLUMN'].includes(type))continue;
    const previous=object.material;
    const dims=object.geometry.parameters;
    if(type==='WALL'||type==='OFFICE') {
      const tiles=Math.max(1,Math.round(Math.max(dims.width,dims.depth)/(type==='WALL'?7:3)));
      const key=type+'_'+tiles;
      if(!wallMaps.has(key)) {
        const map=(type==='WALL'?wallSurface:roomWall).clone();
        map.wrapS=THREE.RepeatWrapping;map.repeat.set(tiles,1);map.needsUpdate=true;
        wallMaps.set(key,map);resource.texture.add(map);
      }
      const wall=material({color:type==='OFFICE'?0xf4f5f3:0xf3f3f0,map:wallMaps.get(key),roughness:.85,metalness:.02,
        transparent:previous.transparent,opacity:previous.opacity,depthWrite:previous.depthWrite,side:THREE.DoubleSide});
      if(type==='OFFICE'){
        wall.transparent=false;wall.opacity=1;wall.depthWrite=true;
        const cap=material({color:0xd2dce0,roughness:.76});
        object.material=[wall,wall,cap,cap,wall,wall];
      } else object.material=wall;
    } else if(type==='COLUMN')object.material=mat.steel;
    else {
      object.material=material({color:0xd5dde1,map:shutter,roughness:.6,metalness:.24});
      object.updateWorldMatrix(true,false);
      const w=dims.width,d=dims.depth,h=dims.height;
      const frame=object.matrixWorld.clone();
      if(w<d)frame.multiply(quarterTurn);
      const length=Math.max(w,d),thick=Math.min(w,d);
      const trim=(m,x,y,z,width,height,depth)=>box(environmentBatches,m,[x,y,z],[width,height,depth],object,null,null,frame);
      for(const side of [-1,1]) {
        trim(mat.dark,side*length*.499,0,0,.1,h+.08,thick+.09);
        for(const f of [-1,1]) {
          const x=side*(length/2-.074),z=f*(thick/2+.048);
          trim(mat.safety,x,-h*.352,z,.13,h*.29,.075);
          for(let band=0;band<3;band++)trim(mat.dark,x,-h*(.44-.09*band),z+f*.04,.132,h*.035,.01);
        }
      }
      trim(mat.dark,0,h*.495,0,length+.12,.13,thick+.12);
    }
    retired.material.add(previous);
  }
  const wallTops=(visualLayout.objects||[]).filter(row=>row.active!==false&&row.type==='WALL')
    .map(row=>Number(row.y??Number(row.height)/2)+Number(row.height)/2).filter(Number.isFinite);
  const highest=Math.max(...rackList.map(r=>r.position.y+r.userData.physicalDimensions.height),warehouse.rackHeight);
  const roofY=Math.max(highest+1.85,...wallTops,6);
  const spanX=warehouse.width,spanZ=warehouse.depth;
  const roofBatches=new Map(), serviceBatches=new Map();
  const ridge=Math.min(1.75,spanX*.046);
  const slope=Math.atan2(ridge,spanX/2);
  const ceilingHeight=x=>roofY+ridge*(1-Math.abs(x)*2/spanX);
  const slant=Math.hypot(ridge,spanX/2);
  const soffit=material({color:0xe3e4de,map:wallMap,roughness:.78,metalness:.05});
  for(const sign of [-1,1]){
    const x=sign*spanX*.25,y=roofY+ridge*.5;
    box(roofBatches,soffit,[x,y,0],[slant,.085,spanZ],null,[0,0,-sign*slope]);
    for(let z=-spanZ/2+.5;z<spanZ/2;z+=6.1){
      box(roofBatches,mat.steel,[x,y-.215,z],[slant,.30,.115],null,[0,0,-sign*slope]);
      box(roofBatches,deck,[x,y-.37,z],[slant,.048,.33],null,[0,0,-sign*slope]);
    }
  }
  const ribCount=Math.min(90,Math.max(4,Math.round(spanX/1.26)));
  for(let n=1;n<ribCount;n++){
    const x=(n/ribCount-.5)*spanX;
    box(roofBatches,mat.steel,[x,ceilingHeight(x)-.07,0],[.053,.092,spanZ]);
  }
  // Close the pitched roof at the two gable ends. This trim belongs to the
  // removable roof and never changes the saved wall meshes or their bounds.
  const gableMaterial=material({color:0xd2d5d5,roughness:.87,side:THREE.DoubleSide});
  const gableGeo=ownGeometry(new THREE.BufferGeometry());
  gableGeo.setAttribute('position',new THREE.Float32BufferAttribute([
    -spanX/2,-.045,0, spanX/2,-.045,0, 0,ridge,0,
  ],3));
  gableGeo.computeVertexNormals();
  for(const sign of [-1,1]){
    const panel=new THREE.Mesh(gableGeo,gableMaterial);
    panel.position.set(0,roofY,sign*(spanZ/2-.025));
    panel.userData.decorativeOnly=true;
    roofGroup.add(panel);
    box(roofBatches,mat.steel,[0,roofY-.046,sign*(spanZ/2-.063)],[spanX,.14,.145]);
  }
  const roofInstances=finish(roofBatches,roofGroup,'Roof');
  const ductWidth=Math.min(1.18,spanX*.13);
  const ducts=spanX>25?[-spanX*.29,0,spanX*.29]:[0];
  for(const x of ducts){
    box(serviceBatches,mat.steel,[x,roofY-.42,0],[ductWidth,.54,spanZ*.94]);
    for(let z=-spanZ*.44;z<spanZ*.45;z+=2.25) {
      box(serviceBatches,deck,[x,roofY-.42,z],[ductWidth+.034,.58,.035]);
      for(const sign of [-1,1])rod(serviceBatches,mat.steel,[x+sign*ductWidth*.47,roofY-.2,z],
        [x+sign*ductWidth*.47,ceilingHeight(x)-.08,z],.013);
    }
    for(let z=-spanZ*.385;z<spanZ*.43;z+=6.75) {
      box(serviceBatches,mat.label,[x,roofY-.715,z],[ductWidth*.84,.056,.88]);
      box(serviceBatches,mat.dark,[x,roofY-.747,z],[ductWidth*.75,.02,.76]);
      for(let k=0;k<9;k++)box(serviceBatches,mat.steel,[x,roofY-.768,z+(k-4)*.078],[ductWidth*.74,.026,.026]);
    }
  }
  for(const x of [-spanX*.155,spanX*.155,spanX*.433]){
    rod(serviceBatches,mat.pipe,[x,roofY-.87,-spanZ*.47],[x,roofY-.87,spanZ*.47],.044);
  }
  const fixtureRows=Math.max(2,Math.min(14,Math.ceil(spanZ/6.5)));
  for(let i=0;i<fixtureRows;i++) {
    const z=-spanZ*.42+spanZ*.84*i/Math.max(1,fixtureRows-1);
    for(const sx of [-.375,-.122,.122,.375]) {
      const x=spanX*sx;
      box(serviceBatches,mat.steel,[x,roofY-1.21,z],[.38,.108,1.92]);
      box(serviceBatches,mat.light,[x,roofY-1.274,z],[.328,.036,1.86]);
      for(const dz of [-.71,.71])rod(serviceBatches,mat.dark,[x,roofY-1.20,z+dz],[x,ceilingHeight(x)-.05,z+dz],.009);
    }
    rod(serviceBatches,mat.pipe,[-spanX*.456,roofY-.90,z],[spanX*.456,roofY-.90,z],.024);
    for(let x=-spanX*.4;x<spanX*.42;x+=5){
      rod(serviceBatches,mat.pipe,[x,roofY-.9,z],[x,roofY-1.11,z],.018);
      rod(serviceBatches,mat.steel,[x,roofY-1.11,z],[x,roofY-1.145,z],.048);
    }
  }
  const serviceInstances=finish(serviceBatches,servicesGroup,'Services');
  environmentInstances=finish(environmentBatches,group,'Environment');
  stats.environmentInstances=[...roofInstances,...serviceInstances,...environmentInstances].reduce((n,b)=>n+b.entries.length,0);
  // In a cutaway, the underside closes the room only when viewed from inside.
  // The roof toggle still controls the exterior. Nothing obscures the top view.
  function updateCeiling(camera) {
    if (!camera)return;
    const eye=camera.position;
    const below=eye.y<roofY-1.32 && Math.abs(eye.x)<spanX*.5+.12 && Math.abs(eye.z)<spanZ*.5+.12;
    const showRoof=roofVisible || (below && interiorVisible && !cutawayRequested);
    const showServices=showRoof || (interiorVisible && eye.y<roofY-.35);
    if(roofGroup.visible!==showRoof||servicesGroup.visible!==showServices) {
      roofGroup.visible=showRoof;servicesGroup.visible=showServices;refreshShadows();
    }
  }
  function syncVisibility(camera) {
    if(disposed)return;
    updateCeiling(camera);
    const signature=rackList.map(rack=>rack.visible?'1':'0').join('');
    if(signature===lastVisibility)return;
    lastVisibility=signature;signage.sync();refreshShadows();
    for(const batch of [...rackInstances,...stockInstances]) {
      // Compact visible transforms on a shelf focus change. Do not submit
      // offscreen hardware or zero-scale instances for every hidden bay.
      if(lean){
        let index=0;
        for(const entry of batch.entries){
          if(entry.owner?.visible===false)continue;
          batch.mesh.setMatrixAt(index,entry.matrix);
          if(batch.mesh.instanceColor)batch.mesh.setColorAt(index,entry.color||whiteColor);
          index++;
        }
        batch.mesh.count=index;
        if(batch.mesh.instanceColor)batch.mesh.instanceColor.needsUpdate=true;
      } else batch.entries.forEach((entry,index)=>batch.mesh.setMatrixAt(index,
        entry.owner?.visible===false?hiddenMatrix:entry.matrix));
      batch.mesh.instanceMatrix.needsUpdate=true;
    }
  }
  const setRoofVisible = (visible, manual=false) => {
    roofVisible=Boolean(visible);
    cutawayRequested=manual && !roofVisible;
    roofGroup.visible=roofVisible;
    servicesGroup.visible=roofVisible || interiorVisible;
    refreshShadows();
  };
  const setStockVisible = visible => {stockVisible=Boolean(visible);cartonGroup.visible=stockVisible;refreshShadows();};
  const setLightingBlend = blend => {
    const intensity=Math.max(0,Math.min(1,Number(blend)||0));
    mat.light.emissiveIntensity=.06+1.42*intensity;
    signage.setLight(intensity);
    mat.light.color.setHex(blend>.5?0xf7fbff:0x687683);
  };
  const setInterior = interior => {
    interiorVisible=Boolean(interior);
    if(!interiorVisible)cutawayRequested=false;
    servicesGroup.visible=Boolean(interiorVisible || roofVisible);
    refreshShadows();
  };
  let frameSamples=0,frameTotal=0;
  const sampleFrame = milliseconds => {
    if(disposed||softwareRenderer||!(milliseconds>0)||milliseconds>500)return;
    frameTotal+=milliseconds;frameSamples++;
    if(frameSamples<24)return;
    const average=frameTotal/frameSamples;frameSamples=0;frameTotal=0;
    if(average>65&&renderer.getPixelRatio()>.85){
      renderer.setPixelRatio(Math.max(.85,renderer.getPixelRatio()*.8));
      renderer.shadowMap.enabled=false;stats.graphicsMode='adaptive';
    }
  };
  const dispose = () => {
    if(disposed)return;disposed=true;
    renderer.shadowMap.autoUpdate=originalShadowAutoUpdate;
    removeInstances([...rackInstances,...stockInstances,...environmentInstances,...roofInstances,...serviceInstances]);
    group.removeFromParent();
    for(const item of resource.texture)item.dispose();
    for(const item of resource.material)item.dispose();
    for(const item of resource.geometry)item.dispose();
    for(const item of retired.geometry)item?.dispose?.();
    for(const item of retired.material)item?.dispose?.();
  };
  // Default elevated view is a cutaway.
  servicesGroup.visible=false;
  updateStock(byCode);
  return {updateStock,setRoofVisible,setStockVisible,setLightingBlend,syncVisibility,
    setInterior,sampleFrame,dispose,stats,roofGroup,pickLabel:signage.pick,ready:Promise.all(pending).then(results=>{
      if(!disposed){for(const paint of finishes)paint();refreshShadows();}
      return results;
    })};
}

/* Printed rack signs are built from the same active meshes used by the stock
 * inspector. An atlas page is one draw call. No per-location texture requests,
 * DOM labels, estimated bay counts or duplicated Location records are needed. */
function createRackSigns(THREE, renderer, parent, resource, signs) {
  const pages = [];
  const cellW = 320, cellH = 64, gutter = 3;
  const limit = Math.min(2048, renderer.capabilities.maxTextureSize);
  const columns = Math.max(1, Math.floor(limit / cellW));
  const capacity = columns * Math.floor(limit / cellH);
  const up = new THREE.Vector3(0, 1, 0);
  const ink = '#122338';
  const drawText = (ctx, text, x, y, width, size, color, weight = 700) => {
    ctx.fillStyle = color;
    ctx.font = weight + ' ' + size + 'px Arial, sans-serif';
    ctx.textAlign = 'center';
    ctx.textBaseline = 'middle';
    ctx.fillText(text, x, y, width);
  };
  function paint(ctx, sign) {
    const {code, end} = sign;
    ctx.fillStyle = end ? '#122f53' : '#eef0ea';
    ctx.fillRect(0, 0, cellW, cellH);
    if (end) {
      ctx.fillStyle='#ffac38'; ctx.fillRect(4, 4, 14, 56);
      ctx.strokeStyle = '#88a2b6'; ctx.lineWidth=1.5; ctx.strokeRect(9, 6, 304, 52);
      // The short endboard has a different aspect ratio than a beam ticket.
      ctx.save(); ctx.translate(163, 33); ctx.scale(2.15, 1);
      drawText(ctx, code, 0, 1, 123, 40, '#fff');
      ctx.restore();
      return;
    }
    ctx.fillStyle = '#fdfdf8'; ctx.fillRect(4, 4, 312, 56);
    ctx.fillStyle = ink; ctx.fillRect(4, 4, 9, 56);
    ctx.fillStyle = '#f1a530'; ctx.fillRect(13, 4, 4, 56);
    // Show the saved rack/level name only. Location references and technical
    // identities remain on the source mesh for inspection and picking.
    drawText(ctx, code, (18+315)/2, 34, 315-29, 43, '#0b1a2a', 800);
  }
  for (let base=0; base<signs.length; base+=capacity) {
    const records = signs.slice(base, base+capacity);
    const canvas = document.createElement('canvas');
    canvas.width = Math.min(columns, records.length)*cellW;
    canvas.height = Math.ceil(records.length/columns)*cellH;
    const ctx = canvas.getContext('2d', {alpha:false});
    const coords=[], uvs=[], indices=[], owners=[];
    for (const [i, sign] of records.entries()) {
      const tx=(i%columns)*cellW, ty=Math.floor(i/columns)*cellH;
      ctx.save();ctx.translate(tx,ty);paint(ctx,sign);ctx.restore();
      const u0=(tx+gutter)/canvas.width, u1=(tx+cellW-gutter)/canvas.width;
      const v0=1-(ty+cellH-gutter)/canvas.height, v1=1-(ty+gutter)/canvas.height;
      // Face outward on both sides. The cross product also keeps reversed
      // and mirrored rows readable from their own aisle.
      for (const face of sign.faces) {
        const start=coords.length/3;
        const along = new THREE.Vector3().crossVectors(up,face.normal);
        for(const [h,v] of [[-1,-1],[1,-1],[1,1],[-1,1]]) {
          const pos=face.center.clone().addScaledVector(along,h*sign.width*.5)
            .addScaledVector(up,v*sign.height*.5).applyMatrix4(sign.frame);
          coords.push(pos.x,pos.y,pos.z);
        }
        uvs.push(u0,v0,u1,v0,u1,v1,u0,v1);
        indices.push(start,start+1,start+2,start,start+2,start+3);
        owners.push({rack:sign.rack,level:sign.level,normal:face.localNormal});
      }
    }
    const texture = new THREE.CanvasTexture(canvas);
    texture.colorSpace=THREE.SRGBColorSpace;
    texture.anisotropy=Math.min(renderer.getPixelRatio()<=1?2:8,renderer.capabilities.getMaxAnisotropy());
    const surface=new THREE.MeshBasicMaterial({map:texture,toneMapped:false,side:THREE.FrontSide});
    const geo=new THREE.BufferGeometry();
    geo.setAttribute('position',new THREE.Float32BufferAttribute(coords,3));
    geo.setAttribute('uv',new THREE.Float32BufferAttribute(uvs,2));
    geo.setIndex(indices);geo.computeBoundingSphere();
    const mesh=new THREE.Mesh(geo,surface);
    mesh.name='WarehouseRackSigns_'+pages.length;
    mesh.userData.decorativeOnly=true;
    parent.add(mesh);
    resource.texture.add(texture); resource.geometry.add(geo); resource.material.add(surface);
    pages.push({mesh,owners,indices});
  }
  // A printed plate sits slightly in front of and below the shelf hit box.
  // Pass its original level to existing hover, click and relocation handling.
  // A nearer real shelf/aisle still wins. Endboards never select a level.
  function pick(raycaster, nearest, eligible) {
    for (const {mesh,owners} of pages) {
      for (const hit of raycaster.intersectObject(mesh,false)) {
        if (nearest && hit.distance>=nearest.distance) break;
        const owner=owners[Math.floor(hit.faceIndex/2)];
        if (!owner?.level || !eligible(owner.level)) continue;
        nearest={object:owner.level,distance:hit.distance,point:hit.point,face:{normal:owner.normal}};
        break;
      }
    }
    return nearest;
  }
  function sync() {
    for (const {mesh,owners,indices} of pages) {
      const index=mesh.geometry.index;
      for (let i=0;i<owners.length;i++) {
        const {rack,level}=owners[i];
        const show=rack.visible && (!level || (level.visible && level.userData.active));
        for(let j=i*6;j<i*6+6;j++) index.array[j]=show ? indices[j] : 0;
      }
      index.needsUpdate=true;
    }
  }
  const setLight=value=>{
    for(const {mesh} of pages)mesh.material.color.setScalar(.38+.62*value);
  };
  return {pick,sync,setLight,pages:pages.length};
}
