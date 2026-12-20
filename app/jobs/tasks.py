"""Tareas ejecutadas en el worker (nivel módulo, picklables). Reciben solo tipos simples."""
from __future__ import annotations

import traceback
from pathlib import Path

from sqlalchemy import update
from sqlalchemy.orm import sessionmaker

from ..geo.kriging import JobCancelled
from ..ml.search import SearchCancelled
from ..storage import ProjectStorage
from .store import JobStore, make_engine, _now
from .turn import WAITING, heavy_turn


def _open(db_url: str):
    engine = make_engine(db_url)
    return engine, sessionmaker(bind=engine, future=True)()


def task_search(job_id: int, ctx: dict) -> None:
    from ..models import Job, Project
    from ..services.training import run_search_job

    store = JobStore.for_url(ctx["db_url"])
    store.update(job_id, status="running", started_at=_now())
    engine, session = _open(ctx["db_url"])
    try:
        project = session.get(Project, ctx["project_id"])
        storage = ProjectStorage.for_project(ctx["projects_dir"], project.id)

        def progress(done, total, msg):
            store.progress(job_id, done, total, msg)
            store.append_log(job_id, msg)

        result = run_search_job(session, storage, job_id, project, ctx["prep_id"], ctx["scalers"],
                                ctx["kernels"], int(ctx["n_iter"]), int(ctx["cv"]),
                                progress, lambda: store.is_cancel_requested(job_id),
                                task=ctx.get("task", "regresion"), scoring=ctx.get("scoring"),
                                class_weight=ctx.get("class_weight"))
        session.commit()
        store.finish(job_id, "done", result)
    except SearchCancelled:
        session.rollback()
        store.finish(job_id, "cancelled", message="Cancelado por el usuario")
    except Exception as exc:  # el error queda en la tabla job
        session.rollback()
        store.append_log(job_id, traceback.format_exc())
        store.finish(job_id, "error", {"error": str(exc)}, message=str(exc))
    finally:
        session.close()
        engine.dispose()


def task_tuning(job_id: int, ctx: dict) -> None:
    """Sprint 12: búsqueda aleatoria, genética o bayesiana (Optuna) para SVM o MLP."""
    from ..models import Project
    from ..services.training import run_tuning_job

    store = JobStore.for_url(ctx["db_url"])
    if store.is_cancel_requested(job_id):
        store.finish(job_id, "cancelled", message="Cancelado antes de empezar")
        return
    store.update(job_id, status="running", started_at=_now())
    engine, session = _open(ctx["db_url"])
    try:
        with heavy_turn(ctx["projects_dir"], lambda: store.is_cancel_requested(job_id), lambda: store.update(job_id, message=WAITING)) as go:
            if not go:
                raise SearchCancelled()
            project = session.get(Project, ctx["project_id"])
            storage = ProjectStorage.for_project(ctx["projects_dir"], project.id)

            def progress(done, total, msg):
                store.progress(job_id, done, total, msg)
                store.append_log(job_id, msg)

            r = run_tuning_job(session, storage, job_id, project, ctx["prep_id"], ctx["cfg"], progress,
                               lambda: store.is_cancel_requested(job_id), ctx.get("user_email"))
            session.commit()
        for n in r["notas"]:
            store.append_log(job_id, n)
        store.finish(job_id, "done", r, message=f"Modelo #{r['model_ids'][0]} entrenado con la mejor configuración")
    except SearchCancelled:
        session.rollback()
        store.finish(job_id, "cancelled", message="Cancelado por el usuario")
    except ValueError as exc:
        session.rollback()
        store.append_log(job_id, f"ERROR: {exc}")
        store.finish(job_id, "error", {"error": str(exc)}, message=str(exc)[:255])
    except Exception as exc:
        session.rollback()
        store.append_log(job_id, traceback.format_exc())
        store.finish(job_id, "error", {"error": str(exc)}, message=str(exc)[:255])
    finally:
        session.close()
        engine.dispose()


