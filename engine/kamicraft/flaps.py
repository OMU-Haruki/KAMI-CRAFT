"""Glue flaps: exactly one flap per logical cut edge, on whichever side has room."""

from __future__ import annotations

import math
from dataclasses import dataclass, field

import numpy as np

from .settings import Settings
from .unfold import Island, Unfolding, label_cuts, side_segment

MIN_FLAP_MM = 2.5
OVERLAP_EPS = 1e-3  # mm; overlaps shallower than this count as touching
MIN_TAB_MM = 6.0  # on a curved seam made of short edges, tabs are at least this far apart
STRAIGHT_DEG = 0.5  # consecutive edges bending less than this on the page form one straight run
SIDE_OK = 0.5  # a seam counts as glued when at least this share of its tabs fits


@dataclass
class Flap:
    island: int
    face: int  # representative face the flap is attached to
    k: int  # its edge index
    label: int
    pts: np.ndarray  # (4,2) polygon: base p, base q, outer q', outer p'
    side_edges: list[tuple[int, int]] = field(default_factory=list)  # (face, k) it covers


def _flap_polygon(p: np.ndarray, q: np.ndarray, inward: np.ndarray, h: float,
                  angle_deg: float, trim: float = 0.0) -> np.ndarray:
    """Trapezoid on edge p-q. `trim` shortens the glued base from both ends (fraction of L)."""
    d = q - p
    L = float(np.linalg.norm(d))
    u = d / L
    n = -inward  # outward normal
    p, q = p + u * trim * L, q - u * trim * L
    inset = min(h / math.tan(math.radians(angle_deg)), (1 - 2 * trim) * L * 0.45)
    return np.array([p, q, q - u * inset + n * h, p + u * inset + n * h])


def _shapes(settings: Settings):
    """Flap shapes in order of preference: normal, trimmed, then slender ones for narrow slits."""
    normal = (settings.flap_angle_deg, 65.0, 78.0)
    slender = (38.0, 28.0, 20.0)
    out = [(s, a, t) for t in (0.0, 0.12, 0.25) for s in (1.0, 0.75, 0.55) for a in normal]
    out += [(s, a, t) for t in (0.0, 0.12) for s in (1.0, 0.75, 0.55, 0.4) for a in slender]
    return out


def _convex_overlap(P, Q, eps: float) -> bool:
    """Separating-axis test for two convex polygons; overlaps shallower than eps do not count."""
    for poly in (P, Q):
        n = len(poly)
        for i in range(n):
            x0, y0 = poly[i]
            x1, y1 = poly[(i + 1) % n]
            ax, ay = y0 - y1, x1 - x0
            ln = math.hypot(ax, ay)
            if ln < 1e-12:
                continue
            ax /= ln
            ay /= ln
            pa = [ax * x + ay * y for x, y in P]
            qa = [ax * x + ay * y for x, y in Q]
            if max(pa) <= min(qa) + eps or max(qa) <= min(pa) + eps:
                return False
    return True


def _cells(isl: Island, poly: list[tuple[float, float]]):
    xs = [p[0] for p in poly]
    ys = [p[1] for p in poly]
    c = isl.cell
    for i in range(int(math.floor(min(xs) / c)), int(math.floor(max(xs) / c)) + 1):
        for j in range(int(math.floor(min(ys) / c)), int(math.floor(max(ys) / c)) + 1):
            yield (i, j)


def _bbox(poly):
    xs = [p[0] for p in poly]
    ys = [p[1] for p in poly]
    return min(xs), min(ys), max(xs), max(ys)


def _page_edge(unf: Unfolding, f: int, k: int):
    isl = unf.islands[int(unf.face_island[f])]
    return isl.pos[f][k], isl.pos[f][(k + 1) % 3]


def _straight_runs(unf: Unfolding, edges: list[tuple[int, int]]) -> list[list[tuple[int, int]]]:
    """Split one side of a seam into runs of consecutive edges that continue in a straight line
    on the page (a straight cube edge made of several mesh edges is one run; a curved rim is
    one run per mesh edge)."""
    runs: list[list[tuple[int, int]]] = [[edges[0]]]
    for prev, cur in zip(edges, edges[1:], strict=False):
        a1, b1 = _page_edge(unf, *prev)
        a2, b2 = _page_edge(unf, *cur)
        d1, d2 = (b1 - a1), (b2 - a2)
        sin = abs(d1[0] * d2[1] - d1[1] * d2[0]) / (np.linalg.norm(d1) * np.linalg.norm(d2))
        touching = min(np.linalg.norm(p - q) for p in (a1, b1) for q in (a2, b2)) < 1e-3
        if touching and math.degrees(math.asin(min(1.0, sin))) < STRAIGHT_DEG:
            runs[-1].append(cur)
        else:
            runs.append([cur])
    return runs


