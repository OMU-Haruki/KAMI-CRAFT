"use client";

import { Canvas, useFrame, useThree } from "@react-three/fiber";
import { ContactShadows, OrbitControls } from "@react-three/drei";
import { useEffect, useLayoutEffect, useMemo, useRef, useState } from "react";
import * as THREE from "three";
import type { GuideStep, Preview } from "@/lib/api";
import { applyDepthRange, deskGap, easeStep, fitDistance, showObject } from "@/lib/camera";
import { buildGuideScene, partLetter, stepSeconds, type GuideScene } from "@/lib/foldscene";
import type { Dict } from "@/lib/i18n";

const PAUSE_BETWEEN_STEPS_MS = 600;
// `?capture` keeps the WebGL buffer so a script can read the picture with canvas.toDataURL()
// (the Browser pane can't screenshot live WebGL); off normally because it costs a little speed
const keepBuffer = () => typeof window !== "undefined" && new URLSearchParams(window.location.search).has("capture");
const ease = (s: number) => (s < 0.5 ? 2 * s * s : 1 - Math.pow(-2 * s + 2, 2) / 2);

type Props = {
  preview: Preview;
  text: Dict["guide"];
  hoverIsland: number | null;
  onHover: (island: number | null) => void;
  /** the piece the current step is about, so the template can light it up too */
  onStepIsland?: (island: number | null) => void;
};

function Scene({ scene, hoverIsland, onHover }: { scene: GuideScene } & Pick<Props, "hoverIsland" | "onHover">) {
  void hoverIsland;
  return (
    <primitive
      object={scene.root}
      onPointerOver={(e: { stopPropagation: () => void; object: { userData: { island?: unknown } } }) => {
        e.stopPropagation();
        const i = e.object.userData.island;
        onHover(typeof i === "number" ? i : null);
      }}
      onPointerOut={() => onHover(null)}
    />
  );
}

type OrbitLike = {
  target: THREE.Vector3;
  update: () => void;
  addEventListener: (type: string, fn: () => void) => void;
  removeEventListener: (type: string, fn: () => void) => void;
};

const FOCUS_SECONDS = 1.3; // how long the camera keeps easing toward a new step's focus

/**
 * Moves the camera so the current step's box fills the view. It keeps the viewing angle the user
 * chose (drag to look around, all the way under the model) and only changes where it looks and how
 * far away it is; the next step refocuses. Touching the controls stops the easing at once so it
 * never fights the user. Every frame it also scales the depth range with the distance and moves the
 * desk and its shadow just under the paper (hiding them when you look from below), so nothing
 * flickers at any distance or angle.
 */
function CameraRig({
  box,
  stepKey,
  scene,
  shadowRef,
}: {
  box: THREE.Box3;
  stepKey: number;
  scene: GuideScene;
  shadowRef: React.RefObject<THREE.Group | null>;
}) {
  const camera = useThree((st) => st.camera) as THREE.PerspectiveCamera;
  const size = useThree((st) => st.size);
  const controls = useThree((st) => st.controls) as unknown as OrbitLike | null;
  const goal = useRef({ target: new THREE.Vector3(), dist: 5 });
  const until = useRef(0);
  const first = useRef(true);

  useEffect(() => {
    if (!controls) return;
    const sphere = box.getBoundingSphere(new THREE.Sphere());
    goal.current.target.copy(sphere.center);
    goal.current.dist = fitDistance(sphere.radius, camera.fov, size.width / Math.max(size.height, 1));
    if (first.current) {
      // the very first view is placed at once, without a sweep
      first.current = false;
      const dir = camera.position.clone().sub(controls.target).normalize();
      controls.target.copy(goal.current.target);
      camera.position.copy(goal.current.target).addScaledVector(dir, goal.current.dist);
      controls.update();
    } else {
      until.current = performance.now() + FOCUS_SECONDS * 1000;
    }
  }, [controls, box, camera, size.width, size.height, stepKey]);

  useEffect(() => {
    if (!controls) return;
    const stop = () => (until.current = 0); // the user took over
    controls.addEventListener("start", stop);
    return () => controls.removeEventListener("start", stop);
  }, [controls]);

  useFrame((_, dt) => {
    if (!controls) return;
    const distance = camera.position.distanceTo(controls.target) || 1;
    applyDepthRange(camera, distance);
    const gap = deskGap(distance);
    const below = camera.position.y < -gap; // looking from under the table: nothing in the way
    showObject(scene.desk, !below, -gap);
    showObject(shadowRef.current, !below, -gap * 0.4);
    if (performance.now() > until.current) return;
    const k = easeStep(dt);
    const from = controls.target.clone();
    const dir = camera.position.clone().sub(from);
    const dist = dir.length() || 1;
    dir.divideScalar(dist);
    const target = from.lerp(goal.current.target, k);
    camera.position.copy(target).addScaledVector(dir, dist + (goal.current.dist - dist) * k);
    controls.target.copy(target);
    controls.update();
  });
  return null;
}

/** Outlines are measured in screen pixels, so they need to know how dense the screen is. */
function PixelRatio({ scene }: { scene: GuideScene }) {
  const dpr = useThree((st) => st.viewport.dpr);
  useEffect(() => scene.setPixelRatio(dpr), [scene, dpr]);
  return null;
}

/** One sentence telling the user what this step does. */
function caption(step: GuideStep, preview: Preview, text: Dict["guide"]): string {
  const part = step.island === null ? "" : partLetter(preview.tree.islands.find((i) => i.id === step.island)?.name ?? 0);
  switch (step.kind) {
    case "curl":
      return text.curl(part);
    case "fold":
      return text.fold(part, step.dir ?? "mixed", step.patches?.length ?? 0);
    case "attach":
      return text.attach(part, step.labels ?? []);
    case "glue":
      return text.glue(step.labels ?? []);
    case "reorient":
      return text.reorient;
    default:
      return text.done;
  }
}

