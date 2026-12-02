"""End-to-end pipeline: model file -> unfolded, flapped, packed -> PDF + preview JSON."""

from __future__ import annotations

import json
from collections.abc import Callable
from dataclasses import dataclass, field
from pathlib import Path

import numpy as np

from .errors import KamiError
from .flaps import place_flaps_with_repair
from .layout import pack
from .mesh import Mesh, load_mesh, repair, scale_to_height, simplify
from .overlap import trim_overlaps
from .preview3d import fold_tree, model3d
from .render import build_items, preview_json, render_pdf
from .search import find_best
from .settings import Settings
from .unfold import build_topology

MAX_INPUT_FACES = 500_000

Progress = Callable[[str, float], None]


@dataclass
class Result:
    pdf_path: Path
    preview: dict
    stats: dict
    warnings: list[dict] = field(default_factory=list)


def load_base(model_path: str | Path) -> Mesh:
    """Parse and repair a model file. Slow for big files, so the API caches the result.
    Parts that pass through each other are trimmed here (see overlap.py), once per model."""
    mesh = load_mesh(model_path)
    if len(mesh.faces) > MAX_INPUT_FACES:
        raise KamiError("too_many_faces", faces=int(len(mesh.faces)), limit=MAX_INPUT_FACES)
    repair(mesh)
    trim_overlaps(mesh, mesh.notes)
    return mesh


def shape_mesh(base: Mesh, settings: Settings, warnings: list[dict]) -> Mesh:
    """The mesh that will actually be built: scaled to the finished height and reduced to
    `max_faces`. `base` is left untouched, so one parsed model serves many settings."""
    mesh = base.copy()
    warnings.extend(base.notes)  # what loading did to the model (parts trimmed where they overlapped)
    scale_to_height(mesh, settings)
    if len(mesh.faces) > settings.max_faces:
        simplify(mesh, settings.max_faces, warnings)
    return mesh


def estimate(mesh: Mesh, settings: Settings, seconds: float = 1.0) -> dict:
    """Quick estimate of pieces and pages for a shape (a short search, not the final one)."""
    quick = settings.model_copy(update={"search_seconds": seconds})
    topo = build_topology(mesh)
    unf, _, info = find_best(topo, quick, [])
    return {"pieces": info.pieces, "pages": info.pages or 1, "glue_edges": unf.cut_count,
            "faces": int(len(mesh.faces)), "missing_flaps": info.missing}


def run(model_path: str | Path, out_pdf: str | Path, settings: Settings | None = None,
        progress: Progress | None = None, lineart_pdf: str | Path | None = None) -> Result:
    settings = settings or Settings()
    warnings: list[dict] = []
    step = progress or (lambda stage, frac: None)

    step("load", 0.05)
    base = load_base(model_path)
    input_faces = int(len(base.faces))

    step("simplify", 0.2)
    mesh = shape_mesh(base, settings, warnings)

    step("unfold", 0.4)
    page_w, page_h = settings.page_size()
    topo = build_topology(mesh)
    unf, flaps0, search_info = find_best(topo, settings, warnings)

    step("flaps", 0.7)
    flaps = place_flaps_with_repair(unf, settings, warnings, flaps=flaps0)

    step("layout", 0.8)
    layout = pack(unf, flaps, page_w, page_h, settings.margin_mm)

    step("render", 0.9)
    items = build_items(mesh, unf, flaps, layout, settings)
    ext = np.ptp(mesh.vertices, axis=0)
    ext = np.append(np.delete(ext, mesh.up_index), ext[mesh.up_index])  # width, depth, height
    stats = {
        "pieces": len(unf.islands),
        "pages": len(layout.pages),
        "faces": int(len(mesh.faces)),
        "input_faces": input_faces,
        "glue_edges": unf.cut_count,
        "size_mm": [round(float(x), 1) for x in ext],
        "paper": settings.paper,
        "search": {"candidates": search_info.candidates, "seconds": search_info.seconds},
    }
    out_pdf = Path(out_pdf)
    out_pdf.parent.mkdir(parents=True, exist_ok=True)
    render_pdf(out_pdf, mesh, items, layout, settings, stats)
    if lineart_pdf is not None:  # same layout, no color: the "color it yourself" version
        render_pdf(lineart_pdf, mesh, items, layout,
                   settings.model_copy(update={"color_mode": "lineart"}), stats)
    preview = preview_json(mesh, items, layout, settings, stats)
    preview["model3d"] = model3d(mesh)
    preview["tree"] = fold_tree(mesh, unf, layout)
    step("done", 1.0)
    return Result(out_pdf, preview, stats, warnings)


def save_preview(result: Result, path: str | Path) -> None:
    Path(path).write_text(json.dumps(result.preview, separators=(",", ":")), encoding="utf-8")
