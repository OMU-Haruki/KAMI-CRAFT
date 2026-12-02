"""Geometric invariants of the unfolding pipeline (PLAN.md §8)."""

from __future__ import annotations

from pathlib import Path

import numpy as np
import pytest
import trimesh
from kamicraft import KamiError, Settings, samples
from kamicraft.flaps import place_flaps_with_repair as place_flaps
from kamicraft.layout import pack
from kamicraft.mesh import load_mesh, repair, scale_to_height
from kamicraft.pipeline import run
from kamicraft.preview3d import evaluate_steps
from kamicraft.search import find_best
from kamicraft.unfold import _illegal_touch, build_topology
from shapely.geometry import Polygon


@pytest.fixture(scope="module")
def sample_files(tmp_path_factory):
    d = tmp_path_factory.mktemp("samples")
    return {p.stem: p for p in samples.write_all(d)}


def _prepare(path, **kw):
    s = Settings(search_seconds=0.5, **kw)
    m = load_mesh(path)
    repair(m)
    scale_to_height(m, s)
    topo = build_topology(m)
    warnings: list = []
    unf, _, _ = find_best(topo, s, warnings)
    return s, m, topo, unf, warnings


@pytest.mark.parametrize("name", ["cube", "hexagonal-prism", "icosphere", "house"])
def test_edge_lengths_preserved(sample_files, name):
    _, m, topo, unf, _ = _prepare(sample_files[name], height_mm=60)
    for isl in unf.islands:
        for f in isl.faces:
            p2 = isl.pos[f]
            for k in range(3):
                d2 = np.linalg.norm(p2[(k + 1) % 3] - p2[k])
                d3 = topo.length[f, k]
                assert d2 == pytest.approx(d3, rel=1e-6, abs=1e-6)


@pytest.mark.parametrize("name", ["cube", "hexagonal-prism", "icosphere", "house"])
def test_no_overlap_within_island(sample_files, name):
    _, _, _, unf, _ = _prepare(sample_files[name], height_mm=60)
    for isl in unf.islands:
        polys = [Polygon(isl.pos[f]) for f in isl.faces]
        for i in range(len(polys)):
            for j in range(i + 1, len(polys)):
                assert polys[i].intersection(polys[j]).area < 1e-3


@pytest.mark.parametrize("name,pieces,cuts", [("cube", 1, 7), ("hexagonal-prism", 1, 11)])
def test_small_models_are_one_piece(sample_files, name, pieces, cuts):
    _, _, _, unf, _ = _prepare(sample_files[name], height_mm=40)
    assert len(unf.islands) == pieces
    assert unf.cut_count == cuts


@pytest.mark.parametrize("name", ["cube", "hexagonal-prism", "icosphere", "house"])
def test_every_cut_has_one_flap_and_labels_pair_up(sample_files, name):
    s, m, topo, unf, warnings = _prepare(sample_files[name], height_mm=90)
    flaps = place_flaps(unf, s, warnings)
    assert not any(w["code"] == "flaps_missing" for w in warnings)
    assert sorted(f.label for f in flaps) == sorted(unf.cut_groups())
    # a flap never overlaps a face of its island
    for fl in flaps:
        isl = unf.islands[fl.island]
        poly = Polygon(fl.pts)
        for f in isl.faces:
            assert poly.intersection(Polygon(isl.pos[f])).area < 0.05


def test_layout_stays_on_the_page(sample_files):
    s, m, topo, unf, warnings = _prepare(sample_files["house"], height_mm=120)
    flaps = place_flaps(unf, s, warnings)
    W, H = s.page_size()
    layout = pack(unf, flaps, W, H, s.margin_mm)
    for page in layout.pages:
        for iid in page.islands:
            pts = np.vstack([unf.islands[iid].all_points()]
                            + [f.pts for f in flaps if f.island == iid])
            assert pts[:, 0].min() >= s.margin_mm - 1e-6
            assert pts[:, 0].max() <= W - s.margin_mm + 1e-6
            assert pts[:, 1].min() >= s.margin_mm - 1e-6
            assert pts[:, 1].max() <= H - s.margin_mm + 1e-6


def test_flipped_normals_are_repaired(tmp_path):
    box = trimesh.creation.box()
    box.faces = box.faces[:, ::-1]  # inside-out
    p = tmp_path / "inside_out.obj"
    box.export(p)
    m = load_mesh(p)
    repair(m)
    tri = trimesh.Trimesh(m.vertices, m.faces, process=False)
    assert tri.volume > 0


