"""Turn an unfolded + packed model into drawable page items, then a PDF and a preview JSON."""

from __future__ import annotations

import io
from dataclasses import dataclass, field
from pathlib import Path

import numpy as np
from reportlab.lib.utils import ImageReader
from reportlab.pdfbase import pdfmetrics
from reportlab.pdfbase.cidfonts import UnicodeCIDFont
from reportlab.pdfgen import canvas
from shapely.geometry import Polygon

from .flaps import Flap
from .layout import HEADER_MM, Layout
from .mesh import Mesh, face_flat_colors
from .settings import Settings
from .textures import encode_texture
from .unfold import Unfolding, side_segment

MM = 72.0 / 25.4
FONT = "HeiseiKakuGo-W5"
LOGO = Path(__file__).parent / "assets" / "logo.png"

STRINGS = {
    "ja": {
        "cover_title": "ペーパークラフト展開図",
        "model": "モデル名",
        "size": "完成サイズ (幅×奥行×高さ)",
        "parts": "パーツ数",
        "pages": "ページ数",
        "faces": "面の数",
        "glue": "のりしろ(糊付け箇所)",
        "paper": "用紙",
        "legend": "線の見方",
        "cut": "切り取り線 (実線)",
        "mountain": "山折り (一点鎖線)",
        "valley": "谷折り (破線)",
        "soft": "曲面のすじ (うすい線・やさしく曲げる)",
        "flap": "のりしろ (番号の同じ辺どうしを貼り合わせる)",
        "howto": "作り方",
        "steps": [
            "100% (実寸・拡大縮小なし) で印刷します。各ページの 30mm の目盛りで確認できます。",
            "太い実線に沿ってパーツを切り抜きます。",
            "折り線は、定規とペン先の出ないボールペンで軽く筋をつけてから折ります。",
            "同じ番号の辺どうしを、のりしろを使って貼り合わせます。",
            "全ての番号を貼り合わせると立体が完成します。",
        ],
        "page": "ページ",
        "part": "パーツ",
        "color_note": "カラー印刷版",
        "line_note": "ぬり絵版 (線画)",
        "footer": "KAMI-CRAFT  想像を超える創造を",
    },
    "en": {
        "cover_title": "Papercraft Template",
        "model": "Model",
        "size": "Finished size (W x D x H)",
        "parts": "Pieces",
        "pages": "Pages",
        "faces": "Faces",
        "glue": "Glue edges",
        "paper": "Paper",
        "legend": "Line legend",
        "cut": "Cut line (solid)",
        "mountain": "Mountain fold (dash-dot)",
        "valley": "Valley fold (dashed)",
        "soft": "Curve guide (faint line, bend gently)",
        "flap": "Glue flap (join edges with the same number)",
        "howto": "How to build",
        "steps": [
            "Print at 100% (actual size, no scaling). Check with the 30 mm bar on each page.",
            "Cut out each piece along the solid lines.",
            "Score the fold lines with a ruler and an empty ballpoint pen, then fold.",
            "Glue edges with the same number together using the flaps.",
            "When every number is joined, your model is complete.",
        ],
        "page": "Page",
        "part": "Piece",
        "color_note": "Full color",
        "line_note": "Line art (color it yourself)",
        "footer": "KAMI-CRAFT  Creation beyond imagination",
    },
}


def part_name(i: int) -> str:
    s = ""
    i += 1
    while i:
        i, r = divmod(i - 1, 26)
        s = chr(65 + r) + s
    return s


@dataclass
class PageItems:
    index: int
    faces: list[dict] = field(default_factory=list)
    flaps: list[np.ndarray] = field(default_factory=list)
    lines: list[tuple[str, np.ndarray, np.ndarray]] = field(default_factory=list)
    labels: list[tuple[str, float, float]] = field(default_factory=list)
    parts: list[tuple[str, float, float]] = field(default_factory=list)


LABEL_EVERY_MM = 60.0  # a long seam repeats its number about this often


