"""Trabajo de descarga: busca las escenas del periodo y descarga las bandas elegidas.

- Reanudable: un archivo ya completo no se vuelve a descargar (relanzar = continuar).
- Cancelable: revisa la cancelación cada 2 s, también a mitad de un archivo.
- Seguro con el disco: escribe en .part y renombra al terminar; se detiene si el espacio libre
  baja de SAT_MIN_FREE_GB.
- Registra cada escena en la tabla satellite_scene (insumo del módulo 2 de preprocesamiento).
"""
from __future__ import annotations

import json
import re
import time
from datetime import datetime
from pathlib import Path, PurePosixPath
from urllib.parse import urlparse

import requests
from sqlalchemy import select

from .catalog import seed_entry
from .providers import Provider, ProviderError, Scene
from .resources import disk_free_gb

CHUNK = 1024 * 1024
CANCEL_CHECK_S = 2.0
MB = 1024 * 1024


class DownloadCancelled(Exception):
    pass


def scene_dir(root: Path | str, satellite: str, product: str, item_id: str) -> Path:
    safe = "".join(c if c.isalnum() or c in "._-" else "_" for c in item_id)
    return Path(root) / satellite / product / safe


def _ext(href: str) -> str:
    path = urlparse(href).path
    node = re.findall(r"Nodes\(([^()]+)\)", path)          # Copernicus: …/Nodes(T18NTH_B04_10m.jp2)/$value
    suffix = PurePosixPath(node[-1] if node else path).suffix
    return suffix.lower() if 1 < len(suffix) <= 6 else ".bin"


def file_name(band: str, href: str) -> str:
    """Nombre local de una banda: 'red' -> 'red.tif'; 'mtl.json' se queda igual (ya trae extensión)."""
    ext = _ext(href)
    return band if band.lower().endswith(ext) else f"{band}{ext}"


def _parse_dt(value: str | None):
    if not value:
        return None
    try:
        return datetime.fromisoformat(value.replace("Z", "+00:00")).replace(tzinfo=None)
    except ValueError:
        return None


class Downloader:
    def __init__(self, provider: Provider, store, job_id: int, min_free_gb: float, log=None):
        self.provider = provider
        self.store = store
        self.job_id = job_id
        self.min_free_gb = float(min_free_gb or 0)
        self.log = log or (lambda msg: store.append_log(job_id, msg))
        self._last_check = 0.0

    def check_cancel(self, force: bool = False) -> None:
        now = time.monotonic()
        if force or now - self._last_check >= CANCEL_CHECK_S:
            self._last_check = now
            if self.store.is_cancel_requested(self.job_id):
                raise DownloadCancelled()

    def fetch(self, href: str, collection: str, dest: Path, expected: int | None) -> tuple[str, int]:
        """Descarga un archivo. Devuelve ('ok'|'skip', bytes)."""
        if dest.exists() and dest.stat().st_size > 0 and (expected is None or dest.stat().st_size == expected):
            return "skip", dest.stat().st_size
        free = disk_free_gb(dest.parent)
        if free < self.min_free_gb:
            raise ProviderError(f"Espacio libre insuficiente: {free:.1f} GB (mínimo {self.min_free_gb:g} GB, "
                                f"SAT_MIN_FREE_GB)")
        dest.parent.mkdir(parents=True, exist_ok=True)
        part = dest.with_name(dest.name + ".part")
        url, headers = self.provider.signed_request(href, collection)
        done = 0
        try:
            with self.provider.session.get(url, headers=headers, stream=True,
                                           timeout=self.provider.timeout) as resp:
                if resp.status_code >= 400:
                    raise ProviderError(f"HTTP {resp.status_code} al descargar {dest.name}")
                length = resp.headers.get("Content-Length")
                expected = expected or (int(length) if length and length.isdigit() else None)
                with open(part, "wb") as fh:
                    for chunk in resp.iter_content(CHUNK):
                        self.check_cancel()
                        if chunk:
                            fh.write(chunk)
                            done += len(chunk)
            if expected is not None and done != expected:
                raise ProviderError(f"{dest.name}: llegaron {done} de {expected} bytes (descarga incompleta)")
            part.replace(dest)
            return "ok", done
        except requests.RequestException as exc:
            raise ProviderError(f"Error de red al descargar {dest.name}: {exc}")
        finally:
            if part.exists():
                part.unlink(missing_ok=True)


