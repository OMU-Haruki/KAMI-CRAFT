export const API = (process.env.NEXT_PUBLIC_API_URL ?? "http://localhost:8000").replace(/\/+$/, "");

export type ApiSettings = {
  height_mm: number;
  up_axis: "auto" | "x" | "y" | "z";
  paper: "A4" | "A3" | "B5" | "Letter";
  landscape: boolean;
  max_faces: number;
  flap_height_mm: number;
  numbering: boolean;
  language: "ja" | "en";
  search_seconds?: number;
};

export type Sample = {
  id: string;
  name: { ja: string; en: string };
  model_url: string;
  model_id: string; // "sample-<id>": a prepared model the server already holds
  faces: number;
  height_cm: number; // the finished height this sample starts at
  keep_faces: boolean; // the same at every difficulty: faces are never taken away
};

export type SampleGroup = { id: string; name: { ja: string; en: string }; samples: Sample[] };

export type Warning = { code: string } & Record<string, number | boolean | string>;

export type Stats = {
  pieces: number;
  pages: number;
  faces: number;
  input_faces: number;
  glue_edges: number;
  size_mm: [number, number, number];
  paper: string;
  search?: { candidates: number; seconds: number };
};

export type JobStatus =
  | { status: "queued" | "running"; stage: string; progress: number }
  | { status: "done"; stage: string; progress: number; stats: Stats; warnings: Warning[]; name: string }
  | { status: "error"; error: { code: string; params: Record<string, unknown> } };

/** The finished shape, one flat color (or texture) per triangle. Millimetres, Y up. */
export type Model3D = {
  positions: number[]; // faces * 3 corners * xyz
  colors: number[]; // faces * rgb (0..255)
  tex: number[]; // per face: texture index or -1
  uv: number[]; // faces * 3 corners * uv (empty when untextured)
  textures: string[]; // data URLs
  faces: number;
  size: [number, number, number];
};

export type FoldPatch = {
  id: number;
  parent: number; // index into patches, -1 for the root of a piece
  island: number;
  faces: number[];
  hinge?: [number, number, number, number]; // ax, ay, bx, by in the flat desk layout
  angle?: number; // radians, positive = mountain fold (folds down)
  soft: boolean; // a gentle bend of a curved surface
  level: number; // number of hard folds between this patch and its root
};

export type GuideStep = {
  kind: "fold" | "curl" | "attach" | "glue" | "reorient" | "done";
  island: number | null;
  patches?: number[]; // indices into FoldTree.patches that move in this step
  labels?: number[]; // seam numbers (attach / glue)
  dir?: "mountain" | "valley" | "mixed";
};

export type FoldTree = {
  patches: FoldPatch[];
  flat: number[]; // faces * 3 corners * xy, pieces laid out on the desk
  final: number[]; // faces * 3 corners * xyz, the finished model (Y up, standing on 0)
  face_island: number[];
  islands: { id: number; name: number; base: boolean; attach: { q: number[]; t: number[] } | null }[];
  base: number;
  orient: { q: number[]; pivot: number[]; turn: number };
  steps: GuideStep[];
  seams: Record<string, { islands: [number, number]; segments: number[] }>;
  span: number;
  arc?: number; // how high (mm) a piece lifts while it is carried over the model
  residual: number;
};

export type Estimate = {
  pieces: number;
  pages: number;
  glue_edges: number;
  faces: number;
  missing_flaps: number;
};

export type ShapeResult = {
  model: Model3D;
  estimate: Estimate;
  warnings: Warning[];
  input_faces: number;
};

export type ModelInfo = { model_id: string; name: string; faces: number };

export type Preview = {
  model3d: Model3D;
  tree: FoldTree;
  pages: {
    w: number;
    h: number;
    faces: { f: number; i: number; p: number[][]; c: string }[];
    flaps: number[][][];
    lines: { k: "cut" | "mountain" | "valley" | "soft"; a: number[]; b: number[] }[];
    labels: { t: string; x: number; y: number }[];
    parts: { t: string; x: number; y: number }[];
    header: number;
  }[];
  stats: Stats;
};

export class ApiError extends Error {
  constructor(public code: string, public params: Record<string, unknown> = {}) {
    super(code);
  }
}

async function fail(res: Response): Promise<never> {
  let code = "internal";
  let params: Record<string, unknown> = {};
  try {
    const body = await res.json();
    const d = body?.detail;
    if (d && typeof d === "object" && typeof d.code === "string") {
      code = d.code;
      params = d;
    } else if (res.status === 413) code = "file_too_large";
    else if (res.status === 415) code = "unsupported_format";
  } catch {
    /* keep default */
  }
  throw new ApiError(code, params);
}

async function call(input: string, init?: RequestInit): Promise<Response> {
  try {
    const res = await fetch(`${API}${input}`, init);
    if (!res.ok) await fail(res);
    return res;
  } catch (e) {
    if (e instanceof ApiError) throw e;
    if (e instanceof DOMException && e.name === "AbortError") throw e;
    throw new ApiError("network");
  }
}

export async function listSamples(): Promise<SampleGroup[]> {
  return (await call("/api/samples")).json();
}

/** Upload once; the server parses and caches the model so shapes can be previewed quickly. */
export async function createModel(
  source: { files: File[] } | { sample: string },
  language: string,
): Promise<ModelInfo> {
  const form = new FormData();
  form.append("language", language);
  if ("sample" in source) form.append("sample", source.sample);
  else source.files.forEach((f) => form.append("files", f, f.name));
  return (await call("/api/models", { method: "POST", body: form })).json();
}

export async function getShape(
  modelId: string,
  settings: ApiSettings,
  signal?: AbortSignal,
): Promise<ShapeResult> {
  const res = await call(`/api/models/${modelId}/shape`, {
    method: "POST",
    headers: { "Content-Type": "application/json" },
    body: JSON.stringify(settings),
    signal,
  });
  return res.json();
}

export async function createJob(modelId: string, settings: ApiSettings): Promise<string> {
  const form = new FormData();
  form.append("settings", JSON.stringify(settings));
  form.append("model_id", modelId);
  const res = await call("/api/jobs", { method: "POST", body: form });
  return (await res.json()).job_id as string;
}

export async function getJob(id: string): Promise<JobStatus> {
  return (await call(`/api/jobs/${id}`)).json();
}

export async function getPreview(id: string): Promise<Preview> {
  return (await call(`/api/jobs/${id}/preview`)).json();
}

export const pdfUrl = (id: string, variant: "color" | "lineart") =>
  `${API}/api/jobs/${id}/pdf?variant=${variant}`;
