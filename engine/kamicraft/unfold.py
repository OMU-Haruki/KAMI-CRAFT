"""Unfolding: choose which edges to fold or cut and flatten the surface into 2D islands.

Faces that lie in one plane are grouped into *patches* (an L-shaped end face stays one L, not
several triangles). Patches are laid out flat once and then placed as rigid units by Prim-style
region growing over the patch graph: each step joins the cheapest frontier edge, places the next
patch in the plane of its neighbour and rejects it if it would overlap the island, touch it along
an edge that is not a real joint, or no longer fit on a page. Rejected patches are reached through
another edge or start a new island. `search.py` runs many such growths and keeps the best one.
"""

from __future__ import annotations

import heapq
import math
from dataclasses import dataclass, field

import numpy as np
from shapely.geometry import MultiPoint

from .errors import KamiError
from .mesh import Mesh
from .settings import Settings

EPS_OVERLAP = 1e-3  # mm; overlaps shallower than this count as touching
EPS_JOIN = 1e-3  # mm; copies of an edge closer than this are the same fold
TOUCH_MIN_LEN = 0.1  # mm; two non-joined edges sharing a segment longer than this are rejected


# ----------------------------------------------------------------------------- topology


@dataclass
class Topology:
    tf: np.ndarray  # (F,3) welded vertex ids
    P: np.ndarray  # (F,3,3) corner positions (mm)
    normals: np.ndarray  # (F,3)
    area: np.ndarray  # (F,)
    # nbr[f][k] = (g, kg) for the manifold edge (tf[f,k], tf[f,k+1]); None otherwise
    nbr: list[list[tuple[int, int] | None]]
    nonmanifold: int
    # per face-edge metrics (only meaningful where nbr is set)
    angle: np.ndarray  # (F,3) degrees between normals, 0 = flat
    convex: np.ndarray  # (F,3) bool
    seam: np.ndarray  # (F,3) bool (texture/color discontinuity)
    length: np.ndarray  # (F,3) 3D edge length
    median_edge: float = 1.0
    # filled by prepare_patches()
    region: np.ndarray | None = None  # (F,) smooth-region id (neighbours bending < smooth_deg)
    region_patches: np.ndarray | None = None  # (R,) how many patches each region contains
    patch: np.ndarray | None = None  # (F,) patch id of each face
    patches: list[list[int]] = field(default_factory=list)  # faces of each patch
    plocal: np.ndarray | None = None  # (F,3,2) 2D corner positions in the patch's own frame


def build_topology(mesh: Mesh) -> Topology:
    tf = mesh.welded_faces()
    P = mesh.corner_xyz()
    F = len(tf)
    cr = np.cross(P[:, 1] - P[:, 0], P[:, 2] - P[:, 0])
    area = 0.5 * np.linalg.norm(cr, axis=1)
    normals = cr / (2 * area[:, None])
    edges: dict[tuple[int, int], list[tuple[int, int]]] = {}
    for f in range(F):
        for k in range(3):
            a, b = int(tf[f, k]), int(tf[f, (k + 1) % 3])
            edges.setdefault((a, b) if a < b else (b, a), []).append((f, k))
    nbr: list[list[tuple[int, int] | None]] = [[None] * 3 for _ in range(F)]
    angle = np.zeros((F, 3))
    convex = np.zeros((F, 3), dtype=bool)
    seam = np.zeros((F, 3), dtype=bool)
    length = np.linalg.norm(P[:, [1, 2, 0]] - P, axis=2)
    nonmanifold = 0
    colors = mesh.face_colors
    for lst in edges.values():
        if len(lst) > 2:
            nonmanifold += 1
            continue
        if len(lst) != 2:
            continue
        (f, kf), (g, kg) = lst
        nbr[f][kf] = (g, kg)
        nbr[g][kg] = (f, kf)
        cosang = float(np.clip(np.dot(normals[f], normals[g]), -1.0, 1.0))
        ang = math.degrees(math.acos(cosang))
        s = float(np.dot(normals[f], P[g][(kg + 2) % 3] - P[f][kf]))
        cx = s < -1e-9
        # seam: UV discontinuity, texture switch or flat-color change
        fa, fb = mesh.faces[f, kf], mesh.faces[f, (kf + 1) % 3]
        ga, gb = mesh.faces[g, (kg + 1) % 3], mesh.faces[g, kg]
        tex_f, tex_g = mesh.tex_index[f], mesh.tex_index[g]
        if tex_f != tex_g:
            sm = True
        elif tex_f >= 0:
            sm = bool(
                np.abs(mesh.uv[fa] - mesh.uv[ga]).max() > 1e-4
                or np.abs(mesh.uv[fb] - mesh.uv[gb]).max() > 1e-4
            )
        else:
            sm = bool(colors is not None and np.abs(colors[f].astype(int) - colors[g]).max() > 12)
        for ff, kk in ((f, kf), (g, kg)):
            angle[ff, kk] = ang
            convex[ff, kk] = cx
            seam[ff, kk] = sm
    med = float(np.median(length)) or 1.0
    return Topology(tf, P, normals, area, nbr, nonmanifold, angle, convex, seam, length, med)


