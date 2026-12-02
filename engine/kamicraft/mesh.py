"""Internal mesh type, model loading, repair, scaling and simplification."""

from __future__ import annotations

import tempfile
import zipfile
from dataclasses import dataclass, field
from pathlib import Path

import numpy as np
import trimesh
from PIL import Image

from .errors import KamiError
from .settings import Settings

MODEL_EXTS = {".glb", ".gltf", ".obj", ".stl", ".ply"}
DEFAULT_COLOR = (236, 236, 236)
MAX_TEXTURE_PX = 2048


@dataclass
class Mesh:
    """Triangle mesh. Vertices may be duplicated (UV seams); `topo` welds them for adjacency."""

    vertices: np.ndarray  # (V,3) float64
    faces: np.ndarray  # (F,3) int, indexes `vertices`
    uv: np.ndarray  # (V,2) float, per vertex (zeros when untextured)
    tex_index: np.ndarray  # (F,) int, -1 = untextured
    textures: list[Image.Image] = field(default_factory=list)
    face_colors: np.ndarray | None = None  # (F,3) uint8 flat/fallback color per face
    name: str = "model"
    topo: np.ndarray | None = None  # (V,) welded vertex id
    up_index: int = 2  # axis treated as "height" (set by scale_to_height)
    src_suffix: str = ""  # file type it was loaded from (".glb", ".obj", ...)
    notes: list[dict] = field(default_factory=list)  # warnings from loading, shown with the result

    def corner_xyz(self) -> np.ndarray:
        return self.vertices[self.faces]  # (F,3,3)

    def welded_faces(self) -> np.ndarray:
        return self.topo[self.faces]

    def copy(self) -> Mesh:
        """Independent copy of the arrays (textures are shared; nothing edits them in place)."""
        return Mesh(
            vertices=self.vertices.copy(), faces=self.faces.copy(), uv=self.uv.copy(),
            tex_index=self.tex_index.copy(), textures=list(self.textures),
            face_colors=None if self.face_colors is None else self.face_colors.copy(),
            name=self.name, topo=None if self.topo is None else self.topo.copy(),
            up_index=self.up_index, src_suffix=self.src_suffix, notes=list(self.notes),
        )

    def has_texture(self) -> bool:
        return bool(self.textures) and bool((self.tex_index >= 0).any())


# ----------------------------------------------------------------------------- loading


def _extract_zip(path: Path, dest: Path) -> Path:
    total = 0
    with zipfile.ZipFile(path) as z:
        for info in z.infolist():
            target = (dest / info.filename).resolve()
            if not str(target).startswith(str(dest.resolve())):
                raise KamiError("load_failed", "unsafe zip entry")
            total += info.file_size
            if total > 300 * 1024 * 1024:
                raise KamiError("load_failed", "zip too large")
        z.extractall(dest)
    models = sorted(p for p in dest.rglob("*") if p.suffix.lower() in MODEL_EXTS)
    if not models:
        raise KamiError("load_failed", "no model in zip")
    # prefer glb/gltf, then obj
    models.sort(key=lambda p: [".glb", ".gltf", ".obj", ".ply", ".stl"].index(p.suffix.lower()))
    return models[0]


def _texture_of(material) -> Image.Image | None:
    for attr in ("baseColorTexture", "image"):
        img = getattr(material, attr, None)
        if img is not None and not _is_placeholder(img):
            return img
    return None


def _is_placeholder(img: Image.Image) -> bool:
    """trimesh invents a tiny uniform gray image for materials without a texture file
    (e.g. an OBJ whose .mtl is missing). It is not real artwork, so ignore it."""
    if max(img.size) > 8:
        return False
    arr = np.asarray(img.convert("RGB"))
    return bool((arr == arr.reshape(-1, 3)[0]).all())


def _prepare_texture(img: Image.Image) -> Image.Image:
    if img.mode in ("RGBA", "LA", "P"):
        img = img.convert("RGBA")
        bg = Image.new("RGB", img.size, (255, 255, 255))
        bg.paste(img, mask=img.split()[-1])
        img = bg
    else:
        img = img.convert("RGB")
    if max(img.size) > MAX_TEXTURE_PX:
        img.thumbnail((MAX_TEXTURE_PX, MAX_TEXTURE_PX), Image.LANCZOS)
    return img