def task_kriging(job_id: int, ctx: dict) -> None:
    from ..models import Deployment
    from ..services.deployment import run_kriging_job

    store = JobStore.for_url(ctx["db_url"])
    store.update(job_id, status="running", started_at=_now())
    engine, session = _open(ctx["db_url"])
    ids = [int(i) for i in ctx["deployment_ids"]]
    try:
        storage = ProjectStorage(Path(ctx["projects_dir"]) / str(ctx["project_id"]))

        def progress(done, total):
            store.progress(job_id, done, total, f"Kriging: {done} de {total} puntos")

        def cancel():
            return store.is_cancel_requested(job_id)

        result = run_kriging_job(session, storage, ids, progress, cancel)
        session.commit()
        store.finish(job_id, "done", result)
    except JobCancelled:
        session.rollback()
        session.execute(update(Deployment).where(Deployment.id.in_(ids)).values(status="error",
                                                                              error_msg="Cancelado"))
        session.commit()
        store.finish(job_id, "cancelled", message="Cancelado por el usuario")
    except Exception as exc:
        session.rollback()
        session.execute(update(Deployment).where(Deployment.id.in_(ids))
                        .values(status="error", error_msg=str(exc)[:500]))
        session.commit()
        store.append_log(job_id, traceback.format_exc())
        store.finish(job_id, "error", {"error": str(exc)}, message=str(exc))
    finally:
        session.close()
        engine.dispose()


def task_pipeline(job_id: int, ctx: dict) -> None:
    """Pipeline gráfico: ejecuta las fases del PipelineSpec (ctx solo con tipos simples, R10)."""
    from ..models import Project
    from ..services.pipeline_runner import record_run_results, run_pipeline

    store = JobStore.for_url(ctx["db_url"])
    store.update(job_id, status="running", started_at=_now())
    engine, session = _open(ctx["db_url"])
    try:
        project = session.get(Project, ctx["project_id"])
        storage = ProjectStorage.for_project(ctx["projects_dir"], project.id)
        outcome, result = run_pipeline(session, storage, project, ctx["spec"], job_id, ctx["steps"], store,
                                       ctx.get("user_email"))
        record_run_results(session, project, ctx["steps"], result, ctx.get("fingerprints") or {}, job_id)
        session.commit()
        msg = {"cancelled": "Cancelado por el usuario", "error": result.get("error", "Error"),
               "done": "Pipeline terminado"}[outcome]
        store.finish(job_id, outcome, result, message=msg)
    except Exception as exc:  # fallo inesperado fuera de las fases
        session.rollback()
        store.append_log(job_id, traceback.format_exc())
        store.finish(job_id, "error", {"error": str(exc)}, message=str(exc))
    finally:
        session.close()
        engine.dispose()


def task_satellite_download(job_id: int, ctx: dict) -> None:
    """Módulo 1: descarga de imágenes satelitales de un periodo (ver app/satellite/download.py)."""
    from ..satellite.download import DownloadCancelled, run_download_job
    from ..satellite.providers import ProviderError

    store = JobStore.for_url(ctx["db_url"])
    if store.is_cancel_requested(job_id):   # cancelado mientras esperaba en la cola
        store.finish(job_id, "cancelled", message="Cancelado antes de empezar")
        return
    store.update(job_id, status="running", started_at=_now(), message="Iniciando descarga")
    engine, session = _open(ctx["db_url"])
    try:
        result = run_download_job(session, store, job_id, ctx)
        session.commit()
        msg = (f"Escenas: {result['scenes']} · archivos descargados: {result['files_ok']} · "
               f"ya estaban: {result['files_skipped']} · con error: {result['files_error']}")
        store.append_log(job_id, msg)
        store.finish(job_id, "done", result, message=msg)
    except DownloadCancelled:
        session.commit()   # conserva las escenas ya completas
        store.append_log(job_id, "Cancelado por el usuario: lo descargado se conserva y se reanuda al relanzar")
        store.finish(job_id, "cancelled", message="Cancelado por el usuario")
    except ProviderError as exc:
        session.commit()
        store.append_log(job_id, f"ERROR: {exc}")
        store.finish(job_id, "error", {"error": str(exc)}, message=str(exc))
    except Exception as exc:
        session.rollback()
        store.append_log(job_id, traceback.format_exc())
        store.finish(job_id, "error", {"error": str(exc)}, message=str(exc))
    finally:
        session.close()
        engine.dispose()


