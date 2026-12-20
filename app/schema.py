"""Migración idempotente de columnas/tablas nuevas (SQLite y PostgreSQL)."""
from __future__ import annotations

from sqlalchemy import inspect, text

from .extensions import db

BOOL_F = "BOOLEAN NOT NULL DEFAULT FALSE"   # SQLite acepta FALSE desde 3.23; en PG es nativo
MIGRATIONS: dict[str, list[tuple[str, str]]] = {
    "project": [("task_type", "VARCHAR(14) NOT NULL DEFAULT 'regresion'")],
    "column_mapping": [("column_groups_json", "TEXT"), ("groups_confirmed", BOOL_F)],
    "preparation": [("task_type", "VARCHAR(14) NOT NULL DEFAULT 'regresion'"), ("n_classes", "INTEGER"),
                    ("discretize_strategy", "VARCHAR(10)"), ("class_edges_json", "TEXT"), ("class_labels_json", "TEXT"),
                    ("class_counts_json", "TEXT"), ("stratify", BOOL_F), ("feature_ranges_json", "TEXT")],
    "model_run": [("task_type", "VARCHAR(14) NOT NULL DEFAULT 'regresion'"), ("cv_scoring", "VARCHAR(20)"),
                  ("accuracy", "FLOAT"), ("balanced_accuracy", "FLOAT"), ("f1_macro", "FLOAT"), ("f1_weighted", "FLOAT"),
                  ("roc_auc_macro", "FLOAT"), ("pr_auc_macro", "FLOAT"), ("accuracy_train", "FLOAT"),
                  ("metrics_path", "VARCHAR(500)"), ("feature_ranges_json", "TEXT"),
                  ("algorithm", "VARCHAR(10) NOT NULL DEFAULT 'svm'"), ("extra_json", "TEXT")],
    "deployment": [("task_type", "VARCHAR(14) NOT NULL DEFAULT 'regresion'"), ("opacity", "FLOAT"),
                   ("layer_path", "VARCHAR(500)"), ("cls_path", "VARCHAR(500)"), ("classes_json", "TEXT"),
                   ("allow_public_predict", BOOL_F), ("point_style_json", "TEXT")],
    "pipeline_graph": [("node_results_json", "TEXT")],
}


def _user_columns(dialect: str) -> dict[str, str]:
    """Columnas de 'user' añadidas en el sprint 2 (la lógica previa de auth_jwt)."""
    true = "1" if dialect == "sqlite" else "TRUE"
    return {"password_hash": "VARCHAR(255)",
            "role": "VARCHAR(20) NOT NULL DEFAULT 'admin'",
            "is_active": f"BOOLEAN NOT NULL DEFAULT {true}",
            "token_version": "INTEGER NOT NULL DEFAULT 0"}


def ensure_schema() -> list[str]:
    """db.create_all() (crea rate_event y tablas nuevas) y luego, por cada tabla existente,
    ALTER TABLE ... ADD COLUMN para las columnas ausentes. Devuelve la lista 'tabla.columna' añadidas."""
    db.create_all()
    insp = inspect(db.engine)
    added: list[str] = []
    with db.engine.begin() as conn:
        if insp.has_table("user"):
            have = {c["name"] for c in insp.get_columns("user")}
            for name, ddl in _user_columns(db.engine.dialect.name).items():
                if name not in have:
                    conn.execute(text(f'ALTER TABLE "user" ADD COLUMN {name} {ddl}'))
                    added.append(f"user.{name}")
        for table, cols in MIGRATIONS.items():
            if not insp.has_table(table):
                continue
            have = {c["name"] for c in insp.get_columns(table)}
            for name, ddl in cols:
                if name not in have:
                    conn.execute(text(f'ALTER TABLE "{table}" ADD COLUMN {name} {ddl}'))
                    added.append(f"{table}.{name}")
    return added
