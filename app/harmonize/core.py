"""Armonización de dos satélites: emparejamiento espectral, malla común, ajuste lineal por banda, validación con puntos
reservados y fusión. Solo numpy, pandas y scipy: no depende de Flask ni de la base de datos."""
from __future__ import annotations

import re

import numpy as np
import pandas as pd

from ..validation.spatial import block_ids

# Bandas homólogas por región del espectro. El NÚMERO de banda no es comparable entre satélites: la banda 1 es azul en
# Landsat 7 y roja en MODIS. Cada región lista los números de banda del sensor, por orden de preferencia.
SPECTRAL = ("azul", "verde", "rojo", "nir", "swir1", "swir2")
SENSORS = {
    "landsat7": {"label": "Landsat 4-7 (TM/ETM+)", "pixel_m": 30.0,
                 "bands": {"azul": ["1"], "verde": ["2"], "rojo": ["3"], "nir": ["4"], "swir1": ["5"],
                           "swir2": ["7"]}},
    "landsat8": {"label": "Landsat 8-9 (OLI)", "pixel_m": 30.0,
                 "bands": {"azul": ["2"], "verde": ["3"], "rojo": ["4"], "nir": ["5"], "swir1": ["6"],
                           "swir2": ["7"]}},
    "modis": {"label": "MODIS (Terra/Aqua)", "pixel_m": 500.0,
              "bands": {"azul": ["3"], "verde": ["4"], "rojo": ["1"], "nir": ["2"], "swir1": ["6"],
                        "swir2": ["7"]}},
    "sentinel2": {"label": "Sentinel-2 (MSI)", "pixel_m": 10.0,
                  "bands": {"azul": ["2"], "verde": ["3"], "rojo": ["4"], "nir": ["8a", "8"], "swir1": ["11"],
                            "swir2": ["12"]}},
}
MODES = ("conjunto", "promedio", "referencia")
MIN_COMMON = 30          # celdas coincidentes mínimas para ajustar y validar
MIN_R = 0.5              # correlación mínima en validación para considerar fiable el ajuste de una banda
_BAND = re.compile(r"^b(?:and)?_?0*(\d+a?)$", re.I)


def detect_sensor(filename: str) -> str | None:
    """Satélite según el nombre del archivo; None si no se reconoce o si ya es un dataset armonizado."""
    low = filename.lower()
    if "armoniz" in low:
        return None
    if re.search(r"landsat[-_ ]?[89]|lc0[89]", low):
        return "landsat8"
    if "landsat" in low or re.search(r"le07|lt0[45]", low):
        return "landsat7"
    if re.search(r"modis|mod09|myd09|mcd43", low):
        return "modis"
    if re.search(r"sentinel[-_ ]?2|(^|[^a-z0-9])s2", low):
        return "sentinel2"
    return None


def spectral_columns(columns, sensor: str) -> dict[str, str]:
    """{región espectral: columna del dataset} según la numeración de bandas del sensor."""
    by_num = {}
    for c in columns:
        m = _BAND.match(str(c))
        if m:
            by_num.setdefault(m.group(1).lower(), str(c))
    out = {}
    for region, nums in SENSORS[sensor]["bands"].items():
        col = next((by_num[n] for n in nums if n in by_num), None)
        if col:
            out[region] = col
    return out


def reflectance_factor(df: pd.DataFrame, cols: list[str], sensor: str) -> float:
    """Factor para pasar a reflectancia 0-1. MODIS y Sentinel-2 se distribuyen como DN × 10 000."""
    med = float(np.nanmedian(df[cols].to_numpy(float)))
    if not np.isfinite(med):
        raise ValueError(f"Las bandas de {SENSORS[sensor]['label']} no tienen datos")
    if med <= 2:
        return 1.0
    if sensor.startswith("landsat"):
        raise ValueError("Las bandas de Landsat están en DN sin convertir: use reflectancia (módulo Reflectancia)")
    return 1e-4