def run_download_job(session, store, job_id: int, ctx: dict) -> dict:
    """Ejecuta la descarga completa. Lanza DownloadCancelled o ProviderError; devuelve el resumen."""
    from ..models import SatelliteScene

    entry = ctx.get("entry") or seed_entry(ctx["satellite"], ctx["product"], ctx["provider"])
    prod = entry["product"]
    provider = Provider(ctx["provider"], ctx.get("config") or {}, spec=entry["provider"])
    dl = Downloader(provider, store, job_id, ctx.get("min_free_gb", 0))
    root = Path(ctx["download_root"])

    dl.log(f"Buscando escenas de {prod['label']} entre {ctx['date_from']} y {ctx['date_to']} "
           f"(bbox {ctx['bbox']}, nubes ≤ {ctx.get('max_cloud')})")
    store.progress(job_id, 0, 0, "Buscando escenas…")
    scenes: list[Scene] = provider.search(ctx["satellite"], ctx["product"], ctx["bbox"], ctx["date_from"],
                                          ctx["date_to"], ctx.get("max_cloud"), ctx["bands"],
                                          int(ctx["max_scenes"]), entry)
    dl.check_cancel(force=True)
    total = sum(len(s.assets) for s in scenes)
    dl.log(f"Escenas encontradas: {len(scenes)} · archivos a revisar: {total}")
    summary = {"scenes": len(scenes), "files_ok": 0, "files_skipped": 0, "files_error": 0, "bytes": 0,
               "dir": str(root / ctx["satellite"] / ctx["product"]), "errors": []}
    if not scenes:
        return summary

    done_files = 0
    for i, scene in enumerate(scenes, start=1):
        folder = scene_dir(root, ctx["satellite"], ctx["product"], scene.item_id)
        files, errors = {}, 0
        for band, asset in scene.assets.items():
            dest = folder / file_name(band, asset["href"])
            try:
                status, nbytes = dl.fetch(asset["href"], scene.collection, dest, asset.get("size"))
                files[band] = {"path": dest.as_posix(), "bytes": nbytes}
                summary["bytes"] += nbytes
                summary["files_ok" if status == "ok" else "files_skipped"] += 1
                if status == "ok":
                    dl.log(f"[{i}/{len(scenes)}] {scene.item_id} · {band}: {nbytes / MB:.1f} MB")
            except ProviderError as exc:
                if "Espacio libre insuficiente" in str(exc):
                    raise
                errors += 1
                summary["files_error"] += 1
                summary["errors"].append(f"{scene.item_id}/{band}: {exc}")
                dl.log(f"[{i}/{len(scenes)}] {scene.item_id} · {band}: ERROR {exc}")
            done_files += 1
            store.progress(job_id, done_files, total,
                           f"Escena {i} de {len(scenes)} · {summary['bytes'] / MB:,.0f} MB")
        _save_scene(session, SatelliteScene, ctx, job_id, scene, folder, files, errors)
        session.commit()
    summary["errors"] = summary["errors"][:50]
    return summary


def _save_scene(session, model, ctx, job_id, scene: Scene, folder: Path, files: dict, errors: int) -> None:
    row = session.execute(select(model).where(model.project_id == ctx["project_id"],
                                              model.provider == ctx["provider"],
                                              model.collection == scene.collection,
                                              model.item_id == scene.item_id)).scalars().first()
    if row is None:
        row = model(project_id=ctx["project_id"], provider=ctx["provider"], collection=scene.collection,
                    item_id=scene.item_id)
        session.add(row)
    previous = json.loads(row.assets_json or "{}")
    previous.update(files)
    row.job_id = job_id
    row.satellite = ctx["satellite"]
    row.product = ctx["product"]
    row.platform = scene.platform
    row.acquired_at = _parse_dt(scene.acquired)
    row.cloud_cover = scene.cloud_cover
    row.bbox_json = json.dumps(scene.bbox) if scene.bbox else None
    row.folder = folder.as_posix()
    row.assets_json = json.dumps(previous, ensure_ascii=False)
    row.status = "done" if errors == 0 else ("partial" if files else "error")