def _label_anchors(unf: Unfolding, edges: list[tuple[int, int]]) -> list[tuple[int, int]]:
    """Edges to put the seam number next to: one for a short seam, one per ~60 mm of a long one."""
    seglen = []
    for f, k in edges:
        isl = unf.islands[int(unf.face_island[f])]
        seglen.append(float(np.linalg.norm(isl.pos[f][(k + 1) % 3] - isl.pos[f][k])))
    total = sum(seglen)
    n = max(1, round(total / LABEL_EVERY_MM))
    mids = np.cumsum(seglen) - np.array(seglen) / 2
    picks: list[int] = []
    for i in range(n):
        j = int(np.argmin(np.abs(mids - total * (i + 0.5) / n)))
        if j not in picks:
            picks.append(j)
    return [edges[j] for j in picks]


def build_items(mesh: Mesh, unf: Unfolding, flaps: list[Flap], layout: Layout,
                settings: Settings) -> list[PageItems]:
    flat = face_flat_colors(mesh)
    owned_by_label: dict[int, set[tuple[int, int]]] = {}
    for fl in flaps:  # a seam can have many tabs; together they own these edges
        owned_by_label.setdefault(fl.label, set()).update(map(tuple, fl.side_edges))
    island_page = {}
    pages = [PageItems(p.index) for p in layout.pages]
    for p in layout.pages:
        for iid in p.islands:
            island_page[iid] = p.index

    def seg(f: int, k: int):
        isl = unf.islands[unf.face_island[f]]
        return isl.pos[f][k], isl.pos[f][(k + 1) % 3]

    def centroid(f: int):
        return unf.islands[unf.face_island[f]].pos[f].mean(axis=0)

    def add_label(page: PageItems, text: str, edges: list[tuple[int, int]]) -> None:
        """Number one side of a logical edge, just inside the face at the middle of the run."""
        _, f, _, p, q = side_segment(unf, edges)
        mid = (p + q) / 2
        c = centroid(f)
        dist = float(np.linalg.norm(c - mid)) or 1.0
        frac = min(0.45, 2.4 / dist)
        pt = mid + (c - mid) * frac
        page.labels.append((text, float(pt[0]), float(pt[1])))

    for isl in unf.islands:
        page = pages[island_page[isl.id]]
        biggest = max(isl.faces, key=lambda f: Polygon(isl.pos[f]).area)
        c = isl.pos[biggest].mean(axis=0)
        page.parts.append((part_name(isl.id), float(c[0]), float(c[1])))
        for f in isl.faces:
            page.faces.append({"face": f, "pts": isl.pos[f], "color": tuple(int(x) for x in flat[f]),
                               "tex": int(mesh.tex_index[f]), "island": isl.id})
    for fl in flaps:
        pages[island_page[fl.island]].flaps.append(fl.pts)
        # the two outer sides + the slanted ends are cut lines; the base is drawn as a fold
        pg = pages[island_page[fl.island]]
        for i in (1, 2, 3):
            pg.lines.append(("cut", fl.pts[i], fl.pts[(i + 1) % 4]))
    for e in unf.edges:
        page = pages[island_page[int(unf.face_island[e.f])]]
        if e.kind == "boundary":
            a, b = seg(e.f, e.kf)
            page.lines.append(("cut", a, b))
        elif e.kind == "fold":
            if e.fold != "flat":
                a, b = seg(e.f, e.kf)
                page.lines.append((e.fold, a, b))
        else:
            owned = owned_by_label.get(e.label, set())
            for (f, k) in ((e.f, e.kf), (e.g, e.kg)):
                pg = pages[island_page[int(unf.face_island[f])]]
                a, b = seg(f, k)
                pg.lines.append(("mountain" if (f, k) in owned else "cut", a, b))
    if settings.numbering:
        for label in unf.cut_groups():
            for side in unf.sides(label):
                pg = pages[island_page[int(unf.face_island[side[0][0]])]]
                for anchor in _label_anchors(unf, side):
                    add_label(pg, str(label), [anchor])
    return pages


# ----------------------------------------------------------------------------- PDF drawing


