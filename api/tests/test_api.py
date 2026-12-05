import json
import time

import pytest
from fastapi.testclient import TestClient


@pytest.fixture()
def client(tmp_path, monkeypatch):
    monkeypatch.setenv("KAMICRAFT_DATA", str(tmp_path / "jobs"))
    monkeypatch.setenv("KAMICRAFT_SAMPLES", str(tmp_path / "samples"))
    import importlib

    import kamicraft_api.main as main

    importlib.reload(main)
    with TestClient(main.app) as c:
        yield c


def _wait(client, job_id, timeout=90):
    end = time.time() + timeout
    while time.time() < end:
        st = client.get(f"/api/jobs/{job_id}").json()
        if st["status"] in ("done", "error"):
            return st
        time.sleep(0.3)
    raise AssertionError("job did not finish")


def _sample_ids(client):
    return {s["id"] for group in client.get("/api/samples").json() for s in group["samples"]}


def test_sample_job_roundtrip(client):
    assert {"cube", "hexagonal-prism"} <= _sample_ids(client)
    r = client.post("/api/jobs", data={"sample": "hexagonal-prism",
                                       "settings": json.dumps({"height_mm": 60})})
    assert r.status_code == 200
    job = r.json()["job_id"]
    st = _wait(client, job)
    assert st["status"] == "done", st
    assert st["stats"]["pieces"] >= 1
    pdf = client.get(f"/api/jobs/{job}/pdf")
    assert pdf.status_code == 200 and pdf.content.startswith(b"%PDF")
    assert client.get(f"/api/jobs/{job}/pdf?variant=lineart").content.startswith(b"%PDF")
    prev = client.get(f"/api/jobs/{job}/preview").json()
    assert len(prev["pages"]) == st["stats"]["pages"]


def test_upload_obj_and_errors(client, tmp_path):
    import trimesh

    p = tmp_path / "box.obj"
    trimesh.creation.box().export(p)
    with open(p, "rb") as fh:
        r = client.post("/api/jobs", files=[("files", ("box.obj", fh))],
                        data={"settings": json.dumps({"height_mm": 40, "language": "en"})})
    st = _wait(client, r.json()["job_id"])
    assert st["status"] == "done"

    bad = client.post("/api/jobs", files=[("files", ("evil.exe", b"MZ"))])
    assert bad.status_code == 415

    empty = tmp_path / "empty.obj"
    empty.write_text("# nothing\n")
    with open(empty, "rb") as fh:
        r = client.post("/api/jobs", files=[("files", ("empty.obj", fh))])
    st = _wait(client, r.json()["job_id"])
    assert st["status"] == "error" and st["error"]["code"] in ("no_geometry", "load_failed")


def test_bad_ids_and_settings(client):
    assert client.get("/api/jobs/../../etc/passwd").status_code in (404, 422)
    assert client.get("/api/jobs/" + "0" * 32).status_code == 404
    r = client.post("/api/jobs", data={"sample": "cube", "settings": json.dumps({"height_mm": -5})})
    assert r.status_code == 422


def test_model_shape_preview_then_job(client):
    r = client.post("/api/models", data={"sample": "house"})
    assert r.status_code == 200
    model = r.json()
    assert model["faces"] > 0
    mid = model["model_id"]

    cfg = {"height_mm": 80, "max_faces": 12}
    first = client.post(f"/api/models/{mid}/shape", json=cfg).json()
    assert first["model"]["faces"] <= 20
    assert len(first["model"]["positions"]) == first["model"]["faces"] * 9
    assert first["estimate"]["pieces"] >= 1 and first["estimate"]["pages"] >= 1
    # the same cached model serves a different detail level without being uploaded again
    second = client.post(f"/api/models/{mid}/shape", json={"height_mm": 80, "max_faces": 2000}).json()
    assert second["model"]["faces"] == first["input_faces"]

    r = client.post("/api/jobs", data={"model_id": mid, "settings": json.dumps(cfg)})
    assert r.status_code == 200
    st = _wait(client, r.json()["job_id"])
    assert st["status"] == "done", st
    prev = client.get(f"/api/jobs/{r.json()['job_id']}/preview").json()
    assert prev["tree"]["patches"] and prev["model3d"]["faces"] == st["stats"]["faces"]


