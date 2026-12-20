"""Búsqueda STAC y acceso a los archivos por proveedor.

- planetary:  Microsoft Planetary Computer. Búsqueda pública; las URL de descarga se firman con un
              token SAS anónimo por colección (PC_SUBSCRIPTION_KEY es opcional, da más cuota).
- earthdata:  NASA CMR-STAC (LP DAAC). Descarga con 'Authorization: Bearer EARTHDATA_TOKEN'.
- copernicus: Copernicus Data Space (STAC). Token OAuth con CDSE_USER / CDSE_PASSWORD.

- otros:      cualquier STAC público agregado en la página Satélite (auth «none»: sin credenciales).

La búsqueda se probó en vivo en todos los proveedores de la base por defecto. La descarga, solo en los que no piden
cuenta (Planetary Computer y Earth Search).
"""
from __future__ import annotations

import threading
import time
from dataclasses import dataclass, field
from datetime import datetime, timezone
from urllib.parse import urlparse

import requests
from requests.adapters import HTTPAdapter
from urllib3.util.retry import Retry

from .catalog import AUTH, PROVIDERS, seed_entry

STAC_URLS = {k: v["stac_url"] for k, v in PROVIDERS.items()}
# El token SAS es por cuenta y contenedor de Azure (p. ej. MODIS guarda los COG en otro contenedor que el HDF).
PC_TOKEN_URL = "https://planetarycomputer.microsoft.com/api/sas/v1/token/{account}/{container}"
CDSE_TOKEN_URL = "https://identity.dataspace.copernicus.eu/auth/realms/CDSE/protocol/openid-connect/token"
PAGE_SIZE = 100
USER_AGENT = "landsat-unir-descargas/1.0"


class ProviderError(RuntimeError):
    """Error de configuración o de comunicación con el proveedor (mensaje para el usuario)."""


def http_session(retries: int = 3) -> requests.Session:
    """Sesión HTTP con reintentos para 429/5xx. Las pruebas la reemplazan por una falsa."""
    s = requests.Session()
    retry = Retry(total=retries, backoff_factor=2, status_forcelist=(429, 500, 502, 503, 504),
                  allowed_methods=frozenset({"GET", "POST"}), raise_on_status=False)
    s.mount("https://", HTTPAdapter(max_retries=retry))
    s.mount("http://", HTTPAdapter(max_retries=retry))
    s.headers["User-Agent"] = USER_AGENT
    return s


@dataclass
class Scene:
    """Una escena (ítem STAC) con los archivos elegidos para descargar."""
    item_id: str
    collection: str
    acquired: str | None
    cloud_cover: float | None
    bbox: list | None
    platform: str | None
    assets: dict = field(default_factory=dict)  # banda -> {"href", "size"}

    def to_dict(self) -> dict:
        return {"item_id": self.item_id, "collection": self.collection, "acquired": self.acquired,
                "cloud_cover": self.cloud_cover, "bbox": self.bbox, "platform": self.platform,
                "assets": self.assets}


def missing_credentials(auth: str, config: dict) -> list[str]:
    """Credenciales de .env que faltan para una forma de acceso (clave de catalog.AUTH)."""
    if auth not in AUTH:
        raise ProviderError(f"Forma de acceso no soportada: {auth}")
    return [k for k in AUTH[auth]["requires"] if not str(config.get(k) or "").strip()]


def platform_variants(platforms) -> list[str]:
    """El mismo satélite se escribe distinto según la fecha de la escena (SENTINEL-1B, Sentinel-2A, sentinel-1c) y el
    filtro de los catálogos distingue mayúsculas: se piden todas las formas."""
    out = []
    for p in platforms:
        for v in (p, p.lower(), p.upper(), p.title()):
            if v not in out:
                out.append(v)
    return out


def find_asset(assets: dict, key: str) -> dict | None:
    """Archivo de una banda. Earthdata usa claves que cambian por escena: ahí se busca por el final de la clave
    («…_LST») o por la extensión del archivo («hdf», «h5»)."""
    if key in assets:
        return assets[key]
    low = key.lower()
    for k, a in assets.items():
        if k.startswith("s3_") or not str(a.get("href") or "").startswith("http"):
            continue
        path = urlparse(a["href"]).path.lower()
        if k.lower().endswith("_" + low) or (low in ("hdf", "h5") and path.endswith("." + low)):
            return a
    return None


