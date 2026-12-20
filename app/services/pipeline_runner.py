"""Ejecución del pipeline en segundo plano y de nodos sueltos (sprint 5, secciones 9 y 10.4).

Encadena preparación, modelado, evaluación, kriging y publicación. Reutiliza los servicios de las fases 3 a 6; aquí
solo se orquesta, se reporta progreso, se gestionan cancelación y fallos por fase (una fase fallida conserva lo ya
confirmado) y se registra el resultado de cada nodo (`PipelineGraph.node_results_json`, sección 9.7).
"""
from __future__ import annotations

import json
import time
from datetime import datetime, timezone

import pandas as pd
from sqlalchemy import select, update

from ..constants import TASK_CLF
from ..geo.kriging import JobCancelled
from ..ml.discretize import discretize
from ..ml.prepare import PrepConfig, clean_frame, make_scaler
from ..ml.search import SearchCancelled
from ..models import Deployment, Job, ModelRun, PipelineGraph, Preparation
from ..validation.job import ValidationCancelled, model_input, run_validation_job
from .deployment import create_deployments, run_kriging_job
from .pipeline_graph import PHASE_OF, pick_best
from .prep_service import active_dataset, active_preparation, run_preparation
from .publication import publish_deployment
from ..jobs.turn import WAITING, heavy_turn
from ..options import SCORING_LABELS
from .kernel_specs import kernel_choice
from .training import run_search_job, run_tuning_job, select_model, train_manual

PHASE_ORDER = ("prep", "model", "evaluation", "validation", "kriging", "publish")
WEIGHTS = {"prep": 5, "model": 60, "evaluation": 5, "validation": 20, "kriging": 30, "publish": 2}
CRITERIA_LABELS = {"r2": "R²", "rmse": "RMSE", "cv_mean": "CV media", "accuracy": "Accuracy",
                   "balanced_accuracy": "Acc. balanceada", "f1_macro": "F1 macro"}
CANCEL_ERRORS = (SearchCancelled, JobCancelled, ValidationCancelled)
SYNC_KEYS = ("fuente", "variables", "nulos", "atipicos", "escalador", "discretizador", "evaluacion", "publicacion")
DATASET_FILE = ("data", "dataset_3857.csv")


def _fmt(value, decimals: int = 4) -> str:
    return f"{value:.{decimals}f}".replace(".", ",")


def _thousands(n) -> str:
    return f"{int(n):,}".replace(",", ".")


def _noop(*_args) -> None:
    return None


def _iso_now() -> str:
    return datetime.now(timezone.utc).replace(tzinfo=None).isoformat(timespec="seconds")


def _set_phase(steps: list[dict], phase: str, status: str, seconds=None, summaries: dict | None = None) -> None:
    for step in steps:
        if step["phase"] != phase:
            continue
        step["status"] = status
        step["seconds"] = seconds
        if summaries and step["kind"] in summaries:
            step["summary"] = summaries[step["kind"]]


def _skip_after(steps: list[dict], phases: list[str], phase: str) -> None:
    for later in phases[phases.index(phase) + 1:]:
        _set_phase(steps, later, "skipped")


def _fail_deployments(session, ids: list[int], message: str) -> None:
    if ids:
        session.execute(update(Deployment).where(Deployment.id.in_(ids))
                        .values(status="error", error_msg=message[:500]))
        session.commit()


class _ChildStore:
    """Registro del experimento de validación: su avance también mueve el del pipeline y comparte la cancelación."""

    def __init__(self, runner, child_id: int):
        self.runner, self.child_id = runner, child_id

    def progress(self, _job_id, done, total, message=""):
        self.runner.store.progress(self.child_id, done, total, message)
        self.runner.tick("validation", done / total if total else 0.0, "Validación: " + message)

    def append_log(self, _job_id, line):
        self.runner.store.append_log(self.child_id, line)

    def is_cancel_requested(self, _job_id):
        store = self.runner.store
        return store.is_cancel_requested(self.child_id) or store.is_cancel_requested(self.runner.job_id)