def _register_font() -> None:
    try:
        pdfmetrics.getFont(FONT)
    except KeyError:
        pdfmetrics.registerFont(UnicodeCIDFont(FONT))


def _label(c: canvas.Canvas, text: str, x: float, y: float, size: float,
           color=(0, 0, 0), halo: bool = True, left: bool = False) -> None:
    w = 0.0 if left else pdfmetrics.stringWidth(text, FONT, size)
    ox, oy = x - w / 2, y - size * 0.35
    passes = ("halo", "fill") if halo else ("fill",)
    for kind in passes:
        c.saveState()
        t = c.beginText()
        t.setFont(FONT, size)
        t.setTextOrigin(ox, oy)
        if kind == "halo":
            t.setTextRenderMode(1)  # stroke only, drawn first so the glyph fill stays on top
            c.setStrokeColorRGB(1, 1, 1)
            c.setLineWidth(size * 0.28)
            c.setLineJoin(1)
        else:
            c.setFillColorRGB(*color)
        t.textOut(text)
        c.drawText(t)
        c.restoreState()


def _tri_path(c: canvas.Canvas, pts) -> object:
    p = c.beginPath()
    p.moveTo(float(pts[0][0]), float(pts[0][1]))
    for q in pts[1:]:
        p.lineTo(float(q[0]), float(q[1]))
    p.close()
    return p


def _uv_affine(uv_px: np.ndarray, pts: np.ndarray):
    """Affine (a,b,c,d,e,f) mapping texture pixel coords onto page mm, or None if degenerate."""
    S = np.hstack([uv_px, np.ones((3, 1))])
    if abs(np.linalg.det(S)) < 1e-9:
        return None
    sol = np.linalg.solve(S, pts)  # (3,2)
    return sol[0, 0], sol[0, 1], sol[1, 0], sol[1, 1], sol[2, 0], sol[2, 1]


DASH = {"mountain": [3.0, 1.0, 0.6, 1.0], "valley": [1.6, 1.0], "cut": [], "soft": []}
LINE_W = {"cut": 0.22, "mountain": 0.16, "valley": 0.16, "soft": 0.12}


def _draw_line(c: canvas.Canvas, kind: str, a, b) -> None:
    c.saveState()
    gray = {"cut": 0.0, "soft": 0.62}.get(kind, 0.25)
    c.setStrokeColorRGB(gray, gray, gray)
    c.setLineWidth(LINE_W[kind])
    c.setDash(DASH[kind]) if DASH[kind] else c.setDash([])
    c.line(float(a[0]), float(a[1]), float(b[0]), float(b[1]))
    c.restoreState()