def _plan_tabs(unf: Unfolding, edges: list[tuple[int, int]]) -> list[list[tuple[int, int]]]:
    """Which runs of a seam side get a tab: every long run, and on short-edged curves a tab about
    every MIN_TAB_MM so the teeth are evenly spread along the whole seam."""
    runs = _straight_runs(unf, edges)

    def length(run):
        return sum(float(np.linalg.norm(np.subtract(*_page_edge(unf, f, k)))) for f, k in run)

    tabs, since = [], MIN_TAB_MM
    for run in runs:
        L = length(run)
        if L >= MIN_TAB_MM or since >= MIN_TAB_MM:
            tabs.append(run)
            since = 0.0
        else:
            since += L
    return tabs or [max(runs, key=length)]


def place_flaps(unf: Unfolding, settings: Settings, warnings: list[dict],
                report: bool = True) -> list[Flap]:
    islands = unf.islands
    topo = unf.topo
    placed: dict[int, list[tuple[list, tuple]]] = {isl.id: [] for isl in islands}
    count = {isl.id: 0 for isl in islands}
    flaps: list[Flap] = []
    unplaced = 0
    shapes = _shapes(settings)

    def fits(iid: int, poly_arr: np.ndarray, extra=()) -> bool:
        """No overlap with any face of the island or any flap already placed there."""
        isl = islands[iid]
        poly = [(float(x), float(y)) for x, y in poly_arr]
        seen: set[int] = set()
        for cell in _cells(isl, poly):
            for g in isl.grid.get(cell, ()):
                if g in seen:
                    continue
                seen.add(g)
                tri = [(float(x), float(y)) for x, y in isl.pos[g]]
                if _convex_overlap(poly, tri, OVERLAP_EPS):
                    return False
        bb = _bbox(poly)
        for other, obb in list(placed[iid]) + list(extra):
            if obb[0] > bb[2] or bb[0] > obb[2] or obb[1] > bb[3] or bb[1] > obb[3]:
                continue
            if _convex_overlap(poly, other, OVERLAP_EPS):
                return False
        return True

    def tab_geometry(run) -> tuple[int, int, int, np.ndarray, np.ndarray, float]:
        iid, f, k, p, q = side_segment(unf, run)
        return iid, f, k, p, q, float(np.linalg.norm(q - p))

    def build(tab, h: float, angle: float, trim: float) -> np.ndarray:
        iid, f, _k, p, q, _L = tab
        d = (q - p) / np.linalg.norm(q - p)
        nrm = np.array([-d[1], d[0]])
        if np.dot(nrm, islands[iid].pos[f].mean(axis=0) - p) < 0:
            nrm = -nrm  # point toward the face
        return _flap_polygon(p, q, nrm, h, angle, trim)

    def height(L: float, scale: float) -> float | None:
        h0 = min(settings.flap_height_mm, 0.45 * L)
        h = max(h0 * scale, MIN_FLAP_MM)
        return None if (h > h0 * 1.001 and scale != 1.0) else h

    def plan_side(edges):
        """Tabs for one side of a seam: (list of (tab, polygon)), planned tabs)."""
        runs = _plan_tabs(unf, edges)
        tabs = [tab_geometry(r) for r in runs]
        iid = tabs[0][0]
        # one tab shape for the whole seam when possible: looks consistent and tidy
        for scale, angle, trim in shapes:
            trial: list[tuple[list, tuple]] = []
            out = []
            for run, tab in zip(runs, tabs, strict=True):
                h = height(tab[5], scale)
                if h is None:
                    break
                poly = build(tab, h, angle, trim)
                if not fits(iid, poly, trial):
                    break
                pl = [(float(x), float(y)) for x, y in poly]
                trial.append((pl, _bbox(pl)))
                out.append((run, tab, poly))
            else:
                return out, len(runs)
        # otherwise place what fits, tab by tab
        trial = []
        out = []
        for run, tab in zip(runs, tabs, strict=True):
            for scale, angle, trim in shapes:
                h = height(tab[5], scale)
                if h is None:
                    continue
                poly = build(tab, h, angle, trim)
                if fits(iid, poly, trial):
                    pl = [(float(x), float(y)) for x, y in poly]
                    trial.append((pl, _bbox(pl)))
                    out.append((run, tab, poly))
                    break
        return out, len(runs)

    def side_pref(edges):
        f = edges[0][0]
        curved = topo.region_patches is not None and topo.region_patches[int(topo.region[f])] > 1
        return (0 if curved else 1, count[int(unf.face_island[f])])

    jobs = []
    for label in unf.cut_groups():
        sides = list(unf.sides(label))
        total = sum(float(np.linalg.norm(np.subtract(*_page_edge(unf, f, k)))) for f, k in sides[0])
        jobs.append((total, label, sides))
    jobs.sort(key=lambda j: -j[0])

    for _total, label, sides in jobs:
        best = None  # (coverage, out, iid)
        for edges in sorted(sides, key=side_pref):
            out, planned = plan_side(edges)
            coverage = len(out) / planned
            if best is None or coverage > best[0]:
                best = (coverage, out, edges)
            if coverage >= 1.0:
                break  # the whole seam fits on this side: keep it consistent, stop looking
        coverage, out, edges = best
        if coverage < SIDE_OK or not out:
            unplaced += 1
            continue
        for run, tab, poly in out:
            iid = tab[0]
            pl = [(float(x), float(y)) for x, y in poly]
            placed[iid].append((pl, _bbox(pl)))
            flaps.append(Flap(iid, tab[1], tab[2], label, poly, list(run)))
        count[out[0][1][0]] += 1
    if unplaced and report:
        warnings.append({"code": "flaps_missing", "count": unplaced})
    return flaps


