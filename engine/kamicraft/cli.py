"""Command line: kamicraft model.glb -o out.pdf --height 150"""

from __future__ import annotations

import argparse
import sys
from pathlib import Path

from .errors import KamiError
from .pipeline import run, save_preview
from .settings import Settings


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(prog="kamicraft", description="3D model -> papercraft PDF")
    ap.add_argument("model", help=".glb/.gltf/.obj/.stl/.ply or a .zip containing one")
    ap.add_argument("-o", "--out", help="output PDF (default: <model>.pdf)")
    ap.add_argument("--height", type=float, default=150.0, help="finished height in mm")
    ap.add_argument("--paper", default="A4", choices=["A4", "A3", "B5", "Letter"])
    ap.add_argument("--landscape", action="store_true")
    ap.add_argument("--max-faces", type=int, default=200)
    ap.add_argument("--lineart", action="store_true", help="no color (coloring-in version)")
    ap.add_argument("--lang", default="ja", choices=["ja", "en"])
    ap.add_argument("--up", default="auto", choices=["auto", "x", "y", "z"])
    ap.add_argument("--preview-json", help="also write the 2D preview JSON here")
    args = ap.parse_args(argv)

    settings = Settings(
        height_mm=args.height, paper=args.paper, landscape=args.landscape,
        max_faces=args.max_faces, color_mode="lineart" if args.lineart else "texture",
        language=args.lang, up_axis=args.up,
    )
    out = Path(args.out) if args.out else Path(args.model).with_suffix(".pdf")
    try:
        res = run(args.model, out, settings, progress=lambda s, f: print(f"[{f:4.0%}] {s}"))
    except KamiError as exc:
        print(f"error: {exc.code} {exc.params}", file=sys.stderr)
        return 1
    for w in res.warnings:
        print("warning:", w)
    print(f"{res.stats['pieces']} pieces / {res.stats['pages']} pages -> {out}")
    if args.preview_json:
        save_preview(res, args.preview_json)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
