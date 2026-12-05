"""Saved results for the sample models.

A sample never changes, so its finished shape and its PDFs are made once and then served from disk.
Two places hold them, both outside the folder of uploaded jobs (so the hourly cleanup and the
uploads never touch them):

* ``samples/baked/<key>/``   made ahead of time by ``scripts/bake_samples.py``; never removed.
* ``<data>/sample-cache/<key>/``   made on first use for any other settings; the oldest are
  removed when the folder grows past ``KAMICRAFT_SAMPLE_CACHE_MB``.

The key is a hash of the engine code, the sample and the settings that change the result, so a
result made by older code or other settings is simply never found. Uploaded models are never
saved: they do not come through here.
"""

from __future__ import annotations

import hashlib
import json
import math
import shutil
from pathlib import Path

import kamicraft
from kamicraft import Settings
from kamicraft.mesh import Mesh
from kamicraft.pipeline import estimate, shape_mesh
from kamicraft.preview3d import model3d

# settings that do not change what comes out (how long the search may run) or are filled in from
# the sample itself (the name printed on the PDF)
_IGNORED = ("search_seconds", "max_candidates", "model_name")
LEVELS = ("easy", "normal", "hard")
SHAPE_DIR = "shapes"


def engine_version() -> str:
    """Hash of the engine's source: results made by other code never match. Line endings are
    ignored, so results prepared on Windows are found by a Linux server (git changes them)."""
    h = hashlib.sha256()
    for p in sorted(Path(kamicraft.__file__).parent.glob("*.py")):
        h.update(p.name.encode())
        h.update(p.read_bytes().replace(b"\r\n", b"\n"))
    return h.hexdigest()[:12]


def _digest(version: str, sample_id: str, cfg: Settings, drop: tuple[str, ...]) -> str:
    data = {k: v for k, v in cfg.model_dump().items() if k not in drop}
    text = f"{version}|{sample_id}|{json.dumps(data, sort_keys=True)}"
    return hashlib.sha256(text.encode()).hexdigest()[:32]


def job_key(version: str, sample_id: str, cfg: Settings) -> str:
    """Key of a finished job (PDFs + preview). Has the same shape as a job id."""
    return _digest(version, sample_id, cfg, _IGNORED)


def shape_key(version: str, sample_id: str, cfg: Settings) -> str:
    """Key of a finished shape. The language does not change it."""
    return _digest(version, sample_id, cfg, (*_IGNORED, "language"))


def faces_for_level(original_faces: int, level: str, keep_all: bool = False) -> int:
    """Faces for a difficulty. Must equal presetFaces in web/lib/difficulty.ts (a fixture checks
    both): it decides which results are prepared ahead."""
    n = max(1, int(original_faces))
    low = max(12, min(n, 30))
    high = max(12, min(n, 2000))
    if keep_all:  # a model that must stay whole is the same at every difficulty
        return max(12, high)
    position = {"easy": 0.25, "normal": 0.6, "hard": 1.0}[level]
    return max(12, math.floor(low * (high / low) ** position + 0.5))


def site_defaults(height_cm: int, original_faces: int, level: str, language: str,
                  keep_all: bool = False) -> Settings:
    """What the website sends when someone picks a sample and changes nothing."""
    return Settings(height_mm=height_cm * 10, up_axis="auto", paper="A4", landscape=False,
                    max_faces=faces_for_level(original_faces, level, keep_all), flap_height_mm=7,
                    numbering=True, language=language)


def shape_body(base: Mesh, cfg: Settings) -> dict:
    """What POST /api/models/{id}/shape answers: the finished shape and a quick estimate."""
    warnings: list[dict] = []
    mesh = shape_mesh(base, cfg, warnings)
    return {"model": model3d(mesh), "estimate": estimate(mesh, cfg, seconds=1.0),
            "warnings": warnings, "input_faces": int(len(base.faces))}


class Store:
    """One folder of saved entries (a job folder or a shape file per key)."""

    def __init__(self, root: Path, limit_mb: int | None = None):
        self.root = root
        self.limit = limit_mb * 1024 * 1024 if limit_mb else None

    def job(self, key: str) -> Path:
        return self.root / key

    def shape(self, key: str) -> Path:
        return self.root / SHAPE_DIR / f"{key}.json"

    def _entries(self) -> list[tuple[float, int, Path]]:
        out = []
        if not self.root.is_dir():
            return out
        for p in self.root.iterdir():
            if p.name == SHAPE_DIR and p.is_dir():
                items = list(p.iterdir())
            elif p.is_dir():
                items = [p]
            else:
                continue
            for q in items:
                try:
                    files = [q] if q.is_file() else [f for f in q.rglob("*") if f.is_file()]
                    out.append((q.stat().st_mtime, sum(f.stat().st_size for f in files), q))
                except OSError:
                    continue
        return out

    def evict(self, keep: set[str] = frozenset()) -> None:
        """Remove the least recently used entries until the folder is under its limit."""
        if not self.limit:
            return
        entries = sorted(self._entries())
        total = sum(size for _, size, _ in entries)
        for _, size, path in entries:
            if total <= self.limit * 0.9:
                break
            if path.name in keep:
                continue
            if path.is_dir():
                shutil.rmtree(path, ignore_errors=True)
            else:
                path.unlink(missing_ok=True)
            total -= size

    def size(self) -> int:
        return sum(size for _, size, _ in self._entries())


def job_is_done(folder: Path) -> bool:
    try:
        return json.loads((folder / "status.json").read_text(encoding="utf-8"))["status"] == "done" \
            and (folder / "preview.json").is_file() and (folder / "result.pdf").is_file()
    except (OSError, ValueError, KeyError):
        return False
