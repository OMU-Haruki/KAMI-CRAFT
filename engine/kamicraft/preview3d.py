"""3D data for the website: the finished shape and the fold-up animation.

Everything is plain JSON (lists of numbers) so the browser can build three.js geometry directly.
Coordinates are millimetres, Y up (three.js convention).
"""

from __future__ import annotations

import base64
import math
from collections import deque

import numpy as np

from .layout import Layout
from .mesh import Mesh, face_flat_colors
from .textures import encode_texture
from .unfold import Unfolding

PREVIEW_TEXTURE_PX = 1024
DESK_GAP_MM = 30.0  # minimum space between pieces lying on the desk (also 0.35 x model span)
ROW_MAX = 3  # waiting pieces per row
REORIENT_MIN_DEG = 10.0  # turn the finished model over only if it was built tilted more than this


def to_y_up(points: np.ndarray, up_index: int) -> np.ndarray:
    """Rotate model coordinates so the model's up axis becomes +Y (proper rotation)."""
    p = np.asarray(points, dtype=float)
    x, y, z = p[..., 0], p[..., 1], p[..., 2]
    if up_index == 1:
        out = (x, y, z)
    elif up_index == 2:  # Z up -> Y up
        out = (x, z, -y)
    else:  # X up
        out = (y, x, -z)
    return np.stack(out, axis=-1)


def _texture_urls(mesh: Mesh) -> list[str]:
    urls = []
    for img in mesh.textures:
        data, mime = encode_texture(img, max_px=PREVIEW_TEXTURE_PX)
        urls.append(f"data:{mime};base64," + base64.b64encode(data).decode())
    return urls


def model3d(mesh: Mesh) -> dict:
    """The finished shape: per-face corner positions, flat colors and (if any) textures."""
    pos = to_y_up(mesh.corner_xyz(), mesh.up_index)  # (F,3,3)
    # center on the origin, resting on the ground, so the viewer needs no extra math
    lo, hi = pos.reshape(-1, 3).min(axis=0), pos.reshape(-1, 3).max(axis=0)
    shift = np.array([(lo[0] + hi[0]) / 2, lo[1], (lo[2] + hi[2]) / 2])
    colors = face_flat_colors(mesh)
    return {
        "positions": np.round((pos - shift).reshape(-1), 3).tolist(),
        "colors": colors.reshape(-1).tolist(),
        "tex": mesh.tex_index.tolist(),
        "uv": np.round(mesh.uv[mesh.faces].reshape(-1), 5).tolist() if mesh.has_texture() else [],
        "textures": _texture_urls(mesh),
        "faces": int(len(mesh.faces)),
        "shift": [float(v) for v in shift],
        "size": [float(v) for v in (hi - lo)],
    }


def _kabsch(src: np.ndarray, dst: np.ndarray):
    """Rigid transform (R, t) with dst ~= src @ R.T + t."""
    cs, cd = src.mean(axis=0), dst.mean(axis=0)
    H = (src - cs).T @ (dst - cd)
    U, _, Vt = np.linalg.svd(H)
    d = np.sign(np.linalg.det(Vt.T @ U.T))
    R = Vt.T @ np.diag([1, 1, d]) @ U.T
    return R, cd - R @ cs


def _quat(R: np.ndarray) -> list[float]:
    """Rotation matrix -> quaternion [x, y, z, w]."""
    tr = np.trace(R)
    if tr > 0:
        s = math.sqrt(tr + 1.0) * 2
        q = [(R[2, 1] - R[1, 2]) / s, (R[0, 2] - R[2, 0]) / s, (R[1, 0] - R[0, 1]) / s, s / 4]
    else:
        i = int(np.argmax(np.diag(R)))
        j, k = (i + 1) % 3, (i + 2) % 3
        s = math.sqrt(R[i, i] - R[j, j] - R[k, k] + 1.0) * 2
        q = [0.0, 0.0, 0.0, 0.0]
        q[i] = s / 4
        q[j] = (R[j, i] + R[i, j]) / s
        q[k] = (R[k, i] + R[i, k]) / s
        q[3] = (R[k, j] - R[j, k]) / s
    if q[3] < 0:  # w >= 0: the same rotation by the short way round (matches three.js slerp)
        q = [-v for v in q]
    return [float(v) for v in q]


