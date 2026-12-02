import assert from "node:assert/strict";
import { test } from "node:test";
import { baryCoords, edgeWeights } from "./edgeshader.ts";

// two triangles of a square, sharing the diagonal (0,0)-(1,1)
const flatQuad = [0, 0, 0, 1, 0, 0, 1, 1, 0, /**/ 0, 0, 0, 1, 1, 0, 0, 1, 0];
// the same two triangles, the second one folded up 90 degrees about that diagonal
const foldedQuad = [0, 0, 0, 1, 0, 0, 1, 1, 0, /**/ 0, 0, 0, 1, 1, 0, 0.5, 0.5, 1];

/** weights[tri][edge], where edge i is the one opposite corner i */
const weights = (p: number[], crease: number) => {
  const w = edgeWeights(p, crease);
  return [0, 1].map((t) => [w[t * 9], w[t * 9 + 1], w[t * 9 + 2]]);
};

test("a flat piece is outlined all round but not across its inside", () => {
  const w = weights(flatQuad, 20);
  // triangle 0: corners (0,0) (1,0) (1,1). The edge opposite corner 1 is the shared diagonal.
  assert.deepEqual(w[0], [1, 0, 1]);
  // triangle 1: corners (0,0) (1,1) (0,1). The edge opposite corner 2 is the shared diagonal.
  assert.deepEqual(w[1], [1, 1, 0]);
});

test("a crease sharper than the limit gets half a line from each side", () => {
  const w = weights(foldedQuad, 20);
  assert.equal(w[0][1], 0.5);
  assert.equal(w[1][2], 0.5);
});

test("a crease gentler than the limit is left alone", () => {
  const w = weights(foldedQuad, 100);
  assert.equal(w[0][1], 0);
  assert.equal(w[1][2], 0);
});

test("a lone triangle is outlined on all three edges", () => {
  assert.deepEqual(Array.from(edgeWeights([0, 0, 0, 1, 0, 0, 0, 1, 0], 20).slice(0, 3)), [1, 1, 1]);
});

test("the weights are the same at all three corners of a triangle", () => {
  const w = edgeWeights(flatQuad, 20);
  for (let t = 0; t < 2; t++) {
    for (let c = 1; c < 3; c++) {
      assert.deepEqual(Array.from(w.slice(t * 9 + c * 3, t * 9 + c * 3 + 3)), Array.from(w.slice(t * 9, t * 9 + 3)));
    }
  }
});

test("barycentric coordinates run (1,0,0) (0,1,0) (0,0,1) per triangle", () => {
  assert.deepEqual(Array.from(baryCoords(2)), [1, 0, 0, 0, 1, 0, 0, 0, 1, 1, 0, 0, 0, 1, 0, 0, 0, 1]);
});
