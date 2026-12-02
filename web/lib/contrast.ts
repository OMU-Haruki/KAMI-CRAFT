/**
 * Colours that stay readable whatever the model looks like: the desk (and its backdrop), the
 * outline of each piece, and the highlight for the current step are all chosen from the model's own
 * colours by contrast, so a grey model is not lost on a grey desk and a red piece is not
 * "highlighted" in red.
 */

export type Palette = {
  desk: string;
  background: string;
  outline: string;
  /** the piece the current step is about */
  highlight: string;
  /** the seam being glued: always a clearly different colour from the highlight */
  glue: string;
  /** true when the desk is dark (so the outline is light) */
  dark: boolean;
};

export type ModelStats = {
  /** luminance of the 10th / 50th / 90th percentile of the surface (area weighted), 0..1 */
  lo: number;
  mid: number;
  hi: number;
  /** average hue in degrees and how colourful the model is (0 = grey, 1 = vivid) */
  hue: number;
  sat: number;
};

const lin = (c: number) => {
  const v = c / 255;
  return v <= 0.04045 ? v / 12.92 : Math.pow((v + 0.055) / 1.055, 2.4);
};

/** WCAG relative luminance of an sRGB colour (0..255 channels). */
export const luminance = (r: number, g: number, b: number) => 0.2126 * lin(r) + 0.7152 * lin(g) + 0.0722 * lin(b);

/** WCAG contrast ratio between two luminances (1 = identical, 21 = black on white). */
export const contrast = (a: number, b: number) => (Math.max(a, b) + 0.05) / (Math.min(a, b) + 0.05);

export function hexRgb(hex: string): [number, number, number] {
  const n = parseInt(hex.slice(1), 16);
  return [(n >> 16) & 255, (n >> 8) & 255, n & 255];
}
export const hexLuminance = (hex: string) => luminance(...hexRgb(hex));

function mixHex(a: string, b: string, t: number): string {
  const x = hexRgb(a);
  const y = hexRgb(b);
  const c = x.map((v, i) => Math.round(v + (y[i] - v) * t));
  return "#" + c.map((v) => v.toString(16).padStart(2, "0")).join("");
}

/** Hue (degrees) and saturation (0..1) of an sRGB colour. */
export function hueSat(r: number, g: number, b: number): { h: number; s: number } {
  const max = Math.max(r, g, b);
  const min = Math.min(r, g, b);
  const d = max - min;
  if (d === 0) return { h: 0, s: 0 };
  let h = max === r ? ((g - b) / d) % 6 : max === g ? (b - r) / d + 2 : (r - g) / d + 4;
  h = (h * 60 + 360) % 360;
  return { h, s: d / max };
}

const hueGap = (a: number, b: number) => {
  const d = Math.abs(a - b) % 360;
  return d > 180 ? 360 - d : d;
};

/**
 * Luminance spread and average colour of a model, weighting every face by its area so a tiny
 * red flap does not outvote a large grey wall. `colors` is faces*3 (0..255); `positions` is
 * faces*9 (the corners), used only for the areas.
 */