class _PipelineRun:
    """Fases del pipeline. Cada método devuelve el resumen textual de los nodos de su fase."""

    def __init__(self, session, storage, project, spec, job_id, result, store, user_email, tick):
        self.session, self.storage, self.project = session, storage, project
        self.spec, self.job_id, self.result = spec, job_id, result
        self.store, self.user_email, self.tick = store, user_email, tick

    def prep(self) -> dict:
        self.tick("prep", 0.0, "Preparando los datos")
        prep = run_preparation(self.session, self.storage, self.project, self.spec["prep"], self.user_email)
        self.session.commit()
        self.result["prep_id"], self.result["prep_version"] = prep.id, prep.version
        return {"particion": f"v{prep.version} · {_thousands(prep.n_train)} entrenamiento / "
                             f"{_thousands(prep.n_test)} prueba"}

    def model(self) -> dict:
        m = self.spec["model"]
        prep = self.session.get(Preparation, self.result["prep_id"])
        if m["mode"] == "manual":
            self.tick("model", 0.0, "Entrenando el modelo")
            kernel, extra = kernel_choice(self.session, self.project.id, m["kernel"])
            run = train_manual(self.session, self.storage, self.project, prep, m["scaler_name"], kernel,
                               {**m["params"], **extra}, origin="manual", job_id=self.job_id, user_email=self.user_email)
            self.session.commit()
            self.result["model_ids"] = [run.id]
            metric = (f"accuracy {_fmt(run.accuracy)}" if self.spec["task"] == TASK_CLF
                      else f"R² {_fmt(run.r2)}")
            return {"estimador": f"Modelo #{run.id} · {metric}"}
        if m["mode"] == "tuning":
            return {"busqueda": self._tuning(m, prep)}
        result = run_search_job(self.session, self.storage, self.job_id, self.project, prep.id, m["scalers"],
                                m["kernels"], m["n_iter"], m["cv"], self._search_progress,
                                lambda: self.store.is_cancel_requested(self.job_id),
                                task=self.spec["task"], scoring=m["scoring"], class_weight=m["class_weight"])
        self.result["model_ids"] = list(result["model_ids"])
        return {"busqueda": f"{len(result['model_ids'])} modelos"}

    def _tuning(self, m: dict, prep) -> str:
        """Búsqueda aleatoria, genética o bayesiana: entrena un modelo, el de mejor validación cruzada."""
        scalers = [s for s in m["scalers"] if s in ("minmax", "standard")]
        if not scalers:
            raise ValueError("La búsqueda necesita el escalador minmax o standard")
        svm = m["algorithm"] == "svm"
        specs, meta = {}, {}
        for k in m["kernels"] if svm else []:
            name, extra = kernel_choice(self.session, self.project.id, k)
            if extra:
                specs[k], meta[k] = extra["kernel_spec"], extra["kernel_name"]
        cfg = {"algorithm": m["algorithm"], "methods": [m["method"]], "scalers": scalers,
               "kernels": m["kernels"] if svm else [], "specs": specs, "spec_meta": meta,
               "scoring": m["scoring"] or "rmse", "scheme": m["scheme"], "block_km": 20.0, "cv": m["cv"],
               "n_trials": m["n_trials"], "seed": 2025, "repeats": 1, "max_minutes": 0,
               "class_weight": m["class_weight"] if svm else None}

        def cancelled():
            return self.store.is_cancel_requested(self.job_id)

        with heavy_turn(self.storage.root.parent, cancelled, lambda: self.tick("model", 0.0, WAITING)) as go:
            if not go:
                raise SearchCancelled()
            r = run_tuning_job(self.session, self.storage, self.job_id, self.project, prep.id, cfg, self._search_progress,
                               cancelled, self.user_email)
        self.session.commit()
        self.result["model_ids"] = list(r["model_ids"])
        unit = "RMSE" if self.spec["task"] != TASK_CLF else SCORING_LABELS[cfg["scoring"]]
        return f"Modelo #{r['model_ids'][0]} · {unit} de validación {_fmt(r['mejor'], 3)}"

    def _search_progress(self, done: int, total: int, message: str) -> None:
        self.tick("model", done / total if total else 0.0, message)

    def evaluation(self) -> dict:
        e = self.spec["evaluation"]
        runs = self.session.execute(select(ModelRun).where(ModelRun.id.in_(self.result["model_ids"]),
                                                           ModelRun.status == "ok")).scalars().all()
        best = pick_best(runs, e["criterion"], self.spec["task"])
        if best is None:
            raise ValueError("No hay modelos válidos para seleccionar")
        self.result["best_model_id"] = best.id
        if e["select"]:
            select_model(self.session, self.project, best, self.user_email)
            self.session.commit()
            self.result["selected_model_id"] = best.id
        value = getattr(best, e["criterion"])
        return {"evaluacion": f"Mejor: #{best.id} {best.kernel_label}/{best.scaler_name} · "
                              f"{CRITERIA_LABELS[e['criterion']]} {_fmt(value)}"}

    def validation(self) -> dict:
        """Nodo Validación: recibe el modelo (el mejor de Evaluación o el del estimador) y el dataset activo.
        Crea un experimento propio para que sus resultados se abran también en la página Validación."""
        mid = self.result.get("best_model_id") or next(iter(self.result.get("model_ids") or []), None)
        run = self.session.get(ModelRun, mid) if mid else None
        ds = active_dataset(self.session, self.project.id)
        if run is None or ds is None:
            raise ValueError("La validación necesita un modelo entrenado y el dataset activo")
        params = {"dataset_ids": [ds.id], "paired": False, **self.spec["validation"], **model_input(self.session, run)}
        child = Job(project_id=self.project.id, kind="validation", status="running", params_json=json.dumps(params),
                    started_at=datetime.now(timezone.utc).replace(tzinfo=None), message="Lanzada por el pipeline")
        self.session.add(child)
        self.session.commit()
        self.result["validation_job_id"] = child.id
        ctx = {"project_id": self.project.id, "projects_dir": str(self.storage.root.parent), **params}
        try:
            out = run_validation_job(self.session, _ChildStore(self, child.id), child.id, ctx)
        except ValidationCancelled:
            self.store.finish(child.id, "cancelled", message="Cancelado por el usuario")
            raise
        except Exception as exc:
            self.store.finish(child.id, "error", {"error": str(exc)}, message=str(exc))
            raise
        text = f"RMSE {_fmt(out['rmse_mejor'], 2)} con {out['esquema_mejor']}"
        self.store.finish(child.id, "done", out, message=text)
        return {"validacion": f"Modelo #{run.id} · {ds.filename} · {text}"}

    def kriging(self) -> dict:
        d = self.spec["deploy"]
        model = self.session.get(ModelRun, self.result["selected_model_id"]) \
            if self.result["selected_model_id"] else None
        if model is None:
            raise ValueError("No hay un modelo seleccionado para el kriging")
        deps = create_deployments(self.session, self.project, model, d["sources"], d["variogram_model"],
                                  d["nlags"], d["block_size"], self.user_email, opacity=d["opacity"])
        self.session.flush()
        ids = [dep.id for dep in deps]
        for dep in deps:
            dep.job_id = self.job_id
        self.session.commit()
        self.result["deployment_ids"] = ids   # se conserva para marcar el error si la fase falla
        out = run_kriging_job(self.session, self.storage, ids,
                              lambda done, total: self.tick("kriging", done / total if total else 0.0,
                                                            f"Kriging: {done} de {total} puntos"),
                              lambda: self.store.is_cancel_requested(self.job_id))
        self.session.commit()
        self.result["deployment_ids"] = out["deployment_ids"]
        return {"kriging": f"{len(out['deployment_ids'])} mapas"}

    def publish(self) -> dict:
        """Fase publish (sección 10.4): publica el mapa de la capa elegida del último kriging."""
        p = self.spec["publish"]
        ids = self.result.get("deployment_ids") or []
        deps = self.session.execute(select(Deployment).where(Deployment.id.in_(ids))).scalars().all() if ids else []
        dep = next((d for d in deps if d.source == p["source"] and d.status == "done"), None)
        if dep is None:
            raise ValueError("No hay un mapa de la capa elegida listo para publicar")
        self.tick("publish", 0.0, "Publicando el mapa")
        prev_id = p.get("previous_deployment_id")
        prev = self.session.get(Deployment, prev_id) if p.get("keep_url") and prev_id else None
        out = publish_deployment(self.session, self.project, dep, title=p["title"], description=p["description"],
                                 allow_public_predict=p["allow_public_predict"], point_style=p["point_style"],
                                 user_email=self.user_email, take_slug_from=prev)
        self.result["published"] = {"deployment_id": dep.id, "slug": out["slug"]}
        return {"publicacion": f"Publicado: /p/{out['slug']}"}


