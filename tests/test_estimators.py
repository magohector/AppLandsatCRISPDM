"""KSVR: clone, get_params, referencia MinMax+triangle (HU-4.2 / PA-07), pickle."""
import joblib
import numpy as np
import pytest
from sklearn.base import clone
from sklearn.exceptions import NotFittedError
from sklearn.model_selection import train_test_split
from sklearn.pipeline import Pipeline
from sklearn.preprocessing import MinMaxScaler

from app.ml.estimators import KSVR

FEATURES = ["x", "y"] + [f"band{i}" for i in range(1, 8)]
TRI_GAMMA = 78.47599703514607
TRI_C = 7742.636826811277


def _split(landsat_df):
    df = landsat_df.rename(columns={"latitude": "x", "longitude": "y"})
    X = df[FEATURES].to_numpy(dtype=float)
    y = df["value"].to_numpy(dtype=float)
    return train_test_split(X, y, test_size=0.2, random_state=2025)


def test_ksvr_clone_keeps_kernel():
    est = KSVR(kernel="triangle", gamma=2.0)
    c = clone(est)
    assert c.kernel == "triangle"
    rng = np.random.default_rng(0)
    X = rng.normal(size=(40, 3))
    y = X[:, 0] + 0.1 * rng.normal(size=40)
    est.fit(X, y)
    assert est.kernel == "triangle"
    assert est.get_params()["kernel"] == "triangle"


def test_ksvr_get_params_and_set_params():
    est = KSVR(kernel="rquadratic", coef0=0.5)
    params = est.get_params()
    assert params["kernel"] == "rquadratic"
    assert params["coef0"] == 0.5
    est.set_params(C=3.0)
    assert est.C == 3.0


def test_ksvr_triangle_reference_r2(landsat_df):
    Xtr, Xte, ytr, yte = _split(landsat_df)
    pipe = Pipeline([
        ("scaler", MinMaxScaler()),
        ("svr", KSVR(kernel="triangle", gamma=TRI_GAMMA, C=TRI_C)),
    ])
    pipe.fit(Xtr, ytr)
    r2 = pipe.score(Xte, yte)
    assert r2 >= 0.90, f"R2 test = {r2:.4f}"


def test_ksvr_pickle_reload_same_predictions(landsat_df, tmp_path):
    Xtr, Xte, ytr, yte = _split(landsat_df)
    pipe = Pipeline([
        ("scaler", MinMaxScaler()),
        ("svr", KSVR(kernel="triangle", gamma=TRI_GAMMA, C=TRI_C)),
    ])
    pipe.fit(Xtr, ytr)
    path = tmp_path / "model.joblib"
    joblib.dump(pipe, path)
    loaded = joblib.load(path)
    assert np.allclose(pipe.predict(Xte), loaded.predict(Xte), atol=0, rtol=0)


def test_ksvr_native_rbf_fits():
    rng = np.random.default_rng(1)
    X = rng.normal(size=(60, 2))
    y = np.sin(X[:, 0])
    est = KSVR(kernel="rbf", gamma=0.5, C=10.0).fit(X, y)
    assert est.predict(X).shape == (60,)
    assert est.kernel_fn_ is None


def test_ksvr_unknown_kernel_error():
    X = np.zeros((5, 2)) + np.arange(10).reshape(5, 2)
    with pytest.raises(ValueError, match="Kernel desconocido"):
        KSVR(kernel="no_existe").fit(X, np.arange(5.0))


def test_ksvr_unfitted_predict_raises():
    with pytest.raises(NotFittedError):
        KSVR(kernel="triangle").predict(np.zeros((2, 2)))
