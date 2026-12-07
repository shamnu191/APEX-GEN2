/* Rack focus uses the rendered object's transform and physical geometry only.
   Selection remains owned by warehouse_3d; this module never changes ERP data. */
export function physicalBounds(THREE, object) {
  object.updateWorldMatrix(true, false);
  const dimensions = object.userData?.physicalDimensions;
  let local;
  if (dimensions) {
    local = new THREE.Box3(
      new THREE.Vector3(-dimensions.width / 2, 0, -dimensions.depth / 2),
      new THREE.Vector3(dimensions.width / 2, dimensions.height, dimensions.depth / 2),
    );
  } else if (object.geometry) {
    if (!object.geometry.boundingBox) object.geometry.computeBoundingBox();
    local = object.geometry.boundingBox.clone();
  } else {
    return null;
  }
  const corners = [];
  for (const x of [local.min.x, local.max.x]) for (const y of [local.min.y, local.max.y]) for (const z of [local.min.z, local.max.z]) {
    corners.push(new THREE.Vector3(x, y, z).applyMatrix4(object.matrixWorld));
  }
  return {object, local, corners, world:new THREE.Box3().setFromPoints(corners), inverse:object.matrixWorld.clone().invert()};
}

function obstacleDistance(THREE, origin, direction, obstacle) {
  const localOrigin = origin.clone().applyMatrix4(obstacle.inverse);
  if (obstacle.local.containsPoint(localOrigin)) return 0;
  const localDirection = direction.clone().transformDirection(obstacle.inverse);
  const point = new THREE.Ray(localOrigin, localDirection).intersectBox(obstacle.local, new THREE.Vector3());
  return point ? origin.distanceTo(point.applyMatrix4(obstacle.object.matrixWorld)) : Infinity;
}

function fitCorners(THREE, corners, target, direction, camera, minDistance) {
  const right = new THREE.Vector3().crossVectors(new THREE.Vector3(0, 1, 0), direction).normalize();
  const up = new THREE.Vector3().crossVectors(direction, right).normalize();
  const tanV = Math.tan(THREE.MathUtils.degToRad(camera.fov) / 2);
  const tanH = tanV * Math.max(.1, camera.aspect);
  let distance = Math.max(minDistance, 1);
  for (const corner of corners) {
    const delta = corner.clone().sub(target);
    const depth = delta.dot(direction);
    distance = Math.max(distance,
      depth + Math.abs(delta.dot(right)) * 1.13 / tanH,
      depth + Math.abs(delta.dot(up)) * 1.13 / tanV,
      depth + camera.near * 3 + .25);
  }
  return distance;
}

