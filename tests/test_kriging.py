"""Kriging por bloques: igualdad con una sola llamada, NaN fuera de máscara, progreso y cancelación."""
import numpy as np
import pytest

from app.geo.kriging import JobCancelled, krige_blocks


@pytest.fixture
def sample(landsat_df, grid_df):
    x = landsat_df["latitude"].to_numpy(dtype=float)
    y = landsat_df["longitude"].to_numpy(dtype=float)
    v = landsat_df["value"].to_numpy(dtype=float)
    rng = np.random.default_rng(2025)
    pick = rng.choice(len(grid_df), size=300, replace=False)
    gx = grid_df["lat"].to_numpy(dtype=float)[pick]
    gy = grid_df["lon"].to_numpy(dtype=float)[pick]
    return x, y, v, gx, gy


def test_krige_blocks_equals_single_call(sample):
    x, y, v, gx, gy = sample
    a = krige_blocks(x, y, v, gx, gy, nlags=30, block_size=50)
    b = krige_blocks(x, y, v, gx, gy, nlags=30, block_size=10**9)
    assert np.allclose(a.z, b.z, rtol=0, atol=1e-9, equal_nan=True)
    assert np.allclose(a.ss, b.ss, rtol=0, atol=1e-9, equal_nan=True)
    assert np.isfinite(a.z).all()


def test_nan_outside_mask_and_progress(sample):
    x, y, v, gx, gy = sample
    mask = np.zeros(gx.size, dtype=bool)
    mask[::2] = True
    progress = []
    res = krige_blocks(x, y, v, gx, gy, mask=mask, nlags=30, block_size=40,
                       progress_cb=lambda d, t: progress.append((d, t)))
    assert np.isnan(res.z[~mask]).all()
    assert np.isfinite(res.z[mask]).all()
    dones = [d for d, _ in progress]
    assert dones == sorted(dones) and dones[-1] == mask.sum()


def test_variogram_payload(sample):
    x, y, v, gx, gy = sample
    res = krige_blocks(x, y, v, gx, gy, nlags=30, block_size=100)
    vg = res.variogram
    assert vg["model"] == "spherical"
    assert len(vg["lags"]) == len(vg["semivariance"]) == len(vg["fitted"]["values"])
    assert len(vg["params"]) == 3
    assert vg["range"] is not None and vg["nugget"] is not None
    assert "warning" not in vg


def test_nlags_warning_when_larger_than_samples(sample):
    x, y, v, gx, gy = sample
    small = slice(0, 10)
    res = krige_blocks(x[small], y[small], v[small], gx[:20], gy[:20], nlags=50, block_size=20)
    assert "warning" in res.variogram


def test_cancel_raises(sample):
    x, y, v, gx, gy = sample
    with pytest.raises(JobCancelled):
        krige_blocks(x, y, v, gx, gy, nlags=30, block_size=50, should_cancel=lambda: True)


def test_too_few_samples():
    with pytest.raises(ValueError, match="al menos 3"):
        krige_blocks([1.0, 2.0], [1.0, 2.0], [1.0, 2.0], [0.0], [0.0])
