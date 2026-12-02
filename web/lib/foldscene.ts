import * as THREE from "three";
import { mergeGeometries } from "three/examples/jsm/utils/BufferGeometryUtils.js";
import { modelStats, pickPalette } from "./contrast.ts";
import { addEdgeAttributesFrom, applyEdgeShader, edgeWeights, type EdgeStyle } from "./edgeshader.ts";
import type { GuideStep, Preview } from "./api";
import { buildMeshes, loadTextures } from "./meshbuild.ts";

export const SCALE = 0.01; // millimetres -> scene units
const OUTLINE_PX = 1.3; // outline width of a piece, in screen pixels
const HIGHLIGHT_PX = 3.2; // ... and of the piece the current step is about
const CREASE_DEG = 3; // folds and curved strips bending more than this get a line (flat inside a piece: none)
const BACK_OUTLINE = "#12161b"; // outline on the plain white back of the paper

/** Seconds each kind of step takes to play. */
export function stepSeconds(step: GuideStep): number {
  return { fold: 1.8, curl: 1.8, attach: 2.4, glue: 1.6, reorient: 2.0, done: 0 }[step.kind];
}

export const partLetter = (n: number) => String.fromCharCode(65 + (n % 26)) + (n >= 26 ? String(Math.floor(n / 26)) : "");

/**
 * The build guide as a three.js scene: pieces lie flat on a desk, printed side up; a piece folds its
 * sides DOWN, rising so it rests on the desk instead of sinking into it; the base piece builds the
 * model standing on the desk; the other pieces are carried over one at a time.
 *
 * `apply(step, s)` poses everything at step `step`, progress `s` in [0, 1]. It mirrors
 * `evaluate_steps` in engine/kamicraft/preview3d.py, and lib/foldscene.test.ts checks the two
 * agree on fixtures written by the engine. `focus[i]` is the box the camera should frame at step i.
 */