def edge_cost(topo: Topology, f: int, k: int, settings: Settings) -> float:
    """Lower = joined earlier.

    Coplanar edges are free. Edges that only bend gently inside a smooth (curved) region are
    cheap, so a cone wall stays one continuous strip. Sharp edges cost more, concave edges and
    texture/colour seams prefer a cut, and long edges prefer to stay folds.
    """
    ang = topo.angle[f, k]
    if ang < settings.coplanar_deg:
        return 0.0
    g = topo.nbr[f][k][0]
    if topo.region is not None and topo.region[f] == topo.region[g]:
        base = 0.4 + ang / 90.0
    else:
        base = (1.0 if topo.convex[f, k] else 3.0) + ang / 90.0
    if topo.seam[f, k]:
        base += 10.0
    # long edges are preferably folds (long glued seams are fiddly)
    return base / math.sqrt(max(topo.length[f, k] / topo.median_edge, 0.05))


# ----------------------------------------------------------------------------- 2D helpers

Tri = tuple[tuple[float, float], tuple[float, float], tuple[float, float]]


def _tri_overlap(t1: Tri, t2: Tri, eps: float) -> bool:
    """Separating-axis test; touching or sub-eps overlap counts as no overlap."""
    for tri, other in ((t1, t2), (t2, t1)):
        for i in range(3):
            x0, y0 = tri[i]
            x1, y1 = tri[(i + 1) % 3]
            ax, ay = -(y1 - y0), x1 - x0
            n = math.hypot(ax, ay)
            if n < 1e-12:
                continue
            ax /= n
            ay /= n
            a = [ax * p[0] + ay * p[1] for p in tri]
            b = [ax * p[0] + ay * p[1] for p in other]
            if max(a) <= min(b) + eps or max(b) <= min(a) + eps:
                return False
    return True


def _as_tri(pts: np.ndarray) -> Tri:
    return ((pts[0, 0], pts[0, 1]), (pts[1, 0], pts[1, 1]), (pts[2, 0], pts[2, 1]))


def _shared_segment_len(a1, a2, b1, b2) -> float:
    """Length of the stretch where segments a1-a2 and b1-b2 lie on one line and overlap."""
    dx, dy = a2[0] - a1[0], a2[1] - a1[1]
    L = math.hypot(dx, dy)
    if L < 1e-9:
        return 0.0
    for b in (b1, b2):  # both endpoints of b must lie on the line through a
        if abs(dx * (b[1] - a1[1]) - dy * (b[0] - a1[0])) / L > EPS_JOIN:
            return 0.0
    t1 = ((b1[0] - a1[0]) * dx + (b1[1] - a1[1]) * dy) / L
    t2 = ((b2[0] - a1[0]) * dx + (b2[1] - a1[1]) * dy) / L
    return min(L, max(t1, t2)) - max(0.0, min(t1, t2))


