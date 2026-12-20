"""Lectura parcial de GeoTIFF remotos: baja solo los bloques con puntos útiles y cuenta cada byte recibido.

Se usa `requests` y no /vsicurl de GDAL porque así el tráfico se mide exactamente y los reintentos quedan a la vista."""
from __future__ import annotations

import io
import itertools
import time

import numpy as np
import requests

HEAD_BYTES = 64 * 1024          # la cabecera con el índice de bloques va al comienzo del archivo
MERGE_GAP = 128 * 1024          # dos rangos separados por menos que esto se piden juntos
MAX_RANGE = 8 * 1024 * 1024     # tope por petición: limita la memoria
TRIES = 4
_COUNTER = itertools.count()


class ReadError(RuntimeError):
    """No se pudo leer un archivo remoto (mensaje para el usuario)."""


class Meter:
    """Tráfico y peticiones acumulados."""

    def __init__(self):
        self.bytes = 0
        self.requests = 0


class RangeFile:
    """Archivo remoto de solo lectura: guarda en memoria los rangos ya pedidos."""

    def __init__(self, session, url_fn, meter: Meter, should_cancel=lambda: False, timeout=(30, 120), wait_s: float = 2.0):
        self.session, self.url_fn, self.meter, self.should_cancel = session, url_fn, meter, should_cancel
        self.timeout, self.wait_s = timeout, wait_s
        self.size, self.chunks, self.error = None, [], None      # chunks: (inicio, bytes)
        self._get(0, HEAD_BYTES)

    def read_at(self, start: int, end: int) -> bytes:
        end = min(self.size, end)
        if start >= end:
            return b""
        data = self._cached(start, end)
        if data is None:
            self._get(start, max(end - start, 16 * 1024))
            data = self._cached(start, end)
        return data

    def prefetch(self, ranges):
        """ranges: [(inicio, largo)]. Une los cercanos y los pide en orden."""
        for a, n in merge(ranges):
            if self._cached(a, a + n) is None:
                self._get(a, n)

    def drop(self):
        """Libera los bloques ya usados; conserva la cabecera."""
        self.chunks = self.chunks[:1]

    def _cached(self, a, b):
        for start, data in reversed(self.chunks):
            if start <= a and b <= start + len(data):
                return data[a - start:b - start]
        return None

    def _get(self, start, length):
        last = None
        for k in range(TRIES):
            if self.should_cancel():
                raise InterruptedError()
            try:
                r = self.session.get(self.url_fn(), headers={"Range": f"bytes={start}-{start + length - 1}"}, timeout=self.timeout)
                body = r.content
                self.meter.bytes += len(body)
                self.meter.requests += 1
                if r.status_code == 206:
                    self.size = int(r.headers["Content-Range"].split("/")[-1])
                    if len(body) == min(length, self.size - start):
                        self.chunks.append((start, body))
                        return
                    last = "respuesta incompleta"
                elif r.status_code == 200:                       # sin rangos: llegó el archivo entero
                    self.size = len(body)
                    self.chunks.append((0, body))
                    return
                else:
                    last = f"HTTP {r.status_code}"
                    if r.status_code == 404:
                        break
            except requests.RequestException as exc:
                last = exc.__class__.__name__                    # sin la URL: lleva un token temporal
            time.sleep(self.wait_s * 2 ** k if k < TRIES - 1 else 0)
        raise ReadError(f"No se pudo leer el archivo remoto ({last})")


class _View(io.RawIOBase):
    """Lo que GDAL abre y cierra: comparte los rangos de un RangeFile, así que reabrir no vuelve a descargar."""

    def __init__(self, fh: RangeFile):
        super().__init__()
        self.fh, self.pos = fh, 0

    def readable(self):
        return True

    def seekable(self):
        return True

    def tell(self):
        return self.pos

    def seek(self, offset, whence=0):
        self.pos = max(0, offset + (0 if whence == 0 else self.pos if whence == 1 else self.fh.size))
        return self.pos

    def read(self, n=-1):
        try:
            data = self.fh.read_at(self.pos, self.fh.size if n is None or n < 0 else self.pos + n)
        except Exception as exc:                                 # GDAL oculta la causa: se guarda para mostrarla
            self.fh.error = exc
            raise
        self.pos += len(data)
        return data

    def readinto(self, b):
        data = self.read(len(b))
        b[:len(data)] = data
        return len(data)


