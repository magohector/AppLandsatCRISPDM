"""PA-09: búsqueda reducida con progreso y cancelación; parser seguro; importación de 21 filas."""
from pathlib import Path

import numpy as np
import pytest

from app.ml.search import (SearchCancelled, import_search_csv, parse_best_param,
                           run_random_search)

CSV = (lambda r: next((p for p in (Path(__import__("os").environ.get("LANDSAT_TEST_DATA", "")), r / "Conferencia UDENAR", r / "insumos") if str(p) and (p / "Datasets").exists()), r / "insumos"))(Path(__file__).resolve().parents[2]) / "Datasets" / "regresor_search.csv"


def test_parse_best_param_with_np_float64_no_eval():
    text = ("{'svr__kernel': 'rbf', 'svr__gamma': np.float64(0.0018329807108324356), "
            "'svr__C': np.float64(7742.636826811277)}")
    bp = parse_best_param(text)
    assert bp["svr__kernel"] == "rbf"
    assert bp["svr__C"] == pytest.approx(7742.636826811277)
    assert isinstance(bp["svr__gamma"], float)


def test_parse_best_param_rejects_code():
    with pytest.raises(Exception):
        parse_best_param("__import__('os').system('echo x')")


def test_import_search_csv_21_rows():
    rows = import_search_csv(CSV)
    assert len(rows) == 21
    assert {r["scaler_name"] for r in rows} == {"standard", "minmax", "normalizer"}
    kernels = {r["kernel"] for r in rows}
    assert "truncated" in kernels and "canberra" in kernels
    tri = [r for r in rows if r["kernel"] == "triangle" and r["scaler_name"] == "minmax"]
    assert len(tri) == 1
    assert tri[0]["params"]["C"] == pytest.approx(7742.636826811277, rel=1e-9)
    assert tri[0]["params"]["gamma"] == pytest.approx(78.47599703514607, rel=1e-9)
    assert tri[0]["r2"] == pytest.approx(0.9154, abs=1e-3)


def _small_data(landsat_df, n=120):
    df = landsat_df.rename(columns={"latitude": "x", "longitude": "y"})
    feats = ["x", "y"] + [f"band{i}" for i in range(1, 8)]
    X = df[feats].to_numpy(dtype=float)[:n]
    y = df["value"].to_numpy(dtype=float)[:n]
    cut = int(0.8 * n)
    return X[:cut], X[cut:], y[:cut], y[cut:]


def test_search_progress_monotone(landsat_df):
    Xtr, Xte, ytr, yte = _small_data(landsat_df)
    seen = []
    results = run_random_search(
        Xtr, ytr, Xte, yte, scalers=["minmax"], kernels=["triangle", "rbf"],
        n_iter=3, cv=3, random_state=2025,
        progress_cb=lambda done, total, msg: seen.append((done, total)),
    )
    assert len(results) == 2
    dones = [d for d, _ in seen if d > 0]
    assert dones == sorted(dones)
    assert dones[-1] == 6 and seen[-1][1] == 6
    for r in results:
        assert {"scaler_name", "kernel", "params", "cv_mean", "cv_std", "r2", "mae",
                "rmse", "medae", "fit_seconds", "cv_results"} <= set(r)
        assert len(r["cv_results"]) == 3
        assert "kernel" not in r["params"]
        assert all(not k.startswith("svr__") for k in r["params"])


def test_search_can_be_cancelled(landsat_df):
    Xtr, Xte, ytr, yte = _small_data(landsat_df)
    calls = {"n": 0}

    def cancel_after_two():
        calls["n"] += 1
        return calls["n"] > 2

    with pytest.raises(SearchCancelled):
        run_random_search(Xtr, ytr, Xte, yte, scalers=["minmax"], kernels=["triangle"],
                          n_iter=5, cv=3, should_cancel=cancel_after_two)


def test_chi_pairs_skipped_when_negative(landsat_df):
    Xtr, Xte, ytr, yte = _small_data(landsat_df)
    Xtr, Xte = np.abs(Xtr), np.abs(Xte)  # datos >= 0 para que el par sin escalador sea válido
    grids = {"chi2": {"svr__kernel": ["chi2"], "svr__C": [1.0, 10.0], "svr__gamma": [0.1, 1.0]}}
    messages = []
    results = run_random_search(
        Xtr, ytr, Xte, yte, scalers=["standard", "none"], kernels=["chi2"],
        n_iter=2, cv=3, grids=grids,
        progress_cb=lambda d, t, m: messages.append((d, t, m)),
    )
    assert len(results) == 1
    assert results[0]["scaler_name"] == "none"
    assert any("negativos" in m for _, _, m in messages)
    assert messages[0][1] == 2  # total = 1 par válido x n_iter


def test_no_valid_pair_raises(landsat_df):
    Xtr, Xte, ytr, yte = _small_data(landsat_df)
    with pytest.raises(ValueError, match="Ninguna combinación"):
        run_random_search(Xtr, ytr, Xte, yte, scalers=["standard"], kernels=["chisq"],
                          n_iter=2, cv=3, grids={"chisq": {"svr__kernel": ["chisq"],
                                                           "svr__C": [1.0]}})
