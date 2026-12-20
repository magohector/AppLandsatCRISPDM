"""Discretización del objetivo (sprint 3): bordes y conteos verificados sobre landsat_model.csv."""
import numpy as np
import pandas as pd
import pytest

from app.ml.discretize import apply_edges, discretize


@pytest.fixture(scope="module")
def y(landsat_df):
    return landsat_df["value"].to_numpy(float)


def test_equal_edges_and_counts(y):
    d = discretize(y, 4, "equal", "kW/m²")
    assert np.allclose(d.edges, [188.5, 203.2, 217.9, 232.6, 247.3], atol=1e-6)
    assert d.counts == [251, 37, 67, 79]
    assert d.labels_txt[0] == "188.5–203.2 kW/m²"


def test_kmeans_and_quantile(y):
    k = discretize(y, 4, "kmeans")
    assert k.counts == [253, 36, 59, 86]
    assert np.allclose(k.edges, [188.5, 203.77045, 218.65551, 231.76132, 247.3], atol=1e-4)
    q = discretize(y, 4, "quantile")
    assert q.counts == [102, 114, 109, 109]
    assert np.allclose(q.edges, [188.5, 196.3, 199.1, 228.3, 247.3], atol=1e-1)


def test_uniform_equals_equal(y):
    assert discretize(y, 4, "uniform").counts == discretize(y, 4, "equal").counts


def test_apply_edges_includes_max_and_nan():
    edges = [0.0, 1.0, 2.0, 3.0]
    out = apply_edges([0.0, 0.99, 1.0, 3.0, np.nan, 5.0], edges)
    assert out.tolist() == [0, 0, 1, 2, -1, 2]


def test_invalid_inputs(y):
    with pytest.raises(ValueError):
        discretize(y, 1, "equal")
    with pytest.raises(ValueError):
        discretize(np.full(20, 3.0), 4, "equal")


def test_min_class_warning():
    y = np.concatenate([np.zeros(30), [1.0, 1.0, 1.0], np.full(30, 2.0)])
    d = discretize(y, 3, "equal")
    assert any("solo 3 muestras" in w for w in d.warnings)
