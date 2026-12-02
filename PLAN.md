# KAMI-CRAFT: Project Plan

> キャッチコピー: 「想像を超える創造を」. Upload a 3D model and get a print-ready, full-color papercraft template (PDF).

![KAMI-CRAFT logo](docs/assets/logo.png)

## 1. Goals (from the poster)

| Poster goal | What it means for the software |
|---|---|
| ①簡単にペーパークラフト展開図を作成できるツール | Upload a file, change a few settings, and download a PDF. Sensible defaults, no 3D knowledge needed. |
| ②教育現場の立体学習ツールへ | A simple mode for teachers and children, a line-only version that kids can color in, an assembly guide, and Japanese and English UI. |
| 圧倒的な経済的優位性 (about 1/100 of 3D-printing cost) | Runs in a browser and prints on a normal A4 printer. The project itself also costs nothing to run (see §1.1). |
| 自分でつくる楽しさ, any 3D model | Accept common formats (GLB/glTF, OBJ+MTL+textures, STL, PLY) and handle messy meshes well. |
| 歩留まり・加工性を考慮した最適な展開図 | Few pieces, no overlaps, good glue flaps, efficient page packing, and no faces too small to cut. |
| M: 使用頻度に合わせた4つのモデル | **On hold** until the team decides what it means. The plan does not depend on it (see §5.3). |

### 1.1 Project constraints (decided)
- **Purpose:** a presentable demo project. It is not a public service and will not be monetized.
- **Zero cost:** no paid services. It runs locally with one command, and optionally on a free tier for demos.
- **No login or accounts.** Every session is anonymous and nothing is stored long-term.
- **Languages:** Python (engine and API) and TypeScript (website). The team is comfortable with both.
- **Deadline:** exists but is not close, so the milestones are ordered for quality, not speed.

**Target users:** families (a fun weekend craft), kindergartens, nursery schools and elementary schools (a stand-in for a 3D printer), and anime or game fans making their own merch.

## 2. Architecture

```
┌──────────────────────── Browser (Next.js + three.js) ───────────────────────┐
│ Drag & drop upload → instant 3D preview → settings → 2D layout preview → PDF │
└───────────────┬─────────────────────────────────────────────▲───────────────┘
                │ POST /api/jobs (model + settings)            │ status / result
┌───────────────▼──────────── API (Python, FastAPI) ───────────┴───────────────┐
│ validate upload → enqueue job → serve status, preview JSON, final PDF        │
└───────────────┬──────────────────────────────────────────────────────────────┘
                │ in-process background task (thread/process pool, no Redis)
┌───────────────▼──────────── Unfolding engine (pure Python lib) ──────────────┐
│ load → repair → simplify → scale → segment/unfold → overlap fix → flaps →    │
│ number edges → pack pages → texture → render PDF                             │
└──────────────────────────────────────────────────────────────────────────────┘
        temp folder on local disk, auto-deleted after 1h (no database)
```

No database, queue server or cloud storage is needed, so the whole app runs on one machine for free.

**Why a Python backend instead of running everything in the browser:** the geometry ecosystem is much stronger in Python (trimesh, mesh decimation, shapely, numpy), and PDF generation is mature. The engine is a standalone library with a CLI, so it can be tested and developed without the website. A WebAssembly/TypeScript port is a possible later step for offline classroom use.

### Tech stack

| Layer | Choice |
|---|---|
| Frontend | Next.js 16 (React + TypeScript), plain CSS, react-three-fiber + drei (3D preview), a small built-in JA/EN dictionary (Japanese first) |
| API | FastAPI, Pydantic (settings schema shared with the frontend through OpenAPI → generated TS types) |
| Engine | trimesh (I/O and mesh ops), numpy/scipy, fast-simplification or pymeshlab (quadric decimation), networkx (graphs), shapely 2 (polygon overlap and packing), Pillow (textures), reportlab (PDF) |
| Jobs | In-process `ProcessPoolExecutor` with an in-memory job table. No Redis, no database |
| Fonts | Noto Sans JP embedded in the PDF (free, OFL license) |
| Run & deploy | **Local:** `docker compose up` (or `npm run dev` + `uvicorn`). **Optional free demo hosting:** the API as a Docker Space on Hugging Face Spaces (free CPU tier) and the website on Vercel's free Hobby tier. Alternatively, the API can serve the built website itself, so everything is one Space. |
| Quality | pytest (engine), Playwright (end-to-end web), ruff + mypy, ESLint + Prettier, GitHub Actions CI |