def test_model_errors(client, tmp_path):
    assert client.post("/api/models/" + "0" * 32 + "/shape", json={}).status_code == 404
    assert client.post("/api/models/not-an-id/shape", json={}).status_code == 404
    r = client.post("/api/jobs", data={"model_id": "f" * 32})
    assert r.status_code == 404
    empty = tmp_path / "empty.obj"
    empty.write_text("# nothing\n")
    with open(empty, "rb") as fh:
        r = client.post("/api/models", files=[("files", ("empty.obj", fh))])
    assert r.status_code == 422 and r.json()["detail"]["code"] in ("no_geometry", "load_failed")
    assert client.post("/api/models", files=[("files", ("evil.exe", b"MZ"))]).status_code == 415


def test_curved_samples_are_listed_and_build(client):
    ids = _sample_ids(client)
    assert {"truncated-cone", "cone", "can", "hemisphere"} <= ids
    r = client.post("/api/jobs", data={"sample": "can", "settings": json.dumps(
        {"height_mm": 100, "max_faces": 100})})
    st = _wait(client, r.json()["job_id"])
    assert st["status"] == "done", st
    prev = client.get(f"/api/jobs/{r.json()['job_id']}/preview").json()
    kinds = [s["kind"] for s in prev["tree"]["steps"]]
    assert kinds[-1] == "done" and "attach" in kinds  # the build guide is part of the result


# ----------------------------------------------------------------------------- saved samples

FAST = {"height_mm": 60, "max_faces": 12, "search_seconds": 0.2}


def test_samples_are_listed_in_groups(client):
    groups = client.get("/api/samples").json()
    assert [g["id"] for g in groups][:2] == ["basic", "round"]
    every = [s for g in groups for s in g["samples"]]
    assert len(every) == len({s["id"] for s in every}) >= 20
    first = every[0]
    assert first["model_id"] == f"sample-{first['id']}" and first["faces"] > 0 and first["height_cm"] >= 3
    assert all("(" not in s["name"]["ja"] + s["name"]["en"] for s in every)  # short names, no brackets


def test_a_sample_is_made_once_per_settings(client, monkeypatch):
    import kamicraft_api.main as main

    runs = []
    real = main._supervise
    monkeypatch.setattr(main, "_supervise", lambda *a: (runs.append(1), real(*a))[1])
    post = lambda cfg: client.post("/api/jobs", data={"model_id": "sample-cube",  # noqa: E731
                                                      "settings": json.dumps(cfg)}).json()["job_id"]
    first = post(FAST)
    assert _wait(client, first)["status"] == "done"
    assert client.get(f"/api/jobs/{first}/pdf").content.startswith(b"%PDF")

    again = post(FAST)  # same settings: the saved result, no new run
    assert again == first and len(runs) == 1
    assert client.get(f"/api/jobs/{again}").json()["status"] == "done"
    assert post({**FAST, "search_seconds": 1.0}) == first  # how long the search may run does not matter

    other = post({**FAST, "height_mm": 80})  # other settings: made once, then saved too
    assert other != first and _wait(client, other)["status"] == "done" and len(runs) == 2
    assert post({**FAST, "language": "en"}) != first  # the PDF text differs by language
    assert (main.CACHED.root / first / "result.pdf").is_file()


def test_sample_shape_is_saved(client):
    import kamicraft_api.main as main

    cfg = {"height_mm": 70, "max_faces": 12}
    a = client.post("/api/models/sample-house/shape", json=cfg).json()
    assert list((main.CACHED.root / "shapes").glob("*.json"))
    assert client.post("/api/models/sample-house/shape", json=cfg).json() == a
    assert client.post("/api/models/sample-nope/shape", json=cfg).status_code == 404
    assert client.post("/api/models/sample-..%2Fx/shape", json=cfg).status_code == 404