def _illegal_touch(topo: Topology, f: int, pf: np.ndarray, g: int, pg: np.ndarray) -> bool:
    """True if faces f and g lie against each other along an edge that is not a real joint."""
    for ka in range(3):
        a1, a2 = pf[ka], pf[(ka + 1) % 3]
        for kb in range(3):
            b1, b2 = pg[kb], pg[(kb + 1) % 3]
            if _shared_segment_len(a1, a2, b1, b2) <= TOUCH_MIN_LEN:
                continue
            legit = (
                topo.nbr[f][ka] == (g, kb)
                and math.hypot(a1[0] - b2[0], a1[1] - b2[1]) < EPS_JOIN
                and math.hypot(a2[0] - b1[0], a2[1] - b1[1]) < EPS_JOIN
            )
            if not legit:
                return True
    return False


@dataclass
class Island:
    id: int
    faces: list[int] = field(default_factory=list)
    pos: dict[int, np.ndarray] = field(default_factory=dict)  # face -> (3,2)
    grid: dict[tuple[int, int], list[int]] = field(default_factory=dict)
    bounds: list[float] = field(default_factory=lambda: [1e18, 1e18, -1e18, -1e18])
    cell: float = 1.0

    def _cells(self, pts: np.ndarray):
        x0, y0 = pts.min(axis=0)
        x1, y1 = pts.max(axis=0)
        c = self.cell
        for i in range(int(math.floor(x0 / c)), int(math.floor(x1 / c)) + 1):
            for j in range(int(math.floor(y0 / c)), int(math.floor(y1 / c)) + 1):
                yield (i, j)

    def conflicts(self, topo: Topology, tris: list[tuple[int, np.ndarray]]) -> bool:
        """Would adding these (face, 2D triangle) pairs overlap the island or touch it illegally?"""
        for f, pts in tris:
            tri = _as_tri(pts)
            seen: set[int] = set()
            for cell in self._cells(pts):
                for g in self.grid.get(cell, ()):
                    if g in seen:
                        continue
                    seen.add(g)
                    pg = self.pos[g]
                    if _tri_overlap(tri, _as_tri(pg), EPS_OVERLAP):
                        return True
                    if _illegal_touch(topo, f, pts, g, pg):
                        return True
        return False

    def add(self, f: int, pts: np.ndarray) -> None:
        self.faces.append(f)
        self.pos[f] = pts
        for cell in self._cells(pts):
            self.grid.setdefault(cell, []).append(f)
        b = self.bounds
        b[0] = min(b[0], float(pts[:, 0].min()))
        b[1] = min(b[1], float(pts[:, 1].min()))
        b[2] = max(b[2], float(pts[:, 0].max()))
        b[3] = max(b[3], float(pts[:, 1].max()))

    def all_points(self) -> np.ndarray:
        return np.vstack([self.pos[f] for f in self.faces])


def _rect_fits(pts: np.ndarray, fit_w: float, fit_h: float) -> bool:
    """Does the minimum-area bounding rectangle of `pts` fit a (fit_w x fit_h) page?"""
    big, small = max(fit_w, fit_h), min(fit_w, fit_h)
    rect = np.asarray(MultiPoint(pts).minimum_rotated_rectangle.exterior.coords)
    e1 = np.linalg.norm(rect[1] - rect[0])
    e2 = np.linalg.norm(rect[2] - rect[1])
    return max(e1, e2) <= big and min(e1, e2) <= small


def _fits(isl: Island, new_pts: np.ndarray, fit_w: float, fit_h: float) -> bool:
    """Would the island still fit on a (fit_w x fit_h) page, at any rotation?"""
    b = isl.bounds
    x0 = min(b[0], float(new_pts[:, 0].min()))
    y0 = min(b[1], float(new_pts[:, 1].min()))
    x1 = max(b[2], float(new_pts[:, 0].max()))
    y1 = max(b[3], float(new_pts[:, 1].max()))
    w, h = x1 - x0, y1 - y0
    big, small = max(fit_w, fit_h), min(fit_w, fit_h)
    if (w <= fit_w and h <= fit_h) or (w <= fit_h and h <= fit_w):
        return True
    if max(w, h) > math.hypot(fit_w, fit_h) or min(w, h) > big:
        return False
    pts = np.vstack([isl.all_points(), new_pts]) if isl.faces else new_pts
    return _rect_fits(pts, big, small)


