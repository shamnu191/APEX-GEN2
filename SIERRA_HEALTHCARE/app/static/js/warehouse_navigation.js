/* Camera-only warehouse navigation. All obstacles and aisle targets come from the
 * selected warehouse's published layout; this module never reads or writes stock. */
export function createWarehouseNavigation(THREE, options) {
  const {root, stage, camera, controls, visualLayout, warehouse, onCameraChange} = options;
  const lifetime = new AbortController();
  const listen = (target, type, handler, extra = {}) => target?.addEventListener(type, handler, {...extra, signal:lifetime.signal});
  const byId = id => document.getElementById(id);
  const objects = (visualLayout.objects || []).filter(row => row.active !== false);
  const aisles = objects.filter(row => row.settings?.zone_kind === 'AISLE');
  const entrances = objects.filter(row => ['DOOR', 'LOADING_DOOR'].includes(row.type));
  const solid = objects.filter(row => ['RACK', 'OFFICE', 'COLUMN', 'WALL'].includes(row.type));
  const halfW = warehouse.width / 2, halfD = warehouse.depth / 2;
  const eyeHeight = 1.7, clearance = .32;
  const keys = new Set();
  let walking = false, touring = false, tourPath = [], tourIndex = 0, lastMap = 0, yaw = 0, pitch = 0, pointer = null, disposed = false;
  const map = byId('warehouseMiniMap'), mapWrap = byId('warehouseMiniMapWrap');
  const mapCtx = map?.getContext('2d');
  const walkButton = byId('warehouseWalk'), tourButton = byId('warehouseTour');
  const walkPad = byId('warehouseWalkPad'), status = byId('warehouseNavigationStatus');
  const savedMouseButtons = {...controls.mouseButtons};
  const vector = new THREE.Vector3();
  const radius = .3;
  const rowLocal = (row, x, z) => {
    const angle = Number(row.rotation_y || 0) * Math.PI / 180;
    const dx = x - Number(row.x || 0), dz = z - Number(row.z || 0);
    return {x:Math.cos(angle) * dx - Math.sin(angle) * dz, z:Math.sin(angle) * dx + Math.cos(angle) * dz};
  };
  function inside(row, x, z, margin = 0) {
    const point = rowLocal(row, x, z);
    return Math.abs(point.x) < Number(row.width || 0) / 2 + margin && Math.abs(point.z) < Number(row.depth || 0) / 2 + margin;
  }
  function free(x, z) {
    if (x < -halfW + clearance || x > halfW - clearance || z < -halfD + clearance || z > halfD - clearance) return false;
    return !solid.some(row => {
      if (row.type === 'WALL' && entrances.some(door => inside(door, x, z, .12))) return false;
      return inside(row, x, z, clearance);
    });
  }
  function segmentFree(a, b) {
    const distance = Math.hypot(b.x - a.x, b.z - a.z), steps = Math.max(1, Math.ceil(distance / .2));
    for (let index = 1; index <= steps; index++) {
      const t = index / steps;
      if (!free(a.x + (b.x - a.x) * t, a.z + (b.z - a.z) * t)) return false;
    }
    return true;
  }
  function nearestFree(x, z) {
    x = THREE.MathUtils.clamp(Number(x || 0), -halfW + .6, halfW - .6);
    z = THREE.MathUtils.clamp(Number(z || 0), -halfD + .6, halfD - .6);
    if (free(x, z)) return {x, z};
    for (let distance = .4; distance < Math.max(warehouse.width, warehouse.depth); distance += .4) {
      for (let index = 0; index < 32; index++) {
        const angle = index / 32 * Math.PI * 2;
        const point = {x:x + Math.cos(angle) * distance, z:z + Math.sin(angle) * distance};
        if (free(point.x, point.z)) return point;
      }
    }
    return null;
  }
  const entry = entrances.find(row => /main|entrance|entry|receiv/i.test(`${row.label || ''} ${row.settings?.role || ''}`)) || entrances[0];
  const entryPoint = entry ? nearestFree(entry.x, entry.z) : aisles.length ? nearestFree(aisles[0].x, aisles[0].z) : nearestFree(0, -halfD + 1);
  const dispatch = objects.find(row => /dispatch|receiv/i.test(`${row.label || ''} ${row.settings?.structural_role || ''} ${row.settings?.role || ''}`));
  if (byId('warehouseDispatch')) {
    byId('warehouseDispatch').disabled = !dispatch;
    byId('warehouseDispatch').title = dispatch ? `View ${dispatch.label || 'receiving / dispatch area'}` : 'No receiving or dispatch area is configured in this warehouse.';
  }
  function syncButtons() {
    walkButton?.classList.toggle('is-active', walking);
    walkButton?.setAttribute('aria-pressed', String(walking));
    if (walkButton) walkButton.textContent = walking ? 'Exit Walk' : 'Walk Inside';
    tourButton?.classList.toggle('is-active', touring);
    tourButton?.setAttribute('aria-pressed', String(touring));
    if (tourButton) tourButton.textContent = touring ? 'Stop Tour' : 'Tour';
    if (walkPad) walkPad.hidden = !walking;
    stage.classList.toggle('is-walking', walking);
    if (status && ['phone','tablet'].includes(document.documentElement.dataset.apexLayout)) {
      status.textContent = walking ? 'Drag to look · Use the arrows to walk · Tools to exit' : 'Tap a shelf · Drag to rotate · Pinch to zoom · Two fingers to pan';
    } else if (status) status.textContent = walking ? 'Walk: W A S D / arrows · Drag to look · Escape to exit' : 'Left-drag to pan · Right-drag to rotate · Scroll to zoom';
  }
  function stopTour() {touring = false; tourPath = []; tourIndex = 0; syncButtons();}
  function stop({keepWalk = false} = {}) {
    stopTour(); keys.clear(); pointer = null;
    if (!keepWalk && walking) {
      walking = false; controls.enabled = true; controls.minDistance = 1.2; controls.maxPolarAngle = Math.PI / 2 - .035;
      Object.assign(controls.mouseButtons, savedMouseButtons);
      controls.target.copy(camera.position).add(new THREE.Vector3(Math.sin(yaw) * 3, 0, -Math.cos(yaw) * 3));
      controls.update();
    }
    syncButtons();
  }
  function updateLook() {
    vector.set(Math.sin(yaw) * Math.cos(pitch), Math.sin(pitch), -Math.cos(yaw) * Math.cos(pitch));
    controls.target.copy(camera.position).addScaledVector(vector, 3);
    camera.lookAt(controls.target);
  }
  function enterWalk(point = entryPoint) {
    if (!point) return false;
    onCameraChange?.(); stopTour();
    const safe = nearestFree(point.x, point.z); if (!safe) return false;
    walking = true; controls.enabled = false; keys.clear();
    camera.position.set(safe.x, eyeHeight, safe.z);
    yaw = Math.atan2(-safe.x, safe.z); pitch = 0;
    updateLook(); syncButtons(); return true;
  }
  // A small browser-only walkability grid gives tours collision-free paths.
  // It creates no ERP locations or business entities.
  let grid = null;
  function getGrid() {
    if (grid) return grid;
    const step = Math.max(.5, Math.max(warehouse.width, warehouse.depth) / 110);
    const width = Math.max(1, Math.floor((warehouse.width - .8) / step));
    const depth = Math.max(1, Math.floor((warehouse.depth - .8) / step));
    const nodes = new Map();
    for (let ix = 0; ix <= width; ix++) for (let iz = 0; iz <= depth; iz++) {
      const node = {ix, iz, x:-halfW + .4 + ix * step, z:-halfD + .4 + iz * step};
      if (free(node.x, node.z)) nodes.set(`${ix}:${iz}`, node);
    }
    grid = {step, width, depth, nodes}; return grid;
  }
  function pathBetween(start, end) {
    if (segmentFree(start, end)) return [end];
    const {nodes} = getGrid();
    const nearest = point => {
      let best = null, distance = Infinity;
      for (const node of nodes.values()) {
        const delta = Math.hypot(node.x - point.x, node.z - point.z);
        if (delta < distance && segmentFree(point, node)) {distance = delta; best = node;}
      }
      return best;
    };
    const from = nearest(start), to = nearest(end); if (!from || !to) return [];
    const key = node => `${node.ix}:${node.iz}`;
    const queue = [from], visited = new Set([key(from)]), parents = new Map();
    let cursor = 0;
    while (cursor < queue.length) {
      const node = queue[cursor++]; if (node === to) break;
      for (const [dx, dz] of [[1,0],[-1,0],[0,1],[0,-1]]) {
        const next = nodes.get(`${node.ix + dx}:${node.iz + dz}`);
        if (!next || visited.has(key(next)) || !segmentFree(node, next)) continue;
        visited.add(key(next)); parents.set(key(next), node); queue.push(next);
      }
    }
    if (!visited.has(key(to))) return [];
    const path = [end]; let node = to;
    while (node) {path.push({x:node.x, z:node.z}); if (node === from) break; node = parents.get(key(node));}
    path.reverse();
    const reduced = []; let anchor = start, index = 0;
    while (index < path.length) {
      let far = index;
      while (far + 1 < path.length && segmentFree(anchor, path[far + 1])) far++;
      reduced.push(path[far]); anchor = path[far]; index = far + 1;
    }
    return reduced;
  }
  function navigateArea(row) {
    const destination = nearestFree(row.x, row.z);
    if (!destination) return;
    if (!walking && !enterWalk()) return;
    onCameraChange?.(); stopTour();
    const path = pathBetween(camera.position, destination);
    if (!path.length) {if (status) status.textContent = 'This area has no clear walkway from the current position.'; return;}
    tourPath = path; tourIndex = 0; touring = true; syncButtons();
  }
  function startTour() {
    if (touring) {stopTour(); return;}
    if (!enterWalk()) return;
    const targets = aisles.map(row => nearestFree(row.x, row.z)).filter(Boolean);
    if (dispatch) targets.push(nearestFree(dispatch.x, dispatch.z));
    if (!targets.length) {
      if (status) status.textContent = 'Configure named aisles in Layout Designer to create a warehouse tour.';
      return;
    }
    let from = {x:camera.position.x, z:camera.position.z};
    tourPath = [];
    for (const target of targets) {const path = pathBetween(from, target); if (path.length) {tourPath.push(...path); from = target;}}
    if (entryPoint) tourPath.push(...pathBetween(from, entryPoint));
    tourIndex = 0; touring = tourPath.length > 0; syncButtons();
  }
  function move(dx, dz) {
    const from = {x:camera.position.x, z:camera.position.z};
    const target = {x:from.x + dx, z:from.z + dz};
    if (segmentFree(from, target)) {camera.position.x = target.x; camera.position.z = target.z;}
    else {
      const xOnly = {x:target.x, z:from.z};
      if (segmentFree(from, xOnly)) camera.position.x = xOnly.x;
      const zOnly = {x:camera.position.x, z:target.z};
      if (segmentFree(camera.position, zOnly)) camera.position.z = zOnly.z;
    }
  }
  function drawMap(now, force = false) {
    if (!mapCtx || mapWrap?.hidden || (!force && now - lastMap < 80)) return;
    lastMap = now;
    const width = map.width, height = map.height, pad = 12;
    const scale = Math.min((width - pad * 2) / warehouse.width, (height - pad * 2) / warehouse.depth);
    const px = x => width / 2 + x * scale, pz = z => height / 2 + z * scale;
    mapCtx.clearRect(0, 0, width, height); mapCtx.fillStyle = '#f3f8fa'; mapCtx.fillRect(0, 0, width, height);
    mapCtx.strokeStyle = '#a7bcc9'; mapCtx.lineWidth = 1; mapCtx.strokeRect(px(-halfW), pz(-halfD), warehouse.width * scale, warehouse.depth * scale);
    objects.forEach(row => {
      if (!['RACK','OFFICE','WALL','ZONE'].includes(row.type)) return;
      mapCtx.save(); mapCtx.translate(px(Number(row.x || 0)), pz(Number(row.z || 0))); mapCtx.rotate(-Number(row.rotation_y || 0) * Math.PI / 180);
      mapCtx.fillStyle = row.type === 'RACK' ? '#759bb5' : row.type === 'OFFICE' ? '#c5d6df' : row.settings?.structural_role === 'holding_area' ? '#c9b6db' : row.settings?.structural_role === 'damage_area' ? '#dfbca0' : row.type === 'ZONE' ? '#dce9ea' : '#9fadb5';
      const w = Number(row.width || .2) * scale, d = Number(row.depth || .2) * scale;
      mapCtx.fillRect(-w / 2, -d / 2, w, d); mapCtx.restore();
    });
    camera.getWorldDirection(vector);
    const cx = px(THREE.MathUtils.clamp(camera.position.x, -halfW, halfW)), cz = pz(THREE.MathUtils.clamp(camera.position.z, -halfD, halfD));
    mapCtx.fillStyle = '#078f79'; mapCtx.beginPath(); mapCtx.arc(cx, cz, 4, 0, Math.PI * 2); mapCtx.fill();
    mapCtx.strokeStyle = '#078f79'; mapCtx.lineWidth = 2; mapCtx.beginPath(); mapCtx.moveTo(cx, cz); mapCtx.lineTo(cx + vector.x * 14, cz + vector.z * 14); mapCtx.stroke();
  }
  function update(now, delta) {
    if (disposed) return;
    if (walking) {
      if (touring && tourIndex < tourPath.length) {
        const target = tourPath[tourIndex], dx = target.x - camera.position.x, dz = target.z - camera.position.z, distance = Math.hypot(dx, dz);
        if (distance < .08) {tourIndex++; if (tourIndex >= tourPath.length) stopTour();}
        else {
          const speed = Math.min(distance, delta * 2.4);
          const desired = Math.atan2(dx, -dz), diff = Math.atan2(Math.sin(desired - yaw), Math.cos(desired - yaw));
          yaw += diff * Math.min(1, delta * 5); move(dx / distance * speed, dz / distance * speed);
        }
      } else if (keys.size) {
        let forward = (keys.has('w') || keys.has('arrowup') ? 1 : 0) - (keys.has('s') || keys.has('arrowdown') ? 1 : 0);
        let side = (keys.has('d') || keys.has('arrowright') ? 1 : 0) - (keys.has('a') || keys.has('arrowleft') ? 1 : 0);
        const norm = Math.max(1, Math.hypot(forward, side)), speed = delta * 3.2 / norm;
        move((Math.sin(yaw) * forward + Math.cos(yaw) * side) * speed, (-Math.cos(yaw) * forward + Math.sin(yaw) * side) * speed);
      }
      camera.position.y = eyeHeight; updateLook();
    }
    drawMap(now);
  }
  const typing = event => Boolean(event.target?.closest?.('input, textarea, select, [contenteditable="true"], [role="textbox"]'));
  listen(document, 'keydown', event => {
    if (typing(event) || !walking || event.ctrlKey || event.metaKey || event.altKey) return;
    const key = event.key.toLowerCase();
    if (key === 'escape') {event.preventDefault(); stop(); return;}
    if (!['w','a','s','d','arrowup','arrowdown','arrowleft','arrowright'].includes(key)) return;
    event.preventDefault(); stopTour(); keys.add(key);
  });
  listen(document, 'keyup', event => keys.delete(event.key.toLowerCase()));
  listen(window, 'blur', () => keys.clear());
  listen(document, 'visibilitychange', () => {if (document.hidden) {keys.clear(); stopTour();}});
  listen(walkButton, 'click', () => walking ? stop() : enterWalk());
  listen(tourButton, 'click', startTour);
  listen(byId('warehouseDispatch'), 'click', () => dispatch && navigateArea(dispatch));
  listen(byId('warehouseMiniMapToggle'), 'click', () => {
    if (!mapWrap) return; mapWrap.hidden = !mapWrap.hidden;
    byId('warehouseMiniMapToggle').setAttribute('aria-pressed', String(!mapWrap.hidden)); drawMap(performance.now(), true);
  });
  listen(map, 'click', event => {
    const rect = map.getBoundingClientRect(), scale = Math.min((map.width - 24) / warehouse.width, (map.height - 24) / warehouse.depth);
    const x = ((event.clientX - rect.left) / rect.width * map.width - map.width / 2) / scale;
    const z = ((event.clientY - rect.top) / rect.height * map.height - map.height / 2) / scale;
    const row = aisles.find(item => inside(item, x, z, .25));
    if (row) navigateArea(row);
    else if (status) status.textContent = 'Choose a configured aisle on the mini map.';
  });
  listen(root, 'apex:warehouse-navigate-area', event => {if (event.detail) navigateArea(event.detail);});
  root.querySelectorAll('[data-walk-direction]').forEach(button => {
    listen(button, 'pointerdown', event => {event.preventDefault(); stopTour(); keys.add(button.dataset.walkDirection); button.setPointerCapture?.(event.pointerId);});
    ['pointerup', 'pointercancel', 'lostpointercapture'].forEach(type => listen(button, type, () => keys.delete(button.dataset.walkDirection)));
  });
  listen(options.canvas, 'pointerdown', event => {
    if (!walking) return;
    stopTour(); pointer = {id:event.pointerId, x:event.clientX, y:event.clientY}; options.canvas.setPointerCapture?.(event.pointerId);
  });
  listen(options.canvas, 'pointermove', event => {
    if (!walking || !pointer || pointer.id !== event.pointerId) return;
    yaw += (event.clientX - pointer.x) * .005; pitch = THREE.MathUtils.clamp(pitch - (event.clientY - pointer.y) * .004, -.9, .9);
    pointer.x = event.clientX; pointer.y = event.clientY;
  });
  ['pointerup','pointercancel','lostpointercapture'].forEach(type => listen(options.canvas, type, () => {pointer = null;}));
  syncButtons(); drawMap(0, true);
  return {update, stop, stopTour, navigateArea, get walking(){return walking;}, get touring(){return touring;}, free,
    safeCamera(position, previous) {
      if (walking || position.y > warehouse.rackHeight + 1 || Math.abs(position.x) > halfW || Math.abs(position.z) > halfD) return;
      if (free(position.x, position.z)) return;
      if (previous && free(previous.x, previous.z)) position.copy(previous);
      else {const safe = nearestFree(position.x, position.z); if (safe) {position.x = safe.x; position.z = safe.z;}}
    },
    dispose(){stop();disposed = true; lifetime.abort(); keys.clear(); tourPath = []; grid = null;},
  };
}
