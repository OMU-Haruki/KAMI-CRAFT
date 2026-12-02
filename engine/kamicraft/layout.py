"""Page layout: orient each island to its minimum bounding rectangle and pack pages (MaxRects)."""

from __future__ import annotations

import math
from dataclasses import dataclass, field

import numpy as np
from shapely.geometry import MultiPoint

from .errors import KamiError
from .flaps import Flap
from .unfold import Unfolding

HEADER_MM = 11.0
GAP_MM = 3.0


@dataclass
class Page:
    index: int
    islands: list[int] = field(default_factory=list)


@dataclass
class Layout:
    pages: list[Page]
    page_w: float
    page_h: float
    margin: float


def _rot(theta: float) -> np.ndarray:
    c, s = math.cos(theta), math.sin(theta)
    return np.array([[c, -s], [s, c]])


def _island_points(unf: Unfolding, flaps: list[Flap], iid: int) -> np.ndarray:
    isl = unf.islands[iid]
    pts = [isl.all_points()] + [f.pts for f in flaps if f.island == iid]
    return np.vstack(pts)


def _apply(unf: Unfolding, flaps: list[Flap], iid: int, R: np.ndarray, t: np.ndarray) -> None:
    isl = unf.islands[iid]
    for f in isl.faces:
        isl.pos[f] = isl.pos[f] @ R.T + t
    for fl in flaps:
        if fl.island == iid:
            fl.pts = fl.pts @ R.T + t
    b = isl.all_points()
    isl.bounds = [float(b[:, 0].min()), float(b[:, 1].min()), float(b[:, 0].max()),
                  float(b[:, 1].max())]


def _normalize(unf: Unfolding, flaps: list[Flap], iid: int, uw: float, uh: float
               ) -> tuple[float, float]:
    """Rotate so the island is axis-aligned and as small as possible while fitting the page.

    Candidate angles are the directions of the convex hull's edges (an optimal bounding
    rectangle always has a side along one of them), so this is exact, not a sweep.
    """
    pts = _island_points(unf, flaps, iid)
    hull = np.asarray(MultiPoint(pts).convex_hull.exterior.coords) if len(pts) > 2 else pts
    best = None  # (fits, area, R, w, h)
    for i in range(len(hull) - 1):
        e = hull[i + 1] - hull[i]
        if np.linalg.norm(e) < 1e-9:
            continue
        R = _rot(-math.atan2(e[1], e[0]))
        q = hull @ R.T
        w, h = float(np.ptp(q[:, 0])), float(np.ptp(q[:, 1]))
        fits = (w <= uw + 1e-6 and h <= uh + 1e-6) or (h <= uw + 1e-6 and w <= uh + 1e-6)
        key = (not fits, w * h)
        if best is None or key < best[0]:
            best = (key, R)
    R = best[1] if best else np.eye(2)
    q = pts @ R.T
    if np.ptp(q[:, 1]) > np.ptp(q[:, 0]):
        R = _rot(math.pi / 2) @ R
        q = pts @ R.T
    t = -q.min(axis=0)
    _apply(unf, flaps, iid, R, t)
    return float(np.ptp(q[:, 0])), float(np.ptp(q[:, 1]))


class _MaxRects:
    def __init__(self, w: float, h: float):
        self.free = [(0.0, 0.0, w, h)]

    def insert(self, w: float, h: float):
        best = None  # (score, x, y, rotated)
        for (fx, fy, fw, fh) in self.free:
            for rot, (rw, rh) in ((False, (w, h)), (True, (h, w))):
                if rw <= fw + 1e-9 and rh <= fh + 1e-9:
                    score = (min(fw - rw, fh - rh), max(fw - rw, fh - rh))
                    if best is None or score < best[0]:
                        best = (score, fx, fy, rot, rw, rh)
        if best is None:
            return None
        _, x, y, rot, rw, rh = best
        self._split(x, y, rw, rh)
        return x, y, rot

    def _split(self, x, y, w, h):
        new = []
        for (fx, fy, fw, fh) in self.free:
            if x >= fx + fw or x + w <= fx or y >= fy + fh or y + h <= fy:
                new.append((fx, fy, fw, fh))
                continue
            if x > fx:
                new.append((fx, fy, x - fx, fh))
            if x + w < fx + fw:
                new.append((x + w, fy, fx + fw - x - w, fh))
            if y > fy:
                new.append((fx, fy, fw, y - fy))
            if y + h < fy + fh:
                new.append((fx, y + h, fw, fy + fh - y - h))
        self.free = [
            r for i, r in enumerate(new)
            if not any(j != i and r[0] >= o[0] - 1e-9 and r[1] >= o[1] - 1e-9
                       and r[0] + r[2] <= o[0] + o[2] + 1e-9 and r[1] + r[3] <= o[1] + o[3] + 1e-9
                       for j, o in enumerate(new))
        ]


def usable_area(page_w: float, page_h: float, margin: float) -> tuple[float, float]:
    return page_w - 2 * margin, page_h - 2 * margin - HEADER_MM


def pack(unf: Unfolding, flaps: list[Flap], page_w: float, page_h: float,
         margin: float) -> Layout:
    uw, uh = usable_area(page_w, page_h, margin)
    sizes = {}
    for isl in unf.islands:
        sizes[isl.id] = _normalize(unf, flaps, isl.id, uw, uh)
    order = sorted(sizes, key=lambda i: -(sizes[i][0] * sizes[i][1]))
    pages: list[Page] = []
    packers: list[_MaxRects] = []
    for iid in order:
        w, h = sizes[iid]
        if not ((w <= uw and h <= uh) or (h <= uw and w <= uh)):
            raise KamiError("face_too_large", face_mm=max(w, h))
        spot = None
        for pi, mr in enumerate(packers):  # noqa: B007 - pi is used after the loop
            spot = mr.insert(w + GAP_MM, h + GAP_MM)
            if spot:
                break
        if spot is None:
            packers.append(_MaxRects(uw + GAP_MM, uh + GAP_MM))
            pages.append(Page(len(pages)))
            pi = len(pages) - 1
            spot = packers[pi].insert(w + GAP_MM, h + GAP_MM)
            if spot is None:
                raise KamiError("face_too_large", face_mm=max(w, h))
        x, y, rot = spot
        pages[pi].islands.append(iid)
        if rot:
            # rotate 90deg about the origin; island occupied [0,w]x[0,h] -> [-h,0]x[0,w]
            _apply(unf, flaps, iid, _rot(math.pi / 2), np.array([h, 0.0]))
        _apply(unf, flaps, iid, np.eye(2), np.array([margin + x, margin + y]))
    return Layout(pages, page_w, page_h, margin)