def place_seed(topo: Topology, f: int) -> np.ndarray:
    P = topo.P[f]
    d01 = np.linalg.norm(P[1] - P[0])
    d02 = np.linalg.norm(P[2] - P[0])
    d12 = np.linalg.norm(P[2] - P[1])
    x = (d02**2 + d01**2 - d12**2) / (2 * d01)
    y = math.sqrt(max(d02**2 - x * x, 0.0))
    return np.array([[0.0, 0.0], [d01, 0.0], [x, y]])


def place_across(topo: Topology, pos_u: np.ndarray, ku: int, v: int, kv: int) -> np.ndarray:
    """2D triangle for face v, hinged on edge ku of the already placed face u."""
    pa, pb = pos_u[ku], pos_u[(ku + 1) % 3]
    pu = pos_u[(ku + 2) % 3]
    P = topo.P[v]
    A, B, C = P[(kv + 1) % 3], P[kv], P[(kv + 2) % 3]
    ab = B - A
    t = float(np.dot(C - A, ab) / np.dot(ab, ab))
    h = float(np.linalg.norm((C - A) - t * ab))
    d = pb - pa
    L = float(np.linalg.norm(d))
    perp = np.array([-d[1], d[0]]) / L
    if d[0] * (pu[1] - pa[1]) - d[1] * (pu[0] - pa[0]) > 0:  # u is on the left -> go right
        perp = -perp
    c2 = pa + t * d + h * perp
    out = np.zeros((3, 2))
    out[(kv + 1) % 3] = pa
    out[kv] = pb
    out[(kv + 2) % 3] = c2
    return out


def _rot(theta: float) -> np.ndarray:
    c, s = math.cos(theta), math.sin(theta)
    return np.array([[c, -s], [s, c]])


def place_patch(topo: Topology, pos_u: np.ndarray, ku: int, v: int, kv: int
                ) -> list[tuple[int, np.ndarray]]:
    """Rigidly move the whole patch of face v so its edge kv meets edge ku of placed face u."""
    loc = topo.plocal[v]
    la, lb = loc[(kv + 1) % 3], loc[kv]
    pa, pb = pos_u[ku], pos_u[(ku + 1) % 3]
    ang = math.atan2(pb[1] - pa[1], pb[0] - pa[0]) - math.atan2(lb[1] - la[1], lb[0] - la[0])
    R = _rot(ang)
    t = pa - R @ la
    return [(f, topo.plocal[f] @ R.T + t) for f in topo.patches[int(topo.patch[v])]]


# ----------------------------------------------------------------------------- patches


def _build_regions(topo: Topology, settings: Settings) -> None:
    """Smooth regions: faces chained by edges that bend by less than `smooth_deg`."""
    F = len(topo.tf)
    region = np.full(F, -1, dtype=np.int64)
    rid = 0
    for seed in range(F):
        if region[seed] >= 0:
            continue
        region[seed] = rid
        stack = [seed]
        while stack:
            u = stack.pop()
            for k in range(3):
                nb = topo.nbr[u][k]
                if nb is None or region[nb[0]] >= 0:
                    continue
                if topo.angle[u, k] < settings.smooth_deg:
                    region[nb[0]] = rid
                    stack.append(nb[0])
        rid += 1
    topo.region = region


