"""Parts that pass through each other are trimmed so the model can be built from paper."""

from __future__ import annotations

import numpy as np
import pytest
import trimesh
from kamicraft import Settings
from kamicraft.mesh import Mesh
from kamicraft.pipeline import load_base, run, shape_mesh
from kamicraft.preview3d import evaluate_steps

RED, BLUE = (200, 60, 60, 255), (60, 90, 200, 255)


def _box(lo, hi, color):
    m = trimesh.creation.box(extents=np.subtract(hi, lo))
    m.apply_translation(np.add(lo, hi) / 2)
    m.visual.face_colors = np.tile(color, (len(m.faces), 1))
    return m


def _glb(path, parts):
    scene = trimesh.Scene()
    for p in parts:
        scene.add_geometry(p)
    scene.export(str(path))
    return path


def _parts_volume(mesh: Mesh) -> float:
    """Total volume of the parts of a mesh (each part closed), by the welded faces."""
    tf = mesh.welded_faces()
    uniq, inv = np.unique(tf.ravel(), return_inverse=True)
    verts = np.zeros((len(uniq), 3))
    verts[inv] = mesh.vertices[mesh.faces.ravel()]
    tm = trimesh.Trimesh(verts, inv.reshape(-1, 3), process=False)
    return float(sum(b.volume for b in tm.split(only_watertight=False)))


def test_a_part_through_a_bigger_part_is_trimmed(tmp_path):
    body = _box((0, 0, 0), (1, 1, 1), RED)
    pole = _box((0.3, 0.3, -0.5), (0.7, 0.7, 1.5), BLUE)  # runs right through the body
    path = _glb(tmp_path / "a.glb", [body, pole])
    mesh = load_base(path)
    # the volumes add up to the union: nothing is inside anything else any more
    union = 1.0 + 0.4 * 0.4 * 2.0 - 0.4 * 0.4 * 1.0
    assert _parts_volume(mesh) == pytest.approx(union, rel=1e-6)
    assert mesh.notes == [{"code": "overlap_trimmed", "count": 1}]
    # the pole is in two pieces now (top and bottom), the body is whole
    cols = {tuple(c) for c in mesh.face_colors}
    assert (200, 60, 60) in cols and (60, 90, 200) in cols


def test_touching_parts_are_left_exactly_as_they_are(tmp_path):
    a = _box((0, 0, 0), (1, 1, 1), RED)
    b = _box((1, 0, 0), (2, 1, 1), BLUE)  # shares a whole side with a
    c = _box((0.2, 0.2, 1), (0.8, 0.8, 1.5), BLUE)  # stands on top of a
    mesh = load_base(_glb(tmp_path / "t.glb", [a, b, c]))
    assert mesh.notes == []
    assert len(mesh.faces) == 36
    assert _parts_volume(mesh) == pytest.approx(2.0 + 0.6 * 0.6 * 0.5)


