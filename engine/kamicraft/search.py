"""Search for the best unfolding.

Many different unfoldings are generated (different cut trees and seeds). Each one is scored on
the *finished* result, not only on how it was grown:

    (missing glue flaps, pieces, pages, total glued edge length)

so a layout that needs no repair always beats one that does, even if it uses another page.
"""

from __future__ import annotations

import dataclasses
import time
from dataclasses import dataclass

import numpy as np

from .errors import KamiError
from .flaps import missing_labels, place_flaps
from .layout import pack, usable_area
from .settings import Settings
from .unfold import (
    Island,
    Topology,
    Unfolding,
    _grow,
    fit_area,
    make_unfolding,
    prepare_patches,
)

# noise added to the edge costs: 0 = pure cost-driven Prim, large = nearly random cut trees
NOISE_LEVELS = (0.0, 0.4, 1.0, 2.5, 8.0)


@dataclass
class SearchInfo:
    candidates: int
    seconds: float
    missing: int
    pieces: int
    pages: int


def _glue_length(unf: Unfolding) -> float:
    """Total length of paper to glue (3D length of every cut edge)."""
    topo = unf.topo
    return float(sum(topo.length[e.f, e.kf] for e in unf.edges if e.kind == "cut"))


OVERSIZE_PAGES = 1 << 29


def _pages(unf: Unfolding, flaps, settings: Settings) -> int:
    """Page count of a trial layout. `pack` moves geometry, so it works on a copy."""
    page_w, page_h = settings.page_size()
    islands = [Island(i.id, list(i.faces), dict(i.pos), bounds=list(i.bounds), cell=i.cell)
               for i in unf.islands]
    u2 = Unfolding(islands, unf.face_island, unf.edges, None)
    f2 = [dataclasses.replace(fl) for fl in flaps]
    try:
        return len(pack(u2, f2, page_w, page_h, settings.margin_mm).pages)
    except KamiError:  # a piece (with its flaps) is bigger than a page: this candidate cannot win
        return OVERSIZE_PAGES


def find_best(topo: Topology, settings: Settings, warnings: list[dict]
              ) -> tuple[Unfolding, list, SearchInfo]:
    page_w, page_h = settings.page_size()
    usable = usable_area(page_w, page_h, settings.margin_mm)
    fit_w, fit_h = fit_area(settings, usable)
    if topo.patch is None:
        prepare_patches(topo, settings, fit_w, fit_h)

    start = time.perf_counter()
    best: Unfolding | None = None
    best_flaps: list = []
    best_key: tuple | None = None
    n = 0
    while True:
        noise = NOISE_LEVELS[n % len(NOISE_LEVELS)] if n else 0.0
        rng = np.random.default_rng(1234 + n)
        unf = make_unfolding(topo, _grow(topo, settings, rng, noise, fit_w, fit_h), settings)
        flaps = place_flaps(unf, settings, [], report=False)
        missing = len(missing_labels(unf, flaps))
        pieces = len(unf.islands)
        n += 1
        # pages are only worth computing when the cheaper keys do not already lose
        if best_key is None or (missing, pieces) <= best_key[:2]:
            key = (missing, pieces, _pages(unf, flaps, settings), _glue_length(unf))
        else:
            key = (missing, pieces, 1 << 30, 0.0)
        if best_key is None or key < best_key:
            best, best_key, best_flaps = unf, key, flaps
        elapsed = time.perf_counter() - start
        if best_key[0] == 0 and best_key[1] == 1:
            break  # cannot do better than one piece with every flap
        if elapsed >= settings.search_seconds or n >= settings.max_candidates:
            break
    assert best is not None and best_key is not None
    if topo.nonmanifold:
        warnings.append({"code": "nonmanifold", "count": topo.nonmanifold})
    info = SearchInfo(n, round(time.perf_counter() - start, 2), best_key[0], best_key[1],
                      best_key[2] if best_key[2] < OVERSIZE_PAGES else 0)
    return best, best_flaps, info