def _desk(p: np.ndarray) -> np.ndarray:
    """Flat page frame (x right, y up the page, z out of the printed side) -> world: the page lies
    on the desk, printed side up. A proper rotation, so nothing is mirrored."""
    return np.stack([p[..., 0], p[..., 2], -p[..., 1]], axis=-1)


def _hinge_matrix(h: list[float], theta: float) -> np.ndarray:
    ax, ay, bx, by = h
    d = np.array([bx - ax, by - ay, 0.0])
    d /= np.linalg.norm(d)
    K = np.array([[0, -d[2], d[1]], [d[2], 0, -d[0]], [-d[1], d[0], 0]])
    R = np.eye(3) + math.sin(theta) * K + (1 - math.cos(theta)) * (K @ K)
    M = np.eye(4)
    M[:3, :3] = R
    a = np.array([ax, ay, 0.0])
    M[:3, 3] = a - R @ a
    return M


def _scaled_rotation(q, t: float) -> np.ndarray:
    """3x3 rotation about q's own axis by t times q's angle (slerp from the identity)."""
    x, y, z, w = q
    angle = 2 * math.acos(max(-1.0, min(1.0, w)))
    sn = math.sqrt(max(1 - w * w, 0.0))
    axis = np.array([x, y, z]) / sn if sn > 1e-9 else np.array([1.0, 0.0, 0.0])
    K = np.array([[0, -axis[2], axis[1]], [axis[2], 0, -axis[0]], [-axis[1], axis[0], 0]])
    th = angle * t
    return np.eye(3) + math.sin(th) * K + (1 - math.cos(th)) * (K @ K)


def _island_bbox(unf: Unfolding, isl) -> tuple[float, float, float, float]:
    pts = isl.all_points()
    return float(pts[:, 0].min()), float(pts[:, 1].min()), float(pts[:, 0].max()), float(pts[:, 1].max())


