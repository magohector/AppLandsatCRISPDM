"""Ayudas HTTP para las pruebas de sprint 3: cada función usa el cliente administrador de conftest.py
y devuelve el JSON de la respuesta (o el objeto de Flask cuando la respuesta es una redirección)."""
from __future__ import annotations

import io
import os
import time
from pathlib import Path

from app.extensions import db
from app.models import Job
from app.services.pipeline_graph import build_chain_graph

DATA_ROOT = Path(os.environ.get("LANDSAT_TEST_DATA", "")) if os.environ.get("LANDSAT_TEST_DATA") else \
    Path(__file__).resolve().parents[2] / "insumos"
DATASETS = DATA_ROOT / "Datasets"
NARINO_DIR = DATA_ROOT / "narino"

FEATURES = ["x", "y"] + [f"band{i}" for i in range(1, 8)]
# Contexto válido para compile_graph: dataset confirmado, shape y malla activos (pipeline, sprint 4).
CTX_OK = {"task": "regresion", "dataset_ok": True, "dataset_id": 1, "dataset_name": "d.csv",
          "features": FEATURES, "target": "value", "has_shape": True, "has_grid": True, "units": ""}


def _headers(client) -> dict:
    return {"X-CSRF-Token": client.csrf}


def make_project(client, task_type: str = "regresion", name: str = "Proyecto de prueba") -> int:
    """Crea un proyecto y devuelve su id (la redirección trae /projects/<id>)."""
    resp = client.post("/projects/new", data={"name": name, "target_name": "value", "units": "kW/m²",
                                              "territory": "Nariño", "task_type": task_type,
                                              "csrf_token": client.csrf})
    assert resp.status_code == 302, resp.data[:300]
    return int(resp.headers["Location"].rstrip("/").split("/")[-1])


def upload_csv(client, pid: int, path: Path) -> dict:
    resp = client.post(f"/projects/{pid}/datos/csv",
                       data={"file": (io.BytesIO(path.read_bytes()), path.name), "csrf_token": client.csrf},
                       content_type="multipart/form-data")
    body = resp.get_json()
    assert body and body["ok"], body
    return body


def upload_and_map(client, pid: int, path: Path = DATASETS / "landsat_model.csv", **overrides) -> dict:
    """Sube el CSV y confirma el mapeo de Nariño (latitude/longitude en EPSG:3857, objetivo value)."""
    body = upload_csv(client, pid, path)
    mapping = {"dataset_id": body["dataset_id"], "x_col": "latitude", "y_col": "longitude", "epsg": 3857,
               "target_col": "value", "feature_cols": FEATURES}
    mapping.update(overrides)
    resp = client.post(f"/projects/{pid}/datos/mapping", json=mapping, headers=_headers(client))
    out = resp.get_json()
    assert out and out["ok"], out
    return out


def make_grid(client, pid: int, resolution_m: int = 8000) -> dict:
    """Malla gruesa sobre el shape activo (las pruebas usan cell_size grande para ir rápido)."""
    resp = client.post(f"/projects/{pid}/datos/grid/generate", json={"resolution_m": resolution_m},
                       headers=_headers(client))
    out = resp.get_json()
    assert out and out["ok"], out
    return out


def run_prep(client, pid: int, **kw) -> dict:
    body = {"feature_cols": FEATURES, "scaler_name": "minmax", "null_strategy": "drop",
            "outlier_strategy": "none", "test_size": 0.2, "random_state": 2025}
    body.update(kw)
    resp = client.post(f"/projects/{pid}/preparacion", json=body, headers=_headers(client))
    out = resp.get_json()
    assert out and out["ok"], out
    return out


def train_one(client, pid: int, preparation_id: int = 1, kernel: str = "rbf", **kw) -> dict:
    body = {"preparation_id": preparation_id, "scaler_name": "minmax", "kernel": kernel,
            "C": 10, "gamma": 0.6158, "coef0": 0, "degree": 2}
    body.update(kw)
    resp = client.post(f"/projects/{pid}/modelado/manual", json=body, headers=_headers(client))
    out = resp.get_json()
    assert out and out["ok"], out
    return out["model"]


def publish_dep(client, pid: int, did: int, allow_public_predict: bool = True) -> dict:
    resp = client.post(f"/projects/{pid}/despliegue/{did}/publish",
                       json={"title": "Mapa de prueba", "description": "",
                             "allow_public_predict": allow_public_predict},
                       headers=_headers(client))
    out = resp.get_json()
    assert out and out["ok"], out
    return out


def upload_shape(client, pid: int) -> dict:
    """Sube el polígono de Nariño (EPSG:3857) como zip de componentes .shp/.shx/.dbf/.prj."""
    import zipfile

    buf = io.BytesIO()
    with zipfile.ZipFile(buf, "w") as zf:
        for ext in ("shp", "shx", "dbf", "prj"):
            zf.write(NARINO_DIR / f"narino_3857.{ext}", arcname=f"narino_3857.{ext}")
    resp = client.post(f"/projects/{pid}/datos/shape",
                       data={"files": (io.BytesIO(buf.getvalue()), "narino.zip"), "csrf_token": client.csrf},
                       content_type="multipart/form-data")
    out = resp.get_json()
    assert out and out["ok"], out
    return out


def wait_job(app, job_id: int, timeout: float = 600) -> tuple[str, str]:
    """Espera a que el trabajo termine; devuelve (estado, log)."""
    deadline = time.time() + timeout
    while time.time() < deadline:
        with app.app_context():
            job = db.session.get(Job, job_id)
            db.session.refresh(job)
            if job.status in ("done", "error", "cancelled"):
                return job.status, job.log or ""
        time.sleep(0.5)
    raise AssertionError("El trabajo no terminó a tiempo")


def chain(task: str, specs: list) -> dict:
    """Grafo lineal de nodos [(clave, propiedades), ...] (envuelve build_chain_graph)."""
    return build_chain_graph(task, specs)


def put_graph(client, pid: int, graph: dict, version: int = 0, force: bool = False):
    """PUT del grafo con control de versión. Devuelve la respuesta (para comprobar 200/400/409)."""
    return client.put(f"/projects/{pid}/pipeline/graph",
                      json={"graph": graph, "version": version, "force": force}, headers=_headers(client))


def run_graph(client, pid: int, graph: dict, version: int):
    """POST /run del grafo. Devuelve la respuesta (202, 400 o 409)."""
    return client.post(f"/projects/{pid}/pipeline/run", json={"graph": graph, "version": version},
                       headers=_headers(client))


GRID_CSV = NARINO_DIR / "gridNarinio.csv"   # malla real de 109 747 puntos (H13: columnas lat/lon en EPSG:3857)


def upload_grid_csv(client, pid: int, path: Path = GRID_CSV, x_col: str = "lat", y_col: str = "lon",
                    epsg: int = 3857) -> dict:
    """Sube una malla CSV y confirma su mapeo (EPSG:3857 por defecto). Devuelve la respuesta del mapeo."""
    resp = client.post(f"/projects/{pid}/datos/grid/upload",
                       data={"file": (io.BytesIO(path.read_bytes()), path.name), "csrf_token": client.csrf},
                       content_type="multipart/form-data")
    body = resp.get_json()
    assert body and body["ok"], body
    mapped = client.post(f"/projects/{pid}/datos/mapping",
                         json={"grid_id": body["grid_id"], "x_col": x_col, "y_col": y_col, "epsg": epsg},
                         headers=_headers(client))
    out = mapped.get_json()
    assert out and out["ok"], out
    return body
