"""KAMI-CRAFT web API. No accounts, no database: each job is a temp folder deleted after 1 hour.
Only the sample models are saved (see samplecache.py); an uploaded model never is."""

from __future__ import annotations

import json
import multiprocessing as mp
import os
import pickle
import re
import shutil
import threading
import time
import uuid
from contextlib import asynccontextmanager
from pathlib import Path
from urllib.parse import quote

from fastapi import FastAPI, File, Form, HTTPException, UploadFile
from fastapi.middleware.cors import CORSMiddleware
from fastapi.responses import FileResponse, JSONResponse
from kamicraft import KamiError, Settings
from kamicraft.mesh import MODEL_EXTS, Mesh
from kamicraft.pipeline import estimate, load_base, shape_mesh
from kamicraft.preview3d import model3d
from kamicraft.samples import BY_ID, CATALOG, CATEGORIES, default_height_cm
from pydantic import ValidationError
from starlette.concurrency import run_in_threadpool

from . import samplecache
from .worker import run_job, write_status

ROOT = Path(__file__).resolve().parents[2]
DATA = Path(os.environ.get("KAMICRAFT_DATA", ROOT / ".data" / "jobs"))
SAMPLES = Path(os.environ.get("KAMICRAFT_SAMPLES", ROOT / "samples"))
SAMPLE_CACHE_MB = int(os.environ.get("KAMICRAFT_SAMPLE_CACHE_MB", "500"))
MAX_UPLOAD_MB = int(os.environ.get("KAMICRAFT_MAX_UPLOAD_MB", "50"))
TTL_SECONDS = int(os.environ.get("KAMICRAFT_TTL_SECONDS", str(60 * 60)))
JOB_TIMEOUT = int(os.environ.get("KAMICRAFT_JOB_TIMEOUT", "120"))
MAX_PARALLEL = int(os.environ.get("KAMICRAFT_MAX_PARALLEL", "2"))

ALLOWED_EXTS = MODEL_EXTS | {".zip", ".mtl", ".png", ".jpg", ".jpeg", ".bin", ".webp"}
MODEL_PRIORITY = [".zip", ".glb", ".gltf", ".obj", ".ply", ".stl"]
JOB_ID = re.compile(r"^[0-9a-f]{32}$")
SAMPLE_MODEL_ID = re.compile(r"^sample-([a-z0-9-]+)$")
ENGINE_VERSION = samplecache.engine_version()
# made ahead of time (never removed) and made on first use (limited in size); both sit outside DATA,
# so the hourly cleanup of uploaded jobs never reaches them
BAKED = samplecache.Store(SAMPLES / "baked")
CACHED = samplecache.Store(Path(os.environ.get("KAMICRAFT_SAMPLE_CACHE", DATA.parent / "sample-cache")),
                           SAMPLE_CACHE_MB)
_sample_bases: dict[str, Mesh] = {}  # parsed samples; separate from uploads, so uploads never push them out
_sample_lock = threading.Lock()
_sample_running: set[str] = set()
_sample_list: list[dict] = []  # the answer of GET /api/samples once known
SAMPLE_INDEX = "index.json"  # that answer, written ahead of time by prepare.py
_base_cache: dict[str, Mesh] = {}  # parsed models kept in memory (the .pkl on disk is the backup)
BASE_CACHE_MAX = 8


@asynccontextmanager
async def lifespan(_app: FastAPI):
    DATA.mkdir(parents=True, exist_ok=True)
    from kamicraft.samples import files_stale, write_all

    if files_stale(SAMPLES):  # missing, or older than the model code
        write_all(SAMPLES)
    _check_baked()
    threading.Thread(target=_cleanup_loop, daemon=True).start()
    yield


app = FastAPI(title="KAMI-CRAFT API", version="0.1.0", lifespan=lifespan)
app.add_middleware(
    CORSMiddleware,
    allow_origins=os.environ.get(
        "KAMICRAFT_CORS_ORIGINS", "http://localhost:3000,http://127.0.0.1:3000"
    ).split(","),
    allow_methods=["*"],
    allow_headers=["*"],
)
_slots = threading.Semaphore(MAX_PARALLEL)
_ctx = mp.get_context("spawn")


# ----------------------------------------------------------------------------- helpers


def _job_dir(job_id: str) -> Path:
    if not JOB_ID.match(job_id):
        raise HTTPException(404, "job not found")
    for root in (DATA, BAKED.root, CACHED.root):
        d = root / job_id
        if d.is_dir():
            if root == CACHED.root:
                os.utime(d)  # recently used: removed last
            return d
    raise HTTPException(404, "job not found")