def fold_tree(mesh: Mesh, unf: Unfolding, layout: Layout) -> dict:
    """Everything the website needs to teach the build, one clear action per step.

    The pieces lie on a desk, printed side up. The *base* piece (the one holding the face that
    points most upward in the finished model) stays put while its sides fold DOWN around it, so the
    model stands up on the desk exactly like the finished shape (no spinning in mid-air). Other
    pieces fold in place, then are lifted over and attached one at a time. Steps:

    ``curl``   soft folds of a curved surface bend together (a cone wall rolling up)
    ``fold``   the hard folds at one depth fold together (mountain or valley)
    ``attach`` a finished piece moves to its place on the model
    ``glue``   the seams that can now be glued (highlighted, with their numbers)
    ``reorient`` the model is turned to its natural orientation (only if it was built tilted)
    ``done``

    Positive hinge angle = mountain fold (the printed side folds away, i.e. down).
    """
    topo = unf.topo
    F = len(topo.tf)
    patches = topo.patches
    isl_of_patch = [int(unf.face_island[fs[0]]) for fs in patches]

    final = to_y_up(mesh.corner_xyz(), mesh.up_index)
    lo, hi = final.reshape(-1, 3).min(axis=0), final.reshape(-1, 3).max(axis=0)
    final = final - np.array([(lo[0] + hi[0]) / 2, lo[1], (lo[2] + hi[2]) / 2])
    span = float(max(hi - lo)) or 1.0

    # --- which patch is the base: the one facing most upward in the finished model
    n_up = to_y_up(topo.normals, mesh.up_index)[:, 1]
    area = [float(topo.area[fs].sum()) for fs in patches]
    base_patch = max(range(len(patches)), key=lambda q: (round(float(n_up[patches[q][0]]), 2), area[q]))
    base_island = isl_of_patch[base_patch]

    # --- seams: which two pieces each one joins, and where it runs in the finished model
    seam_isl: dict[int, tuple[int, int]] = {}
    for label in unf.cut_groups():
        left, right = unf.sides(label)
        seam_isl[label] = (int(unf.face_island[left[0][0]]), int(unf.face_island[right[0][0]]))

    # --- order in which the pieces are attached: outward from the base, along shared seams
    order = [base_island]
    queue = deque(order)
    while queue:
        cur = queue.popleft()
        for a, b in seam_isl.values():
            for x, y in ((a, b), (b, a)):
                if x == cur and y not in order:
                    order.append(y)
                    queue.append(y)
    order += [i.id for i in unf.islands if i.id not in order]

    # --- desk layout: the base piece in the middle, the waiting pieces in rows behind it
    bbox = {i.id: _island_bbox(unf, i) for i in unf.islands}
    gap = max(DESK_GAP_MM, 0.35 * span)
    offset: dict[int, np.ndarray] = {}
    bx0, by0, bx1, by1 = bbox[base_island]
    offset[base_island] = np.array([-(bx0 + bx1) / 2, -(by0 + by1) / 2])
    cursor = (by1 - by0) / 2 + gap * 1.5
    rest = [i for i in order if i != base_island]
    for r in range(0, len(rest), ROW_MAX):
        row = rest[r:r + ROW_MAX]
        widths = [bbox[i][2] - bbox[i][0] for i in row]
        heights = [bbox[i][3] - bbox[i][1] for i in row]
        x = -(sum(widths) + gap * (len(row) - 1)) / 2
        for i, w in zip(row, widths, strict=True):
            offset[i] = np.array([x - bbox[i][0], cursor - bbox[i][1]])
            x += w + gap
        cursor += max(heights) + gap
    flat = np.zeros((F, 3, 2))
    for isl in unf.islands:
        for f in isl.faces:
            flat[f] = isl.pos[f] + offset[isl.id]

    # --- the fold hierarchy of every piece (parents before children)
    adj: dict[int, list[tuple[int, object]]] = {}
    for e in unf.edges:
        if e.kind != "fold":
            continue
        pf, pg = int(topo.patch[e.f]), int(topo.patch[e.g])
        if pf != pg:
            adj.setdefault(pf, []).append((pg, e))
            adj.setdefault(pg, []).append((pf, e))
    nodes: list[dict] = []
    index_of: dict[int, int] = {}
    for isl in unf.islands:
        mine = [q for q in range(len(patches)) if isl_of_patch[q] == isl.id]
        root = base_patch if isl.id == base_island else max(mine, key=lambda q: area[q])
        index_of[root] = len(nodes)
        nodes.append({"id": root, "parent": -1, "island": isl.id, "faces": patches[root],
                      "level": 0, "soft": False})
        queue = deque([root])
        while queue:
            cur = queue.popleft()
            for nxt, e in adj.get(cur, ()):
                if nxt in index_of:
                    continue
                f, k = (e.f, e.kf) if int(topo.patch[e.f]) == cur else (e.g, e.kg)
                a, b = flat[f][k], flat[f][(k + 1) % 3]
                ang = math.radians(float(topo.angle[e.f, e.kf]))
                soft = e.fold in ("soft", "flat")
                parent = index_of[cur]
                index_of[nxt] = len(nodes)
                nodes.append({
                    "id": nxt, "parent": parent, "island": isl.id, "faces": patches[nxt],
                    "hinge": [float(a[0]), float(a[1]), float(b[0]), float(b[1])],
                    "angle": ang if bool(topo.convex[e.f, e.kf]) else -ang,
                    "soft": soft, "level": nodes[parent]["level"] + (0 if soft else 1),
                })
                queue.append(nxt)

    # --- fold steps per piece: curl the soft folds, then fold the hard folds level by level
    def fold_steps(island: int) -> list[dict]:
        mine = [i for i, n in enumerate(nodes) if n["island"] == island and n["parent"] != -1]
        out: list[dict] = []
        top = max((nodes[i]["level"] for i in mine), default=0)
        for level in range(0, top + 1):
            hard = [i for i in mine if nodes[i]["level"] == level and not nodes[i]["soft"]]
            soft = [i for i in mine if nodes[i]["level"] == level and nodes[i]["soft"]]
            if hard:
                signs = {nodes[i]["angle"] > 0 for i in hard}
                out.append({"kind": "fold", "island": island, "patches": hard,
                            "dir": "mountain" if signs == {True} else "valley" if signs == {False}
                            else "mixed"})
            if soft:
                out.append({"kind": "curl", "island": island, "patches": soft})
        return out

    # --- fully folded shapes on the desk, then the rigid moves that put pieces on the model
    world_f: list[np.ndarray] = []
    for n in nodes:
        M = np.eye(4) if n["parent"] == -1 else world_f[n["parent"]] @ _hinge_matrix(n["hinge"], n["angle"])
        world_f.append(M)
    built = np.zeros((F, 3, 3))  # folded on the desk, lift 0
    for n, M in zip(nodes, world_f, strict=True):
        for f in n["faces"]:
            p3 = np.concatenate([flat[f], np.zeros((3, 1))], axis=1)
            built[f] = _desk(p3 @ M[:3, :3].T + M[:3, 3])
    base_faces = [f for n in nodes if n["island"] == base_island for f in n["faces"]]
    R_g, t_g = _kabsch(built[base_faces].reshape(-1, 3), final[base_faces].reshape(-1, 3))
    target = (final - t_g) @ R_g  # the model as built (inverse of final = built @ R_g.T + t_g)
    attach: dict[int, dict] = {}
    residual = 0.0
    for isl in unf.islands:
        if isl.id == base_island:
            continue
        fs = isl.faces
        R, t = _kabsch(built[fs].reshape(-1, 3), target[fs].reshape(-1, 3))
        residual = max(residual, float(np.abs(built[fs] @ R.T + t - target[fs]).max()))
        attach[isl.id] = {"q": _quat(R), "t": [float(v) for v in t]}
    pivot = np.concatenate([built[base_faces].reshape(-1, 3),
                            target[[f for f in range(F) if f not in set(base_faces)]].reshape(-1, 3)]
                           ).mean(axis=0)
    q_g = _quat(R_g)
    turn = math.degrees(2 * math.acos(max(-1.0, min(1.0, abs(q_g[3])))))

    # --- seam highlights in the model as built (lift 0)
    seams: dict[str, dict] = {}
    for label in unf.cut_groups():
        left, _right = unf.sides(label)
        segs = []
        for f, k in left:
            segs.extend(((final[f][k] - t_g) @ R_g).tolist())
            segs.extend(((final[f][(k + 1) % 3] - t_g) @ R_g).tolist())
        seams[str(label)] = {"islands": list(seam_isl[label]), "segments": [round(v, 3) for v in segs]}

    # --- the steps
    steps: list[dict] = []
    placed = {base_island}

    def glue_ready() -> list[int]:
        done = {lb for st in steps if st["kind"] == "glue" for lb in st["labels"]}
        return [lb for lb, (a, b) in seam_isl.items() if a in placed and b in placed and lb not in done]

    steps.extend(fold_steps(base_island))
    ready = glue_ready()
    if ready:
        steps.append({"kind": "glue", "island": base_island, "labels": ready})
    for isl_id in order[1:]:
        steps.extend(fold_steps(isl_id))
        placed.add(isl_id)
        ready = glue_ready()
        steps.append({"kind": "attach", "island": isl_id, "labels": ready})
        if ready:
            steps.append({"kind": "glue", "island": isl_id, "labels": ready})
    if turn > REORIENT_MIN_DEG:
        steps.append({"kind": "reorient", "island": None})
    steps.append({"kind": "done", "island": None})

    piece = max(max(b[2] - b[0], b[3] - b[1]) for b in bbox.values())
    arc = max(0.35 * span, float(hi[1] - lo[1]) + 0.6 * piece)  # carried pieces pass above the model

    names = {isl.id: i for i, isl in enumerate(unf.islands)}
    return {
        "patches": [{k: (v if k != "faces" else [int(f) for f in v]) for k, v in n.items()}
                    for n in nodes],
        "flat": np.round(flat.reshape(-1), 3).tolist(),
        "final": np.round(final.reshape(-1), 3).tolist(),
        "face_island": [int(i) for i in unf.face_island],
        "islands": [{"id": int(i.id), "name": names[i.id], "base": i.id == base_island,
                     "attach": attach.get(i.id)} for i in unf.islands],
        "base": int(base_island),
        "orient": {"q": q_g, "pivot": [float(v) for v in pivot], "turn": turn},
        "steps": steps,
        "seams": seams,
        "span": span,
        "arc": arc,
        "residual": residual,
    }