export function resolveRackFocus(THREE, {mesh, camera, racks = [], structures = [], hit = null, minDistance = 4.5}) {
  let rack = mesh;
  for (let ancestor = mesh; ancestor; ancestor = ancestor.parent) {
    if (ancestor.userData?.visualRack) { rack = ancestor; break; }
  }
  const geometry = physicalBounds(THREE, rack);
  if (!geometry) return null;
  const center = geometry.local.getCenter(new THREE.Vector3()).applyMatrix4(rack.matrixWorld);
  const size = geometry.local.getSize(new THREE.Vector3());
  const selectedWorld = mesh.getWorldPosition(new THREE.Vector3());
  // Frame the selected operational shelf; use the whole rack only to resolve
  // its real accessible aisle face and neighboring physical obstructions.
  const selectedGeometry = physicalBounds(THREE, mesh) || geometry;
  const target = selectedGeometry.world.getCenter(new THREE.Vector3());
  const obstacles = [...racks, ...structures].filter(object => object !== rack &&
    (object.userData?.visualRack || ['COLUMN', 'OFFICE', 'WALL'].includes(object.userData?.objectType)))
    .map(object => physicalBounds(THREE, object)).filter(Boolean);

  // The accessible long face is perpendicular to the rack's shorter local
  // floor dimension. MW racks use local X; generic wide racks use local Z.
  // Rotation is applied exactly once via matrixWorld, including parent transforms.
  const axis = size.x <= size.z ? 'x' : 'z';
  const tangentAxis = axis === 'x' ? 'z' : 'x';
  const base = new THREE.Vector3(axis === 'x' ? 1 : 0, 0, axis === 'z' ? 1 : 0)
.applyNormalMatrix(new THREE.Matrix3().getNormalMatrix(rack.matrixWorld));
  base.y = 0; base.normalize();
  const tangent = new THREE.Vector3(tangentAxis === 'x' ? 1 : 0, 0, tangentAxis === 'z' ? 1 : 0)
    .transformDirection(rack.matrixWorld);
  tangent.y = 0; tangent.normalize();
  const currentDirection = camera.position.clone().sub(center); currentDirection.y = 0; currentDirection.normalize();
  let hitNormal = null;
  if (hit?.object === mesh && hit.face?.normal) {
    hitNormal = hit.face.normal.clone().applyNormalMatrix(new THREE.Matrix3().getNormalMatrix(mesh.matrixWorld));
    // A top/end pick must not turn into a spurious front/back choice.
    if (Math.abs(hitNormal.dot(base)) < .55) hitNormal = null;
  }
  const candidates = [-1, 1].map(sign => {
    const normal = base.clone().multiplyScalar(sign);
    const localFace = geometry.local.getCenter(new THREE.Vector3());
    localFace[axis] = sign > 0 ? geometry.local.max[axis] : geometry.local.min[axis];
    let clearance = Infinity;
    // Three samples reject a rear face that opens straight into a paired rack,
    // including staggered/rotated pairs and end bays. Labels never affect bounds.
    for (const offset of [-.28, 0, .28]) {
      const localSample = localFace.clone();
      localSample[tangentAxis] += size[tangentAxis] * offset;
      const origin = localSample.applyMatrix4(rack.matrixWorld).addScaledVector(normal, .08);
      for (const obstacle of obstacles) clearance = Math.min(clearance, obstacleDistance(THREE, origin, normal, obstacle));
    }
    const configuredSign = axis === 'x' && mesh.userData.faceSideExplicit ? Math.sign(mesh.userData.faceSide) : 0;
    return {normal, clearance, score:(hitNormal ? hitNormal.dot(normal) * 6 : 0) +
      currentDirection.dot(normal) * 2 + (configuredSign === sign ? .3 : 0) + Math.min(clearance, 8) * .025};
  });
  const accessible = candidates.filter(candidate => candidate.clearance >= .8);
  // An explicit old default_side is a tie-breaker, never authority to move into
  // the back-to-back rack. If both faces are blocked, choose the larger gap.
  const chosen = accessible.length ? accessible.sort((a, b) => b.score - a.score)[0]
    : candidates.sort((a, b) => b.clearance - a.clearance || b.score - a.score)[0];
  const normal = chosen.normal;
  const lean = THREE.MathUtils.clamp(currentDirection.dot(tangent) * .12, -.12, .12);
  let position, distance, direction;
  for (const rise of [.24, .36, .5, .68, .85]) {
    direction = normal.clone().addScaledVector(tangent, lean).add(new THREE.Vector3(0, rise, 0)).normalize();
    distance = fitCorners(THREE, selectedGeometry.corners, target, direction, camera, Math.max(2.3, minDistance));
    position = target.clone().addScaledVector(direction, distance);
    // Retain the existing smart-focus visibility. A visible paired/end rack may
    // not obscure the selected rack, and the camera may not end inside geometry.
    const blocked = obstacles.some(obstacle => {
      if (obstacle.local.containsPoint(position.clone().applyMatrix4(obstacle.inverse))) return true;
      if (!obstacle.object.userData?.visualRack || obstacle.object.visible === false) return false;
      const first = obstacleDistance(THREE, target, direction, obstacle);
      return first < distance;
    });
    if (!blocked) break;
  }
  return {position, target, normal, corners:selectedGeometry.corners, rack, clearance:chosen.clearance, distance};
}
