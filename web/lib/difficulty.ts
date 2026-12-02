/** Difficulty levels. Face counts scale with the original model, so the same words mean
 *  the same thing for a 20-face block and a 50,000-face scan. */

export type Level = "easy" | "normal" | "hard" | "custom";

export const ENGINE_MIN_FACES = 12;
export const ENGINE_MAX_FACES = 2000;

/** Where each level sits on the log scale between `low` and `high` (0 = low, 1 = high). */
const POSITION = { easy: 0.25, normal: 0.6, hard: 1 } as const;

export function faceRange(originalFaces: number): { low: number; high: number } {
  const n = Math.max(1, Math.round(originalFaces));
  return {
    low: Math.max(ENGINE_MIN_FACES, Math.min(n, 30)),
    high: Math.max(ENGINE_MIN_FACES, Math.min(n, ENGINE_MAX_FACES)),
  };
}

/** `keepAll`: a model that must stay whole (built by hand, with printed pictures) is the same at every level. */
export function presetFaces(originalFaces: number, level: Exclude<Level, "custom">, keepAll = false): number {
  const { low, high } = faceRange(originalFaces);
  if (keepAll) return high;
  return Math.round(low * Math.pow(high / low, POSITION[level]));
}

/** True when this many faces keeps the model as it is (nothing is removed). */
export function isAsIs(originalFaces: number, faces: number): boolean {
  return faces >= originalFaces;
}
