"""SQLAlchemy y ejecutor de trabajos."""
from __future__ import annotations

from flask_sqlalchemy import SQLAlchemy

from .jobs.runner import distributed_runner, download_runner, job_runner, reflectance_runner, series_runner

db = SQLAlchemy()


def init_extensions(app) -> None:
    db.init_app(app)
    job_runner.configure(
        executor=app.config["JOB_EXECUTOR"],
        workers=app.config["JOB_WORKERS"],
        db_url=app.config["SQLALCHEMY_DATABASE_URI"],
        projects_dir=str(app.config["PROJECTS_DIR"]),
    )
    from .satellite.resources import recommended_workers

    workers, info = recommended_workers(app.config.get("SAT_DOWNLOAD_WORKERS", "auto"),
                                        app.config.get("SAT_MAX_WORKERS", 4), app.config["PROJECTS_DIR"])
    download_runner.configure(executor="thread", workers=workers,
                              db_url=app.config["SQLALCHEMY_DATABASE_URI"],
                              projects_dir=str(app.config["PROJECTS_DIR"]))
    app.config["SAT_WORKERS_INFO"] = info
    reflectance_runner.configure(executor="thread", workers=1,
                                 db_url=app.config["SQLALCHEMY_DATABASE_URI"],
                                 projects_dir=str(app.config["PROJECTS_DIR"]))
    distributed_runner.configure(executor="thread", workers=1,
                                 db_url=app.config["SQLALCHEMY_DATABASE_URI"],
                                 projects_dir=str(app.config["PROJECTS_DIR"]))
    series_runner.configure(executor="thread", workers=1,
                            db_url=app.config["SQLALCHEMY_DATABASE_URI"],
                            projects_dir=str(app.config["PROJECTS_DIR"]))