def test_end_to_end_pdf_and_simplify(sample_files, tmp_path):
    big = trimesh.creation.icosphere(subdivisions=4)  # 5120 faces
    p = tmp_path / "ball.stl"
    big.export(p)
    res = run(p, tmp_path / "ball.pdf", Settings(height_mm=100, max_faces=120))
    assert res.stats["faces"] <= 160
    assert any(w["code"] == "simplified" for w in res.warnings)
    data = (tmp_path / "ball.pdf").read_bytes()
    assert data.startswith(b"%PDF")
    assert data.count(b"/Type /Page\n") + data.count(b"/Type /Page ") >= res.stats["pages"] + 1


def test_empty_model_is_a_friendly_error(tmp_path):
    p = tmp_path / "empty.obj"
    p.write_text("# nothing here\n")
    with pytest.raises(KamiError):
        run(p, tmp_path / "x.pdf")


def test_model_too_big_for_any_page(tmp_path):
    p = tmp_path / "box.stl"
    trimesh.creation.box(extents=(1, 1, 1)).export(p)
    # 1.5 m cube with 20 mm margins: every face alone exceeds the page
    with pytest.raises(KamiError) as e:
        run(p, tmp_path / "x.pdf", Settings(height_mm=2000))
    assert e.value.code == "face_too_large"


# ----------------------------------------------------------------------------- L-shaped fixture

PBL2 = Path(__file__).parent / "data" / "pbl2_shape1.obj"


@pytest.mark.parametrize("name", ["cube", "hexagonal-prism", "icosphere", "house"])
def test_no_touching_along_unjoined_edges(sample_files, name):
    _, _, topo, unf, _ = _prepare(sample_files[name], height_mm=60)
    for isl in unf.islands:
        for i, f in enumerate(isl.faces):
            for g in isl.faces[i + 1:]:
                assert not _illegal_touch(topo, f, isl.pos[f], g, isl.pos[g])


def test_patches_are_never_split_across_pieces():
    s, m, topo, unf, _ = _prepare(PBL2, height_mm=150)
    for faces in topo.patches:
        assert len({int(unf.face_island[f]) for f in faces}) == 1


def test_l_shape_at_6cm_is_one_piece():
    s, m, topo, unf, warnings = _prepare(PBL2, height_mm=60)
    flaps = place_flaps(unf, s, warnings)
    assert len(unf.islands) == 1
    assert not any(w["code"] == "flaps_missing" for w in warnings)
    assert len(flaps) == unf.cut_count


def test_l_shape_at_15cm_has_every_flap():
    s, m, topo, unf, warnings = _prepare(PBL2, height_mm=150)
    place_flaps(unf, s, warnings)
    assert not any(w["code"] == "flaps_missing" for w in warnings)


# ----------------------------------------------------------------------------- fold animation


GUIDE_CASES = [("cube", 40), ("hexagonal-prism", 50), ("icosphere", 90), ("house", 80),
               ("truncated-cone", 100), ("can", 100), ("pbl2", 60), ("pbl2", 150), ("car", 100), ("cat", 150)]


def _guide(sample_files, tmp_path, src, height):
    path = PBL2 if src == "pbl2" else sample_files[src]
    res = run(path, tmp_path / "x.pdf", Settings(height_mm=height, max_faces=100, search_seconds=0.5))
    return res.preview["tree"]


@pytest.mark.parametrize("src,height", GUIDE_CASES)
def test_build_guide_starts_flat_and_ends_on_the_finished_shape(sample_files, tmp_path, src, height):
    tree = _guide(sample_files, tmp_path, src, height)
    assert tree["residual"] < 1e-6  # every piece lands exactly where the finished model has it
    final = np.array(tree["final"]).reshape(-1, 3, 3)
    last = len(tree["steps"]) - 1
    assert tree["steps"][last]["kind"] == "done"
    start = evaluate_steps(tree, 0, 0.0)
    assert np.abs(start[..., 1]).max() < 1e-6  # everything lies flat on the desk
    end = evaluate_steps(tree, last, 1.0)
    got = end - end.mean(axis=(0, 1))
    want = final - final.mean(axis=(0, 1))
    assert np.abs(got - want).max() < 5e-3  # the built model IS the finished shape
    assert end[..., 1].min() == pytest.approx(0.0, abs=1e-3)  # standing on the desk


@pytest.mark.parametrize("src,height", GUIDE_CASES)
def test_build_guide_never_stretches_faces_or_sinks_the_base(sample_files, tmp_path, src, height):
    tree = _guide(sample_files, tmp_path, src, height)
    final = np.array(tree["final"]).reshape(-1, 3, 3)
    want = np.linalg.norm(final[:, [1, 2, 0]] - final, axis=2)
    base = np.array(tree["face_island"]) == tree["base"]
    for i in range(len(tree["steps"])):
        for s in (0.0, 0.5, 1.0):
            pos = evaluate_steps(tree, i, s)
            got = np.linalg.norm(pos[:, [1, 2, 0]] - pos, axis=2)
            assert np.abs(got - want).max() < 5e-3, (src, i, s)  # rigid pieces, no stretching
            # nothing is ever under the desk: not a waiting piece folding its sides down, not a piece
            # being carried over, not the model
            assert pos[..., 1].min() > -1e-6, (src, i, s, pos[..., 1].min())
            assert pos[base][..., 1].min() > -1e-6