### Repository layout (as built)

```
KAMI-CRAFT/
├─ engine/                 # pip-installable package "kamicraft" + tests
│  └─ kamicraft/
│     ├─ mesh.py           # internal Mesh, loaders (glb/gltf/obj/stl/ply/zip), repair, scale, simplify
│     ├─ unfold.py         # topology, edge costs, Prim region growing, overlap rejection
│     ├─ flaps.py          # flap placement + slit repair (splits islands when a flap can't fit)
│     ├─ layout.py         # island rotation (hull edges) + MaxRects page packing
│     ├─ render.py         # page items, PDF (reportlab, JA/EN), preview JSON
│     ├─ settings.py       # Pydantic settings (single source of truth)
│     ├─ pipeline.py       # run(model, out_pdf, settings) -> Result
│     ├─ cli.py, samples.py, errors.py
├─ api/                    # FastAPI; one child process per job, status/results as files
├─ web/                    # Next.js app (calls the API directly, CORS)
├─ samples/                # cube, hexagonal prism, sphere, house (generated)
├─ docs/assets/            # logo and poster
├─ docker-compose.yml      # web + api (not yet verified on a machine with Docker running)
└─ .github/workflows/ci.yml
```

## 3. User flow (website)

1. **Landing page:** logo, catchphrase, a "Try a sample" gallery (cube, hexagonal prism from the poster, an animal, a character), and a large upload area.
2. **Upload:** drag and drop or a file picker. Accepts `.glb/.gltf`, `.obj` (as a `.zip` with its `.mtl` and textures, or several files dropped together), `.stl` and `.ply`. The model is parsed **in the browser** with three.js loaders and previewed immediately, so the user sees it before anything is sent. The browser also checks file size and face count.
3. **Settings** (simple mode shows only the first three):
   - Finished height (cm), with an orientation and "which side is up" control
   - Detail level (§5.3)
   - Paper size: A4, A3, Letter, B5
   - Advanced: color on/off (line-only for coloring in), flap style and size, fold-line style, edge numbers on/off, minimum feature size, paper thickness compensation, margins
4. **Generate:** a progress bar (repair → simplify → unfold → layout → render).
5. **Result:** the 3D model and the 2D pages side by side. Hovering a piece highlights its faces in 3D and the reverse. Shows page count, piece count and an estimated build time.
6. **Download the PDF** (later: SVG/DXF for cutting machines). Files are deleted from the server after 1 hour. There is no login, and nothing is saved to an account.

## 4. Unfolding engine: algorithm

### 4.1 Load and normalize
- Convert every format into one internal `Mesh`: vertices, faces, per-face material, UVs, and per-vertex colors.
- Color sources, in priority order: **texture (UV) → vertex colors → material base color → plain white**.
- glTF: apply node transforms and flatten the scene graph into one mesh, keeping the materials.

### 4.2 Repair
- Merge duplicate vertices, but **keep UV seams** (weld by position for topology while UVs stay per face corner).
- Remove degenerate or zero-area faces and fix winding and normals.
- Non-manifold edges (shared by more than 2 faces) become forced cuts. Open boundaries are allowed; they are simply cut edges with no partner.
- Split disconnected parts into separate components, each unfolded on its own.

