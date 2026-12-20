"""Fuente única de opciones y rangos (sprint 4, §3.4): los blueprints reexportan los mismos objetos."""
from app import options
from app.blueprints import deploy, model, prep
from app.constants import TASK_CLF
from app.ml.search import DEFAULT_CLF_GRIDS, DEFAULT_GRIDS


def test_blueprints_reexport_same_objects():
    assert model.SCALERS is options.SCALERS
    assert model.SCORING_LABELS is options.SCORING_LABELS
    assert model._grids is options.grids_for
    assert model._parse_gamma is options.parse_gamma
    assert deploy.VARIOGRAMS is options.VARIOGRAMS
    assert prep.DISCRETIZE_STRATEGIES is options.DISCRETIZE_STRATEGIES


def test_ranges_match_blueprint_clamps():
    # model.search recorta n_iter a [1, 100] y cv a [2, 10]; deploy.kriging recorta nlags a [5, 1000] y block_size a [500, 50000]
    assert options.RANGES["n_iter"] == (1, 100)
    assert options.RANGES["cv"] == (2, 10)
    assert options.RANGES["nlags"] == (5, 1000)
    assert options.RANGES["block_size"] == (500, 50_000)
    assert options.RANGES["test_size"] == (0.05, 0.5)
    assert options.RANGES["opacity"] == (0.1, 1.0)
    assert options.DEFAULT_RANDOM_STATE == 2025


def test_grids_for_and_parse_gamma():
    assert options.grids_for(TASK_CLF) is DEFAULT_CLF_GRIDS
    assert options.grids_for("regresion") is DEFAULT_GRIDS
    assert options.parse_gamma(" auto ") == "auto"
    assert options.parse_gamma("scale") == "scale"
    assert options.parse_gamma("0.5") == 0.5