def _iso_range(date_from: str, date_to: str) -> str:
    try:
        d0 = datetime.strptime(date_from, "%Y-%m-%d")
        d1 = datetime.strptime(date_to, "%Y-%m-%d")
    except (TypeError, ValueError):
        raise ProviderError("Las fechas deben tener el formato AAAA-MM-DD")
    if d1 < d0:
        raise ProviderError("La fecha final es anterior a la inicial")
    return f"{d0:%Y-%m-%d}T00:00:00Z/{d1:%Y-%m-%d}T23:59:59Z"


def _acquired(props: dict) -> str | None:
    return props.get("datetime") or props.get("start_datetime")


class Provider:
    """Búsqueda STAC + preparación de las peticiones de descarga para un proveedor."""

    def __init__(self, name: str, config: dict, session: requests.Session | None = None, spec: dict | None = None):
        """spec: {label, stac_url, auth} del catálogo; sin él se usa la base por defecto."""
        spec = spec or PROVIDERS.get(name)
        if spec is None:
            raise ProviderError(f"Proveedor no soportado: {name}")
        miss = missing_credentials(spec["auth"], config)
        if miss:
            raise ProviderError(f"Faltan credenciales para {spec['label']}: "
                                f"defina {', '.join(miss)} en .env")
        self.name = name
        self.label, self.stac_url, self.auth = spec["label"], spec["stac_url"], spec["auth"]
        self.config = config
        self.session = session or http_session()
        self.timeout = (30, int(config.get("SAT_HTTP_TIMEOUT") or 120))
        self._lock = threading.Lock()
        self._tokens: dict[str, tuple[str, float]] = {}  # clave -> (token, expira_epoch)

    # ------------------------------------------------------------------ búsqueda
    def search(self, satellite: str, product: str, bbox: list, date_from: str, date_to: str,
               max_cloud: float | None, bands: list[str], limit: int, entry: dict | None = None) -> list[Scene]:
        """entry: entrada resuelta del catálogo (catalog.resolve); sin ella se usa la base por defecto."""
        entry = entry or seed_entry(satellite, product, self.name)
        prod, platforms = entry["product"], entry["satellite"]["platforms"]
        body = {"collections": [prod["collection"]], "bbox": [float(v) for v in bbox],
                "limit": min(PAGE_SIZE, max(1, limit))}
        rango = _iso_range(date_from, date_to)
        if not prod["ignore_dates"]:
            body["datetime"] = rango
        query = {}
        if self.auth == "planetary":          # los demás no admiten todos estos filtros: se aplican en _scene
            if platforms:
                query["platform"] = {"in": platform_variants(platforms)}
            if max_cloud is not None and prod["cloud_filter"]:
                query["eo:cloud_cover"] = {"lte": float(max_cloud)}
        if query:
            body["query"] = query
        if self.auth == "planetary":
            body["sortby"] = [{"field": "properties.datetime", "direction": "asc"}]

        scenes: list[Scene] = []
        url, method, payload, pages = self.stac_url, "POST", body, 0
        while url and len(scenes) < limit and pages < 1000:
            pages += 1
            data = self._request_json(method, url, payload)
            for feat in data.get("features") or []:
                scene = self._scene(feat, bands, max_cloud, platforms)
                if scene is not None:
                    scenes.append(scene)
                    if len(scenes) >= limit:
                        break
            url, method, payload = self._next_link(data, payload)
        return scenes

    def _request_json(self, method: str, url: str, payload: dict | None) -> dict:
        try:
            if method == "POST":
                resp = self.session.post(url, json=payload, headers=self.search_headers(), timeout=self.timeout)
            else:
                resp = self.session.get(url, headers=self.search_headers(), timeout=self.timeout)
        except requests.RequestException as exc:
            raise ProviderError(f"No se pudo consultar el catálogo ({urlparse(url).netloc}): {exc}")
        if resp.status_code >= 400:
            raise ProviderError(f"El catálogo respondió {resp.status_code}: {resp.text[:300]}")
        try:
            return resp.json()
        except ValueError:
            raise ProviderError("El catálogo devolvió una respuesta que no es JSON")

    @staticmethod
    def _next_link(data: dict, previous: dict | None):
        for link in data.get("links") or []:
            if link.get("rel") == "next" and link.get("href"):
                method = (link.get("method") or "GET").upper()
                body = link.get("body")
                if method == "POST" and link.get("merge") and previous:
                    body = {**previous, **(body or {})}
                return link["href"], method, body
        return None, None, None

    def _scene(self, feat: dict, bands: list[str], max_cloud: float | None, platforms=()) -> Scene | None:
        props = feat.get("properties") or {}
        plat = str(props.get("platform") or "").lower()
        if platforms and plat and plat not in {p.lower() for p in platforms}:
            return None
        cloud = props.get("eo:cloud_cover")
        if max_cloud is not None and cloud is not None and float(cloud) > float(max_cloud):
            return None
        assets = {}
        for key in bands:
            a = find_asset(feat.get("assets") or {}, key)
            if not a:
                continue
            href = a.get("href") or ""
            if href.startswith("s3://"):  # Copernicus: usar la alternativa https si existe
                href = (((a.get("alternate") or {}).get("https") or {}).get("href")) or ""
            if href.startswith("http"):
                assets[key] = {"href": href, "size": a.get("file:size")}
        if not assets:
            return None
        return Scene(item_id=str(feat.get("id")), collection=str(feat.get("collection") or ""),
                     acquired=_acquired(props), cloud_cover=None if cloud is None else float(cloud),
                     bbox=feat.get("bbox"), platform=props.get("platform"), assets=assets)

    # ------------------------------------------------------------------ autenticación
    def search_headers(self) -> dict:
        h = {}
        if self.auth == "planetary" and self.config.get("PC_SUBSCRIPTION_KEY"):
            h["Ocp-Apim-Subscription-Key"] = self.config["PC_SUBSCRIPTION_KEY"]
        return h

    def signed_request(self, href: str, collection: str) -> tuple[str, dict]:
        """URL y cabeceras para descargar un archivo."""
        if self.auth == "planetary":
            parts = urlparse(href)
            if not parts.netloc.endswith(".blob.core.windows.net"):
                return href, {}
            account = parts.netloc.split(".", 1)[0]
            container = parts.path.lstrip("/").split("/", 1)[0]
            token = self._cached_token(f"pc:{account}/{container}", lambda: self._pc_token(account, container))
            return f"{href}{'&' if '?' in href else '?'}{token}", {}
        if self.auth == "earthdata":
            return href, {"Authorization": f"Bearer {self.config['EARTHDATA_TOKEN']}"}
        if self.auth == "copernicus":
            token = self._cached_token("cdse", self._cdse_token)
            return href, {"Authorization": f"Bearer {token}"}
        return href, {}

    def _cached_token(self, key: str, fetch) -> str:
        with self._lock:
            tok = self._tokens.get(key)
            if tok and tok[1] - time.time() > 300:
                return tok[0]
            value, expires = fetch()
            self._tokens[key] = (value, expires)
            return value

    def _pc_token(self, account: str, container: str) -> tuple[str, float]:
        data = self._request_json("GET", PC_TOKEN_URL.format(account=account, container=container), None)
        if not data.get("token"):
            raise ProviderError("Planetary Computer no entregó el token de descarga")
        expires = time.time() + 45 * 60
        raw = data.get("msft:expiry")
        if raw:
            try:
                expires = datetime.fromisoformat(raw.replace("Z", "+00:00")).astimezone(timezone.utc).timestamp()
            except ValueError:
                pass
        return data["token"], expires

    def _cdse_token(self) -> tuple[str, float]:
        try:
            resp = self.session.post(CDSE_TOKEN_URL, data={
                "grant_type": "password", "client_id": "cdse-public",
                "username": self.config["CDSE_USER"], "password": self.config["CDSE_PASSWORD"]},
                timeout=self.timeout)
        except requests.RequestException as exc:
            raise ProviderError(f"No se pudo obtener el token de Copernicus: {exc}")
        if resp.status_code >= 400:
            raise ProviderError(f"Copernicus rechazó las credenciales ({resp.status_code})")
        data = resp.json()
        return data["access_token"], time.time() + int(data.get("expires_in") or 600)
