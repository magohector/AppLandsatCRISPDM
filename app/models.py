"""Tablas SQLAlchemy (§2 de la arquitectura). Fechas en UTC naive."""
from __future__ import annotations

import json
from datetime import datetime, timezone

from .extensions import db


def utcnow() -> datetime:
    return datetime.now(timezone.utc).replace(tzinfo=None)


class User(db.Model):
    __tablename__ = "user"
    id = db.Column(db.Integer, primary_key=True)
    email = db.Column(db.String(255), unique=True, nullable=False)
    name = db.Column(db.String(255))
    picture = db.Column(db.String(500))
    last_login = db.Column(db.DateTime)
    created_at = db.Column(db.DateTime, default=utcnow, nullable=False)
    password_hash = db.Column(db.String(255))
    role = db.Column(db.String(20), default="admin", nullable=False)
    is_active = db.Column(db.Boolean, default=True, nullable=False)
    token_version = db.Column(db.Integer, default=0, nullable=False)


class RevokedToken(db.Model):
    __tablename__ = "revoked_token"
    jti = db.Column(db.String(64), primary_key=True)
    expires_at = db.Column(db.DateTime, nullable=False, index=True)


class LoginAttempt(db.Model):
    __tablename__ = "login_attempt"
    id = db.Column(db.Integer, primary_key=True)
    email = db.Column(db.String(255), nullable=False, index=True)
    ip = db.Column(db.String(64), nullable=False, index=True)
    created_at = db.Column(db.DateTime, default=utcnow, nullable=False, index=True)


class Project(db.Model):
    __tablename__ = "project"
    id = db.Column(db.Integer, primary_key=True)
    name = db.Column(db.String(150), unique=True, nullable=False)
    description = db.Column(db.Text, default="")
    target_name = db.Column(db.String(80), default="")
    units = db.Column(db.String(40), default="")
    territory = db.Column(db.String(150), default="")
    phase = db.Column(db.String(20), default="negocio", nullable=False)
    archived = db.Column(db.Boolean, default=False, nullable=False)
    selected_model_id = db.Column(
        db.Integer, db.ForeignKey("model_run.id", use_alter=True, name="fk_project_selected_model"),
        nullable=True)
    owner_id = db.Column(db.Integer, db.ForeignKey("user.id"), nullable=True)
    task_type = db.Column(db.String(14), default="regresion", server_default="regresion", nullable=False)
    created_at = db.Column(db.DateTime, default=utcnow, nullable=False)

    datasets = db.relationship("Dataset", back_populates="project", lazy="dynamic",
                               cascade="all, delete-orphan")
    shapes = db.relationship("Shape", back_populates="project", lazy="dynamic",
                             cascade="all, delete-orphan")
    grids = db.relationship("Grid", back_populates="project", lazy="dynamic",
                            cascade="all, delete-orphan")
    preparations = db.relationship("Preparation", back_populates="project", lazy="dynamic",
                                   cascade="all, delete-orphan")
    model_runs = db.relationship("ModelRun", back_populates="project", lazy="dynamic",
                                 cascade="all, delete-orphan",
                                 foreign_keys="ModelRun.project_id")
    jobs = db.relationship("Job", back_populates="project", lazy="dynamic",
                           cascade="all, delete-orphan")
    deployments = db.relationship("Deployment", back_populates="project", lazy="dynamic",
                                  cascade="all, delete-orphan")
    pipeline_graphs = db.relationship("PipelineGraph", lazy="dynamic", cascade="all, delete-orphan")
    kernel_specs = db.relationship("KernelSpec", lazy="dynamic", cascade="all, delete-orphan")


class Dataset(db.Model):
    __tablename__ = "dataset"
    id = db.Column(db.Integer, primary_key=True)
    project_id = db.Column(db.Integer, db.ForeignKey("project.id"), nullable=False, index=True)
    filename = db.Column(db.String(255), nullable=False)
    stored_path = db.Column(db.String(500), nullable=False)
    n_rows = db.Column(db.Integer, default=0)
    n_cols = db.Column(db.Integer, default=0)
    columns_json = db.Column(db.Text, default="[]")
    sep = db.Column(db.String(2), default=",")
    preview_json = db.Column(db.Text, default="[]")
    is_active = db.Column(db.Boolean, default=False, nullable=False)
    created_at = db.Column(db.DateTime, default=utcnow, nullable=False)

    project = db.relationship("Project", back_populates="datasets")
    mapping = db.relationship("ColumnMapping", back_populates="dataset", uselist=False,
                              cascade="all, delete-orphan", foreign_keys="ColumnMapping.dataset_id")

    @property
    def columns(self) -> list[str]:
        return json.loads(self.columns_json or "[]")

    @property
    def preview(self) -> list[dict]:
        return json.loads(self.preview_json or "[]")