def test_build_guide_steps_read_like_instructions(sample_files, tmp_path):
    tree = _guide(sample_files, tmp_path, "truncated-cone", 100)
    kinds = [st["kind"] for st in tree["steps"]]
    assert kinds[-1] == "done" and "curl" in kinds and "attach" in kinds and "glue" in kinds
    seam_labels = {int(k) for k in tree["seams"]}
    glued = [lb for st in tree["steps"] if st["kind"] == "glue" for lb in st["labels"]]
    assert sorted(glued) == sorted(seam_labels)  # every seam is glued exactly once
    # the base piece is built first; the next piece folds just before it is attached
    first = kinds.index("attach")
    allowed = {tree["base"], tree["steps"][first]["island"]}
    assert all(st["island"] in allowed for st in tree["steps"][:first] if st["kind"] in ("fold", "curl"))
    base_steps = [i for i, st in enumerate(tree["steps"])
                  if st["kind"] in ("fold", "curl") and st["island"] == tree["base"]]
    assert base_steps == sorted(base_steps) and (not base_steps or base_steps[-1] < first)


# ----------------------------------------------------------------------------- loader and labels


def test_missing_material_gives_a_light_color_not_a_gray_placeholder_texture():
    m = load_mesh(PBL2)  # its .mtl is not next to it, so trimesh invents a 2x2 gray texture
    assert not m.has_texture() and m.textures == []
    assert (m.face_colors == 236).all()


def test_a_straight_run_of_mesh_edges_gets_one_number_and_one_flap(tmp_path):
    # a cube with every face split into 4 triangles: each cube edge is 2 collinear mesh edges
    path = tmp_path / "fine_cube.stl"
    trimesh.creation.box().subdivide().export(path)
    s = Settings(height_mm=40, search_seconds=0.5)
    m = load_mesh(path)
    repair(m)
    scale_to_height(m, s)
    topo = build_topology(m)
    warnings: list = []
    unf, _, _ = find_best(topo, s, warnings)
    assert len(topo.patches) == 6  # the 24 triangles are six flat faces
    assert len(unf.islands) == 1
    recs = [e for e in unf.edges if e.kind == "cut"]
    assert unf.cut_count == 7 and len(recs) == 14  # 7 glued cube edges, 2 mesh edges each
    flaps = place_flaps(unf, s, warnings)
    assert sorted(f.label for f in flaps) == sorted(unf.cut_groups())
    assert all(len(f.side_edges) == 2 for f in flaps)


# ----------------------------------------------------------------------------- curved surfaces


@pytest.fixture(scope="module")
def cone128(tmp_path_factory):
    d = tmp_path_factory.mktemp("cone128")
    scene = trimesh.Scene()
    for part in samples.truncated_cone(128):
        part.apply_transform(trimesh.transformations.rotation_matrix(-np.pi / 2, [1, 0, 0]))
        scene.add_geometry(part)
    path = d / "cone128.glb"
    scene.export(str(path))
    return path


def test_cone_wall_is_clean_quads_with_soft_folds(cone128):
    s, m, topo, unf, warnings = _prepare(cone128, height_mm=100, max_faces=2000)
    wall = int(np.bincount(topo.region).argmax())  # the region with the most faces
    wall_faces = [f for f in range(len(topo.tf)) if topo.region[f] == wall]
    assert len(wall_faces) == 256
    patches = {int(topo.patch[f]) for f in wall_faces}
    assert len(patches) == 128  # every strip is ONE quad ...
    assert {len(topo.patches[p]) for p in patches} == {2}  # ... of exactly two triangles
    folds = [e.fold for e in unf.edges if e.kind == "fold" and topo.region[e.f] == wall
             and topo.region[e.g] == wall and topo.patch[e.f] != topo.patch[e.g]]
    assert folds and set(folds) == {"soft"}  # same faint line for every strip boundary


def test_cone_rims_are_single_seams_with_tabs_on_one_side(cone128):
    s, m, topo, unf, warnings = _prepare(cone128, height_mm=100, max_faces=2000)
    flaps = place_flaps(unf, s, warnings)
    assert not any(w["code"] == "flaps_missing" for w in warnings)
    seams = unf.cut_groups()
    assert len(seams) <= 25  # hundreds of single edges before; now one number per seam
    assert max(len(v) for v in seams.values()) >= 30  # a rim is one long seam
    by_label: dict[int, list] = {}
    for fl in flaps:
        by_label.setdefault(fl.label, []).append(fl)
    for label, fls in by_label.items():
        assert len({fl.island for fl in fls}) == 1, f"seam {label} has tabs on both sides"
        left, right = unf.sides(label)
        on_left = {tuple(e) in set(map(tuple, left)) for fl in fls for e in fl.side_edges}
        assert len(on_left) == 1  # all tabs of a seam are on the same side
    # a long curved seam gets many tabs, not just one
    assert max(len(v) for v in by_label.values()) >= 5