def _supervise(jd: Path, model: Path, settings_json: str) -> None:
    """Run the job in a child process with a hard timeout (a thread per job, 2 at a time)."""
    with _slots:
        write_status(jd, status="running", stage="load", progress=0.02)
        proc = _ctx.Process(target=run_job, args=(str(jd), str(model), settings_json), daemon=True)
        proc.start()
        proc.join(JOB_TIMEOUT)
        if proc.is_alive():
            proc.terminate()
            proc.join(5)
            write_status(jd, status="error", error={"code": "timeout", "params": {"seconds": JOB_TIMEOUT}})
        elif proc.exitcode not in (0, None) and not _finished(jd):
            write_status(jd, status="error", error={"code": "internal", "params": {}})


def _supervise_sample(key: str, jd: Path, model: Path, settings_json: str) -> None:
    try:
        _supervise(jd, model, settings_json)
        if not samplecache.job_is_done(jd):  # failed or timed out: nothing worth saving, try again next time
            shutil.rmtree(jd, ignore_errors=True)
    finally:
        with _sample_lock:
            _sample_running.discard(key)
        CACHED.evict(keep={key})


def _check_baked() -> None:
    try:
        manifest = json.loads((BAKED.root / "manifest.json").read_text(encoding="utf-8"))
    except (OSError, ValueError):
        manifest = None
    if manifest is None or manifest.get("engine") != ENGINE_VERSION:
        print("KAMI-CRAFT: the prepared sample results are missing or were made by other engine code; "
              "samples are made on first use. Run scripts/bake_samples.py to prepare them again.")


def _finished(jd: Path) -> bool:
    try:
        return json.loads((jd / "status.json").read_text(encoding="utf-8"))["status"] in ("done", "error")
    except (OSError, ValueError, KeyError):
        return False


def _cleanup_loop() -> None:
    while True:
        time.sleep(300)
        try:
            now = time.time()
            for d in DATA.iterdir():
                if d.is_dir() and now - d.stat().st_mtime > TTL_SECONDS:
                    shutil.rmtree(d, ignore_errors=True)
        except OSError:
            pass


def _sample_info(sample_id: str):
    info = BY_ID.get(sample_id)
    if info is None or not (SAMPLES / f"{info.id}.glb").is_file():
        raise HTTPException(404, "sample not found")
    return info


def _sample_base(sample_id: str) -> Mesh:
    info = _sample_info(sample_id)
    with _sample_lock:
        if sample_id not in _sample_bases:
            try:
                _sample_bases[sample_id] = load_base(SAMPLES / f"{info.id}.glb")
            except KamiError as exc:
                raise _kami_http(exc) from exc
        return _sample_bases[sample_id]


def _sample_name(sample_id: str, language: str) -> str:
    info = _sample_info(sample_id)
    return info.en if language == "en" else info.ja


def _sample_model_id(model_id: str) -> str | None:
    m = SAMPLE_MODEL_ID.match(model_id)
    return m.group(1) if m else None


# ----------------------------------------------------------------------------- routes


@app.get("/api/health")
def health():
    return {"ok": True}


@app.get("/api/samples")
def list_samples():
    """The samples in groups, in the order the website shows them. Read from the prepared index
    when there is one, so a small server does not have to parse every sample first."""
    if not _sample_list:
        _sample_list.extend(_read_sample_index() or build_sample_list())
    return _sample_list


def _read_sample_index() -> list[dict] | None:
    try:
        data = json.loads((SAMPLES / SAMPLE_INDEX).read_text(encoding="utf-8"))
        return data["groups"] if data["engine"] == ENGINE_VERSION else None
    except (OSError, ValueError, KeyError):
        return None


def build_sample_list() -> list[dict]:
    out = []
    for cid, names in CATEGORIES:
        items = []
        for info in CATALOG:
            if info.category != cid or not (SAMPLES / f"{info.id}.glb").is_file():
                continue
            items.append({
                "id": info.id, "name": {"ja": info.ja, "en": info.en},
                "model_url": f"/api/samples/{info.id}/model", "model_id": f"sample-{info.id}",
                "faces": int(len(_sample_base(info.id).faces)),
                "height_cm": default_height_cm(info, SAMPLES / f"{info.id}.glb"),
                "keep_faces": info.keep_faces,
            })
        if items:
            out.append({"id": cid, "name": names, "samples": items})
    return out


@app.get("/api/samples/{sample_id}/model")
def sample_model(sample_id: str):
    p = SAMPLES / f"{_sample_info(sample_id).id}.glb"
    return FileResponse(p, media_type="model/gltf-binary", filename=p.name)