class ColumnMapping(db.Model):
    __tablename__ = "column_mapping"
    id = db.Column(db.Integer, primary_key=True)
    dataset_id = db.Column(db.Integer, db.ForeignKey("dataset.id"), nullable=True, index=True)
    grid_id = db.Column(db.Integer, db.ForeignKey("grid.id"), nullable=True, index=True)
    x_col = db.Column(db.String(80), nullable=False)
    y_col = db.Column(db.String(80), nullable=False)
    target_col = db.Column(db.String(80), nullable=True)
    feature_cols_json = db.Column(db.Text, default="[]")
    epsg = db.Column(db.Integer, default=3857)
    names_inverted = db.Column(db.Boolean, default=False)
    pct_inside = db.Column(db.Float, nullable=True)
    confirmed = db.Column(db.Boolean, default=False)
    column_groups_json = db.Column(db.Text, nullable=True)
    groups_confirmed = db.Column(db.Boolean, default=False, server_default=db.false(), nullable=False)
    created_at = db.Column(db.DateTime, default=utcnow, nullable=False)

    dataset = db.relationship("Dataset", back_populates="mapping", foreign_keys=[dataset_id])
    grid = db.relationship("Grid", back_populates="mapping", foreign_keys=[grid_id])

    @property
    def feature_cols(self) -> list[str]:
        return json.loads(self.feature_cols_json or "[]")

    @property
    def column_groups(self) -> dict | None:
        return json.loads(self.column_groups_json) if self.column_groups_json else None


class Shape(db.Model):
    __tablename__ = "shape"
    id = db.Column(db.Integer, primary_key=True)
    project_id = db.Column(db.Integer, db.ForeignKey("project.id"), nullable=False, index=True)
    original_name = db.Column(db.String(255))
    source_epsg = db.Column(db.Integer)
    area_km2 = db.Column(db.Float)
    bbox_4326_json = db.Column(db.Text)
    bbox_3857_json = db.Column(db.Text)
    polygon_path = db.Column(db.String(500))
    geojson_path = db.Column(db.String(500))
    is_active = db.Column(db.Boolean, default=False, nullable=False)
    created_at = db.Column(db.DateTime, default=utcnow, nullable=False)

    project = db.relationship("Project", back_populates="shapes")

    @property
    def bbox_3857(self) -> tuple:
        return tuple(json.loads(self.bbox_3857_json))

    @property
    def bbox_4326(self) -> list:
        return json.loads(self.bbox_4326_json)


class Grid(db.Model):
    __tablename__ = "grid"
    id = db.Column(db.Integer, primary_key=True)
    project_id = db.Column(db.Integer, db.ForeignKey("project.id"), nullable=False, index=True)
    origin = db.Column(db.String(12), nullable=False)
    filename = db.Column(db.String(255))
    stored_path = db.Column(db.String(500), nullable=False)
    n_points = db.Column(db.Integer, default=0)
    dx = db.Column(db.Float)
    dy = db.Column(db.Float)
    nx = db.Column(db.Integer)
    ny = db.Column(db.Integer)
    bbox_3857_json = db.Column(db.Text)
    is_active = db.Column(db.Boolean, default=False, nullable=False)
    created_at = db.Column(db.DateTime, default=utcnow, nullable=False)

    project = db.relationship("Project", back_populates="grids")
    mapping = db.relationship("ColumnMapping", back_populates="grid", uselist=False,
                              cascade="all, delete-orphan", foreign_keys="ColumnMapping.grid_id")


