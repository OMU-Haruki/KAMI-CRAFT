# KAMI-CRAFT

3D model -> full-color papercraft PDF. Japanese-first website. See PLAN.md (design) and README.md (usage).

## Constraints (decided by the user)
- Demo project: **zero cost**, no paid services, no database/queue, **no login/accounts**.
- Japanese first (`web/lib/i18n.ts` has ja + en; PDF strings in `engine/kamicraft/render.py`).
- Difficulty: かんたん / ふつう / むずかしい + カスタム (decided). Face counts scale with the *original* model's face count (`web/lib/difficulty.ts`); only カスタム shows a face-count control. The poster's "M: 4つのモデル" is still undecided — don't build around it.

## Commands (Windows; venv at `.venv`)
- Engine tests: `cd engine && ../.venv/Scripts/python -m pytest`
- Web tests: `cd web && npm test` (Node's test runner; fold math is checked against fixtures from the Python engine)
- API tests: `cd api && ../.venv/Scripts/python -m pytest`
- Lint: `./.venv/Scripts/python -m ruff check engine api` ; web: `cd web && npm run lint && npx tsc --noEmit`
- Run: `.claude/launch.json` has `api` (port 8000) and `web` (port 3000).
- CLI: `./.venv/Scripts/python -m kamicraft.cli samples/house.glb -o .data/house.pdf --height 120`

## Engine pipeline (`engine/kamicraft/`)
mesh.py (load/repair/scale/simplify; `simplify_revolution` reduces cones/cans/bowls to evenly spaced sides, keeping
the texture) -> unfold.py (faces within `coplanar_deg` form one flat *patch*; neighbours bending < `smooth_deg` form a
smooth *region* whose strip boundaries are `soft` folds; Prim growth over patches with overlap AND illegal-touch
rejection; cut edges become numbered *seams*) -> search.py (many candidate unfoldings scored on the finished result:
`(missing flaps, pieces, pages, glue length)`, time budget `search_seconds`) -> flaps.py (one tab row per seam, on one
side, one consistent tab shape; slit repair that splits pieces is the last resort) -> layout.py (hull-edge rotation,
MaxRects) -> render.py (page items, PDF, preview JSON) + preview3d.py (finished shape + the step-by-step build guide).
`overlap.trim_overlaps` (run once in `load_base`) trims a closed part that passes through a bigger one (`B := B - A` with manifold3d), so
nothing is ever built through anything else; it carries colour/picture/UVs over and adds the `overlap_trimmed` note (`Mesh.notes`).
`pipeline.run()` ties it together; `load_base` / `shape_mesh` / `estimate` are the stages the API reuses.

## Build guide (preview3d.fold_tree -> web/lib/foldscene.ts)
Pieces lie on a desk, printed side up. Every piece rests on the desk by its own lowest point (a piece folding its sides
down RISES, it never sinks); the base piece (holds the most upward-facing face) builds the model standing on the desk;
other pieces fold in place, then are carried over (arcing above the model, `tree.arc`) and attached; seams are
highlighted when glued. Steps: `fold` / `curl` (soft folds) / `attach` / `glue` / `reorient` / `done`.
`evaluate_steps` (Python) is the reference; `web/lib/foldscene.ts` must match it - `scripts/make_guide_fixture.py`
regenerates `web/lib/fixtures/guide.json` and `npm test` compares the two at every step (and checks nothing is ever
below the desk). After changing either side, rerun the script.
Readability: `web/lib/contrast.ts` picks the desk, outline, highlight AND glue colours from the model's own colours by
WCAG contrast (a grey model gets a dark desk; the highlight is never the model's hue; the glue lines are always a
different hue, >= 90 degrees from the highlight, and both must read against the desk). Outlines are drawn by the
surface's OWN shader (`web/lib/edgeshader.ts`: per-corner barycentric + per-edge weights, `fwidth` for a constant pixel
width) - never as separate line objects or with a depth offset, which z-fight at low angles / far away. Weights are
computed per sheet from the finished shape (fold = half a line from each side). The back of the paper is plain white
(`paperBack`, so printed faces must be wound CCW in the flat frame; a test checks it). `foldscene.focus[i]` is the box
to frame at step i; `CameraRig` in FoldAnimation eases the camera to it (keeping the user's viewing angle; dragging
stops the easing), scales near/far with the distance (`camera.depthRange`), keeps the desk/shadow just under the paper
(`deskGap`) and hides them when the camera is below the desk. The camera may orbit all the way under the model.