def _build_patches(topo: Topology, settings: Settings) -> None:
    """Group exactly coplanar neighbouring faces (within `coplanar_deg` of the seed's normal)
    and lay each group out flat in its own 2D frame. A flat face stays one polygon; the two
    triangles of a cone strip always form one quad."""
    F = len(topo.tf)
    cos_tol = math.cos(math.radians(max(settings.coplanar_deg, 0.0)))
    patch = np.full(F, -1, dtype=np.int64)
    plocal = np.zeros((F, 3, 2))
    pid = 0
    for seed in np.argsort(-topo.area, kind="stable"):
        seed = int(seed)
        if patch[seed] >= 0:
            continue
        patch[seed] = pid
        plocal[seed] = place_seed(topo, seed)
        stack = [seed]
        while stack:
            u = stack.pop()
            for k in range(3):
                nb = topo.nbr[u][k]
                if nb is None:
                    continue
                v, kv = nb
                if patch[v] >= 0 or topo.angle[u, k] >= settings.coplanar_deg:
                    continue
                if float(np.dot(topo.normals[v], topo.normals[seed])) < cos_tol:
                    continue
                plocal[v] = place_across(topo, plocal[u], k, v, kv)
                patch[v] = pid
                stack.append(v)
        pid += 1
    topo.patch = patch
    topo.plocal = plocal
    _regroup(topo)


def _regroup(topo: Topology) -> None:
    groups: dict[int, list[int]] = {}
    for f, p in enumerate(topo.patch):
        groups.setdefault(int(p), []).append(f)
    ids = sorted(groups)
    remap = {old: new for new, old in enumerate(ids)}
    topo.patch = np.array([remap[int(p)] for p in topo.patch], dtype=np.int64)
    topo.patches = [groups[old] for old in ids]


def _components(topo: Topology, faces: list[int]) -> list[list[int]]:
    """Connected pieces of a set of faces (joined through shared mesh edges)."""
    members = set(faces)
    seen: set[int] = set()
    out: list[list[int]] = []
    for f in faces:
        if f in seen:
            continue
        comp = [f]
        seen.add(f)
        stack = [f]
        while stack:
            u = stack.pop()
            for nb in topo.nbr[u]:
                if nb is not None and nb[0] in members and nb[0] not in seen:
                    seen.add(nb[0])
                    comp.append(nb[0])
                    stack.append(nb[0])
        out.append(comp)
    return out