# ------------------------------------------------------------------ paso 1: malla común
def spacing(x, y) -> float:
    """Separación típica entre puntos (mediana de la distancia al vecino más cercano), en metros."""
    from scipy.spatial import cKDTree

    pts = np.unique(np.column_stack([x, y]), axis=0)
    if len(pts) < 2:
        raise ValueError("Se necesitan al menos dos puntos distintos por dataset")
    q = pts if len(pts) <= 20_000 else pts[np.random.default_rng(0).choice(len(pts), 20_000, replace=False)]
    return float(np.median(cKDTree(pts).query(q, k=2)[0][:, 1]))


def pixel_size(step: float, sensor: str) -> float:
    """Tamaño de píxel del dataset. Una malla densa puede ser más fina que el píxel nominal (450 m en la app); si los
    puntos están más separados que el píxel (estaciones), el tamaño es el nominal."""
    return min(step, SENSORS[sensor]["pixel_m"])


def to_cells(df: pd.DataFrame, value_cols: list[str], x0: float, y0: float, cell: float) -> pd.DataFrame:
    """Promedia los puntos por celda de lado `cell`. Índice (ix, iy); columnas x, y (centroide), n y los valores."""
    ix = np.floor((df["x"].to_numpy(float) - x0) / cell + 0.5).astype(np.int64)
    iy = np.floor((df["y"].to_numpy(float) - y0) / cell + 0.5).astype(np.int64)
    g = df[["x", "y", *value_cols]].groupby([ix, iy])
    out = g.mean()
    out["n"] = g.size()
    out.index.names = ["ix", "iy"]
    return out


# ------------------------------------------------------------------ paso 2: ajuste por banda
def holdout(x, y, fraction: float, block_m: float, seed: int) -> tuple[np.ndarray, str]:
    """Máscara de las celdas reservadas para validar. Con block_m > 0 se reservan bloques cuadrados enteros, porque las
    celdas vecinas no son independientes; si hay menos de 5 bloques se reservan celdas sueltas al azar."""
    n = len(x)
    rng = np.random.default_rng(seed)
    want = max(1, int(round(n * fraction)))
    if block_m > 0:
        b = block_ids(np.asarray(x, float), np.asarray(y, float), block_m)
        blocks = np.unique(b)
        if len(blocks) >= 5:
            mask = np.zeros(n, bool)
            for blk in rng.permutation(blocks)[:-1]:          # siempre queda al menos un bloque para ajustar
                if mask.sum() >= want:
                    break
                mask |= b == blk
            return mask, f"bloques de {block_m / 1000:g} km"
    mask = np.zeros(n, bool)
    mask[rng.permutation(n)[:want]] = True
    return mask, "celdas al azar"


def fit_line(src, ref) -> tuple[float, float]:
    """Mínimos cuadrados ref ≈ ganancia · src + desplazamiento."""
    src, ref = np.asarray(src, float), np.asarray(ref, float)
    var = float(np.var(src))
    if var <= 1e-18:
        raise ValueError("la banda es constante en los puntos de ajuste")
    gain = float(np.mean((src - src.mean()) * (ref - ref.mean())) / var)
    return gain, float(ref.mean() - gain * src.mean())


def corr(a, b) -> float | None:
    a, b = np.asarray(a, float), np.asarray(b, float)
    if len(a) < 3 or a.std() < 1e-12 or b.std() < 1e-12:
        return None
    return float(np.corrcoef(a, b)[0, 1])


def agreement(ref, est) -> dict:
    """Error de `est` respecto a la referencia. sesgo = media(est − ref)."""
    ref, est = np.asarray(ref, float), np.asarray(est, float)
    d = est - ref
    sst = float(np.sum((ref - ref.mean()) ** 2))
    return {"sesgo": float(d.mean()), "rmse": float(np.sqrt(np.mean(d ** 2))), "mae": float(np.abs(d).mean()),
            "r2": float(1 - np.sum(d ** 2) / sst) if sst > 0 else None}