# ----------------------------------------------------------------------------- reference math


def _progress(tree: dict, idx: int, s: float):
    hinge = np.zeros(len(tree["patches"]))
    attach = {i["id"]: 0.0 for i in tree["islands"]}
    c = 0.0
    for i, st in enumerate(tree["steps"]):
        pr = 1.0 if i < idx else (s if i == idx else 0.0)
        if st["kind"] in ("fold", "curl"):
            hinge[st["patches"]] = pr
        elif st["kind"] == "attach":
            attach[st["island"]] = pr
        elif st["kind"] == "reorient":
            c = pr
    return hinge, attach, c


def evaluate_steps(tree: dict, idx: int, s: float) -> np.ndarray:
    """World positions (F,3,3) of every face corner at step `idx`, progress `s` in [0, 1].

    Reference implementation of what the website's build guide computes. Nothing ever goes below
    the desk: the model rests on it as a whole; a piece waiting or folding (or being carried over)
    is lifted by its own lowest point, like paper picked up by its edges."""
    flat = np.array(tree["flat"]).reshape(-1, 3, 2)
    hinge, attach, c = _progress(tree, idx, s)
    nodes = tree["patches"]
    world_f: list[np.ndarray] = []
    out = np.zeros((len(flat), 3, 3))  # lift 0, pose of each piece before any lifting
    for k, n in enumerate(nodes):
        M = np.eye(4) if n["parent"] == -1 else world_f[n["parent"]] @ _hinge_matrix(n["hinge"], n["angle"] * hinge[k])
        world_f.append(M)
        for f in n["faces"]:
            p3 = np.concatenate([flat[f], np.zeros((3, 1))], axis=1)
            out[f] = _desk(p3 @ M[:3, :3].T + M[:3, 3])
    fi = np.array(tree["face_island"])
    base = tree["base"]
    islands = {i["id"]: i for i in tree["islands"]}
    arc = tree.get("arc", 0.35 * tree["span"])

    def pose_full(j: int):
        att = islands[j]["attach"]
        return _scaled_rotation(att["q"], 1.0), np.array(att["t"])

    # pieces that are on the model: the base, and every piece already attached (progress 1)
    in_model_ids = [base] + [j for j in islands if j != base and attach[j] >= 1.0]
    flying = [j for j in islands if j != base and 0 < attach[j] < 1.0]
    waiting = [j for j in islands if j != base and attach[j] <= 0.0]

    # a piece that has not been attached yet rests on the desk by its own lowest point
    rest = {j: -float(out[fi == j][..., 1].min()) for j in waiting + flying}
    for j in waiting:
        out[fi == j] += np.array([0.0, rest[j], 0.0])
    for j in in_model_ids[1:]:
        R, t = pose_full(j)
        m = fi == j
        out[m] = out[m] @ R.T + t
    in_model = np.isin(fi, in_model_ids)

    # The model rests on the desk: lift it so its lowest point touches. While a piece is being
    # carried over, the lift eases toward what the model needs once that piece is in place.
    lift = -float(out[in_model][..., 1].min())
    for j in flying:
        a = attach[j]
        R1, t1 = pose_full(j)
        m = fi == j
        landed = out[m] @ R1.T + t1
        lift_after = -float(min(out[in_model][..., 1].min(), landed[..., 1].min()))
        lift = (1 - a) * lift + a * lift_after
        R = _scaled_rotation(islands[j]["attach"]["q"], a)
        t = np.array(islands[j]["attach"]["t"]) * a + np.array(
            [0.0, (1 - a) * rest[j] + a * lift_after + arc * math.sin(math.pi * a), 0.0])
        out[m] = out[m] @ R.T + t
        # swinging about the origin can dip a corner under the desk mid-flight: lift just enough
        out[m] += np.array([0.0, max(0.0, -float(out[m][..., 1].min())), 0.0])
    pivot = np.array(tree["orient"]["pivot"])
    if c > 0:
        Rg = _scaled_rotation(tree["orient"]["q"], c)
        # while it turns, the model keeps resting on the desk
        rotated = (out[in_model] - pivot) @ Rg.T + pivot
        out[in_model] = rotated + np.array([0.0, -float(rotated[..., 1].min()), 0.0])
    else:
        out[in_model] = out[in_model] + np.array([0.0, lift, 0.0])
    return out