def run_pipeline(session, storage, project, spec: dict, job_id: int, steps: list[dict], store,
                 user_email: str | None = None) -> tuple[str, dict]:
    """Ejecuta las fases presentes en orden. Devuelve (resultado, datos) con resultado done|cancelled|error."""
    result = {"steps": steps, "prep_id": None, "prep_version": None, "model_ids": [], "selected_model_id": None,
              "best_model_id": None, "deployment_ids": [], "published": None}
    phases = [p for p in PHASE_ORDER if any(s["phase"] == p for s in steps)]
    total_weight = sum(WEIGHTS[p] for p in phases) or 1
    finished = {"weight": 0.0}

    def tick(phase: str, fraction: float, message: str) -> None:
        pct = 100.0 * (finished["weight"] + WEIGHTS[phase] * max(0.0, min(1.0, fraction))) / total_weight
        store.progress(job_id, round(pct * 10), 1000, message)

    runner = _PipelineRun(session, storage, project, spec, job_id, result, store, user_email, tick)
    for phase in phases:
        if store.is_cancel_requested(job_id):
            _set_phase(steps, phase, "cancelled")
            _skip_after(steps, phases, phase)
            store.set_result(job_id, result)
            return "cancelled", result
        _set_phase(steps, phase, "running")
        store.set_result(job_id, result)
        t0 = time.perf_counter()
        try:
            summaries = getattr(runner, phase)()
            session.commit()
        except CANCEL_ERRORS:
            session.rollback()
            if phase == "kriging":
                _fail_deployments(session, result["deployment_ids"], "Cancelado")
            _set_phase(steps, phase, "cancelled")
            _skip_after(steps, phases, phase)
            store.set_result(job_id, result)
            return "cancelled", result
        except Exception as exc:  # una fase fallida no tumba lo ya confirmado (CA6)
            session.rollback()
            if phase == "kriging":
                _fail_deployments(session, result["deployment_ids"], str(exc))
            message = str(exc)[:200]
            _set_phase(steps, phase, "error", summaries={s["kind"]: message for s in steps if s["phase"] == phase})
            _skip_after(steps, phases, phase)
            result["error"] = str(exc)
            store.set_result(job_id, result)
            return "error", result
        _set_phase(steps, phase, "done", seconds=round(time.perf_counter() - t0, 2), summaries=summaries)
        finished["weight"] += WEIGHTS[phase]
        store.set_result(job_id, result)
    return "done", result