def calibrate(ref: pd.DataFrame, src: pd.DataFrame, regions: list[str], test: np.ndarray) -> list[dict]:
    """Ajusta cada banda con las celdas ~test y compara antes y después en las celdas test."""
    out = []
    for r in regions:
        a, s = ref[r].to_numpy(float), src[r].to_numpy(float)
        good = np.isfinite(a) & np.isfinite(s)
        tr, te = good & ~test, good & test
        if tr.sum() < 10 or te.sum() < 5:
            raise ValueError(f"Banda {r}: muy pocas celdas coincidentes con dato ({tr.sum()} de ajuste, "
                             f"{te.sum()} de validación)")
        try:
            gain, offset = fit_line(s[tr], a[tr])
        except ValueError as exc:
            raise ValueError(f"Banda {r}: {exc}") from None
        before, after = agreement(a[te], s[te]), agreement(a[te], gain * s[te] + offset)
        rv = corr(a[te], s[te])
        notes = []
        if gain <= 0:
            notes.append("ganancia negativa: los satélites varían en sentido contrario")
        if rv is None or rv < MIN_R:
            notes.append("correlación baja: el ajuste corrige el sesgo, pero no reproduce la variación")
        reliable, helps = not notes, after["rmse"] < before["rmse"]
        if not helps:
            notes.append("los satélites ya concuerdan: no hace falta ajustar" if reliable
                         else "el ajuste no reduce el error")
        out.append({"banda": r, "ganancia": gain, "desplazamiento": offset, "n_ajuste": int(tr.sum()),
                    "n_validacion": int(te.sum()), "r_ajuste": corr(a[tr], s[tr]), "r_validacion": rv,
                    "antes": before, "despues": after,
                    "mejora_rmse_pct": 100 * (1 - after["rmse"] / before["rmse"]) if before["rmse"] > 0 else None,
                    "fiable": reliable, "ayuda": helps, "avisos": notes})
    return out


# ------------------------------------------------------------------ fusión
def merge(ref: pd.DataFrame, adj: pd.DataFrame, regions: list[str], mode: str) -> pd.DataFrame:
    """Une las celdas de ambos satélites. 'referencia': manda la referencia y el otro, ya ajustado, rellena los huecos.
    'promedio': media de los dos donde coinciden."""
    a, b = ref[regions], adj[regions]
    if mode == "referencia":
        return a.combine_first(b)[regions]
    if mode == "promedio":
        idx = a.index.union(b.index)
        sa, sb = a.reindex(idx), b.reindex(idx)
        return ((sa + sb) / 2).combine_first(sa).combine_first(sb)[regions]
    raise ValueError("Modo de unión no válido")


