import type * as THREE from "three";

/**
 * How far a perspective camera must sit from a bounding sphere of `radius` so the sphere fills about
 * `fill` of the narrower side of the view, for any pane shape (a phone is portrait, a desktop pane
 * landscape). `fovDeg` is the vertical field of view, `aspect` is width / height.
 */
export function fitDistance(radius: number, fovDeg: number, aspect: number, fill = 0.7): number {
  const v = (fovDeg * Math.PI) / 360; // half the vertical field of view
  const h = Math.atan(Math.tan(v) * aspect); // half the horizontal field of view
  return radius / (Math.sin(Math.min(v, h)) * fill);
}

/** Exponential smoothing step: how far to move toward a goal this frame (0..1). */
export const easeStep = (dtSeconds: number, speed = 6) => 1 - Math.exp(-dtSeconds * speed);

/**
 * Near and far planes that follow how far the camera is from what it looks at. A fixed range
 * (say 0.02 to 200) wastes almost all of the depth buffer's precision, which is what makes far-away
 * or low-angle surfaces flicker; scaling with the distance keeps the precision proportional.
 */
export function depthRange(dist: number): { near: number; far: number } {
  return { near: Math.max(dist * 0.05, 1e-3), far: Math.max(dist * 80, 20) };
}

/**
 * How far below the paper the desk (and its shadow) sit. It grows with the camera distance, staying
 * thousands of times larger than the depth buffer's resolution there, so the paper never fights the
 * desk; the paper still looks like it is lying on it.
 */
export function deskGap(dist: number): number {
  return Math.max(dist * 0.003, 5e-4);
}

/** Set a camera's near/far planes for its current distance (only when they have really changed). */
export function applyDepthRange(camera: THREE.PerspectiveCamera, dist: number): void {
  const { near, far } = depthRange(dist);
  if (Math.abs(near - camera.near) > camera.near * 0.02 || Math.abs(far - camera.far) > camera.far * 0.02) {
    camera.near = near;
    camera.far = far;
    camera.updateProjectionMatrix();
  }
}

/** Show or hide a scene object and, optionally, set its height. */
export function showObject(obj: THREE.Object3D | null | undefined, visible: boolean, y?: number): void {
  if (!obj) return;
  obj.visible = visible;
  if (y !== undefined) obj.position.y = y;
}