### 4.3 Simplify (the main control over difficulty)
- Quadric edge-collapse decimation to a target face count. Penalize UV-seam and silhouette edges so the textures stay intact.
- **Coplanar merge:** neighboring triangles that are nearly coplanar (dihedral angle < ~1°) become one polygon face, so a cube has 6 squares instead of 12 triangles and there are fewer fold lines.
- **Minimum feature check** after scaling: warn about, or collapse, edges under about 4 mm and faces under about 5 mm² at the chosen size, because they cannot be cut or folded.

### 4.4 Scale
- Scale to the requested height. Calculate how large the biggest piece can be on the chosen paper, and warn if the model needs pieces bigger than one page.

### 4.5 Segment and unfold (the core)
1. **Dual graph:** one node per face and one link per shared edge.
2. **Edge weights** (low weight means "keep joined as a fold"):
   - Prefer to cut along **sharp or concave edges** and **texture seams**. They hide the cut and are easier to glue.
   - Prefer to keep **long, flat edges** joined. Long glued seams are fiddly, and nearly flat folds are invisible.
3. **Spanning forest** (minimum spanning tree over the weights) gives each face a parent it is joined to by a fold.
4. **Flattening:** walk the tree breadth-first from a root face (largest face or most central). Place each child in 2D by rotating it about the shared edge into its parent's plane. Edge lengths and angles are preserved exactly; tests check this.
5. **Overlap resolution** (needed in practice):
   - Grow islands greedily, adding faces in tree order. Before placing a face, test it against the island's existing polygons with an STRtree spatial index (shapely). On overlap, cut that edge and start a new island from the face.
   - Also cut when an island would no longer fit on the printable page area.
   - Optional optimization pass: merge small islands back into neighbors where it causes no overlap, and try several root faces or weight variants and keep the best score (fewest islands, fewest cut edges).
6. **Fold type:** for each kept fold, the sign of the dihedral angle gives **mountain** (dash-dot) or **valley** (dashed). Folds under ~2° are not drawn.

*References:* Straub & Prautzsch, "Creating optimized cut-out sheets for paper models from meshes"; Takahashi et al., "Optimized topological surgery for unfolding 3D meshes" (2011); the Blender "Export Paper Model" add-on and Pepakura Designer as practical baselines. **License note:** do not copy GPL code (the Blender add-on) unless the project will itself be GPL; reimplement from the papers.

### 4.6 Glue flaps (のりしろ)
- Every cut edge between two faces gets **exactly one** flap. Choose the side that:
  1. Does not overlap its own island or other flaps (shapely check). Try side A, then side B, then a shorter flap, then a narrower angle, then (last resort) none, with a warning.
  2. Sits on the face that is folded in **later** during assembly, so the flap tucks under.
  3. Spreads flaps out instead of clustering them on one piece.
- Shape: a trapezoid with 45–60° side angles. Height is `min(8 mm, 0.4 × edge length)`, with a minimum of about 3 mm. Very short edges get triangular flaps.
- Flaps are white or a light tint of the neighbor's color (configurable), so a slightly misaligned seam does not show white.
- **Edge numbering:** both sides of every cut edge carry the same small label (e.g. `12`), placed just inside the face near the edge midpoint. Optionally, color-code the edge pairs.

### 4.7 Page layout
- Rotate each island to its minimum-area bounding rectangle (rotating calipers), then also try 0/90° and keep the best.
- Pack onto pages with a MaxRects bin packer on bounding boxes (start here), with printer-safe margins (about 8 mm). Later: true polygon nesting for less paper.
- Keep the islands of one model part together where possible, and order pages roughly by assembly order.

### 4.8 Color and texture
- Each face has an affine map from its UV triangle (in texture pixels) to its paper triangle (in mm). The map is computed exactly from 3 point pairs; polygon faces use their triangle fan.
- **In the PDF:** embed each texture image **once** and reference it from every face. For each face: clip to the face polygon (expanded about 0.3 mm to avoid hairline gaps), apply the affine matrix, and draw the image. The result is sharp at any zoom and keeps the file small.
- **Bleed:** extend color about 1 mm past the cut lines (outside the clip, under the cut stroke) so imprecise cutting does not leave white edges.
- Vertex colors: rasterize each face at 300 DPI with barycentric interpolation, or use PDF smooth shading (Type 4 shading).
- Optional (later): bake simple ambient-occlusion or lighting so the paper model looks shaded.

