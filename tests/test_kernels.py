"""PA-08: kernels vectorizados frente a las versiones escalares del notebook."""
import pickle

import numpy as np
import pytest

from app.ml.kernels import canonical_name, make_kernel, scalar_reference

VECTORIZED = ["polynomial", "mrbf", "hyperbolic", "triangle", "radial_basic", "rquadratic",
              "canberra", "truncated", "chisq", "chi2", "laplacian", "sigmoid", "cosine"]
NONNEG = {"chisq", "chi2"}
GAMMA = {"triangle": 1.5, "truncated": 1.5, "canberra": 0.5}
DEFAULT_GAMMA = 0.3


def _data(n=50, d=4, nonneg=False, seed=0):
    rng = np.random.default_rng(seed)
    if nonneg:
        return rng.uniform(0.0, 1.0, size=(n, d))
    return rng.normal(size=(n, d))


@pytest.mark.parametrize("name", VECTORIZED)
def test_kernels_match_scalar(name):
    X = _data(50, 4, nonneg=name in NONNEG)
    gamma = GAMMA.get(name, DEFAULT_GAMMA)
    coef0 = 0.2
    k = make_kernel(name, gamma=gamma, degree=2, coef0=coef0)
    G = k(X, X)
    f = scalar_reference(name)
    ref = np.array([[f(X[i], X[j], 2, gamma, coef0) for j in range(X.shape[0])]
                    for i in range(X.shape[0])])
    assert G.shape == ref.shape
    assert np.allclose(G, ref, rtol=0.0, atol=1e-9)


def test_rquadratic_uses_coef0_not_gamma():
    X = _data(20, 3)
    a = make_kernel("rquadratic", gamma=0.1, coef0=0.5)(X, X)
    b = make_kernel("rquadratic", gamma=9.0, coef0=0.5)(X, X)
    assert np.allclose(a, b)


def test_chi2_returns_value_no_print(capsys):
    X = _data(10, 3, nonneg=True)
    G = make_kernel("chi2", gamma=0.5)(X, X)
    assert capsys.readouterr().out == ""
    assert np.all(np.isfinite(G))
    assert np.all(G > 0)
    assert np.any(G != 0)


def test_chi_kernels_reject_negative_data():
    Xneg = _data(10, 3, nonneg=False)
    with pytest.raises(ValueError, match="requiere datos >= 0"):
        make_kernel("chisq", gamma=0.5)(Xneg, Xneg)
    with pytest.raises(ValueError, match="requiere datos >= 0"):
        make_kernel("chi2", gamma=0.5)(Xneg, Xneg)


def test_kernel_pickle():
    k = make_kernel("triangle", 2.0)
    k2 = pickle.loads(pickle.dumps(k))
    X = _data(20, 3)
    assert np.array_equal(k(X, X), k2(X, X))
    assert k == k2


def test_canonical_names_and_aliases():
    assert canonical_name("can") == "canberra"
    assert canonical_name("tru") == "truncated"
    assert canonical_name("RBF") == "rbf"
    with pytest.raises(ValueError, match="Kernel desconocido"):
        canonical_name("no_existe")


def test_kernel_no_stdout_for_all(capsys):
    X = _data(8, 3, nonneg=True)
    for name in VECTORIZED:
        make_kernel(name, gamma=0.5)(X, X)
    assert capsys.readouterr().out == ""