def harmonize(ref: pd.DataFrame, other: pd.DataFrame, sensor_ref: str, sensor_other: str, target: str | None, cfg: dict,
              log=lambda m: None, step=lambda i, m: None) -> dict:
    """Ejecuta los pasos 1 y 2, valida y une. `ref` y `other` traen x, y (EPSG:3857), bandas y, si lo hay, el objetivo.

    Modo 'conjunto' (por omisión): cada celda reúne las bandas de los dos satélites en columnas propias
    (landsat7_band1, modis_band1...). Los modos 'promedio' y 'referencia' las funden en una sola serie.
    Devuelve {"dataset": DataFrame, "celdas": DataFrame, "resumen": dict}."""
    if sensor_ref == sensor_other:
        raise ValueError("Elija dos satélites diferentes")
    if target and target not in ref and target not in other:
        raise ValueError(f"Ningún dataset tiene la variable objetivo «{target}»")
    cr, co = spectral_columns(ref.columns, sensor_ref), spectral_columns(other.columns, sensor_other)
    regions = [r for r in SPECTRAL if r in cr and r in co]
    if not regions:
        raise ValueError("Los datasets no tienen bandas homólogas (se esperan columnas band1, band2… o B02, B03…)")
    log("Bandas homólogas: " + " · ".join(f"{r} {cr[r]}↔{co[r]}" for r in regions))

    # mismas unidades antes de comparar: reflectancia 0-1
    fr = reflectance_factor(ref, [cr[r] for r in regions], sensor_ref)
    fo = reflectance_factor(other, [co[r] for r in regions], sensor_other)
    for name, f in (("referencia", fr), ("otro", fo)):
        if f != 1:
            log(f"Unidades ({name}): DN × {f:g} → reflectancia 0-1")
    mode, only_common = cfg.get("combine", "conjunto"), bool(cfg.get("only_common", True))
    joint = mode == "conjunto"
    if mode not in MODES:
        raise ValueError("Modo de unión no válido")

    def others(df, cols):                            # bandas sin homóloga (p. ej. la térmica de Landsat)
        return sorted((str(c) for c in df.columns if _BAND.match(str(c)) and c not in cols.values()), key=_band_key)

    extra = others(ref, cr) if joint or cfg.get("keep_extra") else []
    extra_o = others(other, co) if joint else []

    def prepare(df, cols, factor, extras):
        out = pd.DataFrame({"x": df["x"].to_numpy(float), "y": df["y"].to_numpy(float)})
        for r in regions:
            out[r] = df[cols[r]].to_numpy(float) * factor
        for c in extras:
            out[c] = df[c].to_numpy(float) * factor
        if target and target in df:
            out[target] = df[target].to_numpy(float)
        return out.replace([np.inf, -np.inf], np.nan)

    A, B = prepare(ref, cr, fr, extra), prepare(other, co, fo, extra_o)

    step(1, "Malla común")
    sa, sb = spacing(A.x, A.y), spacing(B.x, B.y)
    pa, pb = pixel_size(sa, sensor_ref), pixel_size(sb, sensor_other)
    auto = not cfg.get("cell_m")
    cell = max(pa, pb) if auto else float(cfg["cell_m"])
    if cell < max(pa, pb) * 0.999:
        raise ValueError(f"La celda ({cell:g} m) es menor que el píxel más grueso ({max(pa, pb):g} m)")
    ref_coarse = pa >= pb
    anchor = (A if ref_coarse else B).iloc[0]
    log(f"Malla común: celda de {cell:g} m" + (" (automática: el píxel más grueso)" if auto else "")
        + f" · separación entre puntos: referencia {sa:g} m, otro {sb:g} m")

    def grid(df, sp_):
        cols = [c for c in df.columns if c not in ("x", "y")]
        g = to_cells(df, cols, float(anchor.x), float(anchor.y), cell)
        need = max(1.0, (cell / sp_) ** 2) * float(cfg.get("min_coverage", 0.5))
        keep = g["n"] >= need - 1e-9
        return g[keep], int((~keep).sum())

    ga, low_a = grid(A, sa)
    gb, low_b = grid(B, sb)
    log(f"Celdas: referencia {len(ga)} (de {len(A)} puntos), otro {len(gb)} (de {len(B)} puntos)"
        + (f" · descartadas por cobertura: {low_a} y {low_b}" if low_a or low_b else ""))
    common = ga[regions].dropna().index.intersection(gb[regions].dropna().index)
    if len(common) < MIN_COMMON:
        raise ValueError(f"Solo {len(common)} celdas coinciden entre los satélites (mínimo {MIN_COMMON}). Revise que "
                         "cubran la misma zona, aumente la celda o baje la cobertura mínima")

    step(2, "Ajuste por banda")
    # coordenadas de la celda: los puntos del dataset grueso; si no hay, el centroide de los del fino
    first, second = (ga, gb) if ref_coarse else (gb, ga)
    xy = first[["x", "y"]].combine_first(second[["x", "y"]])
    cx = xy.loc[common]
    test, how = holdout(cx.x, cx.y, float(cfg.get("holdout", 0.3)), float(cfg.get("block_m", 20_000)),
                        int(cfg.get("seed", 2025)))
    log(f"Celdas coincidentes: {len(common)} → {int((~test).sum())} para ajustar y {int(test.sum())} reservadas para "
        f"validar ({how})")
    bands = calibrate(ga.loc[common], gb.loc[common], regions, test)
    for b in bands:
        log(f"  {b['banda']}: y = {b['ganancia']:.4f}·x {b['desplazamiento']:+.4f} · validación: RMSE "
            f"{b['antes']['rmse']:.4f} → {b['despues']['rmse']:.4f}, sesgo {b['antes']['sesgo']:+.4f} → "
            f"{b['despues']['sesgo']:+.4f}, r = {b['r_validacion'] if b['r_validacion'] is None else round(b['r_validacion'], 2)}"
            + ((" · " if b["fiable"] else " · AVISO: ") + "; ".join(b["avisos"]) if b["avisos"] else ""))

    step(3, "Unión")
    adj = gb[regions].copy()
    if only_common and mode == "referencia":
        raise ValueError("Con solo celdas coincidentes y «manda la referencia» el resultado sería la referencia sin "
                         "cambios: use el promedio o incluya todas las celdas")
    for b in bands:
        # sin mejora en validación no se toca el dato. En el conjunto cada satélite tiene su columna, así que un ajuste
        # poco fiable tampoco se aplica; al fundirlos sí, porque sin él se mezclarían dos niveles distintos
        b["aplicado"] = b["ayuda"] and (b["fiable"] or not joint)
        if b["aplicado"]:
            adj[b["banda"]] = b["ganancia"] * gb[b["banda"]] + b["desplazamiento"]
    log("Ajuste aplicado a: " + (", ".join(b["banda"] for b in bands if b["aplicado"]) or "ninguna banda")
        + " · sin cambios: " + (", ".join(b["banda"] for b in bands if not b["aplicado"]) or "ninguna"))
    rename = {r: cr[r] for r in regions}             # nombres de las columnas de bandas comunes en la salida
    if joint:
        idx = common if only_common else ga.index.union(gb.index)
        left = ga[regions + extra].rename(columns={r: f"{sensor_ref}_{cr[r]}" for r in regions}
                                          | {c: f"{sensor_ref}_{c}" for c in extra})
        right = pd.concat([adj, gb[extra_o]], axis=1).rename(
            columns={r: f"{sensor_other}_{co[r]}" for r in regions} | {c: f"{sensor_other}_{c}" for c in extra_o})
        out = pd.concat([left.reindex(idx), right.reindex(idx)], axis=1)
        columns = [f"{s}_{c}" for s, cols in ((sensor_ref, [*cr.values(), *extra]), (sensor_other, [*co.values(), *extra_o]))
                   for c in sorted((c for c in cols if f"{s}_{c}" in out), key=_band_key)]
        reflective = [f"{sensor_ref}_{cr[r]}" for r in regions] + [f"{sensor_other}_{co[r]}" for r in regions]
    else:
        out = merge(ga.loc[common], adj.loc[common], regions, mode) if only_common else merge(ga, adj, regions, mode)
        for c in extra:
            out[c] = ga[c].reindex(out.index)
        out = out.rename(columns=rename)
        columns, reflective = sorted([*rename.values(), *extra], key=_band_key), list(rename.values())
    in_a, in_b = out.index.isin(ga.index), out.index.isin(gb.index)
    origin = np.where(in_a & in_b, "ambos", np.where(in_a, "referencia", "otro"))
    conflict = 0
    if target:
        ta = ga[target].reindex(out.index) if target in ga else pd.Series(np.nan, index=out.index)
        tb = gb[target].reindex(out.index) if target in gb else pd.Series(np.nan, index=out.index)
        both = ta.notna() & tb.notna()
        conflict = int((both & ((ta - tb).abs() > 1e-6 * ta.abs().clip(lower=1))).sum())
        out[target] = ta.combine_first(tb)
    if conflict:
        log(f"AVISO: «{target}» difiere entre los datasets en {conflict} celdas; se usa el valor de la referencia")

    pos = xy.reindex(out.index)
    cells = pd.DataFrame({"x": pos.x, "y": pos.y, "origen": origin}, index=out.index)
    cells["conjunto"] = pd.Series(np.where(test, "validacion", "ajuste"), index=common).reindex(out.index).fillna("")
    for r in regions:
        cells[f"{r}_referencia"] = ga[r].reindex(out.index)
        cells[f"{r}_otro"] = gb[r].reindex(out.index)
        cells[f"{r}_otro_ajustado"] = adj[r].reindex(out.index)
    if target:
        cells[target] = out[target]

    # con todas las celdas, el conjunto deja vacías las bandas del satélite que falta: Preparación decide qué hacer
    full = out[columns if joint else list(rename.values())].notna().all(axis=1)
    usable = (pd.Series(True, index=out.index) if joint and not only_common else full)
    if target:
        usable &= out[target].notna()
    usable = usable.to_numpy()
    ds = out.copy()
    ds.insert(0, "longitude", pos.y)                # misma estructura que landsat_model.csv (latitude = este, X)
    ds.insert(0, "latitude", pos.x)
    order = ["latitude", "longitude", *columns, *([target] if target else [])]
    ds = ds.loc[usable, order].sort_values(["latitude", "longitude"]).reset_index(drop=True)
    if ds.empty:
        raise ValueError(f"Ninguna celda tiene a la vez las bandas y «{target}»" if target else
                         "Ninguna celda tiene todas las bandas")
    cnt = pd.Series(origin[usable]).value_counts()
    negative = int((ds[reflective] < 0).any(axis=1).sum())
    if negative:
        log(f"AVISO: {negative} filas con alguna reflectancia negativa")
    log(f"Dataset unido ({mode}, {'solo celdas coincidentes' if only_common else 'todas las celdas'}): {len(ds)} filas × {len(columns)} bandas"
        + (f" con «{target}»" if target else " sin variable objetivo") + f" · en ambos {cnt.get('ambos', 0)}, solo referencia "
        f"{cnt.get('referencia', 0)}, solo el otro {cnt.get('otro', 0)} · celdas sin uso: {int((~usable).sum())}")
    summary = {
        "satelites": {"referencia": sensor_ref, "otro": sensor_other},
        "bandas_homologas": [{"banda": r, "referencia": cr[r], "otro": co[r]} for r in regions],
        "factores": {"referencia": fr, "otro": fo},
        "malla": {"celda_m": cell, "automatica": auto, "separacion_referencia_m": sa, "separacion_otro_m": sb,
                  "celdas_referencia": len(ga), "celdas_otro": len(gb), "descartadas_cobertura": [low_a, low_b]},
        "coincidentes": {"total": len(common), "ajuste": int((~test).sum()), "validacion": int(test.sum()),
                         "reserva": how},
        "bandas": bands, "objetivo": target, "objetivo_distinto": conflict, "modo": mode, "solo_coincidentes": only_common,
        "bandas_extra": extra + extra_o, "columnas": columns,
        "reflectancia_negativa": negative,
        "filas": {"total": len(ds), "ambos": int(cnt.get("ambos", 0)), "referencia": int(cnt.get("referencia", 0)),
                  "otro": int(cnt.get("otro", 0)), "celdas_sin_uso": int((~usable).sum())},
    }
    return {"dataset": ds, "celdas": cells.reset_index(drop=True), "resumen": summary}


def _band_key(col: str):
    m = _BAND.match(col)
    num = re.match(r"\d+", m.group(1))
    return int(num.group()), m.group(1)
