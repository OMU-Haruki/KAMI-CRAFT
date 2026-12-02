import * as THREE from "three";

/**
 * Outlines drawn by the surface's own shader.
 *
 * A separate line object always z-fights with the surface it runs along (the line is a flat strip
 * at one depth, the surface is sloped), and nudging the surface back with a depth offset makes it
 * lose to anything behind it at a low viewing angle. Here the line is part of the SAME fragment as
 * the paper, so there is no depth comparison to lose, at any angle or distance.
 *
 * Every triangle corner carries its barycentric coordinate (`aBary`) and, for each of the three
 * edges, how much outline that edge gets (`aEdge`): 1 for a boundary of the piece, 0.5 for a crease
 * (both neighbours draw half, so the line is one line wide), 0 for the flat inside of a piece.
 */

const KEY_SCALE = 1000; // vertices closer than 1/1000 of a unit are the same vertex

const keyOf = (p: ArrayLike<number>, o: number) =>
  `${Math.round(p[o] * KEY_SCALE)},${Math.round(p[o + 1] * KEY_SCALE)},${Math.round(p[o + 2] * KEY_SCALE)}`;

/**
 * Outline weight of each edge of each triangle of a non-indexed mesh (3 corners * 3 coordinates per
 * triangle). Result: 9 numbers per triangle, the three weights repeated for its three corners;
 * weight i belongs to the edge opposite corner i.
 */
export function edgeWeights(positions: ArrayLike<number>, creaseDeg: number): Float32Array {
  const tris = Math.floor(positions.length / 9);
  const normals: [number, number, number][] = [];
  for (let t = 0; t < tris; t++) {
    const o = t * 9;
    const ax = positions[o + 3] - positions[o];
    const ay = positions[o + 4] - positions[o + 1];
    const az = positions[o + 5] - positions[o + 2];
    const bx = positions[o + 6] - positions[o];
    const by = positions[o + 7] - positions[o + 1];
    const bz = positions[o + 8] - positions[o + 2];
    const nx = ay * bz - az * by;
    const ny = az * bx - ax * bz;
    const nz = ax * by - ay * bx;
    const len = Math.hypot(nx, ny, nz) || 1;
    normals.push([nx / len, ny / len, nz / len]);
  }

  // which triangles use each (undirected) edge
  const uses = new Map<string, { tri: number; edge: number }[]>();
  for (let t = 0; t < tris; t++) {
    for (let i = 0; i < 3; i++) {
      const a = keyOf(positions, t * 9 + ((i + 1) % 3) * 3);
      const b = keyOf(positions, t * 9 + ((i + 2) % 3) * 3);
      const key = a < b ? `${a}|${b}` : `${b}|${a}`;
      const list = uses.get(key);
      if (list) list.push({ tri: t, edge: i });
      else uses.set(key, [{ tri: t, edge: i }]);
    }
  }

  const w = new Float32Array(tris * 3);
  const cosLimit = Math.cos((creaseDeg * Math.PI) / 180);
  for (const list of uses.values()) {
    for (const { tri, edge } of list) {
      let weight = 1; // a boundary of the piece (or a non-manifold edge)
      if (list.length === 2) {
        const [n1, n2] = [normals[list[0].tri], normals[list[1].tri]];
        const dot = n1[0] * n2[0] + n1[1] * n2[1] + n1[2] * n2[2];
        weight = dot < cosLimit ? 0.5 : 0; // a crease sharper than the limit, or flat inside a piece
      }
      w[tri * 3 + edge] = weight;
    }
  }
  const out = new Float32Array(tris * 9);
  for (let t = 0; t < tris; t++) {
    for (let c = 0; c < 3; c++) out.set([w[t * 3], w[t * 3 + 1], w[t * 3 + 2]], t * 9 + c * 3);
  }
  return out;
}

/** Barycentric coordinate of every corner: (1,0,0), (0,1,0), (0,0,1) repeated for each triangle. */
export function baryCoords(tris: number): Float32Array {
  const out = new Float32Array(tris * 9);
  for (let t = 0; t < tris; t++) {
    out.set([1, 0, 0, 0, 1, 0, 0, 0, 1], t * 9);
  }
  return out;
}

