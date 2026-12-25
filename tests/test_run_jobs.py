import importlib.util
from pathlib import Path


def _load():
    spec = importlib.util.spec_from_file_location("run_jobs", Path(__file__).resolve().parents[1] / "scripts" / "run_jobs.py")
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


def test_one_failing_job_does_not_stop_the_rest(monkeypatch):
    jobs = _load()
    ran = []

    def boom():
        raise RuntimeError("smtp down")

    monkeypatch.setattr(jobs, "JOBS", {"a": lambda: ran.append("a"), "b": boom, "c": lambda: ran.append("c")})
    assert jobs.run(["a", "b", "c"]) is False
    assert ran == ["a", "c"]


def test_every_job_runs_on_an_empty_database():
    jobs = _load()
    assert jobs.run(list(jobs.JOBS)) is True


def test_monthly_archive_is_safe_to_repeat_on_an_empty_first_day(db, monkeypatch):
    from datetime import datetime
    from app.api.core import finance_archive, finance_tasks
    from app.db.models.financial_archive import FinancialArchive, FinancialArchiveJob

    now = datetime(2031, 1, 1, 12)
    monkeypatch.setattr(finance_archive, 'utcnow', lambda: now)
    assert finance_tasks.run_monthly_finance_archive() == 0
    assert finance_tasks.run_monthly_finance_archive() == 0
    assert db.query(FinancialArchive).count() == 0
    assert db.query(FinancialArchiveJob).count() == 0


def test_compose_worker_names_its_jobs():
    # the image runs Python 3.11, where a bare `--loop` dies in argparse ("invalid choice: []")
    # because `jobs` is nargs="*" with choices - so the worker has to name at least one job.
    import shlex
    import yaml

    jobs = _load()
    compose = yaml.safe_load((Path(__file__).resolve().parents[1] / "docker-compose.yml").read_text())
    command = compose["services"]["worker"]["command"]
    args = shlex.split(command) if isinstance(command, str) else list(command)
    if args == ["python", "-m", "app.worker"]:
        return  # the outbox worker runs every job itself and takes no names
    assert args[:2] == ["python", "scripts/run_jobs.py"]
    assert "--loop" in args
    names = [arg for arg in args[2:] if not arg.startswith("-")]
    assert names, "the worker command must name its jobs, e.g. `--loop all`"
    assert set(names) <= {*jobs.JOBS, "all"}


def test_both_schedulers_run_every_scheduled_job():
    """Production runs scripts/run_jobs.py --loop, compose runs app.worker. A job added to only one of them silently
    never runs on the other: salon webhooks, price notices and the AI administrator were missing from the first,
    the morning digest, review requests, exports and salon closing from the second."""
    import re
    root = Path(__file__).resolve().parents[1]
    modules = {path.stem for path in (root / "app").rglob("*.py")
               if re.search(r"^def run_scheduled\(", path.read_text(encoding="utf-8"), re.M)}
    assert len(modules) > 8, modules
    for scheduler in ("scripts/run_jobs.py", "app/worker.py"):
        called = set(re.findall(r"(\w+)\.run_scheduled\b", (root / scheduler).read_text(encoding="utf-8")))
        assert modules - called == set(), scheduler


def test_the_worker_queues_review_requests_too():
    from app import worker
    assert "review_requests" in worker.FREQUENT and "review_requests" in _load().FREQUENT