def task_reflectance(job_id: int, ctx: dict) -> None:
    """Módulo 2: preprocesa escenas del módulo 1 y guarda la reflectancia en PostgreSQL (una BD por satélite)."""
    from ..reflectance.job import ReflectanceCancelled, run_reflectance_job
    from ..reflectance.pgstore import PgError

    store = JobStore.for_url(ctx["db_url"])
    if store.is_cancel_requested(job_id):
        store.finish(job_id, "cancelled", message="Cancelado antes de empezar")
        return
    store.update(job_id, status="running", started_at=_now())
    engine, session = _open(ctx["db_url"])
    try:
        r = run_reflectance_job(session, store, job_id, ctx)
        msg = (f"Conjuntos: {len(r['sets'])} · escenas: {r['scenes']} · con error: {len(r['errors'])} · "
               f"filas guardadas: {r['rows']}")
        store.append_log(job_id, msg)
        store.finish(job_id, "done", r, message=msg)
    except ReflectanceCancelled:
        store.append_log(job_id, "Cancelado por el usuario: las escenas terminadas quedan guardadas")
        store.finish(job_id, "cancelled", message="Cancelado por el usuario")
    except (PgError, ValueError) as exc:
        store.append_log(job_id, f"ERROR: {exc}")
        store.finish(job_id, "error", {"error": str(exc)}, message=str(exc))
    except Exception as exc:
        store.append_log(job_id, traceback.format_exc())
        store.finish(job_id, "error", {"error": str(exc)}, message=str(exc))
    finally:
        session.close()
        engine.dispose()


def task_series(job_id: int, ctx: dict) -> None:
    """Sprint 12: catálogo, piloto o carga completa de escenas Landsat y MODIS en PostgreSQL."""
    from ..reflectance.pgstore import PgError
    from ..satellite.providers import ProviderError
    from ..series.job import SeriesCancelled, run_series_job

    store = JobStore.for_url(ctx["db_url"])
    if store.is_cancel_requested(job_id):
        store.finish(job_id, "cancelled", message="Cancelado antes de empezar")
        return
    store.update(job_id, status="running", started_at=_now())
    engine, session = _open(ctx["db_url"])
    try:
        r = run_series_job(session, store, job_id, ctx)
        msg = (f"Catálogo actualizado: {r['nuevas']} escenas nuevas" if r["accion"] == "catalogo" else
               f"Escenas cargadas: {r['escenas']} · sin puntos despejados: {r['vacias']} · con error: {r['errores']} · "
               f"filas: {r['filas']} · tráfico: {r['bytes'] / 1e6:.0f} MB")
        store.append_log(job_id, msg)
        store.finish(job_id, "done", r, message=msg)
    except SeriesCancelled:
        store.append_log(job_id, "Cancelado: las escenas terminadas quedan guardadas y puede seguir después")
        store.finish(job_id, "cancelled", message="Cancelado por el usuario")
    except (PgError, ProviderError, ValueError) as exc:
        store.append_log(job_id, f"ERROR: {exc}")
        store.finish(job_id, "error", {"error": str(exc)}, message=str(exc)[:255])
    except Exception as exc:
        store.append_log(job_id, traceback.format_exc())
        store.finish(job_id, "error", {"error": str(exc)}, message=str(exc)[:255])
    finally:
        session.close()
        engine.dispose()


def task_distributed(job_id: int, ctx: dict) -> None:
    """Módulo 3: agregación fragmentada en PostgreSQL (Ec. 25-30) y dataset R3 para el pipeline."""
    from ..distributed.job import DistributedCancelled, run_distributed_job
    from ..reflectance.pgstore import PgError

    store = JobStore.for_url(ctx["db_url"])
    if store.is_cancel_requested(job_id):
        store.finish(job_id, "cancelled", message="Cancelado antes de empezar")
        return
    store.update(job_id, status="running", started_at=_now())
    engine, session = _open(ctx["db_url"])
    try:
        r = run_distributed_job(session, store, job_id, ctx)
        msg = (f"Corrida {r['corrida']}: {r['n']} filas con {r['procesos']} procesos en "
               f"{r['tiempos']['distribuido']:.2f} s (directa {r['tiempos']['secuencial']:.2f} s) · "
               f"R3 = {r['r3']} filas → dataset «{r['dataset']}»")
        store.append_log(job_id, msg)
        store.finish(job_id, "done", r, message=msg[:255])
    except DistributedCancelled:
        store.append_log(job_id, "Cancelado por el usuario: las tablas temporales se borraron")
        store.finish(job_id, "cancelled", message="Cancelado por el usuario")
    except (PgError, ValueError) as exc:
        store.append_log(job_id, f"ERROR: {exc}")
        store.finish(job_id, "error", {"error": str(exc)}, message=str(exc)[:255])
    except Exception as exc:
        session.rollback()
        store.append_log(job_id, traceback.format_exc())
        store.finish(job_id, "error", {"error": str(exc)}, message=str(exc)[:255])
    finally:
        session.close()
        engine.dispose()