/** Give a non-indexed triangle geometry the attributes the outline shader reads. */
export function addEdgeAttributes(geometry: THREE.BufferGeometry, creaseDeg: number): void {
  const pos = geometry.getAttribute("position");
  addEdgeAttributesFrom(geometry, edgeWeights(pos.array as ArrayLike<number>, creaseDeg));
}

/** The same, with outline weights worked out elsewhere (9 numbers per triangle, see `edgeWeights`). */
export function addEdgeAttributesFrom(geometry: THREE.BufferGeometry, weights: Float32Array): void {
  const tris = Math.floor(geometry.getAttribute("position").count / 3);
  geometry.setAttribute("aBary", new THREE.BufferAttribute(baryCoords(tris), 3));
  geometry.setAttribute("aEdge", new THREE.BufferAttribute(weights, 3));
}

export type EdgeStyle = {
  /** Outline colour on the printed side and on the back of the paper. */
  setColors: (front: string, back: string) => void;
  /** Line width in CSS pixels. */
  setWidth: (px: number) => void;
  /** Device pixels per CSS pixel, so the line is the same thickness on every screen. */
  setPixelRatio: (ratio: number) => void;
};

/** A colour written as is (the outline is added after the renderer's own sRGB conversion). */
const raw = (hex: string) => new THREE.Color().setStyle(hex, THREE.LinearSRGBColorSpace);

/**
 * Add the outline to a standard material. With `paperBack` the back of the paper is plain white,
 * like real printed paper, instead of showing the print through.
 */
export function applyEdgeShader(
  material: THREE.MeshStandardMaterial,
  opts: { color: string; backColor: string; widthPx: number; paperBack: boolean },
): EdgeStyle {
  const uniforms = {
    uEdgeColor: { value: raw(opts.color) },
    uBackEdgeColor: { value: raw(opts.backColor) },
    uEdgeWidth: { value: opts.widthPx },
    uPixelRatio: { value: 1 },
    uPaperBack: { value: opts.paperBack ? 1 : 0 },
  };
  material.onBeforeCompile = (shader) => {
    Object.assign(shader.uniforms, uniforms);
    shader.vertexShader = shader.vertexShader
      .replace("#include <common>", "#include <common>\nattribute vec3 aBary;\nattribute vec3 aEdge;\nvarying vec3 vBary;\nvarying vec3 vEdge;")
      .replace("#include <begin_vertex>", "#include <begin_vertex>\nvBary = aBary;\nvEdge = aEdge;");
    shader.fragmentShader = shader.fragmentShader
      .replace(
        "#include <common>",
        `#include <common>
varying vec3 vBary;
varying vec3 vEdge;
uniform vec3 uEdgeColor;
uniform vec3 uBackEdgeColor;
uniform float uEdgeWidth;
uniform float uPixelRatio;
uniform float uPaperBack;
float edgeLine(float bary, float fw, float weight) {
  float w = weight * uEdgeWidth * uPixelRatio;
  if (w <= 0.0) return 0.0;
  return 1.0 - smoothstep(w - 0.5, w + 0.5, bary / max(fw, 1e-6));
}`,
      )
      .replace(
        "#include <color_fragment>",
        `#include <color_fragment>
if (uPaperBack > 0.5 && !gl_FrontFacing) diffuseColor.rgb = vec3(0.86);`,
      )
      .replace(
        "#include <dithering_fragment>",
        `{
  vec3 fw = fwidth(vBary);
  float line = max(max(edgeLine(vBary.x, fw.x, vEdge.x), edgeLine(vBary.y, fw.y, vEdge.y)), edgeLine(vBary.z, fw.z, vEdge.z));
  gl_FragColor.rgb = mix(gl_FragColor.rgb, gl_FrontFacing ? uEdgeColor : uBackEdgeColor, line);
}
#include <dithering_fragment>`,
      );
  };
  material.customProgramCacheKey = () => `kamicraft-edge-${opts.paperBack ? "back" : "plain"}`;
  material.needsUpdate = true;
  return {
    setColors: (front, back) => {
      uniforms.uEdgeColor.value = raw(front);
      uniforms.uBackEdgeColor.value = raw(back);
    },
    setWidth: (px) => {
      uniforms.uEdgeWidth.value = px;
    },
    setPixelRatio: (ratio) => {
      uniforms.uPixelRatio.value = ratio;
    },
  };
}
