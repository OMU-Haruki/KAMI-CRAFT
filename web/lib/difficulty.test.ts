import { readFileSync } from "node:fs";
import assert from "node:assert/strict";
import { test } from "node:test";
import { faceRange, isAsIs, presetFaces } from "./difficulty.ts";

test("presets follow the original face count on a log scale", () => {
  assert.equal(presetFaces(500, "hard"), 500);
  assert.equal(presetFaces(500, "easy"), 61);
  assert.equal(presetFaces(500, "normal"), 162);
  assert.equal(presetFaces(5000, "hard"), 2000); // engine limit
});

test("levels are ordered and never exceed the model or the engine limit", () => {
  for (const n of [12, 20, 100, 500, 5000, 100000]) {
    const e = presetFaces(n, "easy");
    const m = presetFaces(n, "normal");
    const h = presetFaces(n, "hard");
    assert.ok(e <= m && m <= h, `ordered for ${n}`);
    assert.ok(h <= Math.max(12, Math.min(n, 2000)), `bounded for ${n}`);
  }
});

test("a small model is kept as it is at every level", () => {
  for (const level of ["easy", "normal", "hard"] as const) {
    assert.equal(presetFaces(20, level), 20);
    assert.ok(isAsIs(20, presetFaces(20, level)));
  }
  assert.ok(!isAsIs(500, presetFaces(500, "easy")));
});

test("the custom range stays inside the engine limits", () => {
  assert.deepEqual(faceRange(8), { low: 12, high: 12 });
  assert.deepEqual(faceRange(100000), { low: 30, high: 2000 });
});

test("presets equal the numbers the server prepares results for", () => {
  const raw = readFileSync(new URL("./fixtures/presets.json", import.meta.url), "utf-8");
  const table = JSON.parse(raw) as Record<string, Record<"easy" | "normal" | "hard", number>>;
  for (const [n, levels] of Object.entries(table)) {
    for (const level of ["easy", "normal", "hard"] as const) {
      // the website never asks the engine for fewer than 12 faces
      assert.equal(Math.max(12, presetFaces(Number(n), level)), levels[level], `${level} for ${n} faces`);
    }
  }
});

test("a model that must stay whole is the same at every level", () => {
  for (const level of ["easy", "normal", "hard"] as const) {
    assert.equal(presetFaces(116, level, true), 116);
    assert.equal(presetFaces(5000, level, true), 2000);
  }
});