def load_mesh(path: str | Path) -> Mesh:
    path = Path(path)
    tmp = None
    if path.suffix.lower() == ".zip":
        tmp = tempfile.TemporaryDirectory(prefix="kamicraft_zip_")
        path = _extract_zip(path, Path(tmp.name))
    if path.suffix.lower() not in MODEL_EXTS:
        raise KamiError("unsupported_format", path.suffix)
    try:
        loaded = trimesh.load(str(path))
        geoms = loaded.dump(concatenate=False) if isinstance(loaded, trimesh.Scene) else [loaded]
    except Exception as exc:  # noqa: BLE001 - any parser failure is a user-facing load error
        if tmp is not None:
            tmp.cleanup()
        raise KamiError("load_failed", str(exc)) from exc

    verts, faces, uvs, tex_idx, colors = [], [], [], [], []
    textures: list[Image.Image] = []
    offset = 0
    for g in geoms:
        if not isinstance(g, trimesh.Trimesh) or len(g.faces) == 0:
            continue
        v = np.asarray(g.vertices, dtype=np.float64)
        f = np.asarray(g.faces, dtype=np.int64)
        vis = g.visual
        uv = np.zeros((len(v), 2))
        ti = -1
        if getattr(vis, "kind", None) == "texture":
            img = _texture_of(vis.material)
            if img is not None and getattr(vis, "uv", None) is not None:
                uv = np.asarray(vis.uv, dtype=np.float64)
                textures.append(_prepare_texture(img))
                ti = len(textures) - 1
        defined = bool(getattr(vis, "defined", False))
        if defined:
            try:
                src = vis.to_color() if hasattr(vis, "to_color") else vis
                fc = np.asarray(src.face_colors)[:, :3].astype(np.uint8)
            except Exception:  # noqa: BLE001
                fc = np.tile(np.array(DEFAULT_COLOR, np.uint8), (len(f), 1))
        else:
            fc = np.tile(np.array(DEFAULT_COLOR, np.uint8), (len(f), 1))
        verts.append(v)
        faces.append(f + offset)
        uvs.append(uv)
        tex_idx.append(np.full(len(f), ti, dtype=np.int64))
        colors.append(fc)
        offset += len(v)
    if not faces:
        raise KamiError("no_geometry")
    mesh = Mesh(
        vertices=np.vstack(verts),
        faces=np.vstack(faces),
        uv=np.vstack(uvs),
        tex_index=np.concatenate(tex_idx),
        textures=textures,
        face_colors=np.vstack(colors),
        name=path.stem,
    )
    mesh.src_suffix = path.suffix.lower()
    if tmp is not None:
        tmp.cleanup()
    return mesh


# ----------------------------------------------------------------------------- repair


def weld(mesh: Mesh) -> None:
    """Assign welded vertex ids by position (UV-split vertices share an id)."""
    diag = float(np.linalg.norm(np.ptp(mesh.vertices, axis=0))) or 1.0
    q = np.round(mesh.vertices / (diag * 1e-7)).astype(np.int64)
    _, inverse = np.unique(q, axis=0, return_inverse=True)
    mesh.topo = inverse.reshape(-1)


def _select_faces(mesh: Mesh, keep: np.ndarray) -> None:
    mesh.faces = mesh.faces[keep]
    mesh.tex_index = mesh.tex_index[keep]
    if mesh.face_colors is not None:
        mesh.face_colors = mesh.face_colors[keep]


def repair(mesh: Mesh) -> None:
    """Drop degenerate faces, then make winding consistent and outward-facing."""
    weld(mesh)
    tf = mesh.welded_faces()
    p = mesh.corner_xyz()
    area = 0.5 * np.linalg.norm(np.cross(p[:, 1] - p[:, 0], p[:, 2] - p[:, 0]), axis=1)
    diag = float(np.linalg.norm(np.ptp(mesh.vertices, axis=0))) or 1.0
    keep = (area > (diag * 1e-6) ** 2) & (tf[:, 0] != tf[:, 1]) & (tf[:, 1] != tf[:, 2]) & (
        tf[:, 0] != tf[:, 2]
    )
    if not keep.all():
        _select_faces(mesh, keep)
        tf = mesh.welded_faces()
    if len(mesh.faces) == 0:
        raise KamiError("no_geometry")

    # winding / outward normals, computed on the welded mesh then mapped back
    uniq, first = np.unique(mesh.topo, return_index=True)
    wverts = np.zeros((uniq.max() + 1, 3))
    wverts[mesh.topo] = mesh.vertices
    tm = trimesh.Trimesh(vertices=wverts, faces=tf.copy(), process=False)
    try:
        trimesh.repair.fix_winding(tm)
        trimesh.repair.fix_normals(tm, multibody=True)
    except Exception:  # noqa: BLE001 - best effort; unfolding still works on odd meshes
        return
    flipped = tm.faces[:, 0] != tf[:, 0]  # trimesh reverses a face -> corner 0 changes
    if flipped.any():
        mesh.faces[flipped] = mesh.faces[flipped][:, [0, 2, 1]]