class Preparation(db.Model):
    __tablename__ = "preparation"
    id = db.Column(db.Integer, primary_key=True)
    project_id = db.Column(db.Integer, db.ForeignKey("project.id"), nullable=False, index=True)
    version = db.Column(db.Integer, nullable=False)
    target_col = db.Column(db.String(80), nullable=False)
    feature_cols_json = db.Column(db.Text, default="[]")
    null_strategy = db.Column(db.String(12), default="drop")
    outlier_strategy = db.Column(db.String(12), default="none")
    scaler_name = db.Column(db.String(20), default="none")
    test_size = db.Column(db.Float, default=0.2)
    random_state = db.Column(db.Integer, default=2025)
    n_rows_before = db.Column(db.Integer, default=0)
    n_rows_after = db.Column(db.Integer, default=0)
    n_train = db.Column(db.Integer, default=0)
    n_test = db.Column(db.Integer, default=0)
    n_null_removed = db.Column(db.Integer, default=0)
    n_outliers_removed = db.Column(db.Integer, default=0)
    data_path = db.Column(db.String(500), nullable=False)
    is_active = db.Column(db.Boolean, default=False, nullable=False)
    task_type = db.Column(db.String(14), default="regresion", server_default="regresion", nullable=False)
    n_classes = db.Column(db.Integer, nullable=True)
    discretize_strategy = db.Column(db.String(10), nullable=True)
    class_edges_json = db.Column(db.Text, nullable=True)
    class_labels_json = db.Column(db.Text, nullable=True)
    class_counts_json = db.Column(db.Text, nullable=True)
    stratify = db.Column(db.Boolean, default=False, server_default=db.false(), nullable=False)
    feature_ranges_json = db.Column(db.Text, nullable=True)
    created_at = db.Column(db.DateTime, default=utcnow, nullable=False)

    project = db.relationship("Project", back_populates="preparations")

    @property
    def feature_cols(self) -> list[str]:
        return json.loads(self.feature_cols_json or "[]")

    @property
    def class_edges(self) -> list:
        return json.loads(self.class_edges_json or "[]")

    @property
    def class_labels(self) -> list:
        return json.loads(self.class_labels_json or "[]")

    @property
    def class_counts(self) -> list:
        return json.loads(self.class_counts_json or "[]")


class ModelRun(db.Model):
    __tablename__ = "model_run"
    id = db.Column(db.Integer, primary_key=True)
    project_id = db.Column(db.Integer, db.ForeignKey("project.id"), nullable=False, index=True)
    preparation_id = db.Column(db.Integer, db.ForeignKey("preparation.id"), nullable=True)
    job_id = db.Column(db.Integer, db.ForeignKey("job.id"), nullable=True)
    origin = db.Column(db.String(20), nullable=False)
    scaler_name = db.Column(db.String(20), default="none")
    kernel = db.Column(db.String(30), nullable=False)
    params_json = db.Column(db.Text, default="{}")
    cv_mean = db.Column(db.Float)
    cv_std = db.Column(db.Float)
    r2 = db.Column(db.Float)
    mae = db.Column(db.Float)
    rmse = db.Column(db.Float)
    medae = db.Column(db.Float)
    r2_train = db.Column(db.Float)
    fit_seconds = db.Column(db.Float)
    model_path = db.Column(db.String(500))
    preds_path = db.Column(db.String(500))
    sklearn_version = db.Column(db.String(20))
    status = db.Column(db.String(10), default="ok", nullable=False)
    error_msg = db.Column(db.Text)
    is_selected = db.Column(db.Boolean, default=False, nullable=False)
    task_type = db.Column(db.String(14), default="regresion", server_default="regresion", nullable=False)
    cv_scoring = db.Column(db.String(20), nullable=True)
    accuracy = db.Column(db.Float)
    balanced_accuracy = db.Column(db.Float)
    f1_macro = db.Column(db.Float)
    f1_weighted = db.Column(db.Float)
    roc_auc_macro = db.Column(db.Float)
    pr_auc_macro = db.Column(db.Float)
    accuracy_train = db.Column(db.Float)
    metrics_path = db.Column(db.String(500), nullable=True)
    feature_ranges_json = db.Column(db.Text, nullable=True)
    algorithm = db.Column(db.String(10), default="svm", server_default="svm", nullable=False)   # svm | mlp
    extra_json = db.Column(db.Text, nullable=True)      # MLP: semillas y curva de pérdida; búsqueda: método y RMSE CV
    created_at = db.Column(db.DateTime, default=utcnow, nullable=False)

    project = db.relationship("Project", back_populates="model_runs", foreign_keys=[project_id])

    @property
    def params(self) -> dict:
        return json.loads(self.params_json or "{}")

    @property
    def extra(self) -> dict:
        return json.loads(self.extra_json or "{}")

    @property
    def kernel_label(self) -> str:
        """Texto de la columna Kernel: nombre del kernel compuesto o capas del MLP."""
        p = self.params
        if self.kernel == "composite":
            return f"compuesto: {p.get('kernel_name') or 'sin nombre'}"
        return f"mlp ({p.get('hidden', '')})" if self.kernel == "mlp" else self.kernel

    @property
    def params_text(self) -> str:
        """Hiperparámetros para la tabla, sin el árbol del kernel compuesto (va como fórmula)."""
        p = self.params
        spec = p.pop("kernel_spec", None)
        p.pop("kernel_name", None)
        text = json.dumps(p, ensure_ascii=False)
        if spec:
            from .ml.compose import formula

            text += " · K = " + formula(spec)
        return text

    @property
    def feature_ranges(self) -> dict | None:
        return json.loads(self.feature_ranges_json) if self.feature_ranges_json else None


