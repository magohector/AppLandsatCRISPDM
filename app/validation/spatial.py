"""Validación cruzada aleatoria y espacial por bloques, predicciones fuera de pliegue y comparación pareada.

Idea: las estaciones vecinas tienen irradiancia parecida (autocorrelación espacial). Con una partición aleatoria,
cada estación de prueba tiene vecinas casi iguales en el entrenamiento y el error estimado es optimista. Con bloques
espaciales de lado ≥ rango del variograma, el pliegue de prueba queda lejos del de entrenamiento y el error estima
mejor lo que pasará al predecir en zonas sin estaciones (el mapa de irradiancia de Nariño).

Para comparar fuentes (Landsat vs MODIS) se usan las MISMAS estaciones y los MISMOS pliegues; así la diferencia de
error por estación es pareada y se prueba con Wilcoxon de rangos con signo.
"""
from __future__ import annotations

import numpy as np
import pandas as pd

from app.ml.metrics import regression_metrics
from app.ml.prepare import make_pipeline

COORD_DECIMALS = 1          # emparejamiento de estaciones: coordenadas EPSG:3857 redondeadas a 0,1 m


class Cancelled(Exception):
    pass


# ------------------------------------------------------------------ pliegues
def folds_random(n: int, k: int, seed: int) -> np.ndarray:
    """k pliegues aleatorios de tamaño casi igual."""
    k = _check_k(n, k)
    rng = np.random.default_rng(seed)
    f = np.empty(n, dtype=int)
    f[rng.permutation(n)] = np.arange(n) % k
    return f


def block_ids(x, y, size: float) -> np.ndarray:
    """Bloque cuadrado de lado `size` (m) al que pertenece cada punto (código entero único)."""
    if size <= 0:
        raise ValueError("El lado del bloque debe ser positivo")
    bx = np.floor(np.asarray(x, float) / size).astype(np.int64)
    by = np.floor(np.asarray(y, float) / size).astype(np.int64)
    return (bx - bx.min()) * (by.max() - by.min() + 1) + (by - by.min())


def folds_spatial(x, y, size: float, k: int, seed: int) -> np.ndarray:
    """k pliegues formados por bloques enteros, balanceados en número de estaciones.

    Los bloques se barajan (semilla) y se asignan, del más poblado al menos, al pliegue con menos estaciones.
    Si hay menos bloques que k, se usan tantos pliegues como bloques (mínimo 2)."""
    b = block_ids(x, y, size)
    uniq, counts = np.unique(b, return_counts=True)
    if uniq.size < 2:
        raise ValueError(f"Con bloques de {size / 1000:g} km todas las estaciones caen en un solo bloque")
    k = min(_check_k(len(b), k), uniq.size)
    rng = np.random.default_rng(seed)
    order = rng.permutation(uniq.size)
    order = order[np.argsort(-counts[order], kind="stable")]
    load = np.zeros(k, dtype=int)
    fold_of_block = {}
    for i in order:
        f = int(np.argmin(load))
        fold_of_block[uniq[i]] = f
        load[f] += counts[i]
    return np.array([fold_of_block[v] for v in b], dtype=int)


def _check_k(n: int, k: int) -> int:
    k = int(k)
    if k < 2:
        raise ValueError("Se necesitan al menos 2 pliegues")
    if n < 2 * k:
        raise ValueError(f"Muy pocas estaciones ({n}) para {k} pliegues")
    return k


def nearest_train_distance(x, y, folds) -> np.ndarray:
    """Distancia de cada estación a la estación de entrenamiento más cercana en su partición (m)."""
    from scipy.spatial import cKDTree

    x, y, folds = np.asarray(x, float), np.asarray(y, float), np.asarray(folds)
    out = np.empty(len(x))
    for f in np.unique(folds):
        test = folds == f
        tree = cKDTree(np.c_[x[~test], y[~test]])
        out[test] = tree.query(np.c_[x[test], y[test]])[0]
    return out


