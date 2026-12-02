import assert from "node:assert/strict";
import { readFileSync } from "node:fs";
import { test } from "node:test";
import * as THREE from "three";
import type { Preview } from "./api.ts";
import { SCALE, buildGuideScene } from "./foldscene.ts";

// Written by scripts/make_guide_fixture.py: the engine's build guide for four models, plus the
// exact face positions its Python reference (`evaluate_steps`) gives at every step.
type Fixture = Record<
  string,
  { preview: Pick<Preview, "model3d" | "tree">; checks: { step: number; s: number; positions: number[] }[] }
>;
const fixtures = JSON.parse(
  readFileSync(new URL("./fixtures/guide.json", import.meta.url), "utf-8"),
) as Fixture;

/** World position (mm) of every face corner, read back from the three.js scene graph. */
function corners(scene: ReturnType<typeof buildGuideScene>, faces: number): Float64Array {
  const out = new Float64Array(faces * 9);
  const v = new THREE.Vector3();
  scene.content.traverse((o) => {
    const mesh = o as THREE.Mesh;
    const ids = mesh.userData.faceIds as number[] | undefined;
    if (!mesh.isMesh || !ids) return;
    const pos = mesh.geometry.getAttribute("position");
    ids.forEach((face, i) => {
      for (let c = 0; c < 3; c++) {
        v.fromBufferAttribute(pos, i * 3 + c).applyMatrix4(mesh.matrixWorld).divideScalar(SCALE);
        out.set([v.x, v.y, v.z], face * 9 + c * 3);
      }
    });
  });
  return out;
}

for (const [name, { preview, checks }] of Object.entries(fixtures)) {
  test(`${name}: the browser build guide matches the engine at every step`, () => {
    const scene = buildGuideScene(preview as Preview);
    const faces = preview.model3d.faces;
    let worst = 0;
    for (const { step, s, positions } of checks) {
      // the page applies an easing curve; the fixture is the raw progress, so call apply directly
      scene.apply(step, s);
      const got = corners(scene, faces);
      for (let i = 0; i < positions.length; i++) worst = Math.max(worst, Math.abs(got[i] - positions[i]));
    }
    assert.ok(worst < 5e-3, `worst corner is ${worst} mm off the engine's reference`);
  });

  test(`${name}: the guide starts flat on the desk and ends standing on it`, () => {
    const scene = buildGuideScene(preview as Preview);
    const faces = preview.model3d.faces;
    scene.apply(0, 0);
    const start = corners(scene, faces);
    for (let i = 1; i < start.length; i += 3) assert.ok(Math.abs(start[i]) < 1e-3, "flat at the start");
    const last = preview.tree.steps.length - 1;
    scene.apply(last, 1);
    const end = corners(scene, faces);
    let low = Infinity;
    for (let i = 1; i < end.length; i += 3) low = Math.min(low, end[i]);
    assert.ok(Math.abs(low) < 1e-3, `the finished model rests on the desk (lowest point ${low})`);
  });
}

/** World corners (scene units) of the given pieces. */
function pieceCorners(scene: ReturnType<typeof buildGuideScene>, islands: number[]): THREE.Vector3[] {
  const out: THREE.Vector3[] = [];
  for (const id of islands) {
    for (const mesh of scene.islandMeshes.get(id) ?? []) {
      const pos = mesh.geometry.getAttribute("position");
      for (let i = 0; i < pos.count; i++) out.push(new THREE.Vector3().fromBufferAttribute(pos, i).applyMatrix4(mesh.matrixWorld));
    }
  }
  return out;
}

for (const [name, { preview }] of Object.entries(fixtures)) {
  test(`${name}: nothing is ever under the desk (folds, curls, flights, the turn-over)`, () => {
    const scene = buildGuideScene(preview as Preview);
    const everyone = preview.tree.islands.map((i) => i.id);
    let lowest = Infinity;
    preview.tree.steps.forEach((_, step) => {
      for (const s of [0, 0.25, 0.5, 0.75, 1]) {
        scene.apply(step, s);
        for (const p of pieceCorners(scene, everyone)) lowest = Math.min(lowest, p.y / SCALE);
      }
    });
    assert.ok(lowest > -1e-3, `a corner reaches ${lowest} mm (below the desk)`);
  });

  test(`${name}: the camera focus of every step contains what the step moves`, () => {
    const scene = buildGuideScene(preview as Preview);
    const { steps } = preview.tree;
    steps.forEach((st, i) => {
      const box = scene.focus[i].clone().expandByScalar(1e-6);
      for (const s of [0, 1]) {
        scene.apply(i, s);
        if (st.kind === "fold" || st.kind === "curl" || st.kind === "attach") {
          for (const p of pieceCorners(scene, [st.island!])) {
            assert.ok(box.containsPoint(p), `step ${i} (${st.kind}) at s=${s}: a corner is outside the focus`);
          }
        }
      }
      // the box is never tiny: a thin seam still gets some surroundings
      const size = box.getSize(new THREE.Vector3());
      assert.ok(Math.max(size.x, size.y, size.z) >= preview.tree.span * SCALE * 0.49);
    });
  });
}

for (const [name, { preview }] of Object.entries(fixtures)) {
  test(`${name}: the printed side is the front of every face (the white back never covers the print)`, () => {
    const { flat } = preview.tree;
    const faces = flat.length / 6;
    for (let f = 0; f < faces; f++) {
      const [x0, y0, x1, y1, x2, y2] = flat.slice(f * 6, f * 6 + 6);
      const area2 = (x1 - x0) * (y2 - y0) - (x2 - x0) * (y1 - y0);
      assert.ok(area2 > 1e-9, `face ${f} is wound the wrong way round: its printed side would be the back`);
    }
  });

  test(`${name}: glue lines use the glue colour, which is not the selection colour`, () => {
    const scene = buildGuideScene(preview as Preview);
    assert.notEqual(scene.palette.glue, scene.palette.highlight);
    assert.notEqual(scene.palette.glue, scene.palette.outline);
    const want = new THREE.Color(scene.palette.glue);
    assert.ok(scene.seams.size > 0 || Object.keys(preview.tree.seams).length === 0);
    for (const mesh of scene.seams.values()) {
      assert.ok((mesh.material as THREE.MeshBasicMaterial).color.equals(want), "a seam tube is not the glue colour");
    }
    scene.highlight(new Set([preview.tree.base])); // and highlighting a piece must not disturb them
    for (const mesh of scene.seams.values()) {
      assert.ok((mesh.material as THREE.MeshBasicMaterial).color.equals(want));
    }
  });

  test(`${name}: every piece carries the outline attributes and shader`, () => {
    const scene = buildGuideScene(preview as Preview);
    let meshes = 0;
    for (const list of scene.islandMeshes.values()) {
      for (const mesh of list) {
        meshes++;
        assert.ok(mesh.geometry.getAttribute("aBary") && mesh.geometry.getAttribute("aEdge"));
        assert.equal(typeof (mesh.material as THREE.Material).onBeforeCompile, "function");
        assert.equal((mesh.material as THREE.Material).polygonOffset, false, "no depth offset any more");
      }
    }
    assert.ok(meshes > 0);
  });
}
