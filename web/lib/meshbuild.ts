import * as THREE from "three";
import type { Model3D } from "./api";

/** Textures of a model (decoded once; shared by every mesh built from it). */
export function loadTextures(model: Model3D): THREE.Texture[] {
  const loader = new THREE.TextureLoader();
  return model.textures.map((url) => {
    const t = loader.load(url);
    t.colorSpace = THREE.SRGBColorSpace;
    return t;
  });
}

type Corner = (face: number, corner: number) => [number, number, number];

/**
 * Meshes for a set of faces: one mesh per texture (faces without a texture share one that uses
 * their flat colors). `corner` decides where each face corner goes, so the same code draws the
 * finished shape (final positions) and the flat pieces (page positions).
 */
export function buildMeshes(
  model: Model3D,
  faces: number[],
  corner: Corner,
  textures: THREE.Texture[],
  tag?: Record<string, unknown>,
): THREE.Mesh[] {
  const groups = new Map<number, number[]>();
  for (const f of faces) {
    const t = model.textures.length ? model.tex[f] : -1;
    if (!groups.has(t)) groups.set(t, []);
    groups.get(t)!.push(f);
  }
  const meshes: THREE.Mesh[] = [];
  for (const [t, fs] of groups) {
    const pos = new Float32Array(fs.length * 9);
    const col = new Float32Array(fs.length * 9);
    const uv = new Float32Array(fs.length * 6);
    const rgb = new THREE.Color();
    fs.forEach((f, i) => {
      // face colours are sRGB; vertex colours are read as linear, so convert or it looks washed out
      rgb.setRGB(model.colors[f * 3] / 255, model.colors[f * 3 + 1] / 255, model.colors[f * 3 + 2] / 255, THREE.SRGBColorSpace);
      for (let c = 0; c < 3; c++) {
        const [x, y, z] = corner(f, c);
        pos.set([x, y, z], i * 9 + c * 3);
        col.set([rgb.r, rgb.g, rgb.b], i * 9 + c * 3);
        if (t >= 0) uv.set([model.uv[f * 6 + c * 2], model.uv[f * 6 + c * 2 + 1]], i * 6 + c * 2);
      }
    });
    const g = new THREE.BufferGeometry();
    g.setAttribute("position", new THREE.BufferAttribute(pos, 3));
    g.computeVertexNormals();
    let mat: THREE.MeshStandardMaterial;
    if (t >= 0) {
      g.setAttribute("uv", new THREE.BufferAttribute(uv, 2));
      mat = new THREE.MeshStandardMaterial({ map: textures[t], side: THREE.DoubleSide, roughness: 0.9 });
    } else {
      g.setAttribute("color", new THREE.BufferAttribute(col, 3));
      mat = new THREE.MeshStandardMaterial({ vertexColors: true, side: THREE.DoubleSide, roughness: 0.9 });
    }
    const mesh = new THREE.Mesh(g, mat);
    mesh.userData.faceIds = fs; // which faces, in vertex order (3 vertices each)
    if (tag) Object.assign(mesh.userData, tag);
    meshes.push(mesh);
  }
  return meshes;
}
