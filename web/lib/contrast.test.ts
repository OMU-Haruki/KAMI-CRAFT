import assert from "node:assert/strict";
import { test } from "node:test";
import * as THREE from "three";
import { deskGap, depthRange, fitDistance } from "./camera.ts";
import { contrast, hexLuminance, hexRgb, hueSat, luminance, modelStats, pickPalette } from "./contrast.ts";

/** A model of one flat colour: two triangles of the same size. */
const plain = (r: number, g: number, b: number) =>
  modelStats([r, g, b, r, g, b], [0, 0, 0, 1, 0, 0, 0, 1, 0, 0, 0, 0, 1, 0, 0, 0, 1, 0]);

test("a white or light model gets a dark desk, a black or dark one a light desk", () => {
  assert.ok(hexLuminance(pickPalette(plain(255, 255, 255)).desk) < 0.2);
  assert.ok(hexLuminance(pickPalette(plain(235, 235, 235)).desk) < 0.2);
  assert.ok(hexLuminance(pickPalette(plain(10, 10, 10)).desk) > 0.5);
  assert.ok(hexLuminance(pickPalette(plain(30, 40, 90)).desk) > 0.5);
});

test("grey models, the hard case, stand out from the desk", () => {
  for (const g of [60, 100, 128, 160, 200]) {
    const stats = plain(g, g, g);
    const pal = pickPalette(stats);
    const ratio = contrast(hexLuminance(pal.desk), luminance(g, g, g));
    assert.ok(ratio >= 3, `grey ${g}: desk ${pal.desk} only reaches contrast ${ratio.toFixed(2)}`);
  }
});

test("saturated model colours also read clearly against their desk", () => {
  const colours = [[224, 80, 74], [106, 168, 247], [240, 205, 70], [112, 196, 98], [120, 60, 160]];
  for (const [r, g, b] of colours) {
    const pal = pickPalette(plain(r, g, b));
    assert.ok(contrast(hexLuminance(pal.desk), luminance(r, g, b)) >= 3, `rgb(${r},${g},${b})`);
  }
});

test("the highlight is not the colour of the model it marks", () => {
  for (const [r, g, b] of [[224, 80, 74], [112, 196, 98], [106, 168, 247], [255, 138, 0]]) {
    const stats = plain(r, g, b);
    const pal = pickPalette(stats);
    const rgb = pal.highlight;
    const n = parseInt(rgb.slice(1), 16);
    const hl = hueSat((n >> 16) & 255, (n >> 8) & 255, n & 255);
    const gap = Math.abs(hl.h - stats.hue) % 360;
    assert.ok(Math.min(gap, 360 - gap) >= 60, `highlight ${rgb} vs model hue ${stats.hue.toFixed(0)}`);
  }
});

test("outlines read against the model's own surface", () => {
  for (const g of [20, 128, 240]) {
    const pal = pickPalette(plain(g, g, g));
    assert.ok(contrast(hexLuminance(pal.outline), luminance(g, g, g)) >= 4, `grey ${g}: ${pal.outline}`);
  }
});

test("a large grey wall outweighs a tiny red flap (colours are area weighted)", () => {
  // one big grey triangle (area 50) and one tiny red one (area 0.5)
  const stats = modelStats(
    [128, 128, 128, 224, 80, 74],
    [0, 0, 0, 10, 0, 0, 0, 10, 0, 0, 0, 0, 1, 0, 0, 0, 1, 0],
  );
  assert.ok(stats.sat < 0.1);
  assert.ok(Math.abs(stats.mid - luminance(128, 128, 128)) < 1e-6);
});

test("fitDistance frames a box in portrait, square and landscape panes", () => {
  const box = new THREE.Box3(new THREE.Vector3(-30, 0, -20), new THREE.Vector3(30, 50, 20));
  const center = box.getCenter(new THREE.Vector3());
  const radius = box.getSize(new THREE.Vector3()).length() / 2;
  for (const aspect of [0.55, 0.8, 1, 1.8]) {
    const cam = new THREE.PerspectiveCamera(35, aspect, 0.1, 1000);
    cam.position.copy(center).add(new THREE.Vector3(0, 0, fitDistance(radius, 35, aspect)));
    cam.lookAt(center);
    cam.updateMatrixWorld();
    cam.updateProjectionMatrix();
    const v = new THREE.Vector3();
    for (const x of [box.min.x, box.max.x]) {
      for (const y of [box.min.y, box.max.y]) {
        for (const z of [box.min.z, box.max.z]) {
          v.set(x, y, z).project(cam);
          assert.ok(Math.abs(v.x) <= 1 && Math.abs(v.y) <= 1, `aspect ${aspect}: corner leaves the view`);
        }
      }
    }
  }
});

const hueOf = (hex: string) => hueSat(...hexRgb(hex)).h;
const gapBetween = (a: number, b: number) => {
  const d = Math.abs(a - b) % 360;
  return Math.min(d, 360 - d);
};

test("the glue colour is clearly not the selection colour, for any model", () => {
  const models: [string, number, number, number][] = [
    ["grey 20", 20, 20, 20], ["grey 128", 128, 128, 128], ["grey 240", 240, 240, 240],
    ["red", 224, 80, 74], ["green", 112, 196, 98], ["blue", 106, 168, 247],
    ["yellow", 240, 205, 70], ["orange", 255, 138, 0], ["black", 0, 0, 0], ["white", 255, 255, 255],
  ];
  for (const [name, r, g, b] of models) {
    const stats = plain(r, g, b);
    const pal = pickPalette(stats);
    assert.notEqual(pal.glue, pal.highlight, name);
    assert.ok(gapBetween(hueOf(pal.glue), hueOf(pal.highlight)) >= 90, `${name}: glue ${pal.glue} vs highlight ${pal.highlight}`);
    assert.ok(contrast(hexLuminance(pal.glue), hexLuminance(pal.desk)) >= 3, `${name}: glue ${pal.glue} on desk ${pal.desk}`);
    if (stats.sat > 0.3) {
      assert.ok(gapBetween(hueOf(pal.glue), stats.hue) >= 40, `${name}: glue ${pal.glue} is the model's own hue ${stats.hue.toFixed(0)}`);
    }
  }
});

test("a red, yellow and blue model (the truncated cone) gets a glue colour apart from its highlight", () => {
  // three equal triangles, one of each colour
  const stats = modelStats(
    [224, 80, 74, 240, 205, 70, 106, 168, 247],
    [0, 0, 0, 1, 0, 0, 0, 1, 0, 0, 0, 0, 1, 0, 0, 0, 1, 0, 0, 0, 0, 1, 0, 0, 0, 1, 0],
  );
  const pal = pickPalette(stats);
  assert.ok(gapBetween(hueOf(pal.glue), hueOf(pal.highlight)) >= 90, `${pal.glue} vs ${pal.highlight}`);
});

test("the depth range follows the camera and the desk gap stays far above its resolution", () => {
  for (const d of [0.05, 0.5, 5, 50]) {
    const { near, far } = depthRange(d);
    assert.ok(near < d && far > d * 10, `distance ${d}`);
    // depth buffer resolution (24 bit) at the camera's distance
    const resolution = (d * d) / (near * 2 ** 24);
    assert.ok(deskGap(d) >= 100 * resolution, `distance ${d}: gap ${deskGap(d)} vs resolution ${resolution}`);
  }
});
