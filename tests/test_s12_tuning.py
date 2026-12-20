"""Sprint 12: MLP y búsqueda aleatoria, genética y bayesiana."""
import numpy as np
import pytest
from sklearn.base import clone

from app.ml import tuning as tn
from app.ml.mlp import KMLPRegressor, clean_params, parse_hidden
from app.ml.prepare import make_pipeline
from app.ml.search import SearchCancelled

RNG = np.random.default_rng(3)
X = RNG.uniform(0, 1, (120, 3))
Y = 4000 + 900 * np.sin(4 * X[:, 0]) + 500 * X[:, 1] + RNG.normal(0, 30, 120)
XY = RNG.uniform(0, 150_000, (120, 2))


def cfg(**kw):
    return {"algorithm": "svm", "methods": ["aleatoria"], "kernels": ["rbf"], "scalers": ["minmax"], "specs": {}, "n_trials": 8,
            "seed": 1, "scoring": "rmse", "task": "regresion", **kw}


def test_mlp_escala_el_objetivo_y_se_reproduce():
    p = clean_params({"hidden": "16, 8", "max_iter": 400, "seed": 5, "batch_size": 64})
    assert p == {"hidden": "16,8", "activation": "relu", "solver": "lbfgs", "alpha": 1e-3, "max_iter": 400, "seed": 5}
    pipe = make_pipeline("minmax", "mlp", "regresion", **p).fit(X, Y)
    assert pipe.score(X, Y) > 0.95
    np.testing.assert_array_equal(pipe.predict(X), clone(pipe).fit(X, Y).predict(X))
    with pytest.raises(ValueError, match="necesita un escalador"):
        make_pipeline("none", "mlp", "regresion", **p)
    k = make_pipeline("standard", "mlp", "clasificacion", **p).fit(X, (Y > 4300).astype(int))
    assert k.predict_proba(X).shape == (120, 2) and list(k.classes_) == [0, 1]
    assert KMLPRegressor(solver="adam", max_iter=20, batch_size=999).fit(X, Y).loss_curve_


@pytest.mark.parametrize("raw, msg", [({"hidden": "0"}, "neuronas"), ({"hidden": "8,8,8,8,8"}, "capas"), ({"hidden": "a"}, "capas"),
                                      ({"alpha": -1}, "alpha"), ({"solver": "sgd"}, "Optimizador"), ({"activation": "x"}, "Activación"),
                                      ({"max_iter": "mil"}, "número"), ({"solver": "adam", "batch_size": 0}, "lote")])
def test_mlp_rechaza_valores_no_validos(raw, msg):
    with pytest.raises(ValueError, match=msg):
        clean_params(raw)
    assert parse_hidden("64; 32") == (64, 32)


def test_los_tres_metodos_usan_el_mismo_presupuesto_y_son_reproducibles():
    folds = tn.make_folds("espacial", 4, 1, Y, "regresion", XY)
    c = cfg(methods=list(tn.METHODS), n_trials=16)
    a, b = tn.run_tuning(X, Y, folds, c), tn.run_tuning(X, Y, folds, c)
    assert [len(s["trials"]) for s in a["estudios"]] == [16, 16, 16]
    for s, t in zip(a["estudios"], b["estudios"]):
        assert s["curva"] == t["curva"] and s["curva"] == sorted(s["curva"], reverse=True)
        assert s["importancia"] and abs(sum(s["importancia"].values()) - 1) < 0.01
    assert a["ganador"]["valor"] == min(s["mejor"]["valor"] for s in a["estudios"])
    assert a["ganador"]["r2"] > 0.7 and len(a["resumen"]) == 3


def test_varias_semillas_kernels_y_espacio():
    folds = tn.make_folds("aleatoria", 3, 1, Y, "regresion")
    r = tn.run_tuning(X, Y, folds, cfg(kernels=["rbf", "canberra", "rquadratic"], scalers=["minmax", "standard"],
                                       repeats=2, n_trials=15, methods=["genetica"]))
    assert len(r["estudios"]) == 2 and r["resumen"][0]["corridas"] == 2 and r["resumen"][0]["sd"] is not None
    for t in (t for s in r["estudios"] for t in s["trials"]):
        p = t["cand"]["params"]
        assert 0.1 <= p["C"] <= 1e4
        if t["cand"]["kernel"] == "canberra":
            assert p["gamma"] <= 1                         # fuera de ese rango deja de ser SDP
        if t["cand"]["kernel"] == "rquadratic":
            assert p["coef0"] > 0 and "gamma" not in p     # coef0 = 0 sería la matriz identidad


def test_busca_pesos_del_kernel_compuesto():
    tree = {"op": "sum", "weights": [1, 1], "children": [{"op": "kernel", "kernel": "rbf", "gamma": 1},
                                                         {"op": "kernel", "kernel": "linear"}]}
    r = tn.run_tuning(X, Y, tn.make_folds("aleatoria", 3, 1, Y, "regresion"),
                      cfg(kernels=["composite:1"], specs={"composite:1": tree}, methods=["bayesiana"], n_trials=6))
    k = r["ganador"]["cand"]
    assert k["kernel"] == "composite" and k["params"]["kernel_spec"]["weights"] != [1, 1]


def test_mlp_y_clasificacion():
    c = (Y > np.median(Y)).astype(int)
    f = tn.make_folds("aleatoria", 3, 1, c, "clasificacion")
    r = tn.run_tuning(X, c, f, cfg(algorithm="mlp", task="clasificacion", scoring="balanced_accuracy", n_trials=4))
    assert r["ganador"]["cand"]["kernel"] == "mlp" and 0.5 < r["ganador"]["valor"] <= 1


def test_un_candidato_que_falla_no_detiene_y_se_cuenta():
    f = tn.make_folds("aleatoria", 3, 1, Y, "regresion")
    r = tn.run_tuning(X, Y, f, cfg(kernels=["chi2"], scalers=["minmax", "standard"], n_trials=12))
    s = r["estudios"][0]
    assert 0 < s["fallidas"] < 12 and r["ganador"]["cand"]["scaler"] == "minmax"
    with pytest.raises(ValueError, match="Ninguna combinación"):
        tn.run_tuning(X, Y, f, cfg(kernels=["chi2"], scalers=["standard"], n_trials=3))


def test_cancelar_y_bloques_sin_coordenadas():
    seen = []
    with pytest.raises(SearchCancelled):
        tn.run_tuning(X, Y, tn.make_folds("aleatoria", 3, 1, Y, "regresion"), cfg(), lambda d, t, m: seen.append(d),
                      lambda: len(seen) >= 3)
    assert seen == [1, 2, 3]
    with pytest.raises(ValueError, match="coordenadas"):
        tn.make_folds("espacial", 5, 1, Y, "regresion")


def test_turno_unico(tmp_path):
    from app.jobs.turn import heavy_turn

    waits = []
    with heavy_turn(tmp_path) as a:
        assert a is True
        with heavy_turn(tmp_path, lambda: True, lambda: waits.append(1), poll_s=0.01) as b:
            assert b is False
    assert waits == [1]
    with heavy_turn(tmp_path) as c:
        assert c is True
