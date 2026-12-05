"use client";

import dynamic from "next/dynamic";
import { useCallback, useEffect, useMemo, useRef, useState } from "react";
import {
  ApiError,
  API,
  type ApiSettings,
  type JobStatus,
  type ModelInfo,
  type Preview,
  type Sample,
  type SampleGroup,
  type ShapeResult,
  type Stats,
  type Warning,
  createJob,
  createModel,
  getJob,
  getPreview,
  getShape,
  listSamples,
  pdfUrl,
} from "@/lib/api";
import { faceRange, isAsIs, presetFaces, type Level } from "@/lib/difficulty";
import { dict } from "@/lib/i18n";
import { useLang } from "@/lib/lang";
import PagePreview from "./PagePreview";
import { MODEL_EXTS, extOf, type ModelSource } from "./ModelViewer";

const ModelViewer = dynamic(() => import("./ModelViewer"), { ssr: false });
const FinishedView = dynamic(() => import("./FinishedView"), { ssr: false });
const FoldAnimation = dynamic(() => import("./FoldAnimation"), { ssr: false });

const ACCEPT = [...MODEL_EXTS, ".zip", ".mtl", ".png", ".jpg", ".jpeg", ".bin", ".webp"];
const LEVELS: Exclude<Level, "custom">[] = ["easy", "normal", "hard"];

type Choice =
  | { kind: "files"; files: File[]; label: string }
  | { kind: "sample"; sample: Sample; label: string };

type Phase = "idle" | "working" | "done" | "error";
type ModelState = "idle" | "loading" | "ready" | "error";