def scale_to_height(mesh: Mesh, settings: Settings, src_suffix: str | None = None) -> float:
    """Scale so the extent along the up axis equals `height_mm`; stores the axis on the mesh."""
    suffix = src_suffix or mesh.src_suffix
    axis = settings.up_axis
    if axis == "auto":
        axis = "y" if suffix in (".glb", ".gltf") else "z"
    mesh.up_index = "xyz".index(axis)
    ext = np.ptp(mesh.vertices, axis=0)
    h = float(ext[mesh.up_index])
    if h < 1e-9:
        h = float(ext.max())
    if h < 1e-9:
        raise KamiError("no_geometry")
    s = settings.height_mm / h
    mesh.vertices = (mesh.vertices - mesh.vertices.min(axis=0)) * s
    return s


# ----------------------------------------------------------------------------- simplify


def face_flat_colors(mesh: Mesh) -> np.ndarray:
    """Mean color per face (sampled at the UV centroid for textured faces)."""
    colors = mesh.face_colors.copy()
    for ti, img in enumerate(mesh.textures):
        sel = np.where(mesh.tex_index == ti)[0]
        if len(sel) == 0:
            continue
        uv = mesh.uv[mesh.faces[sel]].mean(axis=1)
        arr = np.asarray(img)
        h, w = arr.shape[:2]
        x = np.clip((uv[:, 0] % 1.0) * w, 0, w - 1).astype(int)
        y = np.clip((1.0 - (uv[:, 1] % 1.0)) * h, 0, h - 1).astype(int)
        colors[sel] = arr[y, x, :3]
    return colors


@dataclass
class _Rings:
    """A surface of revolution read from a mesh: rings (or poles) along a profile chain."""

    chain: list[int]  # ring ids in order along the profile
    n: int  # vertices per ring (sections)
    pos: dict[tuple[int, int], np.ndarray]  # (ring, column) -> position
    pole_pos: dict[int, np.ndarray]  # ring id -> position, for rings of radius 0
    ring_v: dict[int, float]  # mean texture v of each ring (0 when untextured)
    uv_ok: bool  # the texture maps u by angle and v by ring, so it can be rebuilt
    start: int = 0  # original column where the texture's u is 0 (the texture seam)
    sign: int = 1  # +1 if u grows with the column index, -1 if it shrinks