# ----------------------------------------------------------------------------- resultados por nodo (9.7)
def _refs_for(key: str, result: dict) -> dict:
    if key == "particion":
        return {"prep_id": result.get("prep_id")}
    if key in ("estimador", "busqueda"):
        return {"model_ids": list(result.get("model_ids") or [])}
    if key == "evaluacion":
        return {"model_ids": list(result.get("model_ids") or []), "best_model_id": result.get("best_model_id")}
    if key == "validacion":
        return {"validation_job_id": result.get("validation_job_id")}
    if key == "kriging":
        return {"deployment_ids": list(result.get("deployment_ids") or [])}
    if key == "publicacion":
        pub = result.get("published") or {}
        return {"deployment_id": pub.get("deployment_id"), "slug": pub.get("slug")}
    return {}


def save_node_result(session, project, nid: int, key: str, *, status: str, summary, fingerprint,
                     refs: dict | None = None, error: str | None = None, job_id: int | None = None) -> None:
    """Escribe el resultado de un nodo en el registro del grafo del proyecto (no hace commit)."""
    row = session.execute(select(PipelineGraph).where(PipelineGraph.project_id == project.id,
                                                      PipelineGraph.task_type == project.task_type)).scalars().first()
    if row is None:
        return
    data = row.node_results
    data[str(nid)] = {"kind": key, "status": status, "finished_at": _iso_now(), "fingerprint": fingerprint,
                      "summary": summary, "job_id": job_id, "refs": refs or {}, "error": error}
    row.node_results_json = json.dumps(data, ensure_ascii=False)


