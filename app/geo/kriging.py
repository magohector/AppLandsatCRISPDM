"""Kriging ordinario por bloques sobre una malla, con variograma ajustado."""
from __future__ import annotations

from dataclasses import dataclass
from typing import Callable

import numpy as np
from pykrige.ok import OrdinaryKriging


class JobCancelled(Exception):
    """El trabajo fue cancelado por el usuario."""


@dataclass
class KrigingResult:
    z: np.ndarray
    ss: np.ndarray
    variogram: dict


def _flat(a) -> np.ndarray:
    return np.asarray(np.ma.filled(np.ma.asarray(a, dtype=np.float64), np.nan)).ravel()


def krige_blocks(x, y, values, gx, gy, mask: np.ndarray | None = None,
                 variogram_model: str = "spherical", nlags: int = 450,
                 block_size: int = 5000,
                 progress_cb: Callable[[int, int], None] | None = None,
                 should_cancel: Callable[[], bool] | None = None) -> KrigingResult:
    x = np.asarray(x, dtype=np.float64).ravel()
    y = np.asarray(y, dtype=np.float64).ravel()
    v = np.asarray(values, dtype=np.float64).ravel()
    if v.size < 3:
        raise ValueError("Se necesitan al menos 3 muestras para kriging")
    gx = np.asarray(gx, dtype=np.float64).ravel()
    gy = np.asarray(gy, dtype=np.float64).ravel()

    ok = OrdinaryKriging(x, y, v, variogram_model=variogram_model, nlags=nlags,
                         enable_plotting=False, coordinates_type="euclidean")

    n_total = gx.size
    z = np.full(n_total, np.nan)
    ss = np.full(n_total, np.nan)
    idx = np.arange(n_total) if mask is None else np.flatnonzero(np.asarray(mask, dtype=bool))
    total = int(idx.size)
    done = 0
    for start in range(0, total, block_size):
        if should_cancel and should_cancel():
            raise JobCancelled("Kriging cancelado")
        b = idx[start:start + block_size]
        zb, ssb = ok.execute("points", gx[b], gy[b])
        z[b] = _flat(zb)
        ss[b] = _flat(ssb)
        done += b.size
        if progress_cb:
            progress_cb(done, total)

    params = np.asarray(ok.variogram_model_parameters, dtype=np.float64)
    lags = np.asarray(ok.lags, dtype=np.float64)
    fitted = np.asarray(ok.variogram_function(ok.variogram_model_parameters, ok.lags),
                        dtype=np.float64)
    sill = range_ = nugget = None
    if params.size == 3:
        sill = float(params[0] + params[2])
        range_ = float(params[1])
        nugget = float(params[2])
    elif params.size == 2:
        nugget = float(params[1])

    variogram = {
        "model": variogram_model,
        "lags": lags.tolist(),
        "semivariance": np.asarray(ok.semivariance, dtype=np.float64).tolist(),
        "fitted": {"lags": lags.tolist(), "values": fitted.tolist()},
        "params": params.tolist(),
        "sill": sill,
        "range": range_,
        "nugget": nugget,
    }
    if nlags > v.size:
        variogram["warning"] = (
            f"nlags={nlags} supera el número de muestras ({v.size}); "
            "se recomienda un valor entre 20 y 50."
        )
    return KrigingResult(z=z, ss=ss, variogram=variogram)