# ------------------------------------------------------------------ variograma (sugiere el lado del bloque)
VARIOGRAM_SAMPLE = 3000     # PyKrige calcula todas las distancias por pares (memoria ∝ n²): se usa una muestra


def variogram_range(x, y, v, model: str = "spherical", nlags: int = 20, seed: int = 0) -> dict:
    """Rango del variograma experimental de la variable objetivo (PyKrige). None si no se puede ajustar."""
    try:
        from pykrige.ok import OrdinaryKriging

        x, y, v = np.asarray(x, float), np.asarray(y, float), np.asarray(v, float)
        if x.size > VARIOGRAM_SAMPLE:
            idx = np.random.default_rng(seed).choice(x.size, VARIOGRAM_SAMPLE, replace=False)
            x, y, v = x[idx], y[idx], v[idx]
        ok = OrdinaryKriging(x, y, v, variogram_model=model, nlags=nlags, enable_plotting=False,
                             coordinates_type="euclidean")
        p = np.asarray(ok.variogram_model_parameters, float)
        return {"model": model, "range": float(p[1]), "sill": float(p[0] + p[2]), "nugget": float(p[2]),
                "n": int(x.size), "lags": np.asarray(ok.lags, float).tolist(),
                "semivariance": np.asarray(ok.semivariance, float).tolist(),
                "fitted": np.asarray(ok.variogram_function(ok.variogram_model_parameters, ok.lags), float).tolist()}
    except Exception as exc:          # pocas estaciones, varianza nula, etc.
        return {"model": model, "range": None, "error": str(exc)[:200]}


# ------------------------------------------------------------------ predicción fuera de pliegue
def oof_predict(X: np.ndarray, y: np.ndarray, folds: np.ndarray, model: dict, should_cancel=lambda: False,
                xy: np.ndarray | None = None, buffer_m: float = 0.0) -> dict:
    """Entrena el mismo pipeline (escalador ajustado solo con el pliegue de entrenamiento) en cada pliegue.

    Con buffer_m > 0 (y xy), se quitan del entrenamiento las estaciones a menos de buffer_m de cualquier estación
    de prueba: zona de exclusión que evita vecinas inmediatas en el borde de los bloques."""
    from scipy.spatial import cKDTree

    pred = np.full(len(y), np.nan)
    per_fold = []
    excluded = 0
    for f in np.unique(folds):
        if should_cancel():
            raise Cancelled()
        test = folds == f
        train = ~test
        if buffer_m > 0 and xy is not None:
            d, _ = cKDTree(xy[test]).query(xy[train])
            keep = np.flatnonzero(train)[d >= buffer_m]
            excluded += int(train.sum() - keep.size)
            train = np.zeros(len(y), dtype=bool)
            train[keep] = True
            if train.sum() < 10:
                raise ValueError(f"La zona de exclusión de {buffer_m / 1000:g} km deja menos de 10 estaciones de "
                                 "entrenamiento")
        pipe = make_pipeline(model.get("scaler", "minmax"), model.get("kernel", "rbf"),
                             **{k: v for k, v in model.items() if k not in ("scaler", "kernel")})
        pipe.fit(X[train], y[train])
        pred[test] = pipe.predict(X[test])
        m = regression_metrics(y[test], pred[test])
        m.update(pliegue=int(f), n=int(test.sum()), n_entrenamiento=int(train.sum()))
        per_fold.append(m)
    overall = regression_metrics(y, pred)
    rm = np.array([m["rmse"] for m in per_fold])
    overall.update(rmse_pliegues_media=float(rm.mean()), rmse_pliegues_sd=float(rm.std(ddof=1)) if rm.size > 1 else 0.0,
                   excluidas_por_pliegue=excluded / max(len(per_fold), 1))
    return {"pred": pred, "per_fold": per_fold, "metrics": overall}


