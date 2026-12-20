"""JobStore: resultado parcial sin cambiar el estado y sobrescritura al terminar (sprint 4, §3.3)."""
import json

from app.extensions import db
from app.jobs.store import JobStore
from app.models import Job, Project


def _job(app, status: str) -> int:
    with app.app_context():
        project = Project(name=f"Store {status}")
        db.session.add(project)
        db.session.flush()
        job = Job(project_id=project.id, kind="pipeline", status=status, result_json="{}")
        db.session.add(job)
        db.session.commit()
        return job.id


def test_set_result_keeps_status(app):
    job_id = _job(app, "running")
    with app.app_context():
        db.session.rollback()
        JobStore(db.engine).set_result(job_id, {"steps": [{"node_id": 1, "status": "done"}], "nota": "ñandú"})
        db.session.expire_all()
        job = db.session.get(Job, job_id)
        assert job.status == "running"
        assert job.finished_at is None
        stored = json.loads(job.result_json)
        assert stored == {"steps": [{"node_id": 1, "status": "done"}], "nota": "ñandú"}
        assert "ñandú" in job.result_json          # ensure_ascii=False
        JobStore(db.engine).set_result(job_id, None)
        db.session.expire_all()
        assert json.loads(db.session.get(Job, job_id).result_json) == {}


def test_finish_overrides_result(app):
    job_id = _job(app, "running")
    with app.app_context():
        db.session.rollback()
        store = JobStore(db.engine)
        store.set_result(job_id, {"steps": [{"node_id": 1, "status": "running"}]})
        store.finish(job_id, "done", {"steps": [{"node_id": 1, "status": "done"}]}, message="Pipeline terminado")
        db.session.expire_all()
        job = db.session.get(Job, job_id)
        assert job.status == "done"
        assert job.progress == 100.0
        assert json.loads(job.result_json)["steps"][0]["status"] == "done"
        assert job.message == "Pipeline terminado"