def record_run_results(session, project, steps: list[dict], result: dict, fingerprints_map: dict,
                       job_id: int) -> None:
    """Ejecución completa: registra el estado final de cada nodo de la cadena."""
    for step in steps:
        nid, key = step["node_id"], step["kind"]
        save_node_result(session, project, nid, key, status=step["status"], summary=step.get("summary"),
                         fingerprint=fingerprints_map.get(str(nid)), refs=_refs_for(key, result),
                         error=result.get("error") if step["status"] == "error" else None, job_id=job_id)


def prune_node_results(row: PipelineGraph, graph: dict) -> None:
    """Quita los resultados de nodos que ya no están en el grafo (sección 9.7)."""
    keep = {str(n["id"]) for n in graph["nodes"]}
    data = {k: v for k, v in row.node_results.items() if k in keep}
    row.node_results_json = json.dumps(data, ensure_ascii=False) if data else None


# ----------------------------------------------------------------------------- ejecución de un nodo (9.2 - 9.6)
def params_match(prep: Preparation, spec_prep: dict, task: str) -> bool:
    """Reutilización de la preparación (9.6): mismos parámetros comparables."""
    same = (json.loads(prep.feature_cols_json or "[]") == list(spec_prep["feature_cols"])
            and prep.null_strategy == spec_prep["null_strategy"]
            and prep.outlier_strategy == spec_prep["outlier_strategy"]
            and prep.scaler_name == spec_prep["scaler_name"]
            and abs(float(prep.test_size) - float(spec_prep["test_size"])) < 1e-12
            and int(prep.random_state) == int(spec_prep["random_state"]))
    if task == TASK_CLF:
        same = (same and prep.n_classes == spec_prep["n_classes"]
                and prep.discretize_strategy == spec_prep["discretize_strategy"]
                and bool(prep.stratify) == bool(spec_prep["stratify"]))
    return same


def _upstream_model_ids(session, project, results: dict, steps: list[dict], nid: int) -> list[int]:
    """Modelos candidatos para Evaluación: los del último nodo de modelado aguas arriba o los de la preparación activa."""
    idx = next(i for i, s in enumerate(steps) if s["node_id"] == nid)
    model_steps = [s for s in steps[:idx] if s["kind"] in ("estimador", "busqueda")]
    if model_steps:
        ids = (results.get(str(model_steps[-1]["node_id"])) or {}).get("refs", {}).get("model_ids") or []
        if ids:
            return list(ids)
    prep = active_preparation(session, project.id, project.task_type)
    if prep is None:
        return []
    return list(session.execute(select(ModelRun.id).where(ModelRun.preparation_id == prep.id,
                                                          ModelRun.status == "ok")).scalars())


def _validation_model_id(session, project, results: dict, steps: list[dict]) -> int | None:
    """Modelo que llega a Validación al ejecutar solo ese nodo: el mejor de Evaluación o el último del estimador."""
    ev = next((s for s in steps if s["kind"] == "evaluacion"), None)
    if ev is not None:
        best = (results.get(str(ev["node_id"])) or {}).get("refs", {}).get("best_model_id")
        if best:
            return best
        return project.selected_model_id
    nid = steps[-1]["node_id"]
    return next(iter(_upstream_model_ids(session, project, results, steps, nid)[-1:]), None)


def _kriging_deployment_ids(results: dict, steps: list[dict]) -> list[int]:
    kr = next((s for s in steps if s["kind"] == "kriging"), None)
    if kr is None:
        return []
    return list((results.get(str(kr["node_id"])) or {}).get("refs", {}).get("deployment_ids") or [])


