"""Prepare the results of every sample ahead of time, so picking a sample never makes the server
build anything: samples x easy/normal/hard x ja/en, at the settings the website starts with.

    .venv/Scripts/python scripts/bake_samples.py            # only what is missing
    .venv/Scripts/python scripts/bake_samples.py --force    # everything again
    .venv/Scripts/python scripts/bake_samples.py --only cat,car --seconds 4

Results go to samples/baked/<key>/ (PDFs + preview) and samples/baked/shapes/<key>.json. The key
includes a hash of the engine's code, so run this again after changing the engine; until then the
samples are simply made on first use (the API says so when it starts).
"""

from __future__ import annotations

import argparse
import json
import shutil
import sys
import time
from concurrent.futures import ProcessPoolExecutor, as_completed
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "api"))

from kamicraft import samples  # noqa: E402
from kamicraft.pipeline import load_base  # noqa: E402
from kamicraft_api import samplecache  # noqa: E402
from kamicraft_api.worker import run_job  # noqa: E402

BAKED = ROOT / "samples" / "baked"
LANGS = ("ja", "en")


def _job(args: tuple[str, str, str, str]) -> tuple[str, dict]:
    """Make one result in a temporary folder, then move it into place."""
    key, model, settings_json, out = args
    tmp = Path(out).with_name(f".{key}.tmp")
    shutil.rmtree(tmp, ignore_errors=True)
    tmp.mkdir(parents=True)
    run_job(str(tmp), model, settings_json)
    status = json.loads((tmp / "status.json").read_text(encoding="utf-8"))
    if status.get("status") != "done":
        shutil.rmtree(tmp, ignore_errors=True)
        return key, status
    shutil.rmtree(out, ignore_errors=True)
    tmp.rename(out)
    return key, status


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--force", action="store_true", help="make everything again")
    ap.add_argument("--only", default="", help="comma separated sample ids")
    ap.add_argument("--seconds", type=float, default=10.0, help="how long each unfolding search may run")
    ap.add_argument("--workers", type=int, default=4)
    opts = ap.parse_args()

    version = samplecache.engine_version()
    samples_dir = ROOT / "samples"
    if samples.files_stale(samples_dir):
        samples.write_all(samples_dir)
    only = {s for s in opts.only.split(",") if s}
    wanted = [i for i in samples.CATALOG if not only or i.id in only]

    jobs: dict[str, tuple[str, str, str, str]] = {}
    shapes: dict[str, tuple[str, object]] = {}
    keep_jobs: set[str] = set()
    keep_shapes: set[str] = set()
    for info in samples.CATALOG:
        glb = samples_dir / f"{info.id}.glb"
        base = load_base(glb)
        height = samples.default_height_cm(info, glb)
        for level in samplecache.LEVELS:
            for lang in LANGS:
                cfg = samplecache.site_defaults(height, len(base.faces), level, lang, info.keep_faces)
                cfg = cfg.model_copy(update={"model_name": info.en if lang == "en" else info.ja})
                key = samplecache.job_key(version, info.id, cfg)
                skey = samplecache.shape_key(version, info.id, cfg)
                keep_jobs.add(key)
                keep_shapes.add(skey)
                if info not in wanted:
                    continue
                run_cfg = cfg.model_copy(update={"search_seconds": opts.seconds})
                if (opts.force or not samplecache.job_is_done(BAKED / key)) and key not in jobs:
                    jobs[key] = (key, str(glb), run_cfg.model_dump_json(), str(BAKED / key))
                if (opts.force or not (BAKED / samplecache.SHAPE_DIR / f"{skey}.json").is_file()) \
                        and skey not in shapes:
                    shapes[skey] = (info.id, (base, cfg))

    BAKED.mkdir(parents=True, exist_ok=True)
    (BAKED / samplecache.SHAPE_DIR).mkdir(exist_ok=True)
    started = time.time()
    for n, (skey, (sid, (base, cfg))) in enumerate(shapes.items(), 1):
        body = samplecache.shape_body(base, cfg)
        (BAKED / samplecache.SHAPE_DIR / f"{skey}.json").write_text(
            json.dumps(body, separators=(",", ":")), encoding="utf-8")
        print(f"shape {n}/{len(shapes)} {sid}", flush=True)

    problems = []
    with ProcessPoolExecutor(max_workers=opts.workers) as pool:
        futures = {pool.submit(_job, j): j for j in jobs.values()}
        for n, fut in enumerate(as_completed(futures), 1):
            key, status = fut.result()
            name = json.loads(futures[fut][2]).get("model_name")
            lang = json.loads(futures[fut][2]).get("language")
            faces = json.loads(futures[fut][2]).get("max_faces")
            if status.get("status") != "done":
                problems.append(f"{name} ({lang}, {faces} faces): FAILED {status.get('error')}")
                print(f"job {n}/{len(jobs)} {name} {lang} {faces}: FAILED", flush=True)
                continue
            missing = [w for w in status.get("warnings", []) if w.get("code") == "flaps_missing"]
            if missing:
                problems.append(f"{name} ({lang}, {faces} faces): glue flaps missing {missing[0]}")
            st = status["stats"]
            print(f"job {n}/{len(jobs)} {name} {lang} {faces}: {st['pieces']} pieces, "
                  f"{st['pages']} pages{' (flaps missing)' if missing else ''}", flush=True)

    # drop what older engine code or removed samples left behind
    for p in list(BAKED.iterdir()):
        if p.is_dir() and p.name != samplecache.SHAPE_DIR and not p.name.startswith(".") \
                and p.name not in keep_jobs:
            shutil.rmtree(p, ignore_errors=True)
    for p in list((BAKED / samplecache.SHAPE_DIR).glob("*.json")):
        if p.stem not in keep_shapes:
            p.unlink()
    complete = all(samplecache.job_is_done(BAKED / k) for k in keep_jobs)
    if complete:
        (BAKED / "manifest.json").write_text(json.dumps(
            {"engine": version, "results": len(keep_jobs), "shapes": len(keep_shapes)}), encoding="utf-8")
    mb = sum(f.stat().st_size for f in BAKED.rglob("*") if f.is_file()) / 1e6
    print(f"\nDone in {time.time() - started:.0f}s: {len(keep_jobs)} results, {len(keep_shapes)} shapes, "
          f"{mb:.0f} MB. {'Complete.' if complete else 'NOT complete: some results are missing.'}")
    for line in problems:
        print("  !", line)
    return 0 if complete else 1


if __name__ == "__main__":
    sys.exit(main())
