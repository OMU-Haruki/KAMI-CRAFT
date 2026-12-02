"""Parts that pass through each other.

A model made of several closed parts (a cat whose tail runs through its head) cannot be built from
paper as it is: the tail would have to be cut. The smaller part is trimmed to the bigger one's
surface (B := B - A). What is left of B is still closed, and its new cap lies flat on A's surface,
hidden and glued there, like the underside of the roof of a house. The whole model is then a set of
solids that only touch, which the unfolder and the build guide already handle.
"""

from __future__ import annotations

import numpy as np
import trimesh
from scipy.sparse import coo_matrix
from scipy.sparse.csgraph import connected_components

from .mesh import Mesh, face_flat_colors, repair

MAX_PARTS = 300
MAX_FACES = 60_000
SHARED_VOLUME = 1e-6  # of the smaller part: less than this is only touching (or float noise)
SLIVER = 1e-4  # of the part before trimming: smaller leftovers are dropped
PLANE_EPS = 1e-6  # relative to the model size


def _parts(mesh: Mesh) -> tuple[int, np.ndarray]:
    """Number of connected parts and the part of every face (by welded vertices)."""
    tf = mesh.welded_faces()
    n = int(tf.max()) + 1
    a = np.concatenate([tf[:, 0], tf[:, 1], tf[:, 2]])
    b = np.concatenate([tf[:, 1], tf[:, 2], tf[:, 0]])
    graph = coo_matrix((np.ones(len(a)), (a, b)), shape=(n, n))
    count, label = connected_components(graph, directed=False)
    return int(count), label[tf[:, 0]]


def _solid(mesh: Mesh, face_ids: np.ndarray) -> trimesh.Trimesh | None:
    """The part as a closed solid, or None when it has no inside (an open sheet)."""
    tf = mesh.welded_faces()[face_ids]
    uniq, inv = np.unique(tf.ravel(), return_inverse=True)
    verts = np.zeros((len(uniq), 3))
    verts[inv] = mesh.vertices[mesh.faces[face_ids].ravel()]
    tm = trimesh.Trimesh(verts, inv.reshape(-1, 3), process=False)
    if not (tm.is_watertight and tm.is_winding_consistent) or tm.volume <= 0:
        return None
    return tm


def _overlap(a: trimesh.Trimesh, b: trimesh.Trimesh, smaller_volume: float) -> bool:
    lo = np.maximum(a.bounds[0], b.bounds[0])
    hi = np.minimum(a.bounds[1], b.bounds[1])
    if (hi - lo <= 0).any():
        return False
    try:
        shared = trimesh.boolean.intersection([a, b], engine="manifold")
    except Exception:  # noqa: BLE001 - a failed boolean leaves the pair as it is
        return False
    if len(shared.faces) == 0:
        return False
    with np.errstate(invalid="ignore", divide="ignore"):  # a flat sliver has no centre of mass
        volume = abs(shared.volume)
    return bool(volume > SHARED_VOLUME * smaller_volume)


def _barycentric(p: np.ndarray, tri: np.ndarray) -> np.ndarray:
    """Barycentric coordinates of points p (N,3) in triangle tri (3,3), measured in its plane."""
    a, b, c = tri
    v0, v1 = b - a, c - a
    d00, d01, d11 = v0 @ v0, v0 @ v1, v1 @ v1
    w = p - a
    d20, d21 = w @ v0, w @ v1
    den = d00 * d11 - d01 * d01
    if abs(den) < 1e-30:
        return np.tile([1.0, 0.0, 0.0], (len(p), 1))
    v = (d11 * d20 - d01 * d21) / den
    u = (d00 * d21 - d01 * d20) / den
    return np.stack([1.0 - v - u, v, u], axis=1)


