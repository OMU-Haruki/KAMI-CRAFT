"use client";

import { Canvas, useThree } from "@react-three/fiber";
import { OrbitControls } from "@react-three/drei";
import { useEffect, useMemo } from "react";
import * as THREE from "three";
import type { Model3D } from "@/lib/api";
import { modelStats, pickPalette } from "@/lib/contrast";
import { addEdgeAttributes, applyEdgeShader, type EdgeStyle } from "@/lib/edgeshader";
import { buildMeshes, loadTextures } from "@/lib/meshbuild";

/** The finished paper model: exactly the low-poly shape the template will build. */
/** Outlines are measured in screen pixels, so they need to know how dense the screen is. */
function PixelRatio({ styles }: { styles: EdgeStyle[] }) {
  const dpr = useThree((st) => st.viewport.dpr);
  useEffect(() => styles.forEach((s) => s.setPixelRatio(dpr)), [styles, dpr]);
  return null;
}

export default function FinishedView({ model, busy }: { model: Model3D; busy?: boolean }) {
  // colours chosen from the model itself so a grey model is not lost on a grey backdrop
  const palette = useMemo(() => pickPalette(modelStats(model.colors, model.positions)), [model]);
  const { object, styles } = useMemo(() => {
    const textures = loadTextures(model);
    const faces = Array.from({ length: model.faces }, (_, i) => i);
    const inner = new THREE.Group();
    const styles: EdgeStyle[] = [];
    const corner = (f: number, c: number): [number, number, number] => [
      model.positions[f * 9 + c * 3],
      model.positions[f * 9 + c * 3 + 1],
      model.positions[f * 9 + c * 3 + 2],
    ];
    for (const mesh of buildMeshes(model, faces, corner, textures)) {
      // outlines come from the surface's own shader, so they can never z-fight with it
      addEdgeAttributes(mesh.geometry, 20);
      styles.push(
        applyEdgeShader(mesh.material as THREE.MeshStandardMaterial, {
          color: palette.outline,
          backColor: palette.outline,
          widthPx: 1.2,
          paperBack: false,
        }),
      );
      inner.add(mesh);
    }
    const s = 2 / (Math.max(...model.size) || 1);
    inner.scale.setScalar(s);
    inner.position.y = -(model.size[1] * s) / 2;
    const group = new THREE.Group();
    group.add(inner);
    return { object: group, styles };
  }, [model, palette]);

  useEffect(
    () => () => {
      object.traverse((o) => {
        const m = o as THREE.Mesh;
        m.geometry?.dispose();
        const mat = m.material as THREE.Material | THREE.Material[] | undefined;
        (Array.isArray(mat) ? mat : mat ? [mat] : []).forEach((x) => x.dispose());
      });
    },
    [object],
  );

  return (
    <div className={`viewer ${busy ? "busy" : ""}`} style={{ background: palette.background }}>
      <Canvas camera={{ position: [2.4, 1.8, 3.2], fov: 38 }} dpr={[1, 2]}>
        <hemisphereLight args={["#ffffff", "#c9b8b0", 1.1]} />
        <directionalLight position={[3, 5, 4]} intensity={1.6} />
        <directionalLight position={[-4, 2, -3]} intensity={0.6} />
        <primitive object={object} />
        <PixelRatio styles={styles} />
        <OrbitControls makeDefault enablePan={false} autoRotate autoRotateSpeed={1.2} />
      </Canvas>
    </div>
  );
}