async def _save_upload(inp: Path, files: list[UploadFile]) -> None:
    total = 0
    for up in files:
        name = Path(up.filename or "model").name
        ext = Path(name).suffix.lower()
        if ext not in ALLOWED_EXTS:
            raise HTTPException(415, {"code": "unsupported_format", "ext": ext})
        with open(inp / name, "wb") as fh:
            while chunk := await up.read(1024 * 1024):
                total += len(chunk)
                if total > MAX_UPLOAD_MB * 1024 * 1024:
                    raise HTTPException(413, {"code": "file_too_large", "limit_mb": MAX_UPLOAD_MB})
                fh.write(chunk)


def _main_file(inp: Path) -> Path:
    models = sorted(
        (p for p in inp.iterdir() if p.suffix.lower() in MODEL_PRIORITY),
        key=lambda p: MODEL_PRIORITY.index(p.suffix.lower()),
    )
    if not models:
        raise HTTPException(415, {"code": "unsupported_format", "ext": ""})
    return models[0]


def _sample_path(sample: str) -> Path:
    return SAMPLES / f"{_sample_info(sample).id}.glb"


def _kami_http(exc: KamiError) -> HTTPException:
    return HTTPException(422, {"code": exc.code, **{k: v for k, v in exc.params.items()}})


@app.post("/api/models")
async def create_model(files: list[UploadFile] = File(default=[]), sample: str | None = Form(None),
                       language: str = Form("ja")):
    """Upload a model once. It is parsed and cached so the difficulty can be previewed many
    times (POST /api/models/{id}/shape) before a job is started with `model_id`."""
    if sample:
        info = _sample_info(sample)
        return {"model_id": f"sample-{info.id}", "name": _sample_name(sample, language),
                "faces": int(len(_sample_base(sample).faces))}
    model_id = uuid.uuid4().hex
    md = DATA / model_id
    inp = md / "input"
    inp.mkdir(parents=True)
    try:
        if not files:
            raise HTTPException(400, "no file")
        await _save_upload(inp, files)
        name = None
        main = _main_file(inp)
        name = name or main.stem
        try:
            base = await run_in_threadpool(load_base, main)
        except KamiError as exc:
            raise _kami_http(exc) from exc
    except HTTPException:
        shutil.rmtree(md, ignore_errors=True)
        raise
    (md / "base.pkl").write_bytes(pickle.dumps(base))
    (md / "meta.json").write_text(json.dumps({"name": name}, ensure_ascii=False), encoding="utf-8")
    _remember(model_id, base)
    return {"model_id": model_id, "name": name, "faces": int(len(base.faces))}


def _remember(model_id: str, base: Mesh) -> None:
    _base_cache[model_id] = base
    while len(_base_cache) > BASE_CACHE_MAX:
        _base_cache.pop(next(iter(_base_cache)))


def _model_dir(model_id: str) -> Path:
    if not JOB_ID.match(model_id):
        raise HTTPException(404, "model not found")
    d = DATA / model_id
    if not (d / "base.pkl").is_file():
        raise HTTPException(404, "model not found")
    return d


def _load_cached(model_id: str) -> Mesh:
    if model_id not in _base_cache:
        # our own file, written by create_model above (never client-supplied)
        _remember(model_id, pickle.loads((_model_dir(model_id) / "base.pkl").read_bytes()))  # noqa: S301
    return _base_cache[model_id]


def _shape(model_id: str, cfg: Settings) -> dict:
    base = _load_cached(model_id)
    warnings: list[dict] = []
    mesh = shape_mesh(base, cfg, warnings)
    return {"model": model3d(mesh), "estimate": estimate(mesh, cfg, seconds=1.0),
            "warnings": warnings, "input_faces": int(len(base.faces))}


def _sample_shape(sample_id: str, cfg: Settings) -> FileResponse:
    """A sample's shape is made once per settings and then read from disk."""
    key = samplecache.shape_key(ENGINE_VERSION, sample_id, cfg)
    for store in (BAKED, CACHED):
        f = store.shape(key)
        if f.is_file():
            if store is CACHED:
                os.utime(f)
            return FileResponse(f, media_type="application/json")
    body = samplecache.shape_body(_sample_base(sample_id), cfg)
    f = CACHED.shape(key)
    f.parent.mkdir(parents=True, exist_ok=True)
    tmp = f.with_suffix(f".{uuid.uuid4().hex}.tmp")
    tmp.write_text(json.dumps(body, separators=(",", ":")), encoding="utf-8")
    os.replace(tmp, f)
    CACHED.evict()
    return FileResponse(f, media_type="application/json")