def _transfer(mesh: Mesh, flat: np.ndarray, tris: np.ndarray, own: np.ndarray, eps: float):
    """Colour, picture and UVs for new triangles, taken from the original faces they lie on.
    A triangle on a face of its own part keeps that face's picture; one of the new caps (lying on
    another part) takes that face's plain colour."""
    corners = mesh.vertices[mesh.faces]  # (F,3,3)
    nrm = np.cross(corners[:, 1] - corners[:, 0], corners[:, 2] - corners[:, 0])
    nrm /= np.maximum(np.linalg.norm(nrm, axis=1, keepdims=True), 1e-30)
    n_new = len(tris)
    tex = np.full(n_new, -1, np.int64)
    color = np.zeros((n_new, 3), np.uint8)
    uv = np.zeros((n_new, 3, 2))
    everything = np.arange(len(mesh.faces))
    for i, tri in enumerate(tris):
        c = tri.mean(axis=0)
        n = np.cross(tri[1] - tri[0], tri[2] - tri[0])
        n /= max(np.linalg.norm(n), 1e-30)
        match, picture = None, False
        for pool, sign, pic in ((own, 1.0, True), (everything, -1.0, False)):
            ok = (nrm[pool] @ n) * sign > 0.999
            ok &= np.abs(np.einsum("ij,ij->i", nrm[pool], c - corners[pool, 0])) < eps
            for f in pool[ok]:
                w = _barycentric(c[None], corners[f])[0]
                if (w > -1e-6).all():
                    match, picture = int(f), pic
                    break
            if match is not None:
                break
        if match is None:  # no face under it (a rounding corner case): the nearest face of its own part
            match = int(own[np.argmin(np.linalg.norm(corners[own].mean(axis=1) - c, axis=1))])
            picture = True
        color[i] = flat[match]
        if picture and mesh.tex_index[match] >= 0:
            tex[i] = mesh.tex_index[match]
            w = _barycentric(tri, corners[match])
            uv[i] = w @ mesh.uv[mesh.faces[match]]
    return tex, color, uv


def trim_overlaps(mesh: Mesh, warnings: list[dict]) -> None:
    """Trim parts that pass through a bigger part (see the module doc). Edits `mesh` in place and
    leaves it untouched when nothing overlaps, so touching parts and single bodies never change."""
    if len(mesh.faces) > MAX_FACES:
        return
    count, part = _parts(mesh)
    if not 2 <= count <= MAX_PARTS:
        return
    solids = []
    for p in range(count):
        ids = np.where(part == p)[0]
        tm = _solid(mesh, ids)
        if tm is not None:
            solids.append((ids, tm))
    if len(solids) < 2:
        return
    solids.sort(key=lambda s: -s[1].volume)

    done: list[tuple[trimesh.Trimesh, np.ndarray, bool]] = []
    trims = 0
    for ids, tm in solids:
        pieces, changed, vol0 = [tm], False, tm.volume
        for q, _, _ in done:
            nxt = []
            for p in pieces:
                if not _overlap(q, p, p.volume):
                    nxt.append(p)
                    continue
                try:
                    cut = trimesh.boolean.difference([p, q], engine="manifold")
                except Exception:  # noqa: BLE001
                    nxt.append(p)
                    continue
                trims += 1
                changed = True
                nxt += [s for s in cut.split(only_watertight=False) if s.volume > SLIVER * vol0]
            pieces = nxt
        done += [(p, ids, changed) for p in pieces]
    if trims == 0:
        return

    flat = face_flat_colors(mesh)
    diag = float(np.linalg.norm(np.ptp(mesh.vertices, axis=0))) or 1.0
    keep = np.ones(len(mesh.faces), bool)
    new_tris, new_tex, new_col, new_uv = [], [], [], []
    for piece, ids, changed in done:
        if not changed:
            continue
        keep[ids] = False
        tris = piece.vertices[piece.faces]
        tex, col, uv = _transfer(mesh, flat, tris, ids, diag * PLANE_EPS)
        new_tris.append(tris)
        new_tex.append(tex)
        new_col.append(col)
        new_uv.append(uv)
    tris = np.concatenate(new_tris)
    n_old = len(mesh.vertices)
    verts = np.vstack([mesh.vertices, tris.reshape(-1, 3)])
    uvs = np.vstack([mesh.uv, np.concatenate(new_uv).reshape(-1, 2)])
    faces = np.vstack([mesh.faces[keep], (n_old + np.arange(len(tris) * 3)).reshape(-1, 3)])
    mesh.tex_index = np.concatenate([mesh.tex_index[keep], np.concatenate(new_tex)])
    mesh.face_colors = np.vstack([mesh.face_colors[keep], np.concatenate(new_col)])
    used, inverse = np.unique(faces, return_inverse=True)  # drop the vertices of the removed faces
    mesh.vertices, mesh.uv = verts[used], uvs[used]
    mesh.faces = inverse.reshape(-1, 3)
    repair(mesh)
    warnings.append({"code": "overlap_trimmed", "count": trims})
