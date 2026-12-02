"""The sample models shipped in /samples, and the catalog the website lists them from."""

from __future__ import annotations

import math
from collections.abc import Callable
from dataclasses import dataclass
from pathlib import Path

import numpy as np
import trimesh
from PIL import Image, ImageDraw, ImageFont


def _checker_texture(size: int = 512) -> Image.Image:
    """Colorful texture with the KAMI colors from the logo (red, blue, yellow, green)."""
    img = Image.new("RGB", (size, size), "white")
    d = ImageDraw.Draw(img)
    cols = [(224, 80, 74), (106, 168, 247), (240, 205, 70), (112, 196, 98)]
    cell = size // 4
    for i in range(4):
        for j in range(4):
            d.rectangle([i * cell, j * cell, (i + 1) * cell - 1, (j + 1) * cell - 1],
                        fill=cols[(i + j) % 4])
    try:
        font = ImageFont.truetype("arial.ttf", size // 5)
    except OSError:
        font = ImageFont.load_default()
    d.text((size // 2, size // 2), "KAMI", fill="white", anchor="mm", font=font,
           stroke_width=3, stroke_fill="black")
    return img


def _textured(mesh: trimesh.Trimesh, uv: np.ndarray, image: Image.Image) -> trimesh.Trimesh:
    mat = trimesh.visual.material.SimpleMaterial(image=image)
    mesh.visual = trimesh.visual.TextureVisuals(uv=uv, image=image, material=mat)
    return mesh


def _flat_colored(m: trimesh.Trimesh, face_colors: np.ndarray) -> trimesh.Trimesh:
    """Un-share vertices so each face keeps its own color through a GLB round trip."""
    m = trimesh.Trimesh(m.vertices[m.faces.reshape(-1)], np.arange(len(m.faces) * 3).reshape(-1, 3),
                        process=False)
    vc = np.repeat(np.asarray(face_colors, np.uint8), 3, axis=0)
    m.visual = trimesh.visual.ColorVisuals(m, vertex_colors=vc)
    return m


def cube() -> trimesh.Trimesh:
    """Cube with every face mapped to the full texture (split vertices -> UV seams)."""
    box = trimesh.creation.box(extents=(1, 1, 1))
    verts = box.vertices[box.faces.reshape(-1)]
    m = trimesh.Trimesh(verts, np.arange(len(verts)).reshape(-1, 3), process=False)
    uv = np.zeros((len(verts), 2))
    for fi, n in enumerate(box.face_normals):
        up = np.array([0.0, 1.0, 0.0]) if abs(n[2]) > 0.5 else np.array([0.0, 0.0, 1.0])
        u_axis = np.cross(up, n)  # right-handed as seen from outside
        tri = verts[fi * 3: fi * 3 + 3]
        uv[fi * 3: fi * 3 + 3] = np.stack([tri @ u_axis, tri @ up], axis=1) + 0.5
    return _textured(m, uv, _checker_texture())


def hex_prism() -> trimesh.Trimesh:
    """Hexagonal prism, the example on the poster."""
    m = trimesh.creation.cylinder(radius=0.5, height=1.0, sections=6)
    colors = np.tile(np.array([[240, 205, 70, 255]], np.uint8), (len(m.faces), 1))
    for i, n in enumerate(m.face_normals):
        if abs(n[2]) > 0.9:
            colors[i] = (224, 80, 74, 255)
    return _flat_colored(m, colors)


def icosphere() -> trimesh.Trimesh:
    m = trimesh.creation.icosphere(subdivisions=1, radius=0.5)
    pal = np.array([(224, 80, 74), (106, 168, 247), (240, 205, 70), (112, 196, 98)], np.uint8)
    colors = np.zeros((len(m.faces), 4), np.uint8)
    colors[:, :3] = pal[np.arange(len(m.faces)) % 4]
    colors[:, 3] = 255
    return _flat_colored(m, colors)


def house() -> list[trimesh.Trimesh]:
    """A house with a gable roof, one solid: walls and roof are one pentagonal prism. A door and windows
    are printed on the walls, tiles on the roof."""
    wall, roof, door = (240, 228, 205), (196, 74, 62), (150, 98, 62)
    glass = (150, 200, 232)
    w_h = 0.6 / 0.95  # the walls are this fraction of the gable's height

    def gable(d, w, h):
        top = h * (1 - w_h)
        d.polygon([(0, top), (w / 2, 0), (w, top)], fill=roof)
        d.rounded_rectangle([w * 0.42, h * 0.62, w * 0.58, h + h * 0.02], radius=6, fill=door)
        for x in (0.12, 0.72):
            d.rectangle([w * x, h * 0.5, w * (x + 0.16), h * 0.68], fill=glass, outline=door, width=3)
            d.line([(w * (x + 0.08), h * 0.5), (w * (x + 0.08), h * 0.68)], fill=door, width=2)

    def side(d, w, h):
        for x in (0.22, 0.62):
            d.rectangle([w * x, h * 0.3, w * (x + 0.16), h * 0.62], fill=glass, outline=door, width=3)
            d.line([(w * (x + 0.08), h * 0.3), (w * (x + 0.08), h * 0.62)], fill=door, width=2)

    def tiles(d, w, h):
        for i in range(1, 6):
            d.line([(0, h * i / 6), (w, h * i / 6)], fill=(150, 50, 44), width=3)

    pts = [(x, y, z) for y in (-0.45, 0.45) for x, z in ((-0.5, 0), (0.5, 0), (0.5, 0.6), (0, 0.95), (-0.5, 0.6))]
    rules = [(_facing(0, -1, 0), gable), (_facing(0, 1, 0), gable), (_facing(1, 0, 0), side),
             (_facing(-1, 0, 0), side), (lambda n: n[2] > 0.3, tiles)]
    return _painted_convex(pts, wall, rules, tint=lambda n: roof if n[2] > 0.3 else None)


# ----------------------------------------------------------------------------- curved models

PALETTE = [(224, 80, 74), (106, 168, 247), (240, 205, 70), (112, 196, 98)]


def revolve_segment(a: tuple[float, float], b: tuple[float, float], sections: int,
                    color=None, texture: Image.Image | None = None, rows: int = 1,
                    column_colors: bool = False) -> trimesh.Trimesh:
    """One band of a surface of revolution between profile points a and b, given as
    (radius, height). Radius 0 is a pole/centre (a fan of triangles); otherwise every strip is a
    quad split into two triangles. Normals point outward; the profile runs bottom -> top."""
    (r0, h0), (r1, h1) = a, b
    n_cols = sections + (1 if texture is not None else 0)  # a duplicated seam column for UVs
    verts: list[list[float]] = []
    uvs: list[list[float]] = []
    ring_index: list[list[int]] = []
    for j in range(rows + 1):
        t = j / rows
        r, h = r0 + (r1 - r0) * t, h0 + (h1 - h0) * t
        if r < 1e-12:
            verts.append([0.0, 0.0, h])
            uvs.append([0.5, t])
            ring_index.append([len(verts) - 1] * n_cols)
            continue
        idx = []
        for i in range(n_cols):
            th = 2 * np.pi * i / sections
            verts.append([r * np.cos(th), r * np.sin(th), h])
            uvs.append([i / sections, t])
            idx.append(len(verts) - 1)
        ring_index.append(idx)
    faces: list[list[int]] = []
    face_col: list[int] = []
    for j in range(rows):
        for i in range(sections):
            i2 = i + 1 if texture is not None else (i + 1) % sections
            q = [ring_index[j][i], ring_index[j][i2], ring_index[j + 1][i2], ring_index[j + 1][i]]
            for tri in ([q[0], q[1], q[2]], [q[0], q[2], q[3]]):
                if len({*tri}) == 3:  # drop the degenerate half of a fan quad
                    faces.append(tri)
                    face_col.append(i)
    V = np.array(verts)
    F = np.array(faces)
    # outward = (t_h, -t_r) in the (radius, height) plane
    n_r, n_h = (h1 - h0), -(r1 - r0)
    for fi, tri in enumerate(F):
        c = V[tri].mean(axis=0)
        th = np.arctan2(c[1], c[0])
        want = np.array([n_r * np.cos(th), n_r * np.sin(th), n_h])
        nrm = np.cross(V[tri[1]] - V[tri[0]], V[tri[2]] - V[tri[0]])
        if np.dot(nrm, want) < 0:
            F[fi] = tri[[0, 2, 1]]
    m = trimesh.Trimesh(V, F, process=False)
    if texture is not None:
        m = _textured(m, np.array(uvs), texture)
        return m
    cols = np.zeros((len(F), 4), np.uint8)
    for fi in range(len(F)):
        base = PALETTE[face_col[fi] % 4] if column_colors else color
        cols[fi] = (*base, 255)
    return _flat_colored(m, cols)


def truncated_cone(sections: int = 48) -> list[trimesh.Trimesh]:
    """A cup / lampshade: a cone with the top cut off, closed with two lids."""
    pts = [(0.0, 0.0), (1.0, 0.0), (0.5, 1.0), (0.0, 1.0)]
    cols = [PALETTE[2], PALETTE[0], PALETTE[1]]
    return [revolve_segment(a, b, sections, color=c) for (a, b), c in zip(zip(pts, pts[1:], strict=False), cols, strict=True)]


def cone(sections: int = 48) -> list[trimesh.Trimesh]:
    pts = [(0.0, 0.0), (1.0, 0.0), (0.0, 1.8)]
    cols = [PALETTE[2], PALETTE[3]]
    return [revolve_segment(a, b, sections, color=c) for (a, b), c in zip(zip(pts, pts[1:], strict=False), cols, strict=True)]


def can(sections: int = 48) -> list[trimesh.Trimesh]:
    """A can with a printed label: the texture wraps around the wall without distortion."""
    pts = [(0.0, 0.0), (1.0, 0.0), (1.0, 1.4), (0.0, 1.4)]
    label = _checker_texture(1024)
    return [
        revolve_segment(pts[0], pts[1], sections, color=PALETTE[2]),
        revolve_segment(pts[1], pts[2], sections, texture=label),
        revolve_segment(pts[2], pts[3], sections, color=PALETTE[2]),
    ]


def hemisphere(sections: int = 24, rings: int = 6) -> list[trimesh.Trimesh]:
    """A bowl/dome: a flat base disc and a doubly curved cap made of coloured gores."""
    prof = [(float(np.cos(np.pi / 2 * j / rings)), float(np.sin(np.pi / 2 * j / rings)))
            for j in range(rings + 1)]
    prof[-1] = (0.0, 1.0)
    base = revolve_segment((0.0, 0.0), (1.0, 0.0), sections, color=PALETTE[2])
    dome = [revolve_segment(a, b, sections, column_colors=True) for a, b in zip(prof, prof[1:], strict=False)]
    return [base, *dome]


# ----------------------------------------------------------------------------- building blocks
#
# The models below are small closed solids that touch, like house(). Two solids must never share
# a vertex position: welding would join them into edges with more than two faces. The front of a
# model looks along -Y, up is +Z.

RED, BLUE, YELLOW, GREEN = PALETTE
WHITE = (245, 242, 235)
INK = (45, 42, 42)
GREY = (150, 150, 158)
PINK = (244, 170, 178)
ORANGE = (240, 150, 70)
WOOD = (196, 150, 98)
CREAM = (250, 240, 215)
SPONGE = (240, 205, 130)


def _convex(points, *colors, top=None) -> trimesh.Trimesh:
    """Convex solid, one colour per flat side (cycling through `colors`). `top` overrides the
    colour of a side facing straight up."""
    m = trimesh.convex.convex_hull(np.asarray(points, dtype=float))
    keys = [tuple(np.round(n, 4)) for n in m.face_normals]
    order = {k: i for i, k in enumerate(dict.fromkeys(keys))}
    cols = np.zeros((len(m.faces), 4), np.uint8)
    for fi, k in enumerate(keys):
        c = colors[order[k] % len(colors)]
        if top is not None and k[2] > 0.99:
            c = top
        cols[fi] = (*c, 255)
    return _flat_colored(m, cols)


def _ring(r: float, z: float, n: int, phase: float = 0.0) -> list:
    return [(r * np.cos(np.radians(phase + 360 * i / n)),
             r * np.sin(np.radians(phase + 360 * i / n)), z) for i in range(n)]


def _frustum(r0: float, r1: float, z0: float, z1: float, n: int, color, phase: float = 0.0) -> trimesh.Trimesh:
    pts = _ring(r0, z0, n, phase) + (_ring(r1, z1, n, phase) if r1 > 0 else [(0.0, 0.0, z1)])
    return _convex(pts, color)


def _box(x0, x1, y0, y1, z0, z1, color, top=None) -> trimesh.Trimesh:
    return _convex([(x, y, z) for x in (x0, x1) for y in (y0, y1) for z in (z0, z1)], color, top=top)


SIDES = ("+x", "-x", "+y", "-y", "+z", "-z")
SIDE_VECTORS = {"+x": (1, 0, 0), "-x": (-1, 0, 0), "+y": (0, 1, 0), "-y": (0, -1, 0),
                "+z": (0, 0, 1), "-z": (0, 0, -1)}
SIDE_NAMES = {"front": "-y", "back": "+y", "right": "+x", "left": "-x", "top": "+z", "bottom": "-z"}


PICTURE_PX = 1024  # longest edge of the picture on one side: about 250 dpi on a 10 cm side
SUPERSAMPLE = 6  # pictures are drawn this many times larger, then scaled down: smooth edges


class _Pen:
    """A drawing pen that works in a 512 px frame whatever the real size of the picture: every
    coordinate, line width and corner radius is scaled up before it reaches Pillow."""

    def __init__(self, draw: ImageDraw.ImageDraw, k: float):
        self._draw, self._k = draw, k

    def _scale(self, v):
        if isinstance(v, (list, tuple)):
            return [self._scale(x) for x in v] if isinstance(v[0], (list, tuple)) else [x * self._k for x in v]
        return v * self._k

    def __getattr__(self, name):
        fn = getattr(self._draw, name)

        def call(xy, *args, **kw):
            for key in ("width", "radius"):
                if key in kw:
                    kw[key] = max(1, round(kw[key] * self._k))
            return fn(self._scale(xy), *args, **kw)

        return call


def _picture(fn, w_real: float, h_real: float, color) -> Image.Image:
    """One side's picture, with the real proportions of the side. `fn(pen, w, h)` draws on a
    canvas whose long edge is 512 units."""
    unit = 512 / max(w_real, h_real)
    w, h = max(8.0, w_real * unit), max(8.0, h_real * unit)
    big = Image.new("RGB", (round(w * SUPERSAMPLE), round(h * SUPERSAMPLE)), color)
    fn(_Pen(ImageDraw.Draw(big), SUPERSAMPLE), w, h)
    k = PICTURE_PX / max(w, h)
    return big.resize((max(2, round(w * k)), max(2, round(h * k))), Image.LANCZOS)


def _painted_convex(points, color, rules=(), tint=None) -> list[trimesh.Trimesh]:
    """A convex solid whose flat sides can carry pictures. `rules` is a list of (test, fn): the first
    rule whose test(normal) is true paints that side with fn(pen, width, height), seen from outside
    with up pointing up (on top and bottom faces, +y points up). `tint(normal)` may give the plain
    colour of a side without a picture. Every painted side is a part of its own with its own picture,
    the plain sides are one more part; they share their corners, so loading welds them back into one
    closed solid."""
    hull = trimesh.convex.convex_hull(np.asarray(points, dtype=float))
    corners = hull.vertices[hull.faces]
    groups: dict[tuple, list[int]] = {}
    for fi, n in enumerate(hull.face_normals):
        groups.setdefault(tuple(np.round(n, 4)), []).append(fi)
    parts: list[trimesh.Trimesh] = []
    plain: list[tuple[int, tuple]] = []
    for key, faces in groups.items():
        n = np.array(key)
        base = (tint(n) if tint else None) or color
        fn = next((f for test, f in rules if test(n)), None)
        if fn is None:
            plain += [(fi, base) for fi in faces]
            continue
        v = np.array([0.0, 0.0, 1.0]) - n * n[2]  # up, along this side
        if np.linalg.norm(v) < 1e-6:  # top or bottom: +y is up
            v = np.array([0.0, 1.0, 0.0])
        v /= np.linalg.norm(v)
        u = np.cross(v, n)
        pts = corners[faces].reshape(-1, 3)
        pu, pv = pts @ u, pts @ v
        w_real, h_real = max(float(np.ptp(pu)), 1e-6), max(float(np.ptp(pv)), 1e-6)
        uv = np.stack([(pu - pu.min()) / w_real, (pv - pv.min()) / h_real], axis=1)
        side = trimesh.Trimesh(pts, np.arange(len(pts)).reshape(-1, 3), process=False)
        parts.append(_textured(side, uv, _picture(fn, w_real, h_real, base)))
    if plain:
        pts = np.concatenate([corners[fi] for fi, _ in plain])
        flat = trimesh.Trimesh(pts, np.arange(len(pts)).reshape(-1, 3), process=False)
        parts.append(_flat_colored(flat, np.array([[*c, 255] for _, c in plain], np.uint8)))
    return parts


def _painted_box(x0, x1, y0, y1, z0, z1, color, **paint) -> list[trimesh.Trimesh]:
    """A box whose sides (front, back, right, left, top, bottom) can carry pictures: see
    _painted_convex. The front looks along -y."""
    rules = [(lambda n, k=SIDE_VECTORS[SIDE_NAMES[name]]: bool(np.allclose(n, k, atol=1e-3)), fn)
             for name, fn in paint.items()]
    pts = [(x, y, z) for x in (x0, x1) for y in (y0, y1) for z in (z0, z1)]
    return _painted_convex(pts, color, rules)


def _facing(*axis) -> callable:
    """A side test: the normal points (about) this way, e.g. _facing(0, -1, 0) is the front."""
    want = np.array(axis, float)
    return lambda n: bool(n @ want / np.linalg.norm(want) > 0.97)


def _dot(d, x, y, r, fill) -> None:
    d.ellipse([x - r, y - r, x + r, y + r], fill=fill)


def _rest_flat(m: trimesh.Trimesh) -> trimesh.Trimesh:
    """Stand a polyhedron on one of its flat sides."""
    best = int(np.argmin(m.face_normals[:, 2]))
    m.apply_transform(trimesh.geometry.align_vectors(m.face_normals[best], [0.0, 0.0, -1.0]))
    return m


def _regular(points) -> trimesh.Trimesh:
    return _rest_flat(_convex(points, *PALETTE))


# ----------------------------------------------------------------------------- basic shapes


def triangular_prism() -> trimesh.Trimesh:
    return _convex(_ring(0.6, 0, 3, 90) + _ring(0.6, 1.1, 3, 90), RED, BLUE, YELLOW, GREEN)


def square_pyramid() -> trimesh.Trimesh:
    return _convex([*_ring(0.75, 0, 4, 45), (0, 0, 1.0)], YELLOW, RED, BLUE, GREEN)


def tetrahedron() -> trimesh.Trimesh:
    return _regular([(1, 1, 1), (1, -1, -1), (-1, 1, -1), (-1, -1, 1)])


def octahedron() -> trimesh.Trimesh:
    return _regular([(1, 0, 0), (-1, 0, 0), (0, 1, 0), (0, -1, 0), (0, 0, 1), (0, 0, -1)])


PHI = (1 + 5 ** 0.5) / 2


def dodecahedron() -> trimesh.Trimesh:
    pts = [(x, y, z) for x in (-1, 1) for y in (-1, 1) for z in (-1, 1)]
    for a in (-1 / PHI, 1 / PHI):
        for b in (-PHI, PHI):
            pts += [(0, a, b), (a, b, 0), (b, 0, a)]
    return _regular(pts)


# ----------------------------------------------------------------------------- buildings


def castle_tower() -> list[trimesh.Trimesh]:
    stone, dark = (205, 200, 190), (90, 85, 90)

    def front(d, w, h):
        d.rounded_rectangle([w * 0.36, h * 0.68, w * 0.64, h + 20], radius=int(w * 0.14), fill=WOOD, outline=dark, width=3)
        for x in (0.28, 0.72):
            d.rounded_rectangle([w * (x - 0.05), h * 0.22, w * (x + 0.05), h * 0.40], radius=8, fill=dark)

    def side(d, w, h):
        d.rounded_rectangle([w * 0.44, h * 0.3, w * 0.56, h * 0.5], radius=8, fill=dark)

    def merlons(d, w, h):
        for i in range(5):
            x = (i + 0.5) / 5
            d.rectangle([w * (x - 0.05), 0, w * (x + 0.05), h * 0.45], fill=dark)

    return [
        _painted_box(-0.4, 0.4, -0.4, 0.4, 0, 1.1, stone, front=front, back=side, left=side, right=side),
        _painted_box(-0.5, 0.5, -0.5, 0.5, 1.1, 1.3, stone, front=merlons, back=merlons, left=merlons, right=merlons),
        _convex([*_ring(0.62, 1.3, 4, 45), (0, 0, 1.95)], RED),
    ]


def lighthouse() -> list[trimesh.Trimesh]:
    return [
        _frustum(0.50, 0.44, 0.00, 0.42, 6, RED),
        _frustum(0.42, 0.37, 0.42, 0.84, 6, WHITE),
        _frustum(0.35, 0.31, 0.84, 1.26, 6, RED),
        _frustum(0.42, 0.42, 1.26, 1.33, 6, INK),
        _frustum(0.22, 0.22, 1.33, 1.58, 6, YELLOW),
        _frustum(0.32, 0.0, 1.58, 1.86, 6, RED),
    ]


def torii() -> list[trimesh.Trimesh]:
    red, black = (214, 66, 52), (55, 50, 50)
    return [
        _box(-0.52, -0.36, -0.08, 0.08, 0, 1.0, red),
        _box(0.36, 0.52, -0.08, 0.08, 0, 1.0, red),
        _box(-0.36, 0.36, -0.05, 0.05, 0.66, 0.78, red),
        _box(-0.72, 0.72, -0.11, 0.11, 1.0, 1.1, red),
        _box(-0.86, 0.86, -0.15, 0.15, 1.1, 1.22, black),
    ]


# ----------------------------------------------------------------------------- vehicles


def _wheel(cx: float, y0: float, y1: float, r: float, centre: float | None = None, color=INK) -> trimesh.Trimesh:
    """An eight-sided wheel (an octagonal prism) turning about the y axis."""
    cz = r if centre is None else centre
    pts = [(cx + r * np.cos(np.radians(22.5 + 45 * i)), y, cz + r * np.sin(np.radians(22.5 + 45 * i)))
           for y in (y0, y1) for i in range(8)]
    return _convex(pts, color)


def car() -> list[trimesh.Trimesh]:
    """A small car: a body with a sloped hood and boot, a tapered cabin, and four eight-sided wheels
    that sit under the body. Windows, doors and lights are printed on."""
    body, glass, light = RED, (170, 215, 240), (252, 226, 120)

    def nose(d, w, h):
        for x in (0.2, 0.8):
            _dot(d, w * x, h * 0.5, h * 0.3, light)

    def tail(d, w, h):
        for x in (0.2, 0.8):
            d.rounded_rectangle([w * (x - 0.1), h * 0.25, w * (x + 0.1), h * 0.75], radius=5, fill=(120, 20, 20))

    def flank(d, w, h):
        for a, b in ((0.18, 0.5), (0.54, 0.86)):
            d.rounded_rectangle([w * a, h * 0.1, w * b, h * 0.9], radius=8, outline=(150, 40, 36), width=3)
        d.rounded_rectangle([w * 0.44, h * 0.3, w * 0.49, h * 0.4], radius=3, fill=(235, 235, 235))

    def cabin_side(d, w, h):
        d.polygon([(w * 0.1, h * 0.88), (w * 0.2, h * 0.14), (w * 0.8, h * 0.14), (w * 0.9, h * 0.88)], fill=glass)
        d.line([(w * 0.5, h * 0.14), (w * 0.5, h * 0.88)], fill=WHITE, width=10)

    def screen(d, w, h):
        d.rounded_rectangle([w * 0.08, h * 0.14, w * 0.92, h * 0.86], radius=10, fill=glass)

    prof = [(-1.0, 0.22), (1.0, 0.22), (1.0, 0.44), (0.55, 0.6), (-0.75, 0.6), (-1.0, 0.48)]
    lower = _painted_convex([(x, y, z) for y in (-0.5, 0.5) for x, z in prof], body,
                            [(_facing(1, 0, 0), nose), (_facing(-1, 0, 0), tail), (_facing(0, -1, 0), flank),
                             (_facing(0, 1, 0), flank)], tint=lambda n: INK if n[2] < -0.9 else None)
    cab = [(x, y, 0.6) for x in (-0.62, 0.42) for y in (-0.42, 0.42)] + \
          [(x, y, 1.0) for x in (-0.42, 0.2) for y in (-0.34, 0.34)]
    cabin = _painted_convex(cab, WHITE, [(_facing(0, -1, 0), cabin_side), (_facing(0, 1, 0), cabin_side),
                                         (_facing(1, 0, 0.7), screen), (_facing(-1, 0, 0.7), screen)])
    # wheels start inside the body and are trimmed to it: only the part below the body is left
    wheels = [_wheel(cx, y0, y0 + 0.16, 0.26, centre=0.26) for cx in (-0.62, 0.62) for y0 in (-0.5, 0.34)]
    return [lower, cabin, *wheels]


def train() -> list[trimesh.Trimesh]:
    glass, band = (170, 215, 240), (60, 120, 200)

    def side(d, w, h):
        d.rectangle([0, h * 0.68, w, h * 0.82], fill=band)
        for i in range(5):
            x = (i + 0.5) / 5
            d.rectangle([w * (x - 0.06), h * 0.18, w * (x + 0.06), h * 0.52], fill=glass, outline=INK, width=3)

    def face(d, w, h):
        d.rectangle([0, h * 0.68, w, h * 0.82], fill=band)
        d.rectangle([w * 0.16, h * 0.16, w * 0.84, h * 0.5], fill=glass, outline=INK, width=3)
        for x in (0.22, 0.78):
            _dot(d, w * x, h * 0.6, h * 0.05, (250, 225, 110))

    return [
        _box(-1.15, 1.15, -0.34, 0.34, 0, 0.16, INK),
        _painted_box(-1.4, 1.4, -0.44, 0.44, 0.16, 1.0, WHITE, front=side, back=side, left=face, right=face),
        _convex([(x, y, 1.0) for x in (-1.32, 1.32) for y in (-0.4, 0.4)]
                + [(x, y, 1.18) for x in (-1.12, 1.12) for y in (-0.2, 0.2)], GREY),
    ]


def rocket() -> list[trimesh.Trimesh]:
    r = 0.4
    d = r * np.cos(np.radians(30))
    parts = [
        _frustum(0.2, 0.28, 0.0, 0.3, 6, INK, 30),
        _frustum(r, r, 0.3, 1.2, 6, WHITE, 30),
        _frustum(0.44, 0.44, 1.2, 1.32, 6, BLUE, 30),
        _frustum(0.38, 0.0, 1.32, 2.05, 6, RED, 30),
    ]
    for angle in (0.0, 120.0, 240.0):
        c, s = np.cos(np.radians(angle)), np.sin(np.radians(angle))
        pts = []
        for t in (-0.04, 0.04):
            for rad, z in ((d, 0.35), (d, 0.85), (d + 0.36, 0.12), (d + 0.36, 0.36)):
                pts.append((rad * c - t * s, rad * s + t * c, z))
        parts.append(_convex(pts, RED))
    return parts


def sailboat() -> list[trimesh.Trimesh]:
    t = 0.05
    hull = [(x, y, 0.0) for x in (-0.6, 0.55) for y in (-0.14, 0.14)]
    hull += [(-0.95, -0.32, 0.36), (-0.95, 0.32, 0.36), (0.55, -0.38, 0.36), (0.55, 0.38, 0.36), (1.15, 0, 0.36)]
    return [
        _convex(hull, BLUE, top=WOOD),
        _box(-0.07, 0.07, -0.07, 0.07, 0.36, 2.0, WOOD),
        _convex([(x, y, z) for x, z in ((0.07, 0.56), (0.07, 1.92), (1.0, 0.56)) for y in (-t, t)], WHITE),
        _convex([(x, y, z) for x, z in ((-0.07, 0.56), (-0.07, 1.7), (-0.8, 0.56)) for y in (-t, t)], RED),
    ]


# ----------------------------------------------------------------------------- animals


def _eyes(d, w, h, y=0.42, gap=0.2, r=0.055, color=INK) -> None:
    for x in (0.5 - gap, 0.5 + gap):
        _dot(d, w * x, h * y, min(w, h) * r, color)


def _ear(x0, x1, y0, y1, z0, z1, color) -> trimesh.Trimesh:
    """A triangular ear, thick in y."""
    return _convex([(x, y, z) for x, z in ((x0, z0), (x1, z0), ((x0 + x1) / 2, z1)) for y in (y0, y1)], color)


def cat() -> list[trimesh.Trimesh]:
    fur, inner, stripe = ORANGE, (250, 230, 205), (205, 110, 45)

    def face(d, w, h):
        _eyes(d, w, h, y=0.42, gap=0.2, r=0.07)
        d.polygon([(w * 0.46, h * 0.56), (w * 0.54, h * 0.56), (w * 0.5, h * 0.63)], fill=(210, 80, 90))
        for sx in (-1, 1):
            for dy in (-0.05, 0.03):
                d.line([(w * (0.5 + sx * 0.14), h * 0.62), (w * (0.5 + sx * 0.4), h * (0.62 + dy))], fill=INK, width=3)
        for x in (0.42, 0.5, 0.58):
            d.rectangle([w * (x - 0.02), 0, w * (x + 0.02), h * 0.18], fill=stripe)

    def belly(d, w, h):
        d.ellipse([w * 0.2, h * 0.2, w * 0.8, h * 1.05], fill=inner)

    def stripes(d, w, h):
        for y in (0.2, 0.45, 0.7):
            d.rectangle([w * 0.2, h * y, w * 0.8, h * (y + 0.09)], fill=stripe)

    return [
        _painted_box(-0.4, 0.4, -0.3, 0.3, 0, 0.8, fur, front=belly, back=stripes),
        _painted_box(-0.52, 0.52, -0.4, 0.32, 0.8, 1.45, fur, front=face),
        _ear(-0.48, -0.14, -0.2, 0.1, 1.45, 1.78, fur),
        _ear(0.14, 0.48, -0.2, 0.1, 1.45, 1.78, fur),
        # the tail leans back from the body and ends below the head: nothing passes through the head
        _convex([(x, y, z) for x in (-0.08, 0.08) for y, z in ((0.3, 0.06), (0.3, 0.22), (0.5, 0.6), (0.5, 0.74))],
                stripe, fur),
    ]


def penguin() -> list[trimesh.Trimesh]:
    black = (50, 55, 70)

    def front(d, w, h):
        d.ellipse([w * 0.14, h * 0.32, w * 0.86, h * 1.08], fill=WHITE)
        d.ellipse([w * 0.18, h * 0.05, w * 0.48, h * 0.38], fill=WHITE)
        d.ellipse([w * 0.52, h * 0.05, w * 0.82, h * 0.38], fill=WHITE)
        for x in (0.36, 0.64):
            _dot(d, w * x, h * 0.21, w * 0.05, INK)

    return [
        _painted_box(-0.45, 0.45, -0.34, 0.34, 0.1, 1.55, black, front=front),
        _convex([(x, -0.34, z) for x in (-0.12, 0.12) for z in (1.02, 1.2)] + [(0, -0.56, 1.1)], ORANGE),
        _box(-0.53, -0.45, -0.17, 0.17, 0.5, 1.2, black),
        _box(0.45, 0.53, -0.17, 0.17, 0.5, 1.2, black),
        _box(-0.38, -0.08, -0.48, 0.2, 0, 0.1, ORANGE),
        _box(0.08, 0.38, -0.48, 0.2, 0, 0.1, ORANGE),
    ]


def pig() -> list[trimesh.Trimesh]:
    dark = (214, 120, 135)

    def face(d, w, h):
        _eyes(d, w, h, y=0.3, gap=0.22, r=0.06)

    def snout(d, w, h):
        for x in (0.34, 0.66):
            _dot(d, w * x, h * 0.5, h * 0.14, dark)

    legs = [_box(x0, x0 + 0.24, y0, y0 + 0.24, 0, 0.26, dark)
            for x0 in (-0.44, 0.2) for y0 in (-0.6, 0.4)]
    return [
        _painted_box(-0.52, 0.52, -0.72, 0.72, 0.26, 1.0, PINK),
        _painted_box(-0.42, 0.42, -1.12, -0.72, 0.46, 1.16, PINK, front=face),
        _painted_box(-0.2, 0.2, -1.22, -1.12, 0.52, 0.8, dark, front=snout),
        _ear(-0.4, -0.12, -1.0, -0.84, 1.16, 1.4, dark),
        _ear(0.12, 0.4, -1.0, -0.84, 1.16, 1.4, dark),
        _box(-0.06, 0.06, 0.72, 0.86, 0.72, 0.84, dark),
        *legs,
    ]


# ----------------------------------------------------------------------------- all sorts


def dice() -> trimesh.Trimesh:
    pips = {1: [(0.5, 0.5)], 2: [(0.27, 0.27), (0.73, 0.73)], 3: [(0.25, 0.25), (0.5, 0.5), (0.75, 0.75)],
            4: [(0.27, 0.27), (0.73, 0.27), (0.27, 0.73), (0.73, 0.73)],
            5: [(0.25, 0.25), (0.75, 0.25), (0.5, 0.5), (0.25, 0.75), (0.75, 0.75)],
            6: [(0.28, y) for y in (0.22, 0.5, 0.78)] + [(0.72, y) for y in (0.22, 0.5, 0.78)]}

    def face(n):
        def draw(d, w, h):
            for x, y in pips[n]:
                if n == 1:
                    _dot(d, w * x, h * y, w * 0.2, (214, 50, 50))
                else:
                    _dot(d, w * x, h * y, w * 0.095, INK)
        return draw

    return _painted_box(-0.5, 0.5, -0.5, 0.5, 0, 1, WHITE, top=face(1), bottom=face(6), front=face(2),
                        back=face(5), left=face(3), right=face(4))


def gift_box() -> list[trimesh.Trimesh]:
    paper, ribbon = (106, 168, 247), (240, 205, 70)

    def band(d, w, h):
        d.rectangle([w * 0.42, 0, w * 0.58, h], fill=ribbon)

    def cross(d, w, h):
        d.rectangle([w * 0.42, 0, w * 0.58, h], fill=ribbon)
        d.rectangle([0, h * 0.42, w, h * 0.58], fill=ribbon)

    sides = {"front": band, "back": band, "left": band, "right": band}

    def wing(s):
        return _convex([(s * 0.1, y, z) for y in (-0.05, 0.05) for z in (0.93, 1.0)]
                       + [(s * 0.44, y, z) for y in (-0.13, 0.13) for z in (0.95, 1.2)], ribbon)

    return [
        _painted_box(-0.6, 0.6, -0.6, 0.6, 0, 0.7, paper, **sides),
        _painted_box(-0.66, 0.66, -0.66, 0.66, 0.7, 0.9, paper, top=cross, **sides),
        _box(-0.1, 0.1, -0.1, 0.1, 0.9, 1.05, ribbon),
        wing(-1), wing(1),
    ]


def shortcake() -> list[trimesh.Trimesh]:
    """A slice of strawberry shortcake: one wedge solid with the layers printed on its sides, and a
    strawberry sitting on top."""
    cream, jam = WHITE, (214, 60, 70)
    h_cake = 0.96

    def layers(d, w, h):
        d.rectangle([0, 0, w, h], fill=SPONGE)
        d.rectangle([0, h * 0.40, w, h * 0.50], fill=cream)  # a layer of cream
        d.rectangle([0, h * 0.50, w, h * 0.55], fill=jam)
        d.rectangle([0, 0, w, h * 0.16], fill=cream)  # the frosting on top...
        for i in range(7):  # ...running down in drips
            x = w * (i + 0.5) / 7
            d.ellipse([x - w * 0.045, h * 0.08, x + w * 0.045, h * (0.2 + 0.03 * (i % 3))], fill=cream)

    plan = [(0, -0.95), (-0.6, 0.4), (0.6, 0.4)]
    pts = [(x, y, z) for x, y in plan for z in (0, h_cake)]
    rules = [(lambda n: abs(n[2]) < 0.1, layers)]
    cake = _painted_convex(pts, SPONGE, rules, tint=lambda n: cream if n[2] > 0.9 else None)
    ring = [(0.13 * np.cos(np.radians(30 + 60 * i)), 0.05 + 0.13 * np.sin(np.radians(30 + 60 * i)), h_cake)
            for i in range(6)]
    mid = [(0.2 * np.cos(np.radians(60 * i)), 0.05 + 0.2 * np.sin(np.radians(60 * i)), h_cake + 0.12)
           for i in range(6)]
    berry = _convex([*ring, *mid, (0, 0.05, h_cake + 0.3)], jam, (232, 84, 92))
    return [cake, berry]


def tent() -> list[trimesh.Trimesh]:
    """A camping tent: one triangular prism, with the door, the stripes and the seams printed on."""
    cloth, stripe, floor, dark = (232, 96, 70), (250, 232, 205), (110, 150, 90), (70, 50, 50)

    def door(d, w, h):
        d.polygon([(w * 0.5, h * 0.22), (w * 0.3, h), (w * 0.7, h)], fill=dark)
        d.line([(w * 0.5, h * 0.22), (w * 0.5, h)], fill=stripe, width=4)
        d.polygon([(w * 0.5, 0), (w * 0.5 - w * 0.02, h * 0.22), (w * 0.5 + w * 0.02, h * 0.22)], fill=stripe)

    def back(d, w, h):
        d.rounded_rectangle([w * 0.38, h * 0.45, w * 0.62, h * 0.72], radius=6, fill=(170, 210, 235), outline=dark, width=3)

    def slope(d, w, h):
        d.rectangle([0, h * 0.42, w, h * 0.58], fill=stripe)
        for x in (0.25, 0.75):
            d.line([(w * x, 0), (w * x, h)], fill=(190, 70, 50), width=3)

    pts = [(x, y, z) for y in (-0.7, 0.7) for x, z in ((-0.7, 0.0), (0.7, 0.0), (0.0, 0.95))]
    rules = [(_facing(0, -1, 0), door), (_facing(0, 1, 0), back), (lambda n: n[2] > 0.3, slope)]
    return _painted_convex(pts, cloth, rules, tint=lambda n: floor if n[2] < -0.9 else None)


def robot() -> list[trimesh.Trimesh]:
    metal, dark = (170, 185, 200), (85, 95, 110)

    def face(d, w, h):
        _eyes(d, w, h, y=0.4, gap=0.2, r=0.1, color=(90, 210, 240))
        d.rectangle([w * 0.28, h * 0.68, w * 0.72, h * 0.8], fill=INK)

    def chest(d, w, h):
        d.rounded_rectangle([w * 0.2, h * 0.16, w * 0.8, h * 0.56], radius=10, fill=dark)
        for x, c in ((0.33, RED), (0.5, YELLOW), (0.67, GREEN)):
            _dot(d, w * x, h * 0.36, w * 0.05, c)
        for y in (0.68, 0.8):
            d.rectangle([w * 0.25, h * y, w * 0.75, h * (y + 0.05)], fill=dark)

    return [
        _box(-0.36, -0.06, -0.2, 0.2, 0, 0.6, dark),
        _box(0.06, 0.36, -0.2, 0.2, 0, 0.6, dark),
        _painted_box(-0.5, 0.5, -0.3, 0.3, 0.6, 1.4, metal, front=chest),
        _box(-0.7, -0.5, -0.12, 0.12, 0.72, 1.32, dark),
        _box(0.5, 0.7, -0.12, 0.12, 0.72, 1.32, dark),
        _painted_box(-0.38, 0.38, -0.28, 0.28, 1.4, 1.98, metal, front=face),
        _box(-0.05, 0.05, -0.05, 0.05, 1.98, 2.14, dark),
        _convex(_ring(0.05, 2.14, 6) + _ring(0.12, 2.22, 6) + _ring(0.06, 2.32, 6), RED),
    ]


# ----------------------------------------------------------------------------- the catalog


@dataclass(frozen=True)
class SampleInfo:
    id: str
    build: Callable
    category: str
    ja: str
    en: str
    height_cm: int | None = None  # set when the automatic height is not right for the model
    # Built by hand from separate solids and printed pictures: taking faces away would only break the
    # shape and lose the pictures, so every difficulty keeps the whole model.
    keep_faces: bool = False


CATEGORIES = (
    ("basic", {"ja": "きほんの形", "en": "Basic shapes"}),
    ("round", {"ja": "まるい形", "en": "Round shapes"}),
    ("buildings", {"ja": "たてもの", "en": "Buildings"}),
    ("vehicles", {"ja": "のりもの", "en": "Vehicles"}),
    ("animals", {"ja": "どうぶつ", "en": "Animals"}),
    ("things", {"ja": "いろいろなもの", "en": "All sorts of things"}),
)

CATALOG = (
    SampleInfo("cube", cube, "basic", "立方体", "Cube"),
    SampleInfo("triangular-prism", triangular_prism, "basic", "三角柱", "Triangular prism"),
    SampleInfo("hexagonal-prism", hex_prism, "basic", "六角柱", "Hexagonal prism"),
    SampleInfo("square-pyramid", square_pyramid, "basic", "四角すい", "Square pyramid"),
    SampleInfo("tetrahedron", tetrahedron, "basic", "正四面体", "Tetrahedron"),
    SampleInfo("octahedron", octahedron, "basic", "正八面体", "Octahedron"),
    SampleInfo("dodecahedron", dodecahedron, "basic", "正十二面体", "Dodecahedron"),
    SampleInfo("icosphere", icosphere, "basic", "多面体ボール", "Polyhedral ball"),
    SampleInfo("can", can, "round", "円柱", "Cylinder"),
    SampleInfo("cone", cone, "round", "円すい", "Cone", height_cm=15),
    SampleInfo("truncated-cone", truncated_cone, "round", "円すい台", "Truncated cone", height_cm=15),
    SampleInfo("hemisphere", hemisphere, "round", "半球", "Hemisphere"),
    SampleInfo("house", house, "buildings", "おうち", "House"),
    SampleInfo("castle-tower", castle_tower, "buildings", "お城の塔", "Castle tower", keep_faces=True),
    SampleInfo("lighthouse", lighthouse, "buildings", "灯台", "Lighthouse", keep_faces=True),
    SampleInfo("torii", torii, "buildings", "鳥居", "Torii gate", keep_faces=True),
    SampleInfo("car", car, "vehicles", "車", "Car", keep_faces=True),
    SampleInfo("train", train, "vehicles", "電車", "Train", keep_faces=True),
    SampleInfo("rocket", rocket, "vehicles", "ロケット", "Rocket", keep_faces=True),
    SampleInfo("sailboat", sailboat, "vehicles", "ヨット", "Sailboat", keep_faces=True),
    SampleInfo("cat", cat, "animals", "ねこ", "Cat", keep_faces=True),
    SampleInfo("penguin", penguin, "animals", "ペンギン", "Penguin", keep_faces=True),
    SampleInfo("pig", pig, "animals", "ぶた", "Pig", keep_faces=True),
    SampleInfo("dice", dice, "things", "サイコロ", "Dice"),
    SampleInfo("gift-box", gift_box, "things", "プレゼント箱", "Gift box", keep_faces=True),
    SampleInfo("shortcake", shortcake, "things", "ショートケーキ", "Shortcake", keep_faces=True),
    SampleInfo("robot", robot, "things", "ロボット", "Robot", keep_faces=True),
    SampleInfo("tent", tent, "things", "テント", "Tent", keep_faces=True),
)
BY_ID = {s.id: s for s in CATALOG}


def default_height_cm(info: SampleInfo, glb: str | Path) -> int:
    """The finished height the website starts a sample at. Unless the catalog says otherwise it keeps
    the longest side of the model to about 16 cm, so the biggest (with its glue flaps) flat pieces still fit on a page (a
    train would be half a metre long at 15 cm tall)."""
    if info.height_cm:
        return info.height_cm
    ext = np.asarray(trimesh.load(str(glb)).extents, dtype=float)  # glTF is Y-up
    return int(max(3, min(15, math.floor(16.0 * ext[1] / max(ext.max(), 1e-9)))))


def _flatten(parts) -> list[trimesh.Trimesh]:
    return [q for p in parts for q in (_flatten(p) if isinstance(p, list) else [p])]


def files_stale(out_dir: str | Path) -> bool:
    """True when a sample file is missing or older than this module (the models changed)."""
    newest = Path(__file__).stat().st_mtime
    out = Path(out_dir)
    return any(not (out / f"{i.id}.glb").is_file() or (out / f"{i.id}.glb").stat().st_mtime < newest
               for i in CATALOG)


def write_all(out_dir: str | Path) -> list[Path]:
    out = Path(out_dir)
    out.mkdir(parents=True, exist_ok=True)
    paths = []
    for info in CATALOG:
        p = out / f"{info.id}.glb"
        built = info.build()
        parts = built if isinstance(built, list) else [built]
        scene = trimesh.Scene()
        for part in _flatten(parts):
            # models above are built Z-up; glTF is Y-up
            part.apply_transform(trimesh.transformations.rotation_matrix(-np.pi / 2, [1, 0, 0]))
            scene.add_geometry(part)
        scene.export(str(p))
        paths.append(p)
    return paths


if __name__ == "__main__":
    import sys

    for p in write_all(sys.argv[1] if len(sys.argv) > 1 else "samples"):
        print(p)