def node_precondition(session, project, ctx: dict, spec: dict, nid: int, results: dict,
                      steps: list[dict], complete: bool = True) -> str | None:
    """Precondición del nodo (tabla 9.4). Devuelve el mensaje exacto si no se cumple, o None."""
    key = next(s["kind"] for s in steps if s["node_id"] == nid)
    if not ctx.get("dataset_ok"):
        return "Falta cargar y mapear el dataset"
    if key in ("particion", "estimador", "busqueda") and not complete:
        return "Falta la preparación aguas arriba"
    if key in ("estimador", "busqueda"):
        prep = active_preparation(session, project.id, project.task_type)
        if prep is None or not params_match(prep, spec["prep"], project.task_type):
            return "Ejecute primero la Partición"
    if key == "evaluacion" and not _upstream_model_ids(session, project, results, steps, nid):
        return "Ejecute primero un Estimador o Búsqueda"
    if key == "validacion":
        mid = _validation_model_id(session, project, results, steps)
        run = session.get(ModelRun, mid) if mid else None
        if run is None or run.project_id != project.id or run.status != "ok" or run.task_type != project.task_type:
            return "Ejecute primero el nodo que entrega el modelo"
    if key == "kriging" and project.selected_model_id is None:
        return "Falta un modelo seleccionado"
    if key == "publicacion" and not _kriging_deployment_ids(results, steps):
        return "Ejecute primero el nodo «Kriging y despliegue»"
    return None


def _load_frame(storage) -> pd.DataFrame:
    return pd.read_csv(storage.path(*DATASET_FILE))


def _target(session, project) -> str:
    return active_dataset(session, project.id).mapping.target_col


def run_sync_node(session, storage, project, spec: dict, key: str, nid: int, results: dict,
                  steps: list[dict], user_email: str | None) -> tuple[str, dict, dict]:
    """Vista previa o ejecución síncrona de un nodo (9.3). Devuelve (resumen, resultado, refs)."""
    task = project.task_type
    prep = spec["prep"] if spec else None
    if key == "fuente":
        ds = active_dataset(session, project.id)
        return (f"{_thousands(ds.n_rows)} filas, {ds.n_cols} columnas",
                {"rows": int(ds.n_rows), "cols": int(ds.n_cols)}, {})
    if key == "variables":
        n = len(prep["feature_cols"])
        return f"{n} variables", {"variables": n, "feature_cols": list(prep["feature_cols"])}, {}
    if key in ("nulos", "atipicos", "escalador", "discretizador"):
        df = _load_frame(storage)
        target = _target(session, project)
        cfg = PrepConfig(target_col=target, feature_cols=list(prep["feature_cols"]),
                         null_strategy=prep["null_strategy"], outlier_strategy=prep["outlier_strategy"],
                         test_size=float(prep["test_size"]), random_state=int(prep["random_state"]), task_type=task)
        if key == "nulos":
            cfg.outlier_strategy = "none"
            before = len(df)
            nulls = int(df[list(prep["feature_cols"])].isna().sum().sum())
            after = len(clean_frame(df, cfg)[0])
            return (f"{nulls} nulos · {before - after} filas eliminadas",
                    {"nulls": nulls, "rows_before": before, "rows_after": after}, {})
        if key == "atipicos":
            cfg.outlier_strategy = "none"
            base = len(clean_frame(df, cfg)[0])
            cfg.outlier_strategy = prep["outlier_strategy"]
            after = len(clean_frame(df, cfg)[0])
            return (f"{base - after} filas con atípicos eliminadas", {"rows_before": base, "rows_after": after}, {})
        if key == "escalador":
            name = prep["scaler_name"]
            if name == "none":
                return "Sin escalado", {"scaler": "none"}, {}
            clean = clean_frame(df, cfg)[0]
            scaled = make_scaler(name).fit_transform(clean[list(prep["feature_cols"])].astype(float).values)
            lo, hi = float(scaled.min()), float(scaled.max())
            return f"{name}: rango [{_fmt(lo, 3)}, {_fmt(hi, 3)}]", {"scaler": name, "min": lo, "max": hi}, {}
        if task != TASK_CLF:
            raise ValueError("El discretizador solo aplica a clasificación")
        d = discretize(df[target].dropna().values, n_classes=int(prep["n_classes"]),
                       strategy=prep["discretize_strategy"])
        out = json.loads(json.dumps(d.to_dict(), default=lambda o: o.tolist() if hasattr(o, "tolist") else str(o)))
        return f"{d.n_effective} clases", out, {}
    if key == "evaluacion":
        ids = _upstream_model_ids(session, project, results, steps, nid)
        if not ids:
            raise ValueError("Ejecute primero un Estimador o Búsqueda")
        runner = _PipelineRun(session, storage, project, {"task": task, "evaluation": spec["evaluation"]}, None,
                              {"model_ids": ids, "best_model_id": None, "selected_model_id": None}, None,
                              user_email, _noop)
        summary = runner.evaluation()["evaluacion"]
        return summary, {"best_model_id": runner.result["best_model_id"],
                         "selected": runner.result.get("selected_model_id")}, \
            {"model_ids": ids, "best_model_id": runner.result["best_model_id"]}
    if key == "publicacion":
        dep_ids = _kriging_deployment_ids(results, steps)
        if not dep_ids:
            raise ValueError("Ejecute primero el nodo «Kriging y despliegue»")
        result = {"deployment_ids": dep_ids, "published": None}
        runner = _PipelineRun(session, storage, project, spec, None, result, None, user_email, _noop)
        summary = runner.publish()["publicacion"]
        session.commit()
        return summary, dict(result["published"]), _refs_for("publicacion", result)
    raise ValueError("Este nodo no se puede ejecutar de forma individual")