def task_validation(job_id: int, ctx: dict) -> None:
    """Sprint 9: validación cruzada aleatoria vs. espacial y comparación pareada de fuentes."""
    from ..validation.job import ValidationCancelled, run_validation_job

    store = JobStore.for_url(ctx["db_url"])
    if store.is_cancel_requested(job_id):
        store.finish(job_id, "cancelled", message="Cancelado antes de empezar")
        return
    store.update(job_id, status="running", started_at=_now())
    engine, session = _open(ctx["db_url"])
    try:
        r = run_validation_job(session, store, job_id, ctx)
        msg = (f"Experimento {r['experimento']}: {', '.join(r['fuentes'])} · menor RMSE con {r['esquema_mejor']}: "
               f"{r['mejor']} ({r['rmse_mejor']:.2f})")
        store.append_log(job_id, msg)
        store.finish(job_id, "done", r, message=msg[:255])
    except ValidationCancelled:
        store.append_log(job_id, "Cancelado por el usuario")
        store.finish(job_id, "cancelled", message="Cancelado por el usuario")
    except ValueError as exc:
        store.append_log(job_id, f"ERROR: {exc}")
        store.finish(job_id, "error", {"error": str(exc)}, message=str(exc)[:255])
    except Exception as exc:
        store.append_log(job_id, traceback.format_exc())
        store.finish(job_id, "error", {"error": str(exc)}, message=str(exc)[:255])
    finally:
        session.close()
        engine.dispose()


def task_harmonize(job_id: int, ctx: dict) -> None:
    """Sprint 10: armoniza y une las características de dos satélites y registra el dataset nuevo."""
    from ..harmonize.job import HarmonizeCancelled, run_harmonize_job

    store = JobStore.for_url(ctx["db_url"])
    if store.is_cancel_requested(job_id):
        store.finish(job_id, "cancelled", message="Cancelado antes de empezar")
        return
    store.update(job_id, status="running", started_at=_now())
    engine, session = _open(ctx["db_url"])
    try:
        r = run_harmonize_job(session, store, job_id, ctx)
        msg = (f"«{r['dataset']}»: {r['filas']['total']} filas × {r['caracteristicas']} bandas · celda {r['celda_m']:g} m · "
               f"bandas que concuerdan: {r['bandas_fiables']} de {r['bandas']}")
        store.append_log(job_id, msg)
        store.finish(job_id, "done", r, message=msg[:255])
    except HarmonizeCancelled:
        session.rollback()
        store.append_log(job_id, "Cancelado por el usuario: no se registró ningún dataset")
        store.finish(job_id, "cancelled", message="Cancelado por el usuario")
    except ValueError as exc:
        session.rollback()
        store.append_log(job_id, f"ERROR: {exc}")
        store.finish(job_id, "error", {"error": str(exc)}, message=str(exc)[:255])
    except Exception as exc:
        session.rollback()
        store.append_log(job_id, traceback.format_exc())
        store.finish(job_id, "error", {"error": str(exc)}, message=str(exc)[:255])
    finally:
        session.close()
        engine.dispose()


def task_pipeline_node(job_id: int, ctx: dict) -> None:
    """Ejecución de un nodo de larga duración (partición, estimador, búsqueda o kriging), sección 9.3."""
    from ..models import Project
    from ..services.pipeline_runner import run_node_job

    store = JobStore.for_url(ctx["db_url"])
    store.update(job_id, status="running", started_at=_now())
    engine, session = _open(ctx["db_url"])
    try:
        project = session.get(Project, ctx["project_id"])
        storage = ProjectStorage.for_project(ctx["projects_dir"], project.id)
        outcome, result = run_node_job(session, storage, project, job_id, store, ctx["job"])
        msg = {"cancelled": "Cancelado por el usuario", "error": result.get("error") or "Error",
               "done": "Nodo ejecutado"}[outcome]
        store.finish(job_id, outcome, result, message=msg)
    except Exception as exc:  # fallo inesperado fuera del nodo
        session.rollback()
        store.append_log(job_id, traceback.format_exc())
        store.finish(job_id, "error", {"error": str(exc)}, message=str(exc))
    finally:
        session.close()
        engine.dispose()
