"""Write web/lib/fixtures/presets.json: the face counts of easy / normal / hard for many model
sizes, as the server computes them (api/kamicraft_api/samplecache.py). The website's difficulty.ts
must give the same numbers (web/lib/difficulty.test.ts checks), or the results prepared ahead
would not be found.

    .venv/Scripts/python scripts/make_presets_fixture.py
"""

from __future__ import annotations

import json
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "api"))

from kamicraft_api.samplecache import LEVELS, faces_for_level  # noqa: E402

SIZES = [*range(1, 301), 350, 400, 500, 640, 777, 1000, 1500, 2000, 2500, 5000, 20000, 100000]


def main() -> None:
    out = {str(n): {lv: faces_for_level(n, lv) for lv in LEVELS} for n in SIZES}
    target = ROOT / "web" / "lib" / "fixtures" / "presets.json"
    target.write_text(json.dumps(out, separators=(",", ":")), encoding="utf-8")
    print("wrote", target, len(out), "sizes")


if __name__ == "__main__":
    main()
