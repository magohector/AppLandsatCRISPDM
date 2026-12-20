"""KSVC: clasificador con kernels de Belanche (sprint 3)."""
import numpy as np
import pytest
from sklearn.base import clone
from sklearn.svm import SVC

from app.constants import SEED
from app.ml.estimators import KSVC
from app.ml.prepare import make_pipeline

KERNELS = ["linear", "poly", "rbf", "polynomial", "mrbf", "hyperbolic", "triangle", "radial_basic",
           "rquadratic", "canberra", "truncated", "chisq", "chi2", "laplacian", "sigmoid", "cosine"]


@pytest.fixture(scope="module")
def xy():
    rng = np.random.default_rng(0)
    X = rng.uniform(0, 1, size=(120, 3))
    y = (X[:, 0] * 3).astype(int)
    return X, y


def test_clone_and_params_for_all_kernels():
    for k in KERNELS:
        est = KSVC(kernel=k)
        c = clone(est)
        assert c.get_params()["kernel"] == k


def test_fit_does_not_mutate_params(xy):
    X, y = xy
    est = KSVC(kernel="laplacian", gamma=0.5)
    est.fit(X, y)
    assert est.kernel == "laplacian" and est.gamma == 0.5


def test_rbf_matches_sklearn_svc(xy):
    X, y = xy
    ours = KSVC(kernel="rbf", C=10.0, gamma=0.6).fit(X, y).predict(X)
    ref = SVC(kernel="rbf", C=10.0, gamma=0.6).fit(X, y).predict(X)
    assert np.array_equal(ours, ref)


def test_chisq_needs_clip_but_works_in_pipeline(xy):
    X, y = xy
    Xneg = X - 0.5
    with pytest.raises(ValueError):
        KSVC(kernel="chisq", C=1.0).fit(Xneg, y)
    pipe = make_pipeline("none", "chisq", "clasificacion", C=1.0)
    pipe.fit(Xneg, y)
    assert pipe.predict(Xneg).shape == (len(y),)


def test_predict_proba_only_with_probability(xy):
    X, y = xy
    assert not hasattr(KSVC(kernel="rbf").fit(X, y), "predict_proba")
    est = KSVC(kernel="rbf", probability=True, random_state=SEED).fit(X, y)
    p = est.predict_proba(X)
    assert np.allclose(p.sum(axis=1), 1.0, atol=1e-6)


def test_blocked_prediction_equals_single_call(xy, monkeypatch):
    import app.ml.estimators as est_mod
    X, y = xy
    big = np.vstack([X] * 50)
    est = KSVC(kernel="canberra", C=1.0).fit(X, y)
    single = est.predict(big)
    monkeypatch.setattr(est_mod, "PREDICT_BLOCK", 37)
    assert np.array_equal(est.predict(big), single)


def test_single_class_raises(xy):
    X, _ = xy
    with pytest.raises(ValueError):
        KSVC(kernel="rbf").fit(X, np.zeros(len(X), dtype=int))


def test_reproducible_with_random_state(xy):
    X, y = xy
    a = KSVC(kernel="rbf", probability=True, random_state=SEED).fit(X, y).predict_proba(X)
    b = KSVC(kernel="rbf", probability=True, random_state=SEED).fit(X, y).predict_proba(X)
    assert np.allclose(a, b)