class KernelSpec(db.Model):
    """Kernel compuesto guardado en Módulos > Kernels: árbol JSON validado por ml/compose.py (nunca se ejecuta texto)."""
    __tablename__ = "kernel_spec"
    __table_args__ = (db.UniqueConstraint("project_id", "name", name="uq_kernel_spec_name"),)
    id = db.Column(db.Integer, primary_key=True)
    project_id = db.Column(db.Integer, db.ForeignKey("project.id"), nullable=False, index=True)
    name = db.Column(db.String(60), nullable=False)
    spec_json = db.Column(db.Text, nullable=False)
    verdict = db.Column(db.String(20))
    created_at = db.Column(db.DateTime, default=utcnow, nullable=False)

    @property
    def tree(self) -> dict:
        return json.loads(self.spec_json)


class Job(db.Model):
    __tablename__ = "job"
    id = db.Column(db.Integer, primary_key=True)
    project_id = db.Column(db.Integer, db.ForeignKey("project.id"), nullable=False, index=True)
    kind = db.Column(db.String(20), nullable=False)
    status = db.Column(db.String(12), default="pending", nullable=False)
    progress = db.Column(db.Float, default=0.0)
    done_units = db.Column(db.Integer, default=0)
    total_units = db.Column(db.Integer, default=0)
    message = db.Column(db.String(255), default="")
    log = db.Column(db.Text, default="")
    params_json = db.Column(db.Text, default="{}")
    result_json = db.Column(db.Text, default="{}")
    cancel_requested = db.Column(db.Boolean, default=False, nullable=False)
    started_at = db.Column(db.DateTime)
    finished_at = db.Column(db.DateTime)
    created_at = db.Column(db.DateTime, default=utcnow, nullable=False)

    project = db.relationship("Project", back_populates="jobs")


