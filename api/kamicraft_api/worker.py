"""Runs one job in its own process. Progress and results are plain files in the job folder,
so the API needs no database, queue or shared memory."""

from __future__ import annotations

import json
import os
import time
import traceback
from pathlib import Path


def write_status(job_dir: Path, **data) -> None:
    """Atomic replace; on Windows it can briefly fail while the API is reading the file."""
    tmp = job_dir / f"status.{os.getpid()}.tmp"
    tmp.write_text(json.dumps(data, ensure_ascii=False), encoding="utf-8")
    for attempt in range(50):
        try:
            os.replace(tmp, job_dir / "status.json")
            return
        except PermissionError:
            if attempt == 49:
                raise
            time.sleep(0.02)


def run_job(job_dir: str, model_path: str, settings_json: str) -> None:
    from kamicraft import KamiError, Settings, run
    from kamicraft.pipeline import save_preview

    jd = Path(job_dir)
    try:
        settings = Settings.model_validate_json(settings_json)

        def progress(stage: str, frac: float) -> None:
            write_status(jd, status="running", stage=stage, progress=round(frac, 2))

        res = run(model_path, jd / "result.pdf", settings, progress,
                  lineart_pdf=jd / "lineart.pdf")
        save_preview(res, jd / "preview.json")
        write_status(jd, status="done", stage="done", progress=1.0, stats=res.stats,
                     warnings=res.warnings, name=settings.model_name or Path(model_path).stem)
    except KamiError as exc:
        write_status(jd, status="error", error={"code": exc.code, "params": exc.params})
    except Exception:  # noqa: BLE001 - never leak a traceback to the client
        (jd / "error.log").write_text(traceback.format_exc(), encoding="utf-8")
        write_status(jd, status="error", error={"code": "internal", "params": {}})