export function buildGuideScene(preview: Preview) {
  const { model3d: model, tree } = preview;
  const textures = loadTextures(model);
  const palette = pickPalette(modelStats(model.colors, model.positions));
  const root = new THREE.Group();
  const content = new THREE.Group();
  content.scale.setScalar(SCALE);
  root.add(content);

  // flat frame (x right, y up the page, z out of the printed side) -> world desk (y up)
  const D = new THREE.Matrix4().makeRotationX(-Math.PI / 2);

  const rigs = new Map<number, THREE.Group>();
  for (const isl of tree.islands) {
    const g = new THREE.Group();
    g.matrixAutoUpdate = false;
    content.add(g);
    rigs.set(isl.id, g);
  }
  // Outline weights per sheet of paper, worked out from the finished shape: a fold between two
  // patches is a crease there (half a line from each side), an open edge is a boundary (a full line),
  // and the flat inside of a patch gets none. Triangle corners match tree.flat one to one.
  const weightsOf = new Map<number, [number, number, number]>();
  for (const isl of tree.islands) {
    const faces: number[] = [];
    tree.patches.forEach((pt) => {
      if (pt.island === isl.id) faces.push(...pt.faces);
    });
    const corners = faces.flatMap((f) => tree.final.slice(f * 9, f * 9 + 9));
    const w = edgeWeights(corners, CREASE_DEG);
    faces.forEach((f, i) => weightsOf.set(f, [w[i * 9], w[i * 9 + 1], w[i * 9 + 2]]));
  }
  const nodes: THREE.Group[] = [];
  const islandMeshes = new Map<number, THREE.Mesh[]>(tree.islands.map((i) => [i.id, []]));
  const edgeStyles: EdgeStyle[] = [];
  tree.patches.forEach((pt) => {
    const g = new THREE.Group();
    g.matrixAutoUpdate = false;
    const flat = (f: number, c: number): [number, number, number] => [
      tree.flat[f * 6 + c * 2],
      tree.flat[f * 6 + c * 2 + 1],
      0,
    ];
    for (const m of buildMeshes(model, pt.faces, flat, textures, { island: pt.island })) {
      // The outline is part of the paper's own shader, so it can never z-fight with the surface;
      // the back of the paper is plain white (like real printed paper) with a dark outline.
      const ids = m.userData.faceIds as number[];
      const w = new Float32Array(ids.length * 9);
      ids.forEach((f, i) => {
        const [w0, w1, w2] = weightsOf.get(f) ?? [1, 1, 1];
        for (let c = 0; c < 3; c++) w.set([w0, w1, w2], i * 9 + c * 3);
      });
      addEdgeAttributesFrom(m.geometry, w);
      const style = applyEdgeShader(m.material as THREE.MeshStandardMaterial, {
        color: palette.outline,
        backColor: BACK_OUTLINE,
        widthPx: OUTLINE_PX,
        paperBack: true,
      });
      m.userData.edge = style;
      edgeStyles.push(style);
      g.add(m);
      islandMeshes.get(pt.island)!.push(m);
    }
    (pt.parent === -1 ? rigs.get(pt.island)! : nodes[pt.parent]).add(g);
    nodes.push(g);
  });

  // seams drawn as thin tubes, shown while they are being glued (in the model as built)
  const tubeR = Math.max(tree.span * 0.009, 0.5);
  const seamObjs = new Map<number, THREE.Mesh>();
  for (const [label, seam] of Object.entries(tree.seams)) {
    const parts: THREE.BufferGeometry[] = [];
    const sg = seam.segments;
    for (let i = 0; i + 5 < sg.length; i += 6) {
      const a = new THREE.Vector3(sg[i], sg[i + 1], sg[i + 2]);
      const b = new THREE.Vector3(sg[i + 3], sg[i + 4], sg[i + 5]);
      const len = a.distanceTo(b);
      if (len < 1e-6) continue;
      const geo = new THREE.CylinderGeometry(tubeR, tubeR, len, 6);
      const q = new THREE.Quaternion().setFromUnitVectors(
        new THREE.Vector3(0, 1, 0),
        b.clone().sub(a).normalize(),
      );
      geo.applyMatrix4(new THREE.Matrix4().compose(a.clone().add(b).multiplyScalar(0.5), q, new THREE.Vector3(1, 1, 1)));
      parts.push(geo);
    }
    if (!parts.length) continue;
    const mesh = new THREE.Mesh(
      mergeGeometries(parts, false),
      new THREE.MeshBasicMaterial({ color: palette.glue, depthTest: false, transparent: true, opacity: 0.95 }),
    );
    mesh.matrixAutoUpdate = false;
    mesh.renderOrder = 10;
    mesh.visible = false;
    content.add(mesh);
    seamObjs.set(Number(label), mesh);
  }

  // the desk
  let minX = Infinity, maxX = -Infinity, minY = Infinity, maxY = -Infinity;
  for (let i = 0; i < tree.flat.length; i += 2) {
    minX = Math.min(minX, tree.flat[i]);
    maxX = Math.max(maxX, tree.flat[i]);
    minY = Math.min(minY, tree.flat[i + 1]);
    maxY = Math.max(maxY, tree.flat[i + 1]);
  }
  const cx = (minX + maxX) / 2;
  const cz = -(minY + maxY) / 2;
  const spanX = maxX - minX;
  const spanZ = maxY - minY;
  const radius = Math.max(spanX * 0.6, spanZ * 0.7, tree.span * 1.1);
  const desk = new THREE.Mesh(
    new THREE.PlaneGeometry((spanX + tree.span) * 1.6 * SCALE, (spanZ + tree.span) * 1.6 * SCALE),
    new THREE.MeshStandardMaterial({ color: palette.desk, roughness: 1 }),
  );
  desk.rotation.x = -Math.PI / 2;
  desk.position.set(cx * SCALE, -1.5 * SCALE, cz * SCALE); // a hair below the paper: no z-fighting

  const attachOf = new Map(tree.islands.map((i) => [i.id, i.attach]));
  const arc = tree.arc ?? tree.span * 0.35;
  const m1 = new THREE.Matrix4();
  const m2 = new THREE.Matrix4();
  const identity = new THREE.Quaternion();
  const v = new THREE.Vector3();

  const translation = (x: number, y: number, z: number) => new THREE.Matrix4().makeTranslation(x, y, z);

  /** Lowest point (mm) of the given pieces in their current pose. */
  const lowest = (ids: number[]) => {
    let low = Infinity;
    for (const id of ids) {
      for (const mesh of islandMeshes.get(id) ?? []) {
        const pos = mesh.geometry.getAttribute("position");
        for (let i = 0; i < pos.count; i++) {
          v.fromBufferAttribute(pos, i).applyMatrix4(mesh.matrixWorld);
          low = Math.min(low, v.y / SCALE);
        }
      }
    }
    return low;
  };

  /**
   * Rotation + translation that carries a folded piece to its place on the model (progress a).
   * While it is carried it starts from `rest` (the lift that kept it on the desk), eases toward
   * `liftAfter` (the model's lift once it is in place) and arcs high enough to clear the model.
   */
  const pose = (id: number, a: number, rest: number, liftAfter: number) => {
    const att = attachOf.get(id);
    if (!att) return new THREE.Matrix4();
    const q = identity.clone().slerp(new THREE.Quaternion(att.q[0], att.q[1], att.q[2], att.q[3]), a);
    const y = att.t[1] * a + (1 - a) * rest + a * liftAfter + arc * Math.sin(Math.PI * a);
    return new THREE.Matrix4().compose(new THREE.Vector3(att.t[0] * a, y, att.t[2] * a), q, new THREE.Vector3(1, 1, 1));
  };

  const apply = (stepIdx: number, s: number) => {
    // how far along is everything?
    const hinge = new Float64Array(tree.patches.length);
    const attach = new Map<number, number>(tree.islands.map((i) => [i.id, 0]));
    let c = 0;
    tree.steps.forEach((st, i) => {
      const pr = i < stepIdx ? 1 : i === stepIdx ? s : 0;
      if (st.kind === "fold" || st.kind === "curl") st.patches!.forEach((p) => (hinge[p] = pr));
      else if (st.kind === "attach") attach.set(st.island!, pr);
      else if (st.kind === "reorient") c = pr;
    });

    tree.patches.forEach((pt, i) => {
      const M = nodes[i].matrix;
      if (pt.parent === -1 || !pt.hinge) {
        M.identity();
      } else {
        const [ax, ay, bx, by] = pt.hinge;
        const axis = new THREE.Vector3(bx - ax, by - ay, 0).normalize();
        M.makeTranslation(ax, ay, 0);
        m1.makeRotationAxis(axis, (pt.angle ?? 0) * hinge[i]);
        m2.makeTranslation(-ax, -ay, 0);
        M.multiply(m1).multiply(m2);
      }
      nodes[i].matrixWorldNeedsUpdate = true;
    });

    // pieces on the model: the base and every piece already attached
    const attached = (id: number) => (attach.get(id) ?? 0) >= 1;
    const inModel = tree.islands.filter((i) => i.base || attached(i.id)).map((i) => i.id);
    const flying = tree.islands.find((i) => !i.base && (attach.get(i.id) ?? 0) > 0 && (attach.get(i.id) ?? 0) < 1);
    const loose = tree.islands.filter((i) => !i.base && !attached(i.id)).map((i) => i.id); // waiting or flying

    // measure at lift 0: the model in place, and every other piece flat on the desk as folded
    for (const isl of tree.islands) {
      const rig = rigs.get(isl.id)!;
      if (inModel.includes(isl.id)) rig.matrix.copy(pose(isl.id, 1, 0, 0)).multiply(D);
      else rig.matrix.copy(D);
    }
    content.updateMatrixWorld(true);
    // a piece that is not attached yet rests on the desk by its own lowest point
    const rest = new Map<number, number>(loose.map((id) => [id, -lowest([id])]));

    // the model rests on the desk; while a piece is carried over, the lift eases toward what the
    // model needs once that piece is in place
    let lift = -lowest(inModel);
    let liftAfter = lift;
    if (flying) {
      const a = attach.get(flying.id)!;
      rigs.get(flying.id)!.matrix.copy(pose(flying.id, 1, 0, 0)).multiply(D);
      content.updateMatrixWorld(true);
      liftAfter = -lowest([...inModel, flying.id]);
      lift = (1 - a) * lift + a * liftAfter;
    }

    let MT: THREE.Matrix4;
    if (c > 0) {
      const R = new THREE.Matrix4().makeRotationFromQuaternion(
        identity.clone().slerp(new THREE.Quaternion(...(tree.orient.q as [number, number, number, number])), c),
      );
      const [px, py, pz] = tree.orient.pivot;
      const Mrot = translation(px, py, pz).multiply(R).multiply(translation(-px, -py, -pz));
      for (const id of inModel) rigs.get(id)!.matrix.copy(Mrot).multiply(pose(id, 1, 0, 0)).multiply(D);
      content.updateMatrixWorld(true);
      MT = translation(0, -lowest(inModel), 0).multiply(Mrot); // keeps resting on the desk while turning
    } else {
      MT = translation(0, lift, 0);
    }

    for (const isl of tree.islands) {
      const rig = rigs.get(isl.id)!;
      const a = attach.get(isl.id) ?? 0;
      if (inModel.includes(isl.id)) {
        rig.matrix.copy(MT).multiply(pose(isl.id, 1, 0, 0)).multiply(D);
      } else if (a > 0) {
        rig.matrix.copy(pose(isl.id, a, rest.get(isl.id) ?? 0, liftAfter)).multiply(D);
        // swinging about the origin can dip a corner under the desk mid-flight: lift just enough
        rig.matrixWorldNeedsUpdate = true;
        content.updateMatrixWorld(true);
        const low = lowest([isl.id]);
        if (low < 0) rig.matrix.premultiply(translation(0, -low, 0));
      } else {
        rig.matrix.copy(translation(0, rest.get(isl.id) ?? 0, 0)).multiply(D);
      }
      rig.matrixWorldNeedsUpdate = true;
    }

    const step = tree.steps[stepIdx];
    for (const [label, mesh] of seamObjs) {
      mesh.visible = step?.kind === "glue" && (step.labels ?? []).includes(label);
      mesh.matrix.copy(MT);
      mesh.matrixWorldNeedsUpdate = true;
    }
    content.updateMatrixWorld(true);
  };

  /** Mark these pieces (hover, or the pieces the current step is about) with a bold outline. */
  const highlight = (islands: Set<number>) => {
    for (const [id, meshes] of islandMeshes) {
      const on = islands.has(id);
      for (const mesh of meshes) {
        const surface = mesh.material as THREE.MeshStandardMaterial;
        surface.emissive.set(on ? palette.highlight : "#000000");
        surface.emissiveIntensity = on ? 0.08 : 0;
        const style = mesh.userData.edge as EdgeStyle;
        style.setColors(on ? palette.highlight : palette.outline, on ? palette.highlight : BACK_OUTLINE);
        style.setWidth(on ? HIGHLIGHT_PX : OUTLINE_PX);
      }
    }
  };

  /** Outlines are measured in screen pixels, so they need to know how dense the screen is. */
  const setPixelRatio = (ratio: number) => {
    for (const style of edgeStyles) style.setPixelRatio(ratio);
  };

  // what the camera should frame at each step: the pieces it moves (start and end), the model they
  // land on, or the seam being glued
  const boxOf = (ids: number[]) => {
    const box = new THREE.Box3();
    for (const id of ids) {
      for (const mesh of islandMeshes.get(id) ?? []) {
        const pos = mesh.geometry.getAttribute("position");
        for (let i = 0; i < pos.count; i++) box.expandByPoint(v.fromBufferAttribute(pos, i).applyMatrix4(mesh.matrixWorld));
      }
    }
    return box;
  };
  const minFocus = tree.span * SCALE * 0.5;
  const focus: THREE.Box3[] = tree.steps.map((st, i) => {
    const attachedBy = new Set<number>([tree.base]);
    tree.steps.forEach((x, j) => {
      if (x.kind === "attach" && j <= i) attachedBy.add(x.island!);
    });
    const everyone = tree.islands.map((x) => x.id);
    let box = new THREE.Box3();
    apply(i, 0);
    if (st.kind === "fold" || st.kind === "curl") box.union(boxOf([st.island!]));
    else if (st.kind === "attach") box.union(boxOf([st.island!]));
    else if (st.kind === "reorient" || st.kind === "done") box.union(boxOf([...attachedBy]));
    apply(i, 1);
    if (st.kind === "fold" || st.kind === "curl") box.union(boxOf([st.island!]));
    else if (st.kind === "attach") box.union(boxOf([...attachedBy]));
    else if (st.kind === "reorient" || st.kind === "done") box.union(boxOf(everyone.filter((id) => attachedBy.has(id))));
    else if (st.kind === "glue") {
      for (const label of st.labels ?? []) {
        const mesh = seamObjs.get(label);
        if (mesh) box.union(new THREE.Box3().setFromObject(mesh));
      }
      box.expandByScalar(tree.span * SCALE * 0.3); // a seam is thin: show where it sits on the model
    }
    if (box.isEmpty()) box = boxOf(everyone);
    const size = box.getSize(new THREE.Vector3());
    const longest = Math.max(size.x, size.y, size.z);
    if (longest < minFocus) box.expandByScalar((minFocus - longest) / 2);
    return box;
  });

  const target = new THREE.Vector3(cx * SCALE, tree.span * 0.18 * SCALE, cz * SCALE);
  const camera = target.clone().add(new THREE.Vector3(0, radius * 1.05, radius * 1.25).multiplyScalar(SCALE));

  apply(0, 0); // start flat on the desk

  return {
    root, desk, content, apply, highlight, setPixelRatio, focus, palette, seams: seamObjs,
    steps: tree.steps, islandMeshes, view: { target, camera },
  };
}

export type GuideScene = ReturnType<typeof buildGuideScene>;