class Deployment(db.Model):
    __tablename__ = "deployment"
    id = db.Column(db.Integer, primary_key=True)
    project_id = db.Column(db.Integer, db.ForeignKey("project.id"), nullable=False, index=True)
    model_run_id = db.Column(db.Integer, db.ForeignKey("model_run.id"), nullable=False)
    job_id = db.Column(db.Integer, db.ForeignKey("job.id"), nullable=True)
    source = db.Column(db.String(12), nullable=False)
    variogram_model = db.Column(db.String(20), default="spherical")
    nlags = db.Column(db.Integer, default=450)
    block_size = db.Column(db.Integer, default=5000)
    status = db.Column(db.String(12), default="pending", nullable=False)
    vmin = db.Column(db.Float)
    vmax = db.Column(db.Float)
    units = db.Column(db.String(40), default="")
    z_path = db.Column(db.String(500))
    ss_path = db.Column(db.String(500))
    variogram_json = db.Column(db.Text)
    png_path = db.Column(db.String(500))
    tif3857_path = db.Column(db.String(500))
    tif4326_path = db.Column(db.String(500))
    kmz_path = db.Column(db.String(500))
    bounds_4326_json = db.Column(db.Text)
    bounds_3857_json = db.Column(db.Text)
    width = db.Column(db.Integer)
    height = db.Column(db.Integer)
    title = db.Column(db.String(150), default="")
    description = db.Column(db.Text, default="")
    error_msg = db.Column(db.Text)
    slug = db.Column(db.String(40), unique=True, nullable=True)
    published = db.Column(db.Boolean, default=False, nullable=False)
    published_at = db.Column(db.DateTime)
    task_type = db.Column(db.String(14), default="regresion", server_default="regresion", nullable=False)
    opacity = db.Column(db.Float, nullable=True)
    layer_path = db.Column(db.String(500), nullable=True)
    cls_path = db.Column(db.String(500), nullable=True)
    classes_json = db.Column(db.Text, nullable=True)
    allow_public_predict = db.Column(db.Boolean, default=False, server_default=db.false(), nullable=False)
    point_style_json = db.Column(db.Text, nullable=True)
    created_at = db.Column(db.DateTime, default=utcnow, nullable=False)

    project = db.relationship("Project", back_populates="deployments")
    model_run = db.relationship("ModelRun", foreign_keys=[model_run_id])

    @property
    def bounds_4326(self):
        return json.loads(self.bounds_4326_json) if self.bounds_4326_json else None

    @property
    def classes(self) -> dict | None:
        return json.loads(self.classes_json) if self.classes_json else None

    @property
    def point_style(self) -> dict:
        from .services.map_style import style_from_json
        return style_from_json("predictions", self.point_style_json)


class AuditLog(db.Model):
    __tablename__ = "audit_log"
    id = db.Column(db.Integer, primary_key=True)
    project_id = db.Column(db.Integer, db.ForeignKey("project.id"), nullable=True, index=True)
    user_email = db.Column(db.String(255))
    action = db.Column(db.String(80), nullable=False)
    detail = db.Column(db.Text, default="")
    created_at = db.Column(db.DateTime, default=utcnow, nullable=False)


class PipelineGraph(db.Model):
    __tablename__ = "pipeline_graph"
    __table_args__ = (db.UniqueConstraint("project_id", "task_type", name="uq_pipeline_graph_project_task"),)
    id = db.Column(db.Integer, primary_key=True)
    project_id = db.Column(db.Integer, db.ForeignKey("project.id"), nullable=False, index=True)
    task_type = db.Column(db.String(14), nullable=False)
    graph_json = db.Column(db.Text, nullable=False, default="{}")
    version = db.Column(db.Integer, nullable=False, default=1)
    updated_at = db.Column(db.DateTime, default=utcnow, onupdate=utcnow, nullable=False)
    updated_by = db.Column(db.String(255))
    last_job_id = db.Column(db.Integer, nullable=True)      # sin FK (H12)
    node_results_json = db.Column(db.Text, nullable=True)    # resultados por nodo (sprint 5, sección 9.7)

    @property
    def graph(self) -> dict:
        return json.loads(self.graph_json or "{}")

    @property
    def node_results(self) -> dict:
        """Registro de resultados por nodo (sección 9.7): {"<nid>": {status, fingerprint, summary, refs, ...}}."""
        return json.loads(self.node_results_json or "{}")


class SatelliteScene(db.Model):
    """Escena satelital descargada (módulo 1). assets_json: {banda: {"path", "bytes"}}; insumo del módulo 2."""
    __tablename__ = "satellite_scene"
    __table_args__ = (db.UniqueConstraint("project_id", "provider", "collection", "item_id",
                                          name="uq_satellite_scene_item"),)
    id = db.Column(db.Integer, primary_key=True)
    project_id = db.Column(db.Integer, db.ForeignKey("project.id"), nullable=False, index=True)
    job_id = db.Column(db.Integer, nullable=True)            # último trabajo que la tocó (sin FK, como H12)
    satellite = db.Column(db.String(20), nullable=False)
    product = db.Column(db.String(40), nullable=False)
    provider = db.Column(db.String(20), nullable=False)
    collection = db.Column(db.String(60), nullable=False)
    item_id = db.Column(db.String(200), nullable=False)
    platform = db.Column(db.String(40))
    acquired_at = db.Column(db.DateTime, index=True)
    cloud_cover = db.Column(db.Float)
    bbox_json = db.Column(db.Text)
    folder = db.Column(db.String(500))
    assets_json = db.Column(db.Text, default="{}")
    status = db.Column(db.String(10), default="done", nullable=False)   # done | partial | error
    created_at = db.Column(db.DateTime, default=utcnow, nullable=False)

    @property
    def assets(self) -> dict:
        return json.loads(self.assets_json or "{}")