def _read_rings(mesh: Mesh) -> _Rings | None:
    """Recognise an evenly divided surface of revolution about the up axis, or return None."""
    topo = mesh.topo
    nW = int(topo.max()) + 1
    wpos = np.zeros((nW, 3))
    wpos[topo] = mesh.vertices
    ax = mesh.up_index
    o = [i for i in range(3) if i != ax]
    lo, hi = wpos.min(axis=0), wpos.max(axis=0)
    c = (lo + hi) / 2
    tol = 1e-4 * float(np.linalg.norm(hi - lo))
    h = wpos[:, ax]
    x, y = wpos[:, o[0]] - c[o[0]], wpos[:, o[1]] - c[o[1]]
    r, th = np.hypot(x, y), np.arctan2(y, x)
    key = np.stack([np.round(h / tol), np.round(r / tol)], axis=1).astype(np.int64)
    _, ring_of = np.unique(key, axis=0, return_inverse=True)
    ring_of = ring_of.reshape(-1)
    K = int(ring_of.max()) + 1
    if K < 2 or K > 400:
        return None
    count = np.bincount(ring_of, minlength=K)
    ring_r = np.bincount(ring_of, weights=r, minlength=K) / count
    pole = ring_r < tol * 10
    if (count[pole] != 1).any():
        return None
    sections = {int(n) for n in count[~pole]}
    if len(sections) != 1:
        return None
    n = sections.pop()
    if n < 8:
        return None
    # equally spaced columns, lined up from ring to ring
    spacing = 2 * np.pi / n
    non_pole = ~pole[ring_of]
    ref = th[np.argmax(non_pole)]
    frac = (th[non_pole] - ref) / spacing
    if (np.abs(frac - np.round(frac)) > 0.02).any():
        return None
    col = np.zeros(nW, dtype=np.int64)
    col[non_pole] = np.mod(np.round(frac).astype(np.int64), n)
    pos = {(int(ring_of[w]), int(col[w])): wpos[w] for w in range(nW) if non_pole[w]}
    if len(pos) != n * int((~pole).sum()):
        return None
    pole_pos = {int(ring_of[w]): wpos[w] for w in range(nW) if not non_pole[w]}
    # profile chain: neighbouring rings must form one simple path
    nbrs: dict[int, set[int]] = {k: set() for k in range(K)}
    tf = topo[mesh.faces]
    for tri in tf:
        for i in range(3):
            a, b = int(ring_of[tri[i]]), int(ring_of[tri[(i + 1) % 3]])
            if a != b:
                nbrs[a].add(b)
                nbrs[b].add(a)
    if any(len(v) > 2 for v in nbrs.values()):
        return None
    ends = [k for k, v in nbrs.items() if len(v) == 1]
    if len(ends) != 2:
        return None
    chain = [ends[0]]
    while len(chain) < K:
        nxt = [k for k in nbrs[chain[-1]] if k not in chain]
        if not nxt:
            return None
        chain.append(nxt[0])
    # can the texture be rebuilt? u must follow the angle and v must be constant on a ring
    uv_ok = True
    start = 0
    sign = 1
    ring_v: dict[int, float] = {k: 0.0 for k in range(K)}
    if mesh.has_texture():
        vids = np.unique(mesh.faces[mesh.tex_index >= 0])
        vv: dict[int, list[float]] = {}
        cols: list[int] = []
        us: list[float] = []
        for vi in vids:
            w = int(topo[vi])
            kk = int(ring_of[w])
            vv.setdefault(kk, []).append(float(mesh.uv[vi, 1]))
            if not pole[kk]:
                cols.append(int(col[w]))
                us.append(float(mesh.uv[vi, 0]) * n)
        uv_ok = False
        for sgn in (1, -1):  # u * n = sgn * column + off (mod n), the same off for every vertex
            resid = [u - sgn * c for u, c in zip(us, cols, strict=True)]
            if not resid:
                break
            off = round(resid[0])
            if max(abs(((x - off + n / 2) % n) - n / 2) for x in resid) < 0.01:
                uv_ok, sign, start = True, sgn, (-sgn * off) % n
                break
        for kk, vals in vv.items():
            if np.ptp(vals) > 1e-3 and not pole[kk]:
                uv_ok = False
            ring_v[kk] = float(np.mean(vals))
    return _Rings(chain, n, pos, pole_pos, ring_v, uv_ok, start, sign)


