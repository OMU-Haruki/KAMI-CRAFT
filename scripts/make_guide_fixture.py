"""Write web/lib/fixtures/guide.json: build-guide data from the Python engine, plus the exact
positions `evaluate_steps` gives at every step. The website's tests (web/lib/foldscene.test.ts)
check that the three.js scene reproduces them.

    .venv/Scripts/python scripts/make_guide_fixture.py
"""

from __future__ import annotations

import json
import tempfile
from pathlib import Path

from kamicraft import Settings, run, samples
from kamicraft.preview3d import evaluate_steps

ROOT = Path(__file__).resolve().parents[1]
CASES = [  # (name, source, height_mm, max_faces)
    ("house", "house", 80, 100),
    ("lshape", ROOT / "engine" / "tests" / "data" / "pbl2_shape1.obj", 150, 100),
    ("cone", "truncated-cone", 100, 40),
    ("sphere", "icosphere", 90, 100),  # built tilted: has the "turn it over" step
    ("car", "car", 100, 100),  # many separate solids, wheels hanging off the body
    ("cat", "cat", 150, 100),
]


def main() -> None:
    tmp = Path(tempfile.mkdtemp())
    files = {p.stem: p for p in samples.write_all(tmp)}
    out = {}
    for name, src, height, max_faces in CASES:
        path = src if isinstance(src, Path) else files[src]
        res = run(path, tmp / "x.pdf", Settings(height_mm=height, max_faces=max_faces,
                                                search_seconds=0.5))
        tree = res.preview["tree"]
        checks = []
        for i in range(len(tree["steps"])):
            for s in (0.0, 0.5, 1.0):
                pos = evaluate_steps(tree, i, s)
                checks.append({"step": i, "s": s, "positions": [round(float(v), 3) for v in pos.reshape(-1)]})
        m3 = dict(res.preview["model3d"])  # the tests check geometry only, so the pictures are dropped
        m3.update(textures=[], tex=[-1] * m3["faces"], uv=[])
        out[name] = {"preview": {"model3d": m3, "tree": tree}, "checks": checks}
        kinds = [st["kind"] for st in tree["steps"]]
        print(f"{name}: {len(tree['steps'])} steps {sorted(set(kinds))}")
    target = ROOT / "web" / "lib" / "fixtures" / "guide.json"
    target.write_text(json.dumps(out, separators=(",", ":")), encoding="utf-8")
    print("wrote", target, target.stat().st_size // 1024, "KB")


if __name__ == "__main__":
    main()