@app.post("/api/models/{model_id}/shape")
async def model_shape(model_id: str, cfg: Settings):
    """The finished shape for these settings (reduced to max_faces) plus a quick estimate."""
    sample_id = _sample_model_id(model_id)
    if sample_id:
        try:
            return await run_in_threadpool(_sample_shape, sample_id, cfg)
        except KamiError as exc:
            raise _kami_http(exc) from exc
    _model_dir(model_id)
    try:
        return await run_in_threadpool(_shape, model_id, cfg)
    except KamiError as exc:
        raise _kami_http(exc) from exc


def _sample_job(sample_id: str, cfg: Settings) -> dict:
    info = _sample_info(sample_id)
    cfg = cfg.model_copy(update={"model_name": _sample_name(sample_id, cfg.language)})
    key = samplecache.job_key(ENGINE_VERSION, sample_id, cfg)
    for store in (BAKED, CACHED):
        if samplecache.job_is_done(store.job(key)):
            if store is CACHED:
                os.utime(store.job(key))
            return {"job_id": key}
    with _sample_lock:
        if key in _sample_running:  # someone is already making it: wait for the same result
            return {"job_id": key}
        _sample_running.add(key)
    jd = CACHED.job(key)
    shutil.rmtree(jd, ignore_errors=True)  # a leftover from a crash or a failed run
    jd.mkdir(parents=True)
    write_status(jd, status="queued", stage="queued", progress=0.0)
    model = SAMPLES / f"{info.id}.glb"
    threading.Thread(target=_supervise_sample, args=(key, jd, model, cfg.model_dump_json()),
                     daemon=True).start()
    return {"job_id": key}


@app.post("/api/jobs")
async def create_job(
    files: list[UploadFile] = File(default=[]),
    settings: str = Form("{}"),
    sample: str | None = Form(None),
    model_id: str | None = Form(None),
):
    try:
        cfg = Settings.model_validate_json(settings)
    except ValidationError as exc:
        raise HTTPException(422, json.loads(exc.json())) from exc

    sample_id = _sample_model_id(model_id) if model_id else sample
    if sample_id and not cfg.model_name:
        return _sample_job(sample_id, cfg)  # the same settings give the same saved result

    job_id = uuid.uuid4().hex
    jd = DATA / job_id
    inp = jd / "input"
    inp.mkdir(parents=True)
    try:
        if sample_id:  # a sample with a name of its own is made like any other job, and not saved
            src = _sample_path(sample_id)
            shutil.copy(src, inp / src.name)
            main = _main_file(inp)
        elif model_id:
            md = _model_dir(model_id)
            main = _main_file(md / "input")
            if not cfg.model_name:
                meta = json.loads((md / "meta.json").read_text(encoding="utf-8"))
                cfg = cfg.model_copy(update={"model_name": meta.get("name")})
        else:
            if not files:
                raise HTTPException(400, "no file")
            await _save_upload(inp, files)
            main = _main_file(inp)
            if not cfg.model_name:
                cfg = cfg.model_copy(update={"model_name": main.stem})
    except HTTPException:
        shutil.rmtree(jd, ignore_errors=True)
        raise

    write_status(jd, status="queued", stage="queued", progress=0.0)
    threading.Thread(target=_supervise, args=(jd, main, cfg.model_dump_json()), daemon=True).start()
    return {"job_id": job_id}


@app.get("/api/jobs/{job_id}")
def job_status(job_id: str):
    jd = _job_dir(job_id)
    try:
        return JSONResponse(json.loads((jd / "status.json").read_text(encoding="utf-8")))
    except (OSError, ValueError):
        return {"status": "queued", "stage": "queued", "progress": 0.0}


@app.get("/api/jobs/{job_id}/preview")
def job_preview(job_id: str):
    p = _job_dir(job_id) / "preview.json"
    if not p.is_file():
        raise HTTPException(404, "not ready")
    return FileResponse(p, media_type="application/json")


@app.get("/api/jobs/{job_id}/pdf")
def job_pdf(job_id: str, variant: str = "color"):
    jd = _job_dir(job_id)
    p = jd / ("lineart.pdf" if variant == "lineart" else "result.pdf")
    if not p.is_file():
        raise HTTPException(404, "not ready")
    try:
        name = json.loads((jd / "status.json").read_text(encoding="utf-8")).get("name", "model")
    except (OSError, ValueError):
        name = "model"
    suffix = "-lineart" if variant == "lineart" else ""
    fname = f"KAMI-CRAFT_{name}{suffix}.pdf"
    return FileResponse(
        p,
        media_type="application/pdf",
        headers={"Content-Disposition": f"attachment; filename=\"kami-craft{suffix}.pdf\"; filename*=UTF-8''{quote(fname)}"},
    )