def test_uploads_are_never_saved_as_samples(client, tmp_path):
    import kamicraft_api.main as main
    import trimesh

    p = tmp_path / "box.obj"
    trimesh.creation.box().export(p)
    with open(p, "rb") as fh:
        job = client.post("/api/jobs", files=[("files", ("box.obj", fh))],
                          data={"settings": json.dumps(FAST)}).json()["job_id"]
    assert _wait(client, job)["status"] == "done"
    assert (main.DATA / job).is_dir()  # an upload lives in the job folder, which is cleaned up after an hour
    for store in (main.BAKED, main.CACHED):
        assert not (store.root / job).exists()
        assert not any(store.root.rglob("box.obj"))
    # a sample with a name of its own is an ordinary job too
    named = client.post("/api/jobs", data={"sample": "cube", "settings": json.dumps(
        {**FAST, "model_name": "mine"})}).json()["job_id"]
    assert _wait(client, named)["status"] == "done" and (main.DATA / named).is_dir()
    assert not (main.CACHED.root / named).exists()


def test_cleanup_never_reaches_sample_folders(client):
    import kamicraft_api.main as main

    for store in (main.BAKED, main.CACHED):
        assert main.DATA != store.root and main.DATA not in store.root.parents


def test_cache_limit_removes_the_oldest_but_never_prepared_results(tmp_path):
    import os

    from kamicraft_api.samplecache import Store

    def fill(store, name, age):
        d = store.root / name
        d.mkdir(parents=True)
        (d / "result.pdf").write_bytes(b"x" * 400_000)
        os.utime(d, (age, age))

    cache = Store(tmp_path / "cache", limit_mb=1)
    baked = Store(tmp_path / "baked")
    for i, name in enumerate(("old", "mid", "new")):
        fill(cache, name, 1000 + i)
        fill(baked, name, 1000 + i)
    cache.evict(keep={"new"})
    baked.evict()
    assert sorted(p.name for p in cache.root.iterdir()) == ["mid", "new"] or         sorted(p.name for p in cache.root.iterdir()) == ["new"]
    assert not (cache.root / "old").exists() and (cache.root / "new").exists()
    assert len(list(baked.root.iterdir())) == 3


def test_presets_match_the_website_table():
    """web/lib/fixtures/presets.json is checked against difficulty.ts by `npm test`; the server must
    agree with it too, or the results prepared ahead would never be found."""
    from pathlib import Path

    from kamicraft_api.samplecache import LEVELS, faces_for_level

    table = json.loads((Path(__file__).resolve().parents[2] / "web" / "lib" / "fixtures" / "presets.json")
                       .read_text(encoding="utf-8"))
    for n, levels in table.items():
        for level in LEVELS:
            assert faces_for_level(int(n), level) == levels[level], (n, level)


def test_whole_samples_keep_every_face_at_every_level():
    from kamicraft_api.samplecache import LEVELS, faces_for_level

    assert {faces_for_level(116, lv, True) for lv in LEVELS} == {116}
    assert faces_for_level(5000, "easy", True) == 2000 and faces_for_level(8, "easy", True) == 12


def test_engine_version_ignores_line_endings(tmp_path, monkeypatch):
    """Results are prepared on Windows and looked up on Linux, where git gives other line endings."""
    import kamicraft
    from kamicraft_api import samplecache

    versions = []
    for ending in (b"\n", b"\r\n"):
        d = tmp_path / str(len(ending))
        d.mkdir()
        (d / "__init__.py").write_bytes(b"a = 1" + ending + b"b = 2" + ending)
        monkeypatch.setattr(kamicraft, "__file__", str(d / "__init__.py"))
        versions.append(samplecache.engine_version())
    assert versions[0] == versions[1]


def test_prepared_sample_list_is_used_without_parsing_samples(tmp_path, monkeypatch):
    monkeypatch.setenv("KAMICRAFT_DATA", str(tmp_path / "jobs"))
    monkeypatch.setenv("KAMICRAFT_SAMPLES", str(tmp_path / "samples"))
    import importlib

    import kamicraft_api.main as main
    from kamicraft_api import prepare

    importlib.reload(main)
    importlib.reload(prepare)
    prepare.prepare()
    importlib.reload(main)  # a server that starts after the image was built
    with TestClient(main.app) as c:
        groups = c.get("/api/samples").json()
    assert sum(len(g["samples"]) for g in groups) == len(main.CATALOG)
    assert not main._sample_bases