def _split_oversized(topo: Topology, faces: list[int], fit_w: float, fit_h: float
                     ) -> list[list[int]]:
    """Cut a flat face that is too big for one page into a few large halves, quarters, ...
    (along its long axis, never into single triangles unless nothing else is left)."""
    if len(faces) == 1:
        return [faces]
    pts = np.vstack([topo.plocal[f] for f in faces])
    if _rect_fits(pts, fit_w, fit_h):
        return [faces]
    cent = np.array([topo.plocal[f].mean(axis=0) for f in faces])
    axis = int(np.argmax(np.ptp(cent, axis=0)))
    order = np.argsort(cent[:, axis], kind="stable")
    half = max(1, len(faces) // 2)
    parts = [[faces[i] for i in order[:half]], [faces[i] for i in order[half:]]]
    out: list[list[int]] = []
    for part in parts:
        for comp in _components(topo, part):
            out.extend(_split_oversized(topo, comp, fit_w, fit_h))
    return out


def prepare_patches(topo: Topology, settings: Settings, fit_w: float, fit_h: float) -> None:
    """Build regions and patches; a patch too big for one page is split into a few big pieces."""
    _build_regions(topo, settings)
    _build_patches(topo, settings)
    changed = False
    nxt = int(topo.patch.max()) + 1
    for faces in list(topo.patches):
        pieces = _split_oversized(topo, faces, fit_w, fit_h)
        if len(pieces) > 1:
            changed = True
            for piece in pieces:
                for f in piece:
                    topo.patch[f] = nxt
                nxt += 1
    if changed:
        _regroup(topo)
    counts = np.zeros(int(topo.region.max()) + 1, dtype=np.int64)
    for r, ps in _region_patch_sets(topo).items():
        counts[r] = len(ps)
    topo.region_patches = counts


def _region_patch_sets(topo: Topology) -> dict[int, set[int]]:
    out: dict[int, set[int]] = {}
    for f in range(len(topo.tf)):
        out.setdefault(int(topo.region[f]), set()).add(int(topo.patch[f]))
    return out


# ----------------------------------------------------------------------------- unfolding


@dataclass
class EdgeRec:
    kind: str  # 'fold' | 'cut' | 'boundary'
    f: int
    kf: int
    g: int = -1
    kg: int = -1
    fold: str = ""  # 'mountain' | 'valley' | 'soft' | 'flat' (for kind == 'fold')
    label: int = 0  # edge number; collinear cut edges between the same two patches share one


@dataclass
class Unfolding:
    islands: list[Island]
    face_island: np.ndarray
    edges: list[EdgeRec]
    topo: Topology | None = None
    seams: dict[int, list[EdgeRec]] = field(default_factory=dict)  # label -> edges in order
    # label -> (left side, right side): the (face, edge) pairs along the seam, same order, so
    # every tab of a seam is planned on one consistent side
    seam_sides: dict[int, tuple[list[tuple[int, int]], list[tuple[int, int]]]] = field(
        default_factory=dict)

    @property
    def patch(self) -> np.ndarray:
        return self.topo.patch

    def cut_groups(self) -> dict[int, list[EdgeRec]]:
        """Cut edges grouped by seam (label), each in order along the seam.

        One group = one numbered seam to glue: a straight edge, or a whole curved rim."""
        if self.seams:
            return self.seams
        out: dict[int, list[EdgeRec]] = {}
        for e in self.edges:
            if e.kind == "cut":
                out.setdefault(e.label, []).append(e)
        return dict(sorted(out.items()))

    def sides(self, label: int) -> tuple[list[tuple[int, int]], list[tuple[int, int]]]:
        """The two sides of a seam as ordered (face, edge) lists."""
        if label in self.seam_sides:
            return self.seam_sides[label]
        recs = self.cut_groups()[label]
        return [(e.f, e.kf) for e in recs], [(e.g, e.kg) for e in recs]

    @property
    def cut_count(self) -> int:
        return len({e.label for e in self.edges if e.kind == "cut"})


def _find(parent: list[int], i: int) -> int:
    while parent[i] != i:
        parent[i] = parent[parent[i]]
        i = parent[i]
    return i


SEAM_TURN_DEG = 30.0  # a seam may bend by at most this much between neighbouring edges


def _edge_vertices(topo: Topology, e: EdgeRec) -> tuple[int, int]:
    return int(topo.tf[e.f, e.kf]), int(topo.tf[e.f, (e.kf + 1) % 3])


def _turn_deg(topo: Topology, e1: EdgeRec, e2: EdgeRec, v: int) -> float:
    """How much a path bends when it runs along e1, through vertex v, then along e2."""
    def far(e: EdgeRec):
        """Vector from v to the other end of the edge."""
        a, _ = _edge_vertices(topo, e)
        pa, pb = topo.P[e.f][e.kf], topo.P[e.f][(e.kf + 1) % 3]
        return (pb - pa) if a == v else (pa - pb)

    w1, w2 = far(e1), far(e2)
    c = float(np.dot(w1, w2) / (np.linalg.norm(w1) * np.linalg.norm(w2)))
    return 180.0 - math.degrees(math.acos(max(-1.0, min(1.0, c))))


def _order_chain(topo: Topology, recs: list[EdgeRec]) -> list[tuple[EdgeRec, bool]]:
    """Order the edges of one seam end to end (start at an open end if it has one).

    Each edge comes with `forward`: True when walking along the seam runs the same way as the
    edge's own (f, kf) direction, i.e. face f is then on the left of the walk."""
    verts = [_edge_vertices(topo, e) for e in recs]
    at: dict[int, list[int]] = {}
    for i, (a, b) in enumerate(verts):
        at.setdefault(a, []).append(i)
        at.setdefault(b, []).append(i)
    used = [False] * len(recs)
    out: list[tuple[EdgeRec, bool]] = []
    starts = [i for i, (a, b) in enumerate(verts) if len(at[a]) == 1 or len(at[b]) == 1]
    for first in starts + list(range(len(recs))):
        if used[first]:
            continue
        a, b = verts[first]
        # enter at an open end (a vertex only this edge touches) and walk toward the other end
        enter, cur = (a, b) if len(at[a]) == 1 else (b, a) if len(at[b]) == 1 else (a, b)
        used[first] = True
        out.append((recs[first], verts[first][0] == enter))
        while True:
            nxt = next((j for j in at[cur] if not used[j]), None)
            if nxt is None:
                break
            used[nxt] = True
            x, y = verts[nxt]
            out.append((recs[nxt], x == cur))
            cur = y if x == cur else x
    return out


def label_cuts(unf: Unfolding) -> None:
    """Number the cuts into seams.

    A seam is a run of consecutive cut edges between the same two smooth regions that bends
    gently from edge to edge: a straight edge made of several mesh edges, or a whole curved rim.
    It gets ONE number and its glue tabs go on one side (see flaps.py).
    """
    topo = unf.topo
    buckets: dict[tuple, list[EdgeRec]] = {}
    for e in unf.edges:
        if e.kind == "cut":
            # one seam joins one region (and piece) to one other, so tabs have a single side
            ends = sorted([(int(topo.region[e.f]), int(unf.face_island[e.f])),
                           (int(topo.region[e.g]), int(unf.face_island[e.g]))])
            buckets.setdefault(tuple(ends), []).append(e)
    label = 0
    seams: dict[int, list[EdgeRec]] = {}
    sides: dict[int, tuple[list, list]] = {}
    for recs in buckets.values():
        parent = list(range(len(recs)))
        at: dict[int, list[int]] = {}
        for i, e in enumerate(recs):
            for v in _edge_vertices(topo, e):
                at.setdefault(v, []).append(i)
        for v, idx in at.items():
            # only join where exactly two edges meet and the path continues smoothly
            if len(idx) == 2 and _turn_deg(topo, recs[idx[0]], recs[idx[1]], v) <= SEAM_TURN_DEG:
                parent[_find(parent, idx[0])] = _find(parent, idx[1])
        groups: dict[int, list[EdgeRec]] = {}
        for i, e in enumerate(recs):
            groups.setdefault(_find(parent, i), []).append(e)
        for members in groups.values():
            label += 1
            ordered = _order_chain(topo, members)
            left, right = [], []
            for e, forward in ordered:
                e.label = label
                (a, b) = ((e.f, e.kf), (e.g, e.kg))
                left.append(a if forward else b)
                right.append(b if forward else a)
            seams[label] = [e for e, _ in ordered]
            sides[label] = (left, right)
    unf.seams = seams
    unf.seam_sides = sides


def side_segment(unf: Unfolding, edges: list[tuple[int, int]]):
    """One side of a logical edge as a single straight segment on the page.

    Returns (island id, representative face, its edge index, p, q) with p, q the extreme points.
    """
    f0, k0 = edges[0]
    isl = unf.islands[int(unf.face_island[f0])]
    d = isl.pos[f0][(k0 + 1) % 3] - isl.pos[f0][k0]
    d = d / np.linalg.norm(d)
    pts = []
    for f, k in edges:
        pts.append(isl.pos[f][k])
        pts.append(isl.pos[f][(k + 1) % 3])
    proj = [float(np.dot(p, d)) for p in pts]
    return isl.id, f0, k0, pts[int(np.argmin(proj))], pts[int(np.argmax(proj))]


def _grow(topo: Topology, settings: Settings, rng: np.random.Generator, noise: float,
          fit_w: float, fit_h: float) -> list[Island]:
    F = len(topo.tf)
    NP = len(topo.patches)
    placed = np.full(NP, -1, dtype=np.int64)
    islands: list[Island] = []
    patch_area = np.array([topo.area[fs].sum() for fs in topo.patches])
    seed_key = patch_area * (1.0 + noise * 5.0 * rng.random(NP))
    seed_order = np.argsort(-seed_key, kind="stable")
    tie = rng.random((F, 3)) * noise
    cell = max(topo.median_edge * 2.0, 1e-3)

    def push(heap, u):
        for k in range(3):
            nb = topo.nbr[u][k]
            if nb is None:
                continue
            v, kv = nb
            if placed[topo.patch[v]] >= 0:
                continue
            heapq.heappush(heap, (edge_cost(topo, u, k, settings) + tie[u, k], u, k, v, kv))

    for pid in seed_order:
        pid = int(pid)
        if placed[pid] >= 0:
            continue
        isl = Island(len(islands), cell=cell)
        seed_tris = [(f, topo.plocal[f]) for f in topo.patches[pid]]
        if not _fits(isl, np.vstack([p for _, p in seed_tris]), fit_w, fit_h):
            raise KamiError("face_too_large", face_mm=float(np.ptp(seed_tris[0][1], axis=0).max()))
        heap: list = []
        for f, p in seed_tris:
            isl.add(f, p)
        placed[pid] = isl.id
        for f, _ in seed_tris:
            push(heap, f)
        while heap:
            _, u, k, v, kv = heapq.heappop(heap)
            pv = int(topo.patch[v])
            if placed[pv] >= 0:
                continue
            tris = place_patch(topo, isl.pos[u], k, v, kv)
            new_pts = np.vstack([p for _, p in tris])
            if isl.conflicts(topo, tris) or not _fits(isl, new_pts, fit_w, fit_h):
                continue
            for f, p in tris:
                isl.add(f, p)
            placed[pv] = isl.id
            for f, _ in tris:
                push(heap, f)
        islands.append(isl)
    return islands


def _classify_edges(topo: Topology, islands: list[Island], face_island: np.ndarray,
                    settings: Settings) -> list[EdgeRec]:
    recs: list[EdgeRec] = []
    F = len(topo.tf)
    for f in range(F):
        for k in range(3):
            nb = topo.nbr[f][k]
            if nb is None:
                recs.append(EdgeRec("boundary", f, k))
                continue
            g, kg = nb
            if (g, kg) < (f, k):
                continue  # handle each pair once
            joined = False
            if face_island[f] == face_island[g]:
                isl = islands[face_island[f]]
                a1, b1 = isl.pos[f][k], isl.pos[f][(k + 1) % 3]
                a2, b2 = isl.pos[g][(kg + 1) % 3], isl.pos[g][kg]
                joined = (np.linalg.norm(a1 - a2) < EPS_JOIN
                          and np.linalg.norm(b1 - b2) < EPS_JOIN)
            if joined:
                if topo.angle[f, k] < settings.coplanar_deg:
                    fold = "flat"  # same flat face: no line
                elif topo.region[f] == topo.region[g]:
                    fold = "soft"  # a strip boundary on a curved surface: faint, uniform line
                else:
                    fold = "mountain" if topo.convex[f, k] else "valley"
                recs.append(EdgeRec("fold", f, k, g, kg, fold))
            else:
                recs.append(EdgeRec("cut", f, k, g, kg))
    return recs


def make_unfolding(topo: Topology, islands: list[Island], settings: Settings) -> Unfolding:
    face_island = np.zeros(len(topo.tf), dtype=np.int64)
    for isl in islands:
        for f in isl.faces:
            face_island[f] = isl.id
    unf = Unfolding(islands, face_island, _classify_edges(topo, islands, face_island, settings),
                    topo)
    label_cuts(unf)
    return unf


def fit_area(settings: Settings, usable: tuple[float, float]) -> tuple[float, float]:
    """Page area available to faces; flaps need `flap_height_mm` of room all around."""
    margin = 2.0 * settings.flap_height_mm
    return max(usable[0] - margin, 1.0), max(usable[1] - margin, 1.0)


def unfold(mesh: Mesh, topo: Topology, settings: Settings, usable: tuple[float, float],
           warnings: list[dict], seed: int = 1234, noise: float = 0.0) -> Unfolding:
    """One deterministic growth. `search.find_best` calls the pieces below many times instead."""
    fit_w, fit_h = fit_area(settings, usable)
    if topo.patch is None:
        prepare_patches(topo, settings, fit_w, fit_h)
    islands = _grow(topo, settings, np.random.default_rng(seed), noise, fit_w, fit_h)
    if topo.nonmanifold:
        warnings.append({"code": "nonmanifold", "count": topo.nonmanifold})
    return make_unfolding(topo, islands, settings)