def _draw_page(c: canvas.Canvas, items: PageItems, mesh: Mesh, readers: list[ImageReader],
               layout: Layout, settings: Settings, total_pages: int, name: str,
               logo: ImageReader | None) -> None:
    T = STRINGS[settings.language]
    W, H = layout.page_w, layout.page_h
    c.saveState()
    c.scale(MM, MM)
    color = settings.color_mode == "texture"

    # --- flaps (white, outlined by the cut lines added below)
    c.setFillColorRGB(1, 1, 1)
    for pts in items.flaps:
        c.drawPath(_tri_path(c, pts), stroke=0, fill=1)

    # --- face colors: bleed pass (under) then exact pass
    if color:
        for exact in (False, True):
            for fd in items.faces:
                pts = fd["pts"]
                if exact:
                    clip_pts = pts
                else:
                    poly = Polygon(pts).buffer(settings.bleed_mm, join_style=2, mitre_limit=2.0)
                    if poly.is_empty or settings.bleed_mm <= 0:
                        continue
                    clip_pts = np.asarray(poly.exterior.coords)[:-1]
                c.saveState()
                tex = fd["tex"]
                aff = None
                if tex >= 0:
                    img = mesh.textures[tex]
                    iw, ih = img.size
                    uv = mesh.uv[mesh.faces[fd["face"]]] * np.array([iw, ih])
                    aff = _uv_affine(uv, pts)
                if aff is not None:
                    c.clipPath(_tri_path(c, clip_pts), stroke=0, fill=0)
                    c.transform(*aff)
                    iw, ih = mesh.textures[tex].size
                    c.drawImage(readers[tex], 0, 0, width=iw, height=ih)
                else:
                    c.setFillColorRGB(*(v / 255 for v in fd["color"]))
                    c.drawPath(_tri_path(c, clip_pts), stroke=0, fill=1)
                c.restoreState()

    # --- lines
    for kind, a, b in items.lines:
        _draw_line(c, kind, a, b)

    # --- labels
    for text, x, y in items.labels:
        _label(c, text, x, y, 2.4)
    for text, x, y in items.parts:
        _label(c, text, x, y, 4.2, color=(0.35, 0.35, 0.35))

    # --- header / footer
    top = H - layout.margin
    if logo is not None:
        c.drawImage(logo, layout.margin, top - 9.0, width=14.0, height=9.0,
                    preserveAspectRatio=True, mask="auto")
    _label(c, f"KAMI-CRAFT   {name}", layout.margin + 17, top - 3.0, 3.4, halo=False, left=True)
    pg = f"{T['page']} {items.index + 1} / {total_pages}"
    _label(c, pg, layout.margin + 17, top - 7.2, 2.6, color=(0.25, 0.25, 0.25), halo=False,
           left=True)
    # scale-check bar: 30 mm
    x1 = W - layout.margin
    x0 = x1 - 30.0
    y0 = top - 5.0
    c.setLineWidth(0.25)
    c.setStrokeColorRGB(0, 0, 0)
    c.setDash([])
    c.line(x0, y0, x1, y0)
    for x in (x0, x1):
        c.line(x, y0 - 1.2, x, y0 + 1.2)
    _label(c, "30 mm", (x0 + x1) / 2, y0 + 2.6, 2.4, halo=False)
    c.restoreState()


def _draw_cover(c: canvas.Canvas, mesh: Mesh, stats: dict, layout: Layout, settings: Settings,
                name: str, logo: ImageReader | None) -> None:
    T = STRINGS[settings.language]
    W, H = layout.page_w, layout.page_h
    c.saveState()
    c.scale(MM, MM)
    m = layout.margin + 5
    y = H - m
    # coral banner like the poster
    c.setFillColorRGB(0.94, 0.31, 0.31)
    c.rect(0, H - 52, W, 52, stroke=0, fill=1)
    if logo is not None:
        c.setFillColorRGB(1, 1, 1)
        c.rect(W - m - 38, H - 46, 38, 40, stroke=0, fill=1)
        c.drawImage(logo, W - m - 36, H - 44, width=34, height=36, preserveAspectRatio=True, mask="auto")
    _label(c, T["cover_title"], m, H - 18, 6, color=(1, 1, 1), halo=False, left=True)
    _label(c, "KAMI-CRAFT", m, H - 34, 14, color=(1, 1, 1), halo=False, left=True)
    y = H - 52 - 14

    def row(label: str, value: str) -> None:
        nonlocal y
        t2 = c.beginText()
        t2.setFont(FONT, 3.6)
        t2.setFillColorRGB(0.4, 0.4, 0.4)
        t2.setTextOrigin(m, y)
        t2.textOut(label)
        c.drawText(t2)
        t3 = c.beginText()
        t3.setFont(FONT, 4.2)
        t3.setFillColorRGB(0, 0, 0)
        t3.setTextOrigin(m + 62, y)
        t3.textOut(value)
        c.drawText(t3)
        y -= 8

    ext = stats["size_mm"]
    row(T["model"], name)
    row(T["size"], f"{ext[0]:.0f} × {ext[1]:.0f} × {ext[2]:.0f} mm")
    row(T["parts"], str(stats["pieces"]))
    row(T["pages"], str(stats["pages"]))
    row(T["faces"], str(stats["faces"]))
    row(T["glue"], str(stats["glue_edges"]))
    row(T["paper"], f"{settings.paper}{' ' + ('横' if settings.landscape else '縦') if settings.language == 'ja' else ''}")
    row("", T["color_note"] if settings.color_mode == "texture" else T["line_note"])

    y -= 6
    _label(c, T["legend"], m, y, 5, halo=False, left=True)
    y -= 9
    for kind, key in (("cut", "cut"), ("mountain", "mountain"), ("valley", "valley"),
                      ("soft", "soft")):
        _draw_line(c, kind, (m, y + 1), (m + 24, y + 1))
        t4 = c.beginText()
        t4.setFont(FONT, 3.8)
        t4.setFillColorRGB(0, 0, 0)
        t4.setTextOrigin(m + 30, y)
        t4.textOut(T[key])
        c.drawText(t4)
        y -= 8
    # flap sample
    flap = np.array([[m, y - 2], [m + 24, y - 2], [m + 21, y + 4], [m + 3, y + 4]])
    for i in (1, 2, 3):
        _draw_line(c, "cut", flap[i], flap[(i + 1) % 4])
    _draw_line(c, "mountain", flap[0], flap[1])
    t5 = c.beginText()
    t5.setFont(FONT, 3.8)
    t5.setFillColorRGB(0, 0, 0)
    t5.setTextOrigin(m + 30, y)
    t5.textOut(T["flap"])
    c.drawText(t5)
    y -= 16

    _label(c, T["howto"], m, y, 5, halo=False, left=True)
    y -= 9
    for i, s in enumerate(T["steps"], 1):
        t6 = c.beginText()
        t6.setFont(FONT, 3.8)
        t6.setFillColorRGB(0, 0, 0)
        t6.setTextOrigin(m, y)
        t6.textOut(f"{i}.  {s}")
        c.drawText(t6)
        y -= 7.5
    _label(c, T["footer"], W / 2, layout.margin, 3.2, color=(0.4, 0.4, 0.4), halo=False)
    c.restoreState()


