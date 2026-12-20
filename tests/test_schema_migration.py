"""Migración idempotente desde el esquema del sprint 2 (SQLite)."""
import sqlite3

from sqlalchemy import inspect, text

from app.schema import ensure_schema

SPRINT2_DDL = """
CREATE TABLE project (id INTEGER PRIMARY KEY, name VARCHAR(150) NOT NULL UNIQUE, description TEXT,
  target_name VARCHAR(80), units VARCHAR(40), territory VARCHAR(150), phase VARCHAR(20) NOT NULL,
  archived BOOLEAN NOT NULL, selected_model_id INTEGER, owner_id INTEGER, created_at DATETIME NOT NULL);
CREATE TABLE column_mapping (id INTEGER PRIMARY KEY, dataset_id INTEGER, grid_id INTEGER,
  x_col VARCHAR(80) NOT NULL, y_col VARCHAR(80) NOT NULL, target_col VARCHAR(80), feature_cols_json TEXT,
  epsg INTEGER, names_inverted BOOLEAN, pct_inside FLOAT, confirmed BOOLEAN, created_at DATETIME NOT NULL);
CREATE TABLE preparation (id INTEGER PRIMARY KEY, project_id INTEGER NOT NULL, version INTEGER NOT NULL,
  target_col VARCHAR(80) NOT NULL, feature_cols_json TEXT, null_strategy VARCHAR(12), outlier_strategy VARCHAR(12),
  scaler_name VARCHAR(20), test_size FLOAT, random_state INTEGER, n_rows_before INTEGER, n_rows_after INTEGER,
  n_train INTEGER, n_test INTEGER, n_null_removed INTEGER, n_outliers_removed INTEGER, data_path VARCHAR(500) NOT NULL,
  is_active BOOLEAN NOT NULL, created_at DATETIME NOT NULL);
CREATE TABLE model_run (id INTEGER PRIMARY KEY, project_id INTEGER NOT NULL, preparation_id INTEGER, job_id INTEGER,
  origin VARCHAR(20) NOT NULL, scaler_name VARCHAR(20), kernel VARCHAR(30) NOT NULL, params_json TEXT,
  cv_mean FLOAT, cv_std FLOAT, r2 FLOAT, mae FLOAT, rmse FLOAT, medae FLOAT, r2_train FLOAT, fit_seconds FLOAT,
  model_path VARCHAR(500), preds_path VARCHAR(500), sklearn_version VARCHAR(20), status VARCHAR(10) NOT NULL,
  error_msg TEXT, is_selected BOOLEAN NOT NULL);
CREATE TABLE deployment (id INTEGER PRIMARY KEY, project_id INTEGER NOT NULL, model_run_id INTEGER NOT NULL,
  job_id INTEGER, source VARCHAR(12) NOT NULL, variogram_model VARCHAR(20), nlags INTEGER, block_size INTEGER,
  status VARCHAR(12) NOT NULL, vmin FLOAT, vmax FLOAT, units VARCHAR(40), z_path VARCHAR(500), ss_path VARCHAR(500),
  variogram_json TEXT, png_path VARCHAR(500), tif3857_path VARCHAR(500), tif4326_path VARCHAR(500), kmz_path VARCHAR(500),
  bounds_4326_json TEXT, bounds_3857_json TEXT, width INTEGER, height INTEGER, title VARCHAR(150), description TEXT,
  error_msg TEXT, slug VARCHAR(40), published BOOLEAN NOT NULL, published_at DATETIME, created_at DATETIME NOT NULL);
"""


def test_migration_adds_columns_idempotently(tmp_path):
    from app import create_app
    from app.config import TestConfig
    from app.extensions import db

    db_file = tmp_path / "old.db"
    con = sqlite3.connect(db_file)
    con.executescript(SPRINT2_DDL)
    con.execute("INSERT INTO project (id,name,phase,archived,created_at) VALUES (1,'Antiguo','negocio',0,'2025-01-01')")
    con.execute("INSERT INTO column_mapping (id,x_col,y_col,created_at,confirmed) VALUES (1,'x','y','2025-01-01',1)")
    con.execute("INSERT INTO preparation (id,project_id,version,target_col,data_path,is_active,created_at) "
                "VALUES (1,1,1,'value','prep/1/data.npz',1,'2025-01-01')")
    con.execute("INSERT INTO model_run (id,project_id,origin,kernel,status,is_selected) VALUES (1,1,'manual','rbf','ok',0)")
    con.execute("INSERT INTO deployment (id,project_id,model_run_id,source,status,published,created_at) "
                "VALUES (1,1,1,'predicted','done',0,'2025-01-01')")
    con.commit()
    con.close()

    class OldDB(TestConfig):
        DATABASE_URL = f"sqlite:///{db_file.as_posix()}"

    app = create_app(OldDB, instance_path=tmp_path / "inst")   # el arranque ejecuta ensure_schema()
    with app.app_context():
        assert ensure_schema() == []                            # segunda ejecución: nada que añadir
        insp = inspect(db.engine)
        assert "rate_event" in insp.get_table_names()
        cols = {c["name"] for c in insp.get_columns("deployment")}
        assert {"opacity", "layer_path", "cls_path", "classes_json", "allow_public_predict"} <= cols
        assert "metrics_path" in {c["name"] for c in insp.get_columns("model_run")}
        with db.engine.connect() as conn:
            assert conn.execute(text("SELECT task_type FROM project WHERE id=1")).one()[0] == "regresion"
            assert conn.execute(text("SELECT groups_confirmed FROM column_mapping WHERE id=1")).one()[0] in (0, False)
            assert conn.execute(text("SELECT opacity FROM deployment WHERE id=1")).one()[0] is None
            assert conn.execute(text("SELECT task_type FROM model_run WHERE id=1")).one()[0] == "regresion"


def test_point_style_and_pipeline_tables_created(app):
    """Sprint 4: columna point_style_json en deployment y tabla pipeline_graph; ensure_schema es idempotente."""
    from app.extensions import db
    from app.schema import ensure_schema

    with app.app_context():
        insp = inspect(db.engine)
        assert "point_style_json" in {c["name"] for c in insp.get_columns("deployment")}
        assert "pipeline_graph" in insp.get_table_names()
        assert ensure_schema() == []


def test_node_results_json_column_added_idempotent(app):
    """Sprint 5 (sección 9.7): pipeline_graph.node_results_json se añade si falta y ensure_schema es idempotente."""
    from sqlalchemy import text as sql_text

    from app.extensions import db
    from app.schema import ensure_schema

    with app.app_context():
        assert "node_results_json" in {c["name"] for c in inspect(db.engine).get_columns("pipeline_graph")}
        with db.engine.begin() as conn:
            conn.execute(sql_text("ALTER TABLE pipeline_graph DROP COLUMN node_results_json"))
        assert "node_results_json" not in {c["name"] for c in inspect(db.engine).get_columns("pipeline_graph")}
        assert ensure_schema() == ["pipeline_graph.node_results_json"]
        assert "node_results_json" in {c["name"] for c in inspect(db.engine).get_columns("pipeline_graph")}
        assert ensure_schema() == []