def merge(ranges, gap: int = MERGE_GAP, top: int = MAX_RANGE) -> list[tuple[int, int]]:
    out: list[list[int]] = []
    for a, n in sorted({(int(a), int(n)) for a, n in ranges if n > 0}):
        if out and a - out[-1][1] <= gap and a + n - out[-1][0] <= top:
            out[-1][1] = max(out[-1][1], a + n)
        else:
            out.append([a, a + n])
    return [(a, b - a) for a, b in out]


class Band:
    """Una banda remota. `level` elige una versión reducida del archivo (None = resolución completa)."""

    def __init__(self, fh: RangeFile, level: int | None = None):
        import rasterio

        self.fh = fh
        name = f"serie_{next(_COUNTER)}.tif"                     # nombre propio: rasterio registra un lector por nombre

        def opener(path, mode="rb", *a, **k):
            if not str(path).replace("\\", "/").endswith(name):  # archivos auxiliares (.aux.xml, .ovr) que no existen
                raise FileNotFoundError(path)
            return _View(fh)

        # rasterio.open(objeto) copiaría el archivo entero a memoria; con opener lee por partes
        self._env = rasterio.Env(GDAL_DISABLE_READDIR_ON_OPEN="EMPTY_DIR", GDAL_CACHEMAX=32)
        self._env.__enter__()
        try:
            self.ds = rasterio.open(name, opener=opener, **({} if level is None else {"overview_level": level}))
        except Exception:
            self._env.__exit__(None, None, None)
            raise fh.error or ReadError("El archivo remoto no es un GeoTIFF legible") from None
        if self.ds.crs is None:
            raise ReadError("El archivo no tiene sistema de coordenadas")

    def __enter__(self):
        return self

    def __exit__(self, *exc):
        self.ds.close()
        self._env.__exit__(None, None, None)
        self.fh.chunks = []

    def locate(self, x, y):
        """Fila y columna de puntos dados en el sistema de coordenadas del archivo; −1 fuera de la imagen."""
        inv = ~self.ds.transform
        col = np.floor(inv.a * x + inv.b * y + inv.c).astype(np.int64)
        row = np.floor(inv.d * x + inv.e * y + inv.f).astype(np.int64)
        out = (row < 0) | (col < 0) | (row >= self.ds.height) | (col >= self.ds.width)
        row[out] = col[out] = -1
        return row, col

    def _range(self, i, j):
        off = self.ds.get_tag_item(f"BLOCK_OFFSET_{j}_{i}", "TIFF", bidx=1)
        size = self.ds.get_tag_item(f"BLOCK_SIZE_{j}_{i}", "TIFF", bidx=1)
        return (int(off), int(size)) if off and size else None

    def sample(self, row, col) -> np.ndarray:
        """Valor de cada punto (vecino más cercano). NaN fuera de la imagen o con nodata.

        Recorre las filas de bloques de una en una: en memoria solo hay una franja."""
        from rasterio.windows import Window

        out = np.full(row.shape, np.nan)
        bh, bw = self.ds.block_shapes[0]
        ok = np.flatnonzero(row >= 0)
        bi = row[ok] // bh
        strips = []                                              # (fila de bloques, puntos, columnas de bloque, rangos)
        for i in np.unique(bi):
            pts = ok[bi == i]
            cols = np.unique(col[pts] // bw)
            strips.append((int(i), pts, cols, [r for r in (self._range(int(i), int(j)) for j in cols) if r]))
        k = 0
        while k < len(strips):
            group, total = [], 0                                 # varias franjas por petición, hasta MAX_RANGE
            while k < len(strips) and (not group or total + sum(n for _, n in strips[k][3]) <= MAX_RANGE):
                group.append(strips[k])
                total += sum(n for _, n in strips[k][3])
                k += 1
            self.fh.prefetch([r for s in group for r in s[3]])
            for i, pts, cols, _ in group:
                for j in cols:
                    p = pts[col[pts] // bw == j]
                    win = Window(int(j) * bw, i * bh, min(bw, self.ds.width - int(j) * bw), min(bh, self.ds.height - i * bh))
                    try:
                        block = self.ds.read(1, window=win)
                    except Exception:
                        raise self.fh.error or ReadError("No se pudo leer un bloque de la imagen") from None
                    out[p] = block[row[p] - i * bh, col[p] - int(j) * bw]
            self.fh.drop()
        if self.ds.nodata is not None:
            out[out == self.ds.nodata] = np.nan
        return out
