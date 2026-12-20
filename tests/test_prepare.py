"""Preparación: objetivo fuera de features, semilla reproducible, nulos y outliers."""
import numpy as np
import pandas as pd
import pytest

from app.ml.prepare import PrepConfig, clean_frame, prepare_dataset


def _df():
    rng = np.random.default_rng(3)
    df = pd.DataFrame({
        "x": rng.normal(size=100),
        "y": rng.normal(size=100),
        "b1": rng.normal(size=100),
        "value": rng.normal(size=100),
    })
    return df


def test_target_cannot_be_feature():
    cfg = PrepConfig(target_col="value", feature_cols=["value", "x"])
    with pytest.raises(ValueError, match="objetivo"):
        clean_frame(_df(), cfg)


def test_requires_one_feature():
    with pytest.raises(ValueError, match="al menos una"):
        clean_frame(_df(), PrepConfig(target_col="value", feature_cols=[]))


def test_split_is_reproducible_and_sizes():
    cfg = PrepConfig(target_col="value", feature_cols=["x", "y", "b1"], test_size=0.2, random_state=2025)
    a, stats_a = prepare_dataset(_df(), cfg)
    b, _ = prepare_dataset(_df(), cfg)
    assert len(a["X_train"]) == 80 and len(a["X_test"]) == 20
    assert np.array_equal(a["idx_train"], b["idx_train"])
    assert list(a["feature_names"]) == ["x", "y", "b1"]
    assert stats_a["n_before"] == 100 and stats_a["n_after"] == 100


def test_null_drop_and_median_imputation():
    df = _df()
    df.loc[0:4, "x"] = np.nan
    drop_cfg = PrepConfig(target_col="value", feature_cols=["x", "y"], null_strategy="drop")
    clean, stats = clean_frame(df, drop_cfg)
    assert stats["n_null_removed"] == 5
    assert len(clean) == 95
    med_cfg = PrepConfig(target_col="value", feature_cols=["x", "y"], null_strategy="median")
    clean_m, stats_m = clean_frame(df, med_cfg)
    assert len(clean_m) == 100 and clean_m["x"].isna().sum() == 0
    assert stats_m["n_null_removed"] == 0


def test_iqr_outlier_removal():
    df = _df()
    df.loc[0, "b1"] = 1e6
    cfg = PrepConfig(target_col="value", feature_cols=["b1"], outlier_strategy="iqr")
    clean, stats = clean_frame(df, cfg)
    assert stats["n_outliers_removed"] >= 1
    assert 0 not in clean["_idx"].to_numpy()