def paired_test(y, pred_a, pred_b, groups=None) -> dict:
    """Wilcoxon de rangos con signo sobre |error_a| − |error_b|.

    Por estación (p_valor) y, si se dan `groups` (bloques espaciales), sobre la diferencia media por bloque
    (p_bloques). Las estaciones vecinas no son independientes: p_bloques es la prueba prudente."""
    from scipy.stats import wilcoxon

    ea, eb = np.abs(np.asarray(pred_a) - y), np.abs(np.asarray(pred_b) - y)
    d = ea - eb
    out = {"n": int(d.size), "mediana_diferencia": float(np.median(d)), "media_diferencia": float(d.mean()),
           "gana_a": int((d < 0).sum()), "gana_b": int((d > 0).sum()), "empates": int((d == 0).sum()),
           "p_bloques": None, "n_bloques": None}
    if np.count_nonzero(d) < 10:
        out.update(estadistico=None, p_valor=None, nota="Muy pocas diferencias no nulas para la prueba")
        return out
    res = wilcoxon(ea, eb, zero_method="wilcox", alternative="two-sided")
    out.update(estadistico=float(res.statistic), p_valor=float(res.pvalue))
    if groups is not None:
        dm = pd.Series(d).groupby(np.asarray(groups)).mean().to_numpy()
        out["n_bloques"] = int(dm.size)
        if np.count_nonzero(dm) >= 6:
            out["p_bloques"] = float(wilcoxon(dm, zero_method="wilcox", alternative="two-sided").pvalue)
    out["mejor"] = "a" if out["media_diferencia"] < 0 else "b" if out["media_diferencia"] > 0 else None
    return out


# ------------------------------------------------------------------ alineación de fuentes
def dedupe(df: pd.DataFrame) -> tuple[pd.DataFrame, int]:
    """Promedia las filas con las mismas coordenadas (redondeadas a 0,1 m). Devuelve (df, filas fusionadas)."""
    d = df.copy()
    d["_kx"] = d["x"].round(COORD_DECIMALS)
    d["_ky"] = d["y"].round(COORD_DECIMALS)
    if not d.duplicated(["_kx", "_ky"]).any():
        return d, 0
    g = d.groupby(["_kx", "_ky"], as_index=False).mean(numeric_only=True)
    return g, int(len(d) - len(g))


def align_sources(frames: dict[str, pd.DataFrame], target: str) -> tuple[pd.DataFrame, dict]:
    """Deja solo las estaciones presentes en todas las fuentes (por x, y) y verifica que el objetivo coincida.

    Devuelve un DataFrame con x, y, target y las columnas de cada fuente con prefijo «<fuente>:»."""
    keyed, merged = {}, {}
    for name, df in frames.items():
        keyed[name], merged[name] = dedupe(df)
    names = list(keyed)
    common = keyed[names[0]][["_kx", "_ky", "x", "y", target]]
    for name in names[1:]:
        common = common.merge(keyed[name][["_kx", "_ky", target]], on=["_kx", "_ky"], suffixes=("", f"__{name}"))
    info = {"estaciones_por_fuente": {n: int(len(keyed[n])) for n in names}, "estaciones_comunes": int(len(common)),
            "duplicados_promediados": merged}
    if len(common) == 0:
        raise ValueError("Las fuentes no tienen estaciones en común (coordenadas distintas)")
    mism = 0
    for name in names[1:]:
        mism += int((~np.isclose(common[target], common[f"{target}__{name}"])).sum())
    info["objetivo_distinto"] = mism
    if mism:
        raise ValueError(f"El objetivo no coincide en {mism} estaciones comunes: no son las mismas mediciones")
    out = common[["_kx", "_ky", "x", "y", target]].copy()
    for name in names:
        feats = [c for c in keyed[name].columns if c not in ("x", "y", target, "_kx", "_ky")]
        sub = keyed[name][["_kx", "_ky", *feats]].rename(columns={c: f"{name}:{c}" for c in feats})
        out = out.merge(sub, on=["_kx", "_ky"])
    return out.drop(columns=["_kx", "_ky"]).reset_index(drop=True), info


