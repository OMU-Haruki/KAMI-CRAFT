"use client";

import { Canvas } from "@react-three/fiber";
import { OrbitControls } from "@react-three/drei";
import { useEffect, useState } from "react";
import * as THREE from "three";
import { GLTFLoader } from "three/examples/jsm/loaders/GLTFLoader.js";
import { OBJLoader } from "three/examples/jsm/loaders/OBJLoader.js";
import { MTLLoader } from "three/examples/jsm/loaders/MTLLoader.js";
import { STLLoader } from "three/examples/jsm/loaders/STLLoader.js";
import { PLYLoader } from "three/examples/jsm/loaders/PLYLoader.js";

export type ModelSource = { kind: "files"; files: File[] } | { kind: "url"; url: string; ext: string };

export const MODEL_EXTS = [".glb", ".gltf", ".obj", ".stl", ".ply"];
export const extOf = (name: string) => name.slice(name.lastIndexOf(".")).toLowerCase();

const FALLBACK = new THREE.MeshStandardMaterial({
  color: "#e8e4e0",
  roughness: 0.8,
  metalness: 0,
  side: THREE.DoubleSide,
});

function geometryObject(geometry: THREE.BufferGeometry): THREE.Object3D {
  geometry.computeVertexNormals();
  const mat = geometry.hasAttribute("color")
    ? new THREE.MeshStandardMaterial({ vertexColors: true, side: THREE.DoubleSide, roughness: 0.8 })
    : FALLBACK;
  return new THREE.Mesh(geometry, mat);
}

async function loadObject(src: ModelSource): Promise<{ object: THREE.Object3D; cleanup: () => void }> {
  const urls: string[] = [];
  const blobFor = new Map<string, string>();
  let mainUrl: string;
  let ext: string;
  if (src.kind === "url") {
    mainUrl = src.url;
    ext = src.ext;
  } else {
    let main: File | undefined;
    for (const f of src.files) {
      const u = URL.createObjectURL(f);
      urls.push(u);
      blobFor.set(f.name.toLowerCase(), u);
      if (!main && MODEL_EXTS.includes(extOf(f.name))) main = f;
    }
    if (!main) throw new Error("no model file");
    mainUrl = blobFor.get(main.name.toLowerCase())!;
    ext = extOf(main.name);
  }
  const manager = new THREE.LoadingManager();
  manager.setURLModifier((url) => {
    const base = decodeURIComponent(url.split("?")[0].split("/").pop() ?? "").toLowerCase();
    return blobFor.get(base) ?? url;
  });
  const cleanup = () => urls.forEach((u) => URL.revokeObjectURL(u));

  let object: THREE.Object3D;
  if (ext === ".glb" || ext === ".gltf") {
    const gltf = await new GLTFLoader(manager).loadAsync(mainUrl);
    object = gltf.scene;
  } else if (ext === ".obj") {
    const loader = new OBJLoader(manager);
    const mtlFile = src.kind === "files" ? src.files.find((f) => extOf(f.name) === ".mtl") : undefined;
    if (mtlFile) {
      const mats = await new MTLLoader(manager).loadAsync(blobFor.get(mtlFile.name.toLowerCase())!);
      mats.preload();
      loader.setMaterials(mats);
    }
    object = await loader.loadAsync(mainUrl);
    object.traverse((o) => {
      const m = o as THREE.Mesh;
      if (m.isMesh && !mtlFile) m.material = FALLBACK;
      if (m.isMesh && Array.isArray(m.material) === false) (m.material as THREE.Material).side = THREE.DoubleSide;
    });
  } else if (ext === ".stl") {
    object = geometryObject(await new STLLoader(manager).loadAsync(mainUrl));
  } else if (ext === ".ply") {
    object = geometryObject(await new PLYLoader(manager).loadAsync(mainUrl));
  } else {
    throw new Error("unsupported");
  }
  return { object, cleanup };
}

/** Center the object and scale it to fit a ~2 unit box. */
function normalize(object: THREE.Object3D): THREE.Object3D {
  const box = new THREE.Box3().setFromObject(object);
  const size = box.getSize(new THREE.Vector3());
  const center = box.getCenter(new THREE.Vector3());
  const s = 2 / (Math.max(size.x, size.y, size.z) || 1);
  const group = new THREE.Group();
  object.position.sub(center);
  const inner = new THREE.Group();
  inner.add(object);
  inner.scale.setScalar(s);
  group.add(inner);
  return group;
}

export default function ModelViewer({
  source,
  loadingText,
  failedText,
}: {
  source: ModelSource;
  loadingText: string;
  failedText: string;
}) {
  // result of the most recent load, tagged with the source it belongs to
  const [loaded, setLoaded] = useState<{ source: ModelSource; object: THREE.Object3D | null } | null>(null);

  useEffect(() => {
    let alive = true;
    let cleanup = () => {};
    loadObject(source)
      .then((r) => {
        cleanup = r.cleanup;
        if (alive) setLoaded({ source, object: normalize(r.object) });
        else cleanup();
      })
      .catch(() => alive && setLoaded({ source, object: null }));
    return () => {
      alive = false;
      cleanup();
    };
  }, [source]);

  const current = loaded?.source === source ? loaded : null;
  const object = current?.object ?? null;
  const state = !current ? "loading" : object ? "ok" : "failed";

  return (
    <div className="viewer">
      {state !== "ok" && (
        <div className="viewer-msg">{state === "loading" ? loadingText : failedText}</div>
      )}
      <Canvas camera={{ position: [2.4, 1.8, 3.2], fov: 38 }} dpr={[1, 2]}>
        <hemisphereLight args={["#ffffff", "#c9b8b0", 1.1]} />
        <directionalLight position={[3, 5, 4]} intensity={1.6} />
        <directionalLight position={[-4, 2, -3]} intensity={0.6} />
        {object && <primitive object={object} />}
        <OrbitControls makeDefault enablePan={false} autoRotate autoRotateSpeed={1.2} />
      </Canvas>
    </div>
  );
}