def simplify_revolution(mesh: Mesh, target_faces: int, warnings: list[dict]) -> bool:
    """Reduce a surface of revolution (cone, cylinder, bowl, ...) to fewer, evenly spaced sides.

    Every m-th column is kept, so all sides stay the same width and every strip stays one planar
    quad. Quadric decimation would leave a ragged mix of triangles instead."""
    from scipy.spatial import cKDTree

    info = _read_rings(mesh)
    if info is None:
        return False
    chain, n = info.chain, info.n
    pole = {k for k in chain if k in info.pole_pos}
    per_column = sum(1 if (a in pole or b in pole) else 2
                     for a, b in zip(chain, chain[1:], strict=False))
    def pick(start: int) -> list[int]:
        return [m for m in range(2, n // 3 + 1)
                if n % m == 0 and start % m == 0 and (n // m) * per_column <= target_faces]

    keep_tex = mesh.has_texture() and info.uv_ok
    choices = pick(info.start) if keep_tex else []
    if not choices:  # no even spacing keeps the texture seam on a kept column
        keep_tex = False
        choices = pick(0)
    if not choices:
        return False
    m = choices[0]
    n2 = n // m
    first = info.start if keep_tex else 0
    step = info.sign if keep_tex else 1

    colors = face_flat_colors(mesh)
    tree = cKDTree(mesh.corner_xyz().mean(axis=1))
    verts: list[np.ndarray] = []
    uvs: list[tuple[float, float]] = []
    ring_ids: dict[tuple[int, int], int] = {}

    def vertex(k: int, c: int) -> int:
        """Ring vertex k at new column c; column n2 repeats column 0 (the texture seam)."""
        key = (k, c)
        if key not in ring_ids:
            ring_ids[key] = len(verts)
            verts.append(info.pos[(k, (first + step * c * m) % n)])
            uvs.append((c / n2, info.ring_v[k]))
        return ring_ids[key]

    def pole_vertex(k: int, c: int) -> int:
        verts.append(info.pole_pos[k])
        uvs.append(((c + 0.5) / n2, info.ring_v[k]))
        return len(verts) - 1

    tris: list[tuple[int, int, int]] = []
    for a, b in zip(chain, chain[1:], strict=False):
        if a in pole and b in pole:
            return False
        for c in range(n2):
            if a in pole:
                tris.append((pole_vertex(a, c), vertex(b, c), vertex(b, c + 1)))
            elif b in pole:
                tris.append((vertex(a, c), vertex(a, c + 1), pole_vertex(b, c)))
            else:
                tris.append((vertex(a, c), vertex(a, c + 1), vertex(b, c + 1)))
                tris.append((vertex(a, c), vertex(b, c + 1), vertex(b, c)))
    V = np.array(verts)
    F = np.array(tris, dtype=np.int64)
    P = V[F]
    _, nearest = tree.query(P.mean(axis=1))
    # wind every face like the original surface around it (outward stays outward)
    orig = mesh.corner_xyz()[nearest]
    n_old = np.cross(orig[:, 1] - orig[:, 0], orig[:, 2] - orig[:, 0])
    n_new = np.cross(P[:, 1] - P[:, 0], P[:, 2] - P[:, 0])
    flip = (n_old * n_new).sum(axis=1) < 0
    F[flip] = F[flip][:, [0, 2, 1]]

    before = int(len(mesh.faces))
    had_texture = mesh.has_texture()
    tex_index = mesh.tex_index[nearest]
    mesh.vertices, mesh.faces = V, F
    mesh.uv = np.array(uvs)
    mesh.face_colors = colors[nearest]
    if keep_tex:
        mesh.tex_index = tex_index
    else:
        mesh.tex_index = np.full(len(F), -1, dtype=np.int64)
        mesh.textures = []
    repair(mesh)
    note: dict = {"code": "simplified", "from": before, "to": int(len(mesh.faces)), "even": True}
    if had_texture and not keep_tex:
        note["textureLost"] = True
    warnings.append(note)
    return True


def simplify(mesh: Mesh, target_faces: int, warnings: list[dict]) -> None:
    """Quadric decimation. Colors are carried over as flat per-face colors (low-poly look)."""
    if len(mesh.faces) <= target_faces:
        return
    if simplify_revolution(mesh, target_faces, warnings):
        return
    import fast_simplification
    from scipy.spatial import cKDTree

    orig_before = len(mesh.faces)
    had_texture = mesh.has_texture()
    colors = face_flat_colors(mesh)
    centroids = mesh.corner_xyz().mean(axis=1)
    tf = mesh.welded_faces()
    uniq, inv = np.unique(tf.ravel(), return_inverse=True)
    wverts = np.zeros((len(uniq), 3))
    wverts[inv] = mesh.vertices[mesh.faces.ravel()]
    wfaces = inv.reshape(-1, 3)
    reduction = min(0.99, max(0.0, 1.0 - target_faces / len(wfaces)))
    v2, f2 = fast_simplification.simplify(wverts, wfaces, target_reduction=reduction)
    new = Mesh(
        vertices=np.asarray(v2, dtype=np.float64),
        faces=np.asarray(f2, dtype=np.int64),
        uv=np.zeros((len(v2), 2)),
        tex_index=np.full(len(f2), -1, dtype=np.int64),
        textures=[],
        name=mesh.name,
    )
    c2 = new.corner_xyz().mean(axis=1)
    _, nearest = cKDTree(centroids).query(c2)
    new.face_colors = colors[nearest]
    mesh.vertices, mesh.faces, mesh.uv = new.vertices, new.faces, new.uv
    mesh.tex_index, mesh.textures, mesh.face_colors = new.tex_index, [], new.face_colors
    repair(mesh)
    warnings.append(
        {"code": "simplified", "from": orig_before, "to": int(len(mesh.faces))}
        | ({"textureLost": True} if had_texture else {})
    )
