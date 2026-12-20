"""Registro de blueprints."""
from flask import Flask


def register_blueprints(app: Flask) -> None:
    from .api import bp as api_bp
    from .auth import bp as auth_bp
    from .data import bp as data_bp
    from .deploy import bp as deploy_bp
    from .distributed import bp as distributed_bp
    from .evaluation import bp as evaluation_bp
    from .harmonize import bp as harmonize_bp
    from .kernels import bp as kernels_bp
    from .model import bp as model_bp
    from .pipeline import bp as pipeline_bp
    from .prep import bp as prep_bp
    from .projects import bp as projects_bp
    from .public import bp as public_bp
    from .reflectance import bp as reflectance_bp
    from .satellite import bp as satellite_bp
    from .series import bp as series_bp
    from .validation import bp as validation_bp

    for blueprint in (auth_bp, projects_bp, data_bp, prep_bp, model_bp, evaluation_bp, deploy_bp,
                      pipeline_bp, satellite_bp, reflectance_bp, distributed_bp, harmonize_bp,
                      validation_bp, kernels_bp, series_bp, api_bp, public_bp):
        app.register_blueprint(blueprint)