export default function App() {
  const [lang, setLang] = useLang();
  const t = dict[lang];

  useEffect(() => {
    document.documentElement.lang = lang;
  }, [lang]);

  const [samples, setSamples] = useState<SampleGroup[]>([]);
  const [server, setServer] = useState<"ok" | "waking" | "down">("ok");
  const [choice, setChoice] = useState<Choice | null>(null);
  const [dragging, setDragging] = useState(false);
  const [model, setModel] = useState<ModelInfo | null>(null);
  const [modelState, setModelState] = useState<ModelState>("idle");

  const [heightCm, setHeightCm] = useState(15);
  const [paper, setPaper] = useState<ApiSettings["paper"]>("A4");
  const [landscape, setLandscape] = useState(false);
  const [level, setLevel] = useState<Level>("normal");
  const [customFaces, setCustomFaces] = useState(100);
  const [flap, setFlap] = useState(7);
  const [numbering, setNumbering] = useState(true);
  const [upAxis, setUpAxis] = useState<ApiSettings["up_axis"]>("auto");

  const [view, setView] = useState<"finished" | "original">("finished");
  const [shape, setShape] = useState<{ key: string; data: ShapeResult } | null>(null);

  const [phase, setPhase] = useState<Phase>("idle");
  const [stage, setStage] = useState("queued");
  const [progress, setProgress] = useState(0);
  const [errCode, setErrCode] = useState<string | null>(null);
  const [errParams, setErrParams] = useState<Record<string, unknown>>({});
  const [jobId, setJobId] = useState<string | null>(null);
  const [stats, setStats] = useState<Stats | null>(null);
  const [warnings, setWarnings] = useState<Warning[]>([]);
  const [preview, setPreview] = useState<Preview | null>(null);
  const [pageIdx, setPageIdx] = useState(0);
  const [hoverIsland, setHoverIsland] = useState<number | null>(null);
  const [guideIsland, setGuideIsland] = useState<number | null>(null);
  const cancel = useRef(false);
  const resultRef = useRef<HTMLElement>(null);
  const fileInput = useRef<HTMLInputElement>(null);

  // A free server sleeps when nobody uses it and takes about a minute to wake: say so, keep asking.
  useEffect(() => {
    let stopped = false;
    const slow = setTimeout(() => setServer("waking"), 3000);
    const load = async () => {
      for (const until = Date.now() + 180_000; !stopped; ) {
        try {
          const groups = await listSamples();
          if (stopped) return;
          clearTimeout(slow);
          setSamples(groups);
          setServer("ok");
          return;
        } catch {
          if (Date.now() > until) break;
          if (!stopped) setServer("waking");
          await new Promise((r) => setTimeout(r, 4000));
        }
      }
      if (!stopped) setServer("down");
    };
    void load();
    return () => {
      stopped = true;
      clearTimeout(slow);
      cancel.current = true;
    };
  }, []);

  // ---- difficulty -> number of faces (scales with the original model)
  const originalFaces = model?.faces ?? 0;
  const range = faceRange(originalFaces || 100);
  const maxFaces =
    level === "custom"
      ? Math.min(Math.max(customFaces, range.low), range.high)
      : originalFaces
        ? presetFaces(originalFaces, level, choice?.kind === "sample" && choice.sample.keep_faces)
        : 100;
  const asIs = originalFaces > 0 && isAsIs(originalFaces, maxFaces);

  const settings: ApiSettings = useMemo(
    () => ({
      height_mm: Math.max(1, heightCm) * 10,
      up_axis: upAxis,
      paper,
      landscape,
      max_faces: Math.max(12, maxFaces),
      flap_height_mm: flap,
      numbering,
      language: lang,
    }),
    [heightCm, upAxis, paper, landscape, maxFaces, flap, numbering, lang],
  );

  // ---- finished-shape preview: refreshed shortly after any setting changes
  const shapeKey = model ? `${model.model_id}|${JSON.stringify({ ...settings, language: "" })}` : "";
  useEffect(() => {
    if (!model) return;
    const ctrl = new AbortController();
    const timer = setTimeout(() => {
      getShape(model.model_id, settings, ctrl.signal)
        .then((data) => setShape({ key: shapeKey, data }))
        .catch((e) => {
          if (e instanceof DOMException && e.name === "AbortError") return;
          setErrCode(e instanceof ApiError ? e.code : "internal");
          setErrParams(e instanceof ApiError ? e.params : {});
          setPhase("error");
        });
    }, 300);
    return () => {
      clearTimeout(timer);
      ctrl.abort();
    };
  }, [model, settings, shapeKey]);

  const shapeBusy = !!model && shape?.key !== shapeKey;

  // ---- choosing a model
  const loadModel = useCallback(
    async (c: Choice) => {
      setChoice(c);
      setModel(null);
      setShape(null);
      setPhase("idle");
      setErrCode(null);
      setPreview(null);
      setView("finished");
      if (c.kind === "sample") {
        // a sample is already prepared on the server: nothing to upload or parse
        setHeightCm(c.sample.height_cm);
        setModel({ model_id: c.sample.model_id, name: c.sample.name[lang], faces: c.sample.faces });
        setModelState("ready");
        return;
      }
      setModelState("loading");
      try {
        const info = await createModel({ files: c.files }, lang);
        setModel(info);
        setModelState("ready");
      } catch (e) {
        setErrCode(e instanceof ApiError ? e.code : "internal");
        setErrParams(e instanceof ApiError ? e.params : {});
        setModelState("error");
        setPhase("error");
      }
    },
    [lang],
  );

  const pickFiles = useCallback(
    (list: FileList | File[]) => {
      const files = Array.from(list).filter((f) => ACCEPT.includes(extOf(f.name)));
      if (!files.length) return;
      const main = files.find((f) => [...MODEL_EXTS, ".zip"].includes(extOf(f.name))) ?? files[0];
      void loadModel({ kind: "files", files, label: main.name });
    },
    [loadModel],
  );

  const source: ModelSource | null = useMemo(() => {
    if (!choice) return null;
    if (choice.kind === "sample") return { kind: "url", url: `${API}${choice.sample.model_url}`, ext: ".glb" };
    if (!choice.files.some((f) => MODEL_EXTS.includes(extOf(f.name)))) return null; // zip: no preview
    return { kind: "files", files: choice.files };
  }, [choice]);

  const generate = async () => {
    if (!model) return;
    cancel.current = false;
    setPhase("working");
    setStage("queued");
    setProgress(0);
    setErrCode(null);
    setPreview(null);
    setStats(null);
    setPageIdx(0);
    try {
      const id = await createJob(model.model_id, settings);
      setJobId(id);
      for (let first = true; ; first = false) {
        if (!first) await new Promise((r) => setTimeout(r, 500)); // a saved result is ready at once
        if (cancel.current) return;
        const st: JobStatus = await getJob(id);
        if (st.status === "error") {
          setErrCode(st.error.code);
          setErrParams(st.error.params);
          setPhase("error");
          return;
        }
        setStage(st.stage);
        setProgress(st.progress);
        if (st.status === "done") {
          setStats(st.stats);
          setWarnings(st.warnings);
          setPreview(await getPreview(id));
          setPhase("done");
          setTimeout(() => resultRef.current?.scrollIntoView({ behavior: "smooth", block: "start" }), 50);
          return;
        }
      }
    } catch (e) {
      setErrCode(e instanceof ApiError ? e.code : "internal");
      setErrParams(e instanceof ApiError ? e.params : {});
      setPhase("error");
    }
  };

  const reset = () => {
    setChoice(null);
    setModel(null);
    setShape(null);
    setModelState("idle");
    setPhase("idle");
    setPreview(null);
    setJobId(null);
    setHeightCm(15);
  };

  const errorText = errCode
    ? (t.errors[errCode] ?? t.errors.internal) +
      (errCode === "file_too_large" && errParams.limit_mb ? ` ${t.limitMb(Number(errParams.limit_mb))}` : "")
    : "";

  const levelName = (l: Level) => ({ easy: t.easy, normal: t.normal, hard: t.hard, custom: t.custom })[l];
  const levelHint = (l: Exclude<Level, "custom">) => ({ easy: t.easyHint, normal: t.normalHint, hard: t.hardHint })[l];
  const est = shape?.data.estimate;

  return (
    <>
      <header className="hero">
        <div className="wrap hero-inner">
          <div className="hero-top">
            <div className="lang" role="group" aria-label="language">
              <button className={lang === "ja" ? "on" : ""} onClick={() => setLang("ja")}>
                日本語
              </button>
              <button className={lang === "en" ? "on" : ""} onClick={() => setLang("en")}>
                English
              </button>
            </div>
          </div>
          <div className="hero-brand">
            {/* eslint-disable-next-line @next/next/no-img-element */}
            <img className="logo-mark" src="/logo.png" alt="" width={480} height={366} />
            <div>
              <p className="hero-sub">{t.tagline}</p>
              <h1 className="hero-title" aria-label="KAMI-CRAFT">
                <span className="lw-k">K</span>
                <span className="lw-a">A</span>
                <span className="lw-m">M</span>
                <span className="lw-i">I</span>
                -CRAFT
              </h1>
              <p className="hero-catch">「{t.catch}」</p>
            </div>
          </div>
        </div>
      </header>

      <main className="wrap">
        <section className="card intro">
          <h2>{t.heroTitle}</h2>
          <p>{t.heroText}</p>
        </section>

        <div className="grid">
          <section className="card">
            <h2>{t.uploadTitle}</h2>
            {!choice ? (
              <>
                <div
                  className={`drop ${dragging ? "drag" : ""}`}
                  onDragOver={(e) => {
                    e.preventDefault();
                    setDragging(true);
                  }}
                  onDragLeave={() => setDragging(false)}
                  onDrop={(e) => {
                    e.preventDefault();
                    setDragging(false);
                    pickFiles(e.dataTransfer.files);
                  }}
                  onClick={() => fileInput.current?.click()}
                  role="button"
                  tabIndex={0}
                  onKeyDown={(e) => (e.key === "Enter" || e.key === " ") && fileInput.current?.click()}
                >
                  <div className="drop-icon" aria-hidden>
                    ⬆
                  </div>
                  <p className="drop-main">{t.dropHere}</p>
                  <p className="drop-sub">{t.orClick}</p>
                  <p className="hint">{t.formats}</p>
                  <p className="hint">{t.objHint}</p>
                  <input
                    ref={fileInput}
                    type="file"
                    multiple
                    hidden
                    accept={ACCEPT.join(",")}
                    onChange={(e) => e.target.files && pickFiles(e.target.files)}
                  />
                </div>
                {server !== "ok" && (
                  <p className="server-note" role="status">
                    {server === "waking" ? t.serverWaking : t.serverDown}
                  </p>
                )}
                {samples.length > 0 && (
                  <div className="samples">
                    <h3>{t.samples}</h3>
                    {samples.map((g) => (
                      <div className="sample-group" key={g.id}>
                        <h4>{g.name[lang]}</h4>
                        <div className="chips">
                          {g.samples.map((s) => (
                            <button
                              key={s.id}
                              className="chip"
                              onClick={() => void loadModel({ kind: "sample", sample: s, label: s.name[lang] })}
                            >
                              {s.name[lang]}
                            </button>
                          ))}
                        </div>
                      </div>
                    ))}
                  </div>
                )}
              </>
            ) : (
              <>
                <div className="chosen">
                  <span>
                    {t.selected}: <strong>{choice.kind === "sample" ? choice.sample.name[lang] : choice.label}</strong>
                  </span>
                  <button className="link" onClick={reset}>
                    {t.change}
                  </button>
                </div>
                <div className="tabs" role="tablist">
                  <button className={view === "finished" ? "on" : ""} onClick={() => setView("finished")}>
                    {t.tabFinished}
                  </button>
                  <button
                    className={view === "original" ? "on" : ""}
                    onClick={() => setView("original")}
                    disabled={!source}
                  >
                    {t.tabOriginal}
                  </button>
                </div>
                {view === "original" && source ? (
                  <ModelViewer source={source} loadingText={t.loadingModel} failedText={t.previewFailed} />
                ) : shape ? (
                  <FinishedView model={shape.data.model} busy={shapeBusy} />
                ) : (
                  <div className="viewer viewer-empty">
                    {modelState === "loading" ? t.uploading : modelState === "error" ? "" : t.loadingShape}
                  </div>
                )}
                {view === "finished" && est && (
                  <p className="estimate" aria-live="polite">
                    <strong>{t.estimate(est.pieces, est.pages)}</strong>
                    <span>
                      {" "}
                      · {asIs ? t.asIs : t.approxFaces(est.faces)}
                    </span>
                    <small className="hint">{t.estimateNote}</small>
                  </p>
                )}
                {view === "finished" &&
                  shape?.data.warnings.map((w, i) => {
                    const f = t.warn[w.code];
                    return f ? (
                      <p className="hint" key={i}>
                        {f(w as Record<string, number | boolean>)}
                      </p>
                    ) : null;
                  })}
                <p className="hint center">{t.dragHint}</p>
              </>
            )}
          </section>

          <section className="card">
            <h2>{t.settings}</h2>
            <label className="field">
              <span>
                {t.height} <b>{heightCm} {t.heightUnit}</b>
              </span>
              <input
                type="range"
                min={3}
                max={60}
                step={1}
                value={heightCm}
                onChange={(e) => setHeightCm(Number(e.target.value))}
              />
            </label>
            <label className="field">
              <span>{t.paper}</span>
              <select value={paper} onChange={(e) => setPaper(e.target.value as ApiSettings["paper"])}>
                <option>A4</option>
                <option>A3</option>
                <option>B5</option>
                <option>Letter</option>
              </select>
            </label>
            <label className="check">
              <input type="checkbox" checked={landscape} onChange={(e) => setLandscape(e.target.checked)} />
              {t.landscape}
            </label>

            <div className="field">
              <span>
                {t.difficulty}
                {model && (
                  <b>{asIs ? t.asIs : t.approxFaces(maxFaces)}</b>
                )}
              </span>
              <div className="segmented" role="radiogroup" aria-label={t.difficulty}>
                {([...LEVELS, "custom"] as Level[]).map((l) => (
                  <button
                    key={l}
                    type="button"
                    role="radio"
                    aria-checked={level === l}
                    className={level === l ? "on" : ""}
                    onClick={() => {
                      if (l === "custom") setCustomFaces(Math.min(Math.max(maxFaces, range.low), range.high));
                      setLevel(l);
                    }}
                  >
                    {levelName(l)}
                  </button>
                ))}
              </div>
              {level !== "custom" && <small className="hint">{levelHint(level)}</small>}
              {level === "custom" && (
                <div className="custom-faces">
                  <label>
                    <small>
                      {t.customFaces} ({range.low}–{range.high})
                    </small>
                    <input
                      type="range"
                      min={range.low}
                      max={range.high}
                      value={Math.min(Math.max(customFaces, range.low), range.high)}
                      disabled={range.low >= range.high}
                      onChange={(e) => setCustomFaces(Number(e.target.value))}
                    />
                  </label>
                  <input
                    type="number"
                    min={range.low}
                    max={range.high}
                    value={customFaces}
                    disabled={range.low >= range.high}
                    onChange={(e) => setCustomFaces(Number(e.target.value))}
                    aria-label={t.customFaces}
                  />
                </div>
              )}
            </div>

            <details className="adv">
              <summary>{t.advanced}</summary>
              <label className="field">
                <span>
                  {t.flap} <b>{flap} mm</b>
                </span>
                <input type="range" min={4} max={14} step={1} value={flap} onChange={(e) => setFlap(Number(e.target.value))} />
              </label>
              <label className="check">
                <input type="checkbox" checked={numbering} onChange={(e) => setNumbering(e.target.checked)} />
                {t.numbering}
              </label>
              <label className="field">
                <span>{t.upAxis}</span>
                <select value={upAxis} onChange={(e) => setUpAxis(e.target.value as ApiSettings["up_axis"])}>
                  <option value="auto">{t.upAuto}</option>
                  <option value="y">Y</option>
                  <option value="z">Z</option>
                  <option value="x">X</option>
                </select>
              </label>
            </details>

            <button className="primary" disabled={!model || phase === "working"} onClick={generate}>
              {phase === "working" ? t.generating : t.generate}
            </button>

            {phase === "working" && (
              <div className="progress" aria-live="polite">
                <div className="bar">
                  <div style={{ width: `${Math.round(progress * 100)}%` }} />
                </div>
                <p>{t.stage[stage] ?? stage}</p>
              </div>
            )}
            {phase === "error" && (
              <p className="error" role="alert">
                {errorText}
              </p>
            )}
          </section>
        </div>

        {phase === "done" && stats && preview && jobId && (
          <section className="card result" ref={resultRef}>
            <h2>{t.resultTitle}</h2>
            <dl className="stats">
              <div>
                <dt>{t.pieces}</dt>
                <dd>{stats.pieces}</dd>
              </div>
              <div>
                <dt>{t.pages}</dt>
                <dd>{stats.pages}</dd>
              </div>
              <div>
                <dt>{t.glue}</dt>
                <dd>{stats.glue_edges}</dd>
              </div>
              <div>
                <dt>{t.size}</dt>
                <dd>{stats.size_mm.map((v) => Math.round(v / 10)).join("×")} cm</dd>
              </div>
            </dl>
            <div className="downloads">
              <a className="primary" href={pdfUrl(jobId, "color")}>
                {t.downloadColor}
              </a>
              <a className="secondary" href={pdfUrl(jobId, "lineart")}>
                {t.downloadLine}
              </a>
            </div>
            <p className="hint">{t.printNote}</p>
            {stats.search && stats.search.candidates > 1 && (
              <p className="hint">{t.compared(stats.search.candidates)}</p>
            )}

            {warnings.length > 0 && (
              <div className="notes">
                <h3>{t.warnings}</h3>
                <ul>
                  {warnings.map((w, i) => {
                    const f = t.warn[w.code];
                    return <li key={i}>{f ? f(w as Record<string, number | boolean>) : w.code}</li>;
                  })}
                </ul>
              </div>
            )}

            <h3>{t.foldTitle}</h3>
            <FoldAnimation
              preview={preview}
              text={t.guide}
              hoverIsland={hoverIsland}
              onHover={setHoverIsland}
              onStepIsland={setGuideIsland}
            />
            <p className="hint">{t.foldHint}</p>

            <h3>{t.previewTitle}</h3>
            <div className="legend">
              <span><i className="l-cut" />{t.legendCut}</span>
              <span><i className="l-mountain" />{t.legendMountain}</span>
              <span><i className="l-valley" />{t.legendValley}</span>
              <span><i className="l-soft" />{t.legendSoft}</span>
            </div>
            <div className="tabs">
              {preview.pages.map((_, i) => (
                <button key={i} className={i === pageIdx ? "on" : ""} onClick={() => setPageIdx(i)}>
                  {t.pageOf(i + 1, preview.pages.length)}
                </button>
              ))}
            </div>
            <div className="page-wrap">
              <PagePreview
                preview={preview}
                index={pageIdx}
                hoverIsland={hoverIsland ?? guideIsland}
                onHover={setHoverIsland}
              />
            </div>
            <button className="link" onClick={reset}>
              {t.again}
            </button>
          </section>
        )}

        <p className="privacy">{t.privacy}</p>
      </main>
      <footer className="footer">
        KAMI-CRAFT · {t.footer}
      </footer>
    </>
  );
}