### 4.9 PDF output
- **Cover page:** logo, model name, a preview render (from the browser canvas or an offscreen render), finished size, piece and page count, and the line legend (cut, mountain fold, valley fold, flap).
- **Assembly page:** step order (island order from the unfolding tree) and tips (score the folds with an empty ballpoint pen, glue flaps one at a time).
- **Part pages:** solid cut lines, fold lines, flaps, edge numbers, island IDs, a page header with the logo and page number, and a **scale check box** (e.g. a 50 mm square) so users can confirm the print was not scaled.
- Also offered: the same PDF **without color**, for coloring in.

## 5. Settings

### 5.1 Settings model (Pydantic, shared with the frontend)
`height_mm, paper (A4|A3|Letter|B5), orientation, max_faces, color_mode (texture|flat|none), flap_style, flap_height_mm, fold_line_style, numbering, min_edge_mm, margin_mm, bleed_mm, language`

### 5.2 Upload limits
Up to 50 MB per upload and up to 500k input faces. Textures are downscaled to 4096 px max. Jobs time out after 120 s. These limits also keep a free-tier server (about 2 vCPU, 16 GB RAM on Hugging Face Spaces) responsive.

### 5.3 Detail level
- For now, a single **detail slider** sets `max_faces` (roughly 30 to 1000+), showing a live estimate of piece and page count.
- The slider is a thin layer over `max_faces`, so named presets can be added later without changing the engine. That covers the "4つのモデル" idea once the team decides what it means.

## 6. API sketch

| Method | Path | Purpose |
|---|---|---|
| `POST` | `/api/jobs` | multipart: model file(s) + settings JSON → `{job_id}` |
| `GET` | `/api/jobs/{id}` | status, progress %, warnings |
| `GET` | `/api/jobs/{id}/preview` | JSON: islands (2D polygons, face IDs, page) for the interactive preview |
| `GET` | `/api/jobs/{id}/pdf` | the generated PDF (`?variant=lineart` for the line-only version) |
| `GET` | `/api/samples` | sample model list |

## 7. Milestones