export function modelStats(colors: ArrayLike<number>, positions: ArrayLike<number>): ModelStats {
  const faces = Math.floor(colors.length / 3);
  const items: { l: number; w: number }[] = [];
  let sx = 0;
  let sy = 0;
  let sat = 0;
  let total = 0;
  for (let f = 0; f < faces; f++) {
    const o = f * 9;
    const ax = positions[o + 3] - positions[o];
    const ay = positions[o + 4] - positions[o + 1];
    const az = positions[o + 5] - positions[o + 2];
    const bx = positions[o + 6] - positions[o];
    const by = positions[o + 7] - positions[o + 1];
    const bz = positions[o + 8] - positions[o + 2];
    const w = 0.5 * Math.hypot(ay * bz - az * by, az * bx - ax * bz, ax * by - ay * bx) || 1e-9;
    const [r, g, b] = [colors[f * 3], colors[f * 3 + 1], colors[f * 3 + 2]];
    items.push({ l: luminance(r, g, b), w });
    const { h, s } = hueSat(r, g, b);
    sx += Math.cos((h * Math.PI) / 180) * s * w;
    sy += Math.sin((h * Math.PI) / 180) * s * w;
    sat += s * w;
    total += w;
  }
  if (!items.length) return { lo: 0.2, mid: 0.2, hi: 0.2, hue: 0, sat: 0 };
  items.sort((a, b) => a.l - b.l);
  const at = (q: number) => {
    let acc = 0;
    for (const it of items) {
      acc += it.w;
      if (acc >= q * total) return it.l;
    }
    return items[items.length - 1].l;
  };
  return {
    lo: at(0.1),
    mid: at(0.5),
    hi: at(0.9),
    hue: ((Math.atan2(sy, sx) * 180) / Math.PI + 360) % 360,
    sat: sat / total,
  };
}

const DESKS = ["#f7f2ec", "#cfd8e0", "#3a4550", "#1b2230"];
const OUTLINES = ["#12161b", "#ffffff"];
const HIGHLIGHTS: { color: string; hue: number }[] = [
  { color: "#00d8ff", hue: 190 },
  { color: "#ff8a00", hue: 32 },
  { color: "#ff2d95", hue: 330 },
  { color: "#9dff00", hue: 85 },
  { color: "#ffe600", hue: 55 },
  // darker choices, for models that sit on a light desk (bright colours vanish there)
  { color: "#0b5fff", hue: 222 },
  { color: "#c2185b", hue: 340 },
  { color: "#e65100", hue: 21 },
  { color: "#00796b", hue: 174 },
  { color: "#6a1b9a", hue: 282 },
];

/** Pick the desk, outline and highlight colours for a model. */
export function pickPalette(stats: ModelStats): Palette {
  const worst = (l: number) => Math.min(contrast(l, stats.lo), contrast(l, stats.hi));
  const desk = DESKS.reduce((best, d) => (worst(hexLuminance(d)) > worst(hexLuminance(best)) ? d : best));
  const deskL = hexLuminance(desk);
  const dark = deskL < 0.25;
  // An outline shows folds and the edges between pieces, so it must read against the model's own
  // surface; the desk was already chosen to contrast with the model, so silhouettes read anyway.
  const outline = OUTLINES.reduce((best, c) => {
    const score = (x: string) =>
      Math.min(contrast(hexLuminance(x), stats.mid), 6) * 10 + contrast(hexLuminance(x), deskL) * 0.1;
    return score(c) > score(best) ? c : best;
  });
  // a highlight must differ in brightness AND (for coloured models) in hue
  const score = (h: { color: string; hue: number }) => {
    const l = hexLuminance(h.color);
    const bright = Math.min(contrast(l, deskL), contrast(l, stats.lo), contrast(l, stats.hi), 4.5);
    return bright + 3 * stats.sat * Math.min(1, hueGap(h.hue, stats.hue) / 90);
  };
  // both colours must read against the desk first; brightness against the model and hue decide the rest
  const readable = HIGHLIGHTS.filter((h) => contrast(hexLuminance(h.color), deskL) >= 3);
  const candidates = readable.length ? readable : HIGHLIGHTS;
  const best = candidates.reduce((acc, h) => (score(h) > score(acc) ? h : acc));
  // the glue lines must not be mistaken for the selection outline: another hue, at least 90 degrees off
  const apart = (list: typeof HIGHLIGHTS) => list.filter((h) => hueGap(h.hue, best.hue) >= 90);
  const pool = apart(candidates).length ? apart(candidates) : apart(HIGHLIGHTS);
  const glue = pool.length ? pool.reduce((acc, h) => (score(h) > score(acc) ? h : acc)).color : "#ffffff";
  const highlight = best.color;
  return { desk, background: mixHex(desk, dark ? "#ffffff" : "#000000", 0.12), outline, highlight, glue, dark };
}