def run_node_job(session, storage, project, job_id: int, store, job: dict) -> tuple[str, dict]:
    """Trabajo de un nodo de larga duración (9.3). `job` = {node_id, kind, spec, fingerprint, user_email}.
    Devuelve (resultado done|cancelled|error, datos) con un único paso en `steps` (mismo formato que el pipeline)."""
    nid, key, spec = job["node_id"], job["kind"], job["spec"]
    user_email = job.get("user_email")
    result = {"prep_id": None, "prep_version": None, "model_ids": [], "selected_model_id": None,
              "best_model_id": None, "deployment_ids": [], "published": None}

    def tick(phase: str, fraction: float, message: str) -> None:
        store.progress(job_id, round(max(0.0, min(1.0, fraction)) * 1000), 1000, message)

    runner = _PipelineRun(session, storage, project, spec, job_id, result, store, user_email, tick)
    step = {"node_id": nid, "kind": key, "phase": PHASE_OF[key], "status": "running", "seconds": None,
            "summary": None}
    store.set_result(job_id, {"steps": [step]})
    t0 = time.perf_counter()
    outcome, error, summary = "done", None, ""
    try:
        if key == "particion":
            prep = active_preparation(session, project.id, project.task_type)
            if prep is not None and not job.get("force") and params_match(prep, spec["prep"], project.task_type):
                result["prep_id"], result["prep_version"] = prep.id, prep.version
                summary = f"Reutilizada: v{prep.version} (mismos parámetros)"
            else:
                summary = next(iter(runner.prep().values()))
        elif key in ("estimador", "busqueda"):
            result["prep_id"] = active_preparation(session, project.id, project.task_type).id
            summary = next(iter(runner.model().values()))
        elif key == "validacion":
            result["best_model_id"] = job.get("model_id")
            summary = next(iter(runner.validation().values()))
        elif key == "kriging":
            result["selected_model_id"] = project.selected_model_id
            summary = next(iter(runner.kriging().values()))
        session.commit()
    except CANCEL_ERRORS:
        session.rollback()
        outcome, summary = "cancelled", "Cancelado por el usuario"
        if key == "kriging":
            _fail_deployments(session, result["deployment_ids"], "Cancelado")
    except Exception as exc:  # fallo del nodo: se registra y no altera el resto del grafo
        session.rollback()
        outcome, error = "error", str(exc)[:500]
        summary = error[:200]
        if key == "kriging":
            _fail_deployments(session, result["deployment_ids"], error)
    step.update(status=outcome, seconds=round(time.perf_counter() - t0, 2), summary=summary)
    refs = _refs_for(key, result)
    save_node_result(session, project, nid, key, status=outcome, summary=summary,
                     fingerprint=job.get("fingerprint"), refs=refs, error=error, job_id=job_id)
    session.commit()
    return outcome, {"steps": [step], "node_id": nid, "summary": summary, "refs": refs, "error": error}