class SatProvider(db.Model):
    """Catálogo de descarga, nivel 1: proveedor (servicio STAC). Editable desde la página Satélite."""
    __tablename__ = "sat_provider"
    id = db.Column(db.Integer, primary_key=True)
    key = db.Column(db.String(20), nullable=False, unique=True)
    label = db.Column(db.String(150), nullable=False)
    stac_url = db.Column(db.String(300), nullable=False)
    auth = db.Column(db.String(20), nullable=False, default="none")
    position = db.Column(db.Integer, nullable=False, default=0)
    products = db.relationship("SatProduct", back_populates="provider", cascade="all, delete-orphan",
                               order_by="SatProduct.position, SatProduct.id")

    def to_dict(self) -> dict:
        return {"id": self.id, "key": self.key, "label": self.label, "stac_url": self.stac_url, "auth": self.auth}


class SatProduct(db.Model):
    """Catálogo de descarga, nivel 2: producto (colección STAC) de un proveedor."""
    __tablename__ = "sat_product"
    __table_args__ = (db.UniqueConstraint("provider_id", "key", name="uq_sat_product_key"),)
    id = db.Column(db.Integer, primary_key=True)
    provider_id = db.Column(db.Integer, db.ForeignKey("sat_provider.id"), nullable=False, index=True)
    key = db.Column(db.String(40), nullable=False)
    label = db.Column(db.String(150), nullable=False)
    collection = db.Column(db.String(60), nullable=False)
    bands_json = db.Column(db.Text, nullable=False, default="[]")          # [[clave, etiqueta], ...]
    default_bands_json = db.Column(db.Text, nullable=False, default="[]")
    cloud_filter = db.Column(db.Boolean, nullable=False, default=False)
    ignore_dates = db.Column(db.Boolean, nullable=False, default=False)    # productos sin periodo (DEM, cobertura)
    position = db.Column(db.Integer, nullable=False, default=0)
    provider = db.relationship("SatProvider", back_populates="products")
    satellites = db.relationship("SatSatellite", back_populates="product", cascade="all, delete-orphan",
                                 order_by="SatSatellite.position, SatSatellite.id")

    def to_dict(self) -> dict:
        return {"id": self.id, "key": self.key, "label": self.label, "collection": self.collection,
                "bands": json.loads(self.bands_json or "[]"),
                "default_bands": json.loads(self.default_bands_json or "[]"),
                "cloud_filter": bool(self.cloud_filter), "ignore_dates": bool(self.ignore_dates)}


class SatSatellite(db.Model):
    """Catálogo de descarga, nivel 3: satélite de un producto. platforms: filtro STAC (vacío = todas)."""
    __tablename__ = "sat_satellite"
    __table_args__ = (db.UniqueConstraint("product_id", "key", name="uq_sat_satellite_key"),)
    id = db.Column(db.Integer, primary_key=True)
    product_id = db.Column(db.Integer, db.ForeignKey("sat_product.id"), nullable=False, index=True)
    key = db.Column(db.String(20), nullable=False)
    label = db.Column(db.String(150), nullable=False)
    platforms_json = db.Column(db.Text, nullable=False, default="[]")
    position = db.Column(db.Integer, nullable=False, default=0)
    product = db.relationship("SatProduct", back_populates="satellites")

    def to_dict(self) -> dict:
        return {"id": self.id, "key": self.key, "label": self.label,
                "platforms": json.loads(self.platforms_json or "[]")}


class RateEvent(db.Model):
    __tablename__ = "rate_event"
    id = db.Column(db.Integer, primary_key=True)
    key = db.Column(db.String(120), nullable=False, index=True)
    created_at = db.Column(db.DateTime, default=utcnow, nullable=False, index=True)
