"""Almacenamiento en disco por proyecto: instance/projects/<id>/ (rutas relativas con '/')."""
from __future__ import annotations

import shutil
from pathlib import Path

SUBDIRS = ("raw", "data", "shape/upload", "grid", "prep", "models", "kriging")


class ProjectStorage:
    def __init__(self, root: Path | str):
        self.root = Path(root)

    @classmethod
    def for_project(cls, projects_dir: Path | str, project_id: int) -> "ProjectStorage":
        return cls(Path(projects_dir) / str(project_id))

    def ensure(self) -> None:
        for sub in SUBDIRS:
            (self.root / sub).mkdir(parents=True, exist_ok=True)

    def path(self, *parts: str) -> Path:
        return self.root.joinpath(*parts)

    def rel(self, p: Path | str) -> str:
        return Path(p).relative_to(self.root).as_posix()

    def abs(self, rel: str) -> Path:
        return self.root.joinpath(*str(rel).split("/"))

    def delete_all(self) -> None:
        shutil.rmtree(self.root, ignore_errors=True)
