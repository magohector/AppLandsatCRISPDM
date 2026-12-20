"""Métricas de clasificación: matriz de confusión, ROC/PR y avisos (sprint 3)."""
import numpy as np
import pytest

from app.ml.metrics import classification_metrics, full_scores


@pytest.fixture
def data():
    rng = np.random.default_rng(1)
    n = 300
    yt = rng.integers(0, 4, size=n)
    yp = np.where(rng.uniform(size=n) < 0.7, yt, rng.integers(0, 4, size=n))
    proba = rng.uniform(size=(n, 4))
    proba[np.arange(n), yp] += 1.0
    proba /= proba.sum(axis=1, keepdims=True)
    return yt, yp, proba


def test_confusion_sums_and_normalised(data):
    yt, yp, proba = data
    m = classification_metrics(yt, yp, proba, 4)
    cm = np.asarray(m["confusion"]["matrix"])
    assert cm.shape == (4, 4) and cm.sum() == len(yt)
    norm = np.asarray(m["confusion"]["normalized"])
    assert np.allclose(norm.sum(axis=1), 1.0)


def test_macro_auc_is_mean_of_classes(data):
    yt, yp, proba = data
    m = classification_metrics(yt, yp, proba, 4)
    aucs = [c["auc"] for c in m["roc"]["classes"]]
    assert m["roc_auc_macro"] == pytest.approx(np.mean(aucs))
    assert 0.5 < m["roc_auc_macro"] <= 1.0


def test_missing_class_in_test_gives_none_and_warning(data):
    yt, yp, proba = data
    keep = yt != 2
    m = classification_metrics(yt[keep], yp[keep], proba[keep], 4, ["a", "b", "c", "d"])
    assert m["roc"]["classes"][2]["auc"] is None
    assert any("no tiene muestras" in w for w in m["warnings"])


def test_curves_limited_to_200_points():
    rng = np.random.default_rng(2)
    yt = rng.integers(0, 3, size=5000)
    proba = rng.uniform(size=(5000, 3))
    m = classification_metrics(yt, yt, proba, 3)
    for c in m["roc"]["classes"]:
        assert len(c["fpr"]) <= 200


def test_full_scores_binary_1d():
    s = np.array([0.2, -0.5, 1.0])
    out = full_scores(s, [0, 1], 2)
    assert out.shape == (3, 2)
    assert np.allclose(out[:, 1], s) and np.allclose(out[:, 0], -s)


def test_single_class_no_curves():
    yt = np.zeros(20, dtype=int)
    m = classification_metrics(yt, yt, np.ones((20, 2)), 2)
    assert m["roc"] is None and m["pr"] is None
    assert m["warnings"]


def test_report_support_sums_to_n(data):
    yt, yp, proba = data
    m = classification_metrics(yt, yp, proba, 4)
    assert sum(c["support"] for c in m["report"]["classes"]) == len(yt)
