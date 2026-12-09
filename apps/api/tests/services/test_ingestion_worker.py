import threading
from types import SimpleNamespace
from unittest.mock import Mock

import httpx
import pytest

from app import ingestion_worker as worker
from app.ai.processing_orchestrator import InvalidDocument


@pytest.fixture(autouse=True)
def dedicated_test_worker(monkeypatch):
    monkeypatch.setattr(worker.settings, "ingestion_execution_mode", "dedicated_worker")
    monkeypatch.setattr(worker.settings, "quota_enabled", True)
    monkeypatch.setattr(worker.settings, "embedding_provider", "bge")
    monkeypatch.setattr(worker, "QdrantService", Mock(return_value=Mock()))


def _verified_encoder_fixture():
    pass


def _crash_fixture(_job):
    raise SystemExit(7)


def test_retry_uses_provider_delay_and_exponential_cap(monkeypatch):
    monkeypatch.setattr(worker.random, "uniform", lambda _, upper: upper)
    assert worker.retry_delay(1) == 10
    assert worker.retry_delay(2) == 20
    assert worker.retry_delay(3, retry_after=70) == 70
    assert worker.retry_delay(10) == 300


def test_error_classification():
    assert worker.classify_failure(InvalidDocument()) == ("invalid_file", False)
    assert worker.classify_failure(FileNotFoundError()) == ("missing_file", False)
    assert worker.classify_failure(httpx.ConnectError("fixture")) == (
        "dependency_unavailable",
        True,
    )
    response = httpx.Response(429, headers={"Retry-After": "120"})
    error = httpx.HTTPStatusError("fixture", request=Mock(), response=response)
    assert worker.classify_failure(error) == ("provider_rate_limit", True)
    assert worker._retry_after(error) == 120


def test_shutdown_ends_claiming_and_releases_running_child(monkeypatch):
    stop = threading.Event()
    job = {"job_id": "synthetic", "attempt_id": "lease", "attempts": 1}
    child = Mock()
    running = True

    def terminate():
        nonlocal running
        running = False

    child.is_alive.side_effect = lambda: running
    child.start.side_effect = stop.set
    child.terminate.side_effect = terminate
    verifier = Mock(exitcode=0)
    verifier.is_alive.return_value = False
    context = Mock(Process=Mock(side_effect=[verifier, child]))
    monkeypatch.setattr(worker.multiprocessing, "get_context", lambda _: context)
    monkeypatch.setattr(
        worker,
        "job_repository",
        SimpleNamespace(claim=Mock(return_value=job), finish=Mock(return_value=True), advertise_worker=Mock()),
    )
    monkeypatch.setattr(worker.settings, "ingestion_shutdown_seconds", 0)
    worker.run_worker(stop)
    worker.job_repository.claim.assert_called_once()
    child.terminate.assert_called_once()
    child.close.assert_called_once()
    assert worker.job_repository.finish.call_args.kwargs["error"] == "worker_interrupted"


def test_unexpected_child_exit_is_recorded_for_retry(monkeypatch):
    stop = threading.Event()
    job = {"job_id": "synthetic", "attempt_id": "lease", "attempts": 1}
    claim = Mock(side_effect=[job, None])

    def finish(*_, **__):
        stop.set()
        return True

    repo = SimpleNamespace(claim=claim, finish=Mock(side_effect=finish), advertise_worker=Mock(), claim_cleanup=Mock(return_value=None))
    monkeypatch.setattr(worker, "job_repository", repo)
    monkeypatch.setattr(worker, "_verify_local_encoder", _verified_encoder_fixture)
    monkeypatch.setattr(worker, "execute_job", _crash_fixture)
    monkeypatch.setattr(worker.settings, "concurrent_processing_limit", 1)
    worker.run_worker(stop)
    assert repo.finish.call_args.kwargs["error"] == "worker_interrupted"
    assert repo.finish.call_args.kwargs["delay"] >= 1