def _readers(mesh: Mesh) -> list[ImageReader]:
    out = []
    for img in mesh.textures:  # flat art stays lossless (no JPEG noise around edges), photos get q92
        data, _ = encode_texture(img)
        out.append(ImageReader(io.BytesIO(data)))
    return out


def render_pdf(path: str | Path, mesh: Mesh, pages: list[PageItems], layout: Layout,
               settings: Settings, stats: dict) -> None:
    _register_font()
    name = settings.model_name or mesh.name
    c = canvas.Canvas(str(path), pagesize=(layout.page_w * MM, layout.page_h * MM))
    c.setTitle(f"KAMI-CRAFT - {name}")
    c.setAuthor("KAMI-CRAFT")
    logo = ImageReader(str(LOGO)) if LOGO.exists() else None
    readers = _readers(mesh) if settings.color_mode == "texture" else []
    _draw_cover(c, mesh, stats, layout, settings, name, logo)
    c.showPage()
    for items in pages:
        _draw_page(c, items, mesh, readers, layout, settings, len(pages), name, logo)
        c.showPage()
    c.save()


def preview_json(mesh: Mesh, pages: list[PageItems], layout: Layout, settings: Settings,
                 stats: dict) -> dict:
    def r(a):
        return [round(float(a[0]), 3), round(float(a[1]), 3)]

    out_pages = []
    color = settings.color_mode == "texture"
    for p in pages:
        out_pages.append({
            "w": layout.page_w,
            "h": layout.page_h,
            "faces": [
                {"f": fd["face"], "i": fd["island"], "p": [r(q) for q in fd["pts"]],
                 "c": "#{:02x}{:02x}{:02x}".format(*fd["color"]) if color else "#ffffff"}
                for fd in p.faces
            ],
            "flaps": [[r(q) for q in pts] for pts in p.flaps],
            "lines": [{"k": k, "a": r(a), "b": r(b)} for k, a, b in p.lines],
            "labels": [{"t": t, "x": round(x, 3), "y": round(y, 3)} for t, x, y in p.labels],
            "parts": [{"t": t, "x": round(x, 3), "y": round(y, 3)} for t, x, y in p.parts],
            "header": HEADER_MM,
        })
    return {"pages": out_pages, "stats": stats}