# ------------------------------------------------------------------ experimento
TEST_BLOCK_M = 20_000       # bloques para la prueba de Wilcoxon agregada (unidades más independientes)


def run_experiment(frames: dict[str, pd.DataFrame], features: dict[str, list[str]], target: str, cfg: dict,
                   log=lambda m: None, progress=lambda d, t: None, should_cancel=lambda: False) -> dict:
    """frames: fuente → DataFrame con x, y, objetivo y rasgos. features: fuente → columnas predictoras (pueden
    incluir x, y). cfg: k, seed, block_sizes (m), auto_block, buffer_m, model {...}, paired (bool)."""
    k, seed = int(cfg.get("k", 5)), int(cfg.get("seed", 2025))
    sizes = sorted({float(s) for s in cfg.get("block_sizes") or []})
    buffer_m = float(cfg.get("buffer_m") or 0.0)
    model = dict(cfg.get("model") or {})
    paired = bool(cfg.get("paired", True)) and len(frames) > 1
    if paired:
        data, info = align_sources(frames, target)
        log(f"Estaciones comunes a todas las fuentes: {info['estaciones_comunes']} "
            f"(por fuente: {info['estaciones_por_fuente']}); objetivo idéntico en todas")
        datasets = {n: data.rename(columns={f"{n}:{c}": c for c in features[n] if c not in ("x", "y")})
                    for n in frames}
    else:
        datasets, info = {}, {"estaciones_por_fuente": {}, "duplicados_promediados": {}}
        for n, f in frames.items():
            d, merged = dedupe(f)
            datasets[n] = d.drop(columns=["_kx", "_ky"]).reset_index(drop=True)
            info["estaciones_por_fuente"][n] = int(len(d))
            info["duplicados_promediados"][n] = merged
    for n, merged in info["duplicados_promediados"].items():
        if merged:
            log(f"Fuente {n}: {merged} filas con coordenadas repetidas se promediaron")
    base = next(iter(datasets.values()))
    vg = variogram_range(base["x"], base["y"], base[target], seed=seed)
    extent = float(max(np.ptp(base["x"]), np.ptp(base["y"])))
    if vg.get("range"):
        log(f"Variograma esférico de {target}: rango {vg['range'] / 1000:.1f} km, meseta {vg['sill']:.1f}, "
            f"pepita {vg['nugget']:.1f}")
        if cfg.get("auto_block") and vg["range"] > 0:
            # lado = rango, sin pasar del área de estudio (si deja un solo bloque se omite más abajo)
            auto = min(round(vg["range"] / 1000) * 1000.0 or 1000.0, extent)
            sizes = sorted(set(sizes) | {float(round(auto / 1000) * 1000.0 or 1000.0)})
    if buffer_m:
        log(f"Zona de exclusión: se quitan del entrenamiento las estaciones a menos de {buffer_m / 1000:g} km de "
            "las de prueba (solo en los esquemas por bloques)")
    schemes, skipped = [("aleatoria", None)], []
    for s in sizes:
        try:
            folds_spatial(base["x"], base["y"], s, k, seed)
            schemes.append((f"bloques_{s / 1000:g}km", s))
        except ValueError as exc:
            skipped.append({"bloque_m": s, "motivo": str(exc)})
            log(f"  Se omite bloques de {s / 1000:g} km: {exc}")
    total = len(schemes) * len(datasets)
    done = 0
    results, folds_out, preds = [], {}, {}
    rand_cache = {}        # RMSE aleatorio con el mismo número de pliegues que el esquema espacial

    def rand_rmse(name, df, kk):
        if (name, kk) not in rand_cache:
            f = folds_random(len(df), kk, seed)
            r = oof_predict(df[features[name]].to_numpy(float), df[target].to_numpy(float), f, model, should_cancel)
            rand_cache[(name, kk)] = r["metrics"]["rmse"]
        return rand_cache[(name, kk)]

    for scheme, size in schemes:
        fold_cache = {}
        for name, df in datasets.items():
            key = "comun" if paired else name
            if key not in fold_cache:
                fold_cache[key] = (folds_random(len(df), k, seed) if size is None
                                   else folds_spatial(df["x"], df["y"], size, k, seed))
            folds = fold_cache[key]
            X = df[features[name]].to_numpy(float)
            y = df[target].to_numpy(float)
            xy = df[["x", "y"]].to_numpy(float)
            r = oof_predict(X, y, folds, model, should_cancel, xy=xy, buffer_m=buffer_m if size else 0.0)
            dist = nearest_train_distance(df["x"], df["y"], folds)
            m = r["metrics"]
            kk = int(len(np.unique(folds)))
            row = {"fuente": name, "esquema": scheme, "bloque_m": size, "pliegues": kk, "n": int(len(y)), **m,
                   "dist_media_km": float(dist.mean() / 1000)}
            if size is not None:
                rr = rand_rmse(name, df, kk)
                row["rmse_aleatoria_mismo_k"] = rr
                row["optimismo_pct"] = float(100 * (m["rmse"] - rr) / rr)
            else:
                row["rmse_aleatoria_mismo_k"] = None
                row["optimismo_pct"] = None
            if size is None:
                rand_cache.setdefault((name, kk), m["rmse"])     # la aleatoria con k pliegues ya está calculada
            results.append(row)
            preds[(name, scheme)] = r["pred"]
            folds_out[(name, scheme)] = folds
            done += 1
            progress(done, total)
            log(f"  {name:<12} {scheme:<16} RMSE {m['rmse']:.2f} · MAE {m['mae']:.2f} · R² {m['r2']:.3f} · "
                f"{kk} pliegues · distancia media a la estación de entrenamiento más cercana "
                f"{row['dist_media_km']:.1f} km" + ("" if kk == k or size is None else
                                                    f" (optimismo frente a la aleatoria con {kk} pliegues)"))
    by = {(r["fuente"], r["esquema"]): r for r in results}
    # comparación pareada entre fuentes: por estación y por bloques de 20 km
    pairs = []
    names = list(datasets)
    if paired:
        y = base[target].to_numpy(float)
        groups = block_ids(base["x"], base["y"], TEST_BLOCK_M)
        for scheme, _ in schemes:
            for i in range(len(names)):
                for j in range(i + 1, len(names)):
                    t = paired_test(y, preds[(names[i], scheme)], preds[(names[j], scheme)], groups)
                    t.update(esquema=scheme, a=names[i], b=names[j],
                             rmse_a=by[(names[i], scheme)]["rmse"], rmse_b=by[(names[j], scheme)]["rmse"])
                    pairs.append(t)
                    pv = "—" if t["p_valor"] is None else f"{t['p_valor']:.4f}"
                    pb = "—" if t["p_bloques"] is None else f"{t['p_bloques']:.4f}"
                    log(f"  Wilcoxon {scheme}: {names[i]} vs {names[j]} · mediana |e_a|-|e_b| = "
                        f"{t['mediana_diferencia']:.2f} · p por estación = {pv} · p por bloques de "
                        f"{TEST_BLOCK_M / 1000:g} km ({t['n_bloques']}) = {pb}")
    oof_rows = []
    for (name, scheme), p in preds.items():
        df = datasets[name]
        oof_rows.append(pd.DataFrame({"fuente": name, "esquema": scheme, "x": df["x"], "y": df["y"],
                                      "observado": df[target], "predicho": p,
                                      "pliegue": folds_out[(name, scheme)]}))
    return {"resultados": results, "pareadas": pairs, "variograma": vg, "estaciones": info,
            "esquemas": [s for s, _ in schemes], "omitidos": skipped, "fuentes": names,
            "bloque_prueba_m": TEST_BLOCK_M, "buffer_m": buffer_m,
            "oof": pd.concat(oof_rows, ignore_index=True)}