def missing_labels(unf: Unfolding, flaps: list[Flap]) -> list[int]:
    have = {f.label for f in flaps}
    return [label for label in unf.cut_groups() if label not in have]


# ----------------------------------------------------------------------------- slit repair


def _fold_adjacency(unf: Unfolding) -> dict[int, list[tuple[int, int]]]:
    adj: dict[int, list[tuple[int, int]]] = {}
    for i, e in enumerate(unf.edges):
        if e.kind == "fold":
            adj.setdefault(e.f, []).append((e.g, i))
            adj.setdefault(e.g, []).append((e.f, i))
    return adj


def _component(adj, start: int, banned: set[int]) -> set[int]:
    seen = {start}
    stack = [start]
    while stack:
        u = stack.pop()
        for v, ei in adj.get(u, ()):
            if ei not in banned and v not in seen:
                seen.add(v)
                stack.append(v)
    return seen


def _fold_path(adj, src: int, dst: int) -> list[int]:
    """Edge indices of a shortest fold-path src -> dst (BFS)."""
    prev: dict[int, tuple[int, int]] = {src: (-1, -1)}
    queue = [src]
    for u in queue:
        if u == dst:
            break
        for v, ei in adj.get(u, ()):
            if v not in prev:
                prev[v] = (u, ei)
                queue.append(v)
    path: list[int] = []
    cur = dst
    while cur in prev and prev[cur][0] != -1:
        path.append(prev[cur][1])
        cur = prev[cur][0]
    return path


def _rebuild_islands(unf: Unfolding) -> None:
    """Re-derive islands as connected components of the fold graph (positions are kept)."""
    adj = _fold_adjacency(unf)
    old = {isl.id: isl for isl in unf.islands}
    seen: set[int] = set()
    islands: list[Island] = []
    for f in range(len(unf.face_island)):
        if f in seen:
            continue
        comp = _component(adj, f, set())
        seen |= comp
        src = old[int(unf.face_island[f])]
        isl = Island(len(islands), cell=src.cell)
        for g in sorted(comp):
            isl.add(g, src.pos[g])
        islands.append(isl)
    for isl in islands:
        for g in isl.faces:
            unf.face_island[g] = isl.id
    unf.islands = islands


def place_flaps_with_repair(unf: Unfolding, settings: Settings, warnings: list[dict],
                            rounds: int = 8, flaps: list[Flap] | None = None) -> list[Flap]:
    """Place flaps; where a thin slit leaves no room, split the island so the two copies of the
    cut edge land in different pieces (the flap then fits on the open outside).

    This is the last resort: `search.find_best` already prefers unfoldings that need no repair.
    """
    if flaps is None:
        flaps = place_flaps(unf, settings, warnings, report=False)
    for _ in range(rounds):
        missing = missing_labels(unf, flaps)
        if not missing:
            return flaps
        groups = unf.cut_groups()
        pairs = []
        for label in missing:
            e = groups[label][0]
            if unf.face_island[e.f] == unf.face_island[e.g]:
                pairs.append((e.f, e.g))
        if not pairs:
            break
        adj = _fold_adjacency(unf)
        split_any = False
        for (a, b) in pairs:
            comp_a = _component(adj, a, set())
            if b not in comp_a:
                continue  # an earlier split in this round already separated them
            best = None
            for ei in _fold_path(adj, a, b):
                e = unf.edges[ei]
                if e.fold == "flat":
                    continue
                pp = {int(unf.patch[e.f]), int(unf.patch[e.g])}
                # cutting a joint means cutting every fold between the same two patches
                cut_set = {
                    i for i, x in enumerate(unf.edges)
                    if x.kind == "fold" and x.fold != "flat"
                    and {int(unf.patch[x.f]), int(unf.patch[x.g])} == pp
                }
                side = _component(adj, e.f, cut_set)
                if e.g in side:
                    continue  # not a bridge
                gain = sum(1 for (x, y) in pairs if (x in side) != (y in side))
                # most slits fixed first, then the most balanced split (avoids tiny scraps)
                key = (-gain, -min(len(side), len(comp_a) - len(side)))
                if best is None or key < best[0]:
                    best = (key, cut_set)
            if best is None:
                continue
            for i in best[1]:
                unf.edges[i].kind, unf.edges[i].fold = "cut", ""
            adj = _fold_adjacency(unf)
            split_any = True
        if not split_any:
            break
        _rebuild_islands(unf)
        label_cuts(unf)  # after the pieces are rebuilt: seams are numbered per piece pair
        flaps = place_flaps(unf, settings, warnings, report=False)
    left = len(missing_labels(unf, flaps))
    if left:
        warnings.append({"code": "flaps_missing", "count": left})
    return flaps