def test_a_picture_on_a_trimmed_part_survives(tmp_path):
    from kamicraft.samples import _painted_box

    def stripes(d, w, h):
        d.rectangle([0, 0, w // 2, h], fill=(220, 40, 40))

    body = _box((0, 0, 0), (1, 1, 1), RED)
    painted = _painted_box(0.3, 0.7, -0.5, 0.5, 0.3, 0.7, (240, 240, 240), front=stripes)
    mesh = load_base(_glb(tmp_path / "p.glb", [body, painted]))
    assert mesh.notes and mesh.has_texture()
    textured = mesh.tex_index >= 0
    assert textured.any()
    corners = mesh.uv[mesh.faces[textured]]
    assert corners.min() >= -1e-6 and corners.max() <= 1 + 1e-6  # still inside the picture


def test_an_overlapping_model_builds_and_the_guide_is_valid(tmp_path):
    body = _box((0, 0, 0), (1, 1, 1), RED)
    tail = _box((0.2, 0.9, 0.1), (0.8, 1.4, 0.4), BLUE)  # dips into the back of the body
    head = _box((0.1, -0.5, 0.8), (0.9, 0.5, 1.5), RED)  # sits half inside the body's top
    path = _glb(tmp_path / "m.glb", [body, tail, head])
    res = run(path, tmp_path / "x.pdf", Settings(height_mm=80, search_seconds=1.0))
    assert any(w["code"] == "overlap_trimmed" for w in res.warnings)
    assert not any(w["code"] == "flaps_missing" for w in res.warnings)
    tree = res.preview["tree"]
    assert tree["residual"] < 1e-4 and tree["steps"][-1]["kind"] == "done"
    for i in range(len(tree["steps"])):
        assert evaluate_steps(tree, i, 1.0)[..., 1].min() > -1e-6  # nothing under the desk


def test_shape_mesh_reports_the_trim(tmp_path):
    body = _box((0, 0, 0), (1, 1, 1), RED)
    pole = _box((0.3, 0.3, -0.5), (0.7, 0.7, 1.5), BLUE)
    base = load_base(_glb(tmp_path / "s.glb", [body, pole]))
    warnings: list = []
    shape_mesh(base, Settings(height_mm=60), warnings)
    assert [w["code"] for w in warnings] == ["overlap_trimmed"]


def test_the_old_cat_with_its_tail_through_the_head_is_trimmed(tmp_path):
    """The cat once had a tail that ran up through the back of its head; paper cannot do that."""
    from kamicraft.samples import _painted_box

    body = _painted_box(-0.4, 0.4, -0.3, 0.3, 0, 0.8, (240, 150, 70))
    head = _painted_box(-0.52, 0.52, -0.4, 0.32, 0.8, 1.45, (240, 150, 70))
    tail = _box((-0.08, 0.3, 0.08), (0.08, 0.44, 1.1), (205, 110, 45, 255))
    path = _glb(tmp_path / "cat.glb", [*body, *head, tail])
    mesh = load_base(path)
    assert [w["code"] for w in mesh.notes] == ["overlap_trimmed"]
    shared = 0.16 * 0.02 * 0.3  # the part of the tail that was inside the head
    whole = 0.8 * 0.6 * 0.8 + 1.04 * 0.72 * 0.65 + 0.16 * 0.14 * 1.02
    assert _parts_volume(mesh) == pytest.approx(whole - shared, rel=1e-3)
    res = run(path, tmp_path / "x.pdf", Settings(height_mm=100, search_seconds=1.0))
    tree = res.preview["tree"]
    assert tree["residual"] < 1e-4 and not any(w["code"] == "flaps_missing" for w in res.warnings)


def test_no_sample_has_parts_passing_through_each_other(tmp_path):
    from kamicraft import samples

    on_purpose = {"car"}  # its wheels start inside the body and are trimmed to it
    for p in samples.write_all(tmp_path):
        if p.stem not in on_purpose:
            assert load_base(p).notes == [], f"{p.stem} has overlapping parts"  # models are built clean


def test_sample_pictures_are_sharp_and_stay_lossless(tmp_path):
    import base64
    import io

    from kamicraft import samples
    from kamicraft.pipeline import run as run_pipeline
    from PIL import Image

    path = samples.write_all(tmp_path)[[s.id for s in samples.CATALOG].index("dice")]
    mesh = load_base(path)
    assert mesh.has_texture() and all(max(t.size) >= 1000 for t in mesh.textures)
    res = run_pipeline(path, tmp_path / "x.pdf", Settings(height_mm=100, search_seconds=0.5))
    urls = res.preview["model3d"]["textures"]
    assert urls and all(u.startswith("data:image/png;base64,") for u in urls)  # flat art: no JPEG noise
    img = Image.open(io.BytesIO(base64.b64decode(urls[0].split(",", 1)[1])))
    assert max(img.size) >= 1000