export default function FoldAnimation({ preview, text, hoverIsland, onHover, onStepIsland }: Props) {
  const scene = useMemo(() => buildGuideScene(preview), [preview]);
  const steps = preview.tree.steps;
  const last = steps.length - 1;

  const shadowRef = useRef<THREE.Group>(null);
  const posRef = useRef({ step: 0, s: 0 });
  const modeRef = useRef<"all" | "one" | null>(null);
  const pauseUntil = useRef(0);
  const [pos, setPos] = useState({ step: 0, s: 0 });
  const [mode, setMode] = useState<"all" | "one" | null>(null);

  const start = (m: "all" | "one" | null) => {
    modeRef.current = m;
    setMode(m);
  };
  const jump = (step: number, s: number, m: "all" | "one" | null) => {
    posRef.current = { step, s };
    setPos({ step, s });
    start(m);
  };

  // play the steps one by one
  useEffect(() => {
    if (!mode) return;
    let raf = 0;
    let prev = performance.now();
    const tick = (now: number) => {
      const dt = Math.min((now - prev) / 1000, 0.1);
      prev = now;
      if (now >= pauseUntil.current) {
        const p = posRef.current;
        const dur = stepSeconds(steps[p.step]);
        const s = dur > 0 ? Math.min(1, p.s + dt / dur) : 1;
        posRef.current = { step: p.step, s };
        setPos({ step: p.step, s });
        if (s >= 1) {
          if (modeRef.current === "all" && p.step < last) {
            posRef.current = { step: p.step + 1, s: 0 };
            setPos({ step: p.step + 1, s: 0 });
            pauseUntil.current = now + PAUSE_BETWEEN_STEPS_MS;
          } else {
            modeRef.current = null;
            setMode(null);
            return;
          }
        }
      }
      raf = requestAnimationFrame(tick);
    };
    raf = requestAnimationFrame(tick);
    return () => cancelAnimationFrame(raf);
  }, [mode, steps, last]);

  const step = steps[pos.step];
  const stepIsland = step.island;

  useLayoutEffect(() => {
    scene.apply(pos.step, ease(pos.s));
  }, [scene, pos]);

  useLayoutEffect(() => {
    scene.highlight(new Set(hoverIsland !== null ? [hoverIsland] : stepIsland !== null ? [stepIsland] : []));
  }, [scene, hoverIsland, stepIsland]);

  useEffect(() => {
    onStepIsland?.(stepIsland);
  }, [stepIsland, onStepIsland]);

  const atEnd = pos.step === last && pos.s >= 1;
  const toggle = () => {
    if (mode) return start(null);
    if (atEnd) return jump(0, 0, "all");
    if (pos.s >= 1) return jump(pos.step + 1, 0, "all");
    start("all");
  };

  return (
    <div className="guide">
      <div className="viewer guide-view">
        <Canvas
          camera={{ position: scene.view.camera.toArray(), fov: 35, near: 0.02, far: 200 }}
          dpr={[1, 2]}
          gl={{ preserveDrawingBuffer: keepBuffer() }}
        >
          <color attach="background" args={[scene.palette.background]} />
          <hemisphereLight args={["#ffffff", "#cdbfb8", 1.15]} />
          <directionalLight position={[2, 6, 4]} intensity={1.5} />
          <directionalLight position={[-4, 3, -2]} intensity={0.5} />
          <directionalLight position={[0, -6, 0]} intensity={0.5} />
          <primitive object={scene.desk} />
          <ContactShadows
            ref={shadowRef}
            position={[scene.desk.position.x, -0.001, scene.desk.position.z]}
            scale={Math.max(scene.focus[0].getSize(new THREE.Vector3()).x, 1) * 6}
            far={3}
            blur={2.2}
            opacity={scene.palette.dark ? 0.8 : 0.45}
            resolution={512}
            frames={Infinity}
          />
          <Scene scene={scene} hoverIsland={hoverIsland} onHover={onHover} />
          <PixelRatio scene={scene} />
          <OrbitControls makeDefault target={scene.view.target.toArray()} minDistance={0.05} />
          <CameraRig box={scene.focus[pos.step]} stepKey={pos.step} scene={scene} shadowRef={shadowRef} />
        </Canvas>
      </div>

      <div className="guide-caption" aria-live="polite">
        <span className="guide-count">{text.stepOf(pos.step + 1, steps.length)}</span>
        <p>
          {step.kind === "glue" && <i className="glue-dot" style={{ background: scene.palette.glue }} aria-hidden />}
          {caption(step, preview, text)}
        </p>
      </div>

      <div className="guide-controls">
        <button type="button" className="chip" onClick={() => jump(Math.max(0, pos.step - 1), 0, "one")} disabled={pos.step === 0}>
          {text.prev}
        </button>
        <button type="button" className="primary small" onClick={toggle}>
          {mode ? text.pause : atEnd ? text.replay : text.play}
        </button>
        <button type="button" className="chip" onClick={() => jump(Math.min(last, pos.step + 1), 0, "one")} disabled={pos.step === last}>
          {text.next}
        </button>
      </div>

      <div className="guide-dots" role="tablist" aria-label={text.steps}>
        {steps.map((st, i) => (
          <button
            key={i}
            type="button"
            role="tab"
            aria-selected={i === pos.step}
            aria-label={text.stepOf(i + 1, steps.length)}
            className={`${i === pos.step ? "on" : ""} ${st.kind}`}
            onClick={() => jump(i, 0, "one")}
          />
        ))}
      </div>
    </div>
  );
}