**Update (2026-11-11):** build guide: no z-fighting (outlines drawn by the surface's own shader, depth range follows the camera), orbit all the way under the model (desk disappears, paper back is white), and the glue lines have their own colour apart from the selection outline.

**Update (2026-11-04):** the build guide is easier to watch: every piece rests on the desk (nothing goes under it), the camera follows each step, and the desk, outlines and highlight adapt to the model's colours so grey models are readable.

**Update (2026-10-28):** curved surfaces unfold cleanly (exact-coplanar quads, faint uniform `soft` strip lines, one numbered seam and one tab row per rim, oversized flat faces split into a few big pieces, even-sided reduction of surfaces of revolution). Curved samples added (truncated cone, cone, can, hemisphere). The fold animation was replaced by a step-by-step build guide on a desk. Known gap: the even-sided reduction only handles surfaces of revolution about the up axis; doubly curved domes at full detail still produce many pieces.

**Update (2026-10-14):** unfolding now works on flat *patches* and compares many candidates scored on the finished result (flaps and pages included). Difficulty is three levels plus custom, scaled to the original model. The website previews the finished shape live and animates the fold-up. See CLAUDE.md for the pipeline. Not done from the improvement plan: the *island merge pass* (re-attaching a piece to another across a cut edge) is not implemented; the random cut-tree search covers most of what it would find.

**Update (2026-11-18):** 28 samples in six groups (basic shapes, round shapes, buildings, vehicles, animals, all sorts of things). Sample results are saved: `scripts/bake_samples.py` prepares samples x difficulty x language at the default settings in `samples/baked/`, and any other settings are made once on first use and kept in a size-limited cache; uploaded models are never saved.

**Status (2026-10-07):** phases 0 to 4 are implemented and tested on the four generated samples. Phase 5 is partly done (decimation and mesh repair work; minimum-feature warnings, coplanar-polygon merging and the corpus of real downloaded models are not). Phase 6 is partly done (cover/assembly page, line-art PDF and JA/EN exist; linked 2D/3D hover and classroom testing do not). Phase 7: Docker files are written but unverified. **No real paper build has been done yet**, which is the true acceptance test for phase 2.

| Phase | Deliverable | Done when |
|---|---|---|
| **0. Setup** | Monorepo, CI, sample models, settings schema | `pytest` and lint run green in CI |
| **1. Core unfold (CLI)** | Load GLB/OBJ/STL → spanning-tree unfold → line-only PDF | Cube and hexagonal prism unfold correctly; edge lengths preserved within 1e-6 |
| **2. Buildable templates** | Overlap resolution, flaps, edge numbers, mountain/valley lines, page packing | Unfolding a 200-face animal produces no overlaps; **a real paper build succeeds** |
| **3. Full color** | Textures and vertex colors in the PDF, bleed | A textured sample prints with no visible seams or gaps |
| **4. Website MVP** | Upload with 3D preview, settings, job progress, PDF download | A non-technical tester goes from upload to PDF in under 2 minutes |
| **5. Simplify and robustness** | Decimation with the detail slider, coplanar merge, repair, min-feature warnings | 20+ real-world downloaded models process without crashes |
| **6. Education polish** | Cover and assembly pages, line-art mode, JA/EN, linked hover in 2D/3D | Tried in a classroom or with kids; feedback collected |
| **7. Demo packaging** | `docker compose up` one-command run, 1h auto-delete, optional free Hugging Face Space for a shareable demo link | Runs on a fresh laptop from the README in under 10 minutes |

**Future ideas (could fill 今後の展望 on the poster):** manual seam editing (click edges to cut or join), SVG/DXF export for cutting machines (Cricut, Silhouette), a fold-up animation in the browser, an offline WebAssembly version for schools without internet, a curated teacher library (polyhedra, buildings, animals) linked to the math curriculum (立体図形), lesson-plan handouts, and AR display of the finished model.

## 8. Testing strategy
- **Geometric invariants** (property-based tests with Hypothesis on random convex and concave meshes): every 2D edge length equals its 3D length; no two pieces overlap; every cut edge has exactly one flap and both sides share a label; a "virtual refold" of the 2D pieces rebuilds the original mesh.
- **Golden tests:** fixed sample models produce stable piece and page counts, and a PDF snapshot is compared visually.
- **Physical tests:** print and build each sample at every milestone. This is the true acceptance test.
- **Robustness corpus:** a folder of broken and odd models (non-manifold, huge, no UVs, many materials).

## 9. Risks and mitigations

| Risk | Mitigation |
|---|---|
| High-poly or messy models from the internet | Mandatory decimation, a repair step, clear warnings instead of crashes |
| Pieces too small to cut at the chosen size | Minimum-feature check, suggest a larger size or a lower detail level |
| Unfolding quality worse than Pepakura | Start with the simple heuristic and measure (pieces, cuts, paper used), then add a multi-try optimization |
| Colors print differently, white seams | Bleed, slightly expanded clip paths, sRGB output |
| Uploaded models are copyrighted (fan merch) | Short notice on the upload page: personal and educational use only; models are not stored or shared; deleted after 1h |
| Children's privacy in schools | No login, no accounts, no tracking; files are deleted automatically |
| Cost | Free, open-source libraries only; runs locally; optional free-tier demo hosting. A free Space sleeps when idle, so for a live presentation run it locally or wake it beforehand |

## 10. Open questions
1. **The "4 models" (M in KAMI):** on hold until the team decides. The detail slider (§5.3) makes this easy to add later.
2. ~~**Languages**~~ Decided: **Japanese first**, English available (toggle in the header; the PDF follows the chosen language).