## Samples (`engine/kamicraft/samples.py`, `api/kamicraft_api/samplecache.py`)
`CATALOG` (id, builder, category, ja/en name, optional `height_cm`, `keep_faces`) is the one list of samples; `CATEGORIES` groups
them for the website. Hand-built models are separate convex solids that touch (never share a vertex position) with printed
pictures from `_painted_convex` / `_painted_box` (each painted side is its own 1024 px picture, drawn 6x larger and scaled down; the PDF and
the preview keep flat art lossless via `textures.encode_texture`); `keep_faces` samples give the same face count at every difficulty. `default_height_cm` keeps the
longest side near 16 cm so the biggest flat piece fits a page. UI names use no round brackets (short, readable).
Samples are saved: the key is `sha256(engine-code hash | sample | settings that change the result)`, and `samples/baked/<key>/`
(made by `scripts/bake_samples.py`: samples x easy/normal/hard x ja/en at the site's default settings, ~10 s search each;
never evicted) plus `<data>/sample-cache/<key>/` (made on first use, LRU-limited by `KAMICRAFT_SAMPLE_CACHE_MB`) are looked up
before anything runs. The key is also the job id, so `/api/jobs/{id}`, `/preview`, `/pdf` need no changes. Both stores sit
OUTSIDE `.data/jobs`, so the hourly cleanup and uploads never touch them; **uploaded models are never saved**, and a sample
with a custom `model_name` is made like an upload. Changing any `engine/kamicraft/*.py` changes the key: rerun
`scripts/bake_samples.py` (the API prints a note at startup if the prepared results are stale). `faces_for_level` (Python)
must equal `presetFaces` (`web/lib/difficulty.ts`); `scripts/make_presets_fixture.py` writes the shared fixture both test.

## API flow (`api/kamicraft_api/main.py`)
`GET /api/samples` (groups) -> `POST /api/models` (upload once, parsed + cached; samples skip it: their `model_id` is `sample-<id>`) -> `POST /api/models/{id}/shape` (finished shape + quick estimate for given
settings) -> `POST /api/jobs` with `model_id` -> poll `/api/jobs/{id}` -> `/preview`, `/pdf`. Files/sample still work on `/api/jobs`.

## Gotchas
- Next.js here is v16 (see web/AGENTS.md; docs in `web/node_modules/next/dist/docs/`). The browser calls the API directly
  (CORS), not through Next rewrites (rewrites buffer uploads at 10 MB).
- Windows: `os.replace` on status.json can raise PermissionError while the API reads it; `write_status` retries.
- Samples are built Z-up and rotated to Y-up (glTF) on export; `up_axis=auto` assumes Y for glb/gltf, Z otherwise.
- Hosting: Render free plan from `render.yaml` (static site + Docker API, 512 MB / 0.1 CPU). The API image runs
  `python -m kamicraft_api.prepare` at build time (sample files + `samples/index.json`, so no visitor waits for it) and
  installs the versions in `api/constraints.txt`. `engine_version()` ignores line endings (baked on Windows, served on Linux).
  `STATIC_EXPORT=1` makes `next build` write `web/out`. Verified: the API image under those limits. Not verified: the web
  image / docker compose.
- The Browser pane's screenshots go blank while a large WebGL canvas is on screen (software GL). To inspect a canvas, post
  `canvas.toDataURL()` to a throwaway local receiver and read the PNG; the app itself is fine (~30 fps).
- `?capture=1` on the site keeps the WebGL buffer so `canvas.toDataURL()` works; the pane must be *shown* (`show_pane`
  preview) or animation frames never run. To look from other angles, dispatch `pointerdown`/`pointermove`/`pointerup`
  (pointerType mouse, buttons 1) on the canvas: OrbitControls follows them.
- Node tests import with explicit `.ts` extensions in `web/lib` (allowed via `allowImportingTsExtensions`).