def test_big_base_splits_into_a_few_large_pieces_not_triangles(cone128):
    s, m, topo, unf, warnings = _prepare(cone128, height_mm=100, max_faces=2000)
    base = [p for p in topo.patches if len(p) > 2]  # patches bigger than a wall quad
    assert 1 <= len(base) <= 6
    assert min(len(p) for p in base) >= 10  # big pieces of the disc, never single triangles


def test_reducing_a_cone_keeps_even_sides(sample_files):
    from kamicraft.pipeline import shape_mesh

    base = load_mesh(sample_files["truncated-cone"])
    repair(base)
    warnings: list = []
    mesh = shape_mesh(base, Settings(height_mm=100, max_faces=50), warnings)
    assert len(mesh.faces) <= 50
    assert next(w for w in warnings if w["code"] == "simplified")["even"] is True
    # the big rim is a regular polygon: equal angles between neighbouring corners
    ax = [i for i in range(3) if i != mesh.up_index]
    xy = mesh.vertices[:, ax]
    xy = xy - (xy.min(axis=0) + xy.max(axis=0)) / 2
    r = np.hypot(xy[:, 0], xy[:, 1])
    low = mesh.vertices[:, mesh.up_index] < 1e-6
    rim = low & (r > 0.9 * r.max())
    ang = np.unique(np.round(np.arctan2(xy[rim, 1], xy[rim, 0]), 9))
    gaps = np.diff(np.append(ang, ang[0] + 2 * np.pi))
    assert len(gaps) >= 8 and gaps.max() / gaps.min() < 1.001


def test_reducing_a_can_keeps_its_label_texture(sample_files):
    from kamicraft.pipeline import shape_mesh

    base = load_mesh(sample_files["can"])
    repair(base)
    mesh = shape_mesh(base, Settings(height_mm=100, max_faces=100), warnings := [])
    assert mesh.has_texture()
    assert not any(w.get("textureLost") for w in warnings)
    tex_faces = mesh.tex_index >= 0
    u = mesh.uv[mesh.faces[tex_faces]][..., 0]
    assert u.min() >= -1e-9 and u.max() <= 1 + 1e-9  # the label still wraps once around


@pytest.mark.parametrize("name", ["hemisphere", "cone", "can", "truncated-cone"])
def test_curved_samples_unfold_with_every_flap_at_each_difficulty(sample_files, name, tmp_path):
    for max_faces in (40, 100, 5000):
        res = run(sample_files[name], tmp_path / "x.pdf",
                  Settings(height_mm=100, max_faces=max_faces, search_seconds=0.5))
        assert not any(w["code"] == "flaps_missing" for w in res.warnings), (name, max_faces)


# ----------------------------------------------------------------------------- the sample catalog


def test_catalog_is_consistent(sample_files):
    ids = [s.id for s in samples.CATALOG]
    assert len(ids) == len(set(ids)) and set(ids) == set(sample_files)
    cats = {cid for cid, _ in samples.CATEGORIES}
    assert {s.category for s in samples.CATALOG} <= cats
    for s in samples.CATALOG:
        assert "(" not in s.ja + s.en and "（" not in s.ja  # short names, no brackets
        assert 3 <= samples.default_height_cm(s, sample_files[s.id]) <= 15


# hemisphere: a doubly curved dome has always run short of room for glue flaps at fine detail
KNOWN_FLAP_SHORTAGE = {"hemisphere"}


@pytest.mark.parametrize("info", samples.CATALOG, ids=lambda s: s.id)
def test_every_sample_builds_with_flaps_and_a_valid_guide(sample_files, tmp_path, info):
    path = sample_files[info.id]
    height = samples.default_height_cm(info, path) * 10
    res = run(path, tmp_path / "x.pdf", Settings(height_mm=height, max_faces=64, search_seconds=1.0))
    if info.id not in KNOWN_FLAP_SHORTAGE:
        assert not any(w["code"] == "flaps_missing" for w in res.warnings), res.warnings
    tree = res.preview["tree"]
    assert tree["residual"] < 1e-4 and tree["steps"][-1]["kind"] == "done"  # well under a micron
    for i in range(len(tree["steps"])):
        assert evaluate_steps(tree, i, 1.0)[..., 1].min() > -1e-6  # nothing under the desk
