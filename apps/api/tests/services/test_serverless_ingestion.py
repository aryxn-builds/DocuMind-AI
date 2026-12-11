from hmac import digest
from time import time
from unittest.mock import Mock

import pytest

from app import serverless_ingestion as worker
from app.ai.processing_orchestrator import LeaseLost
from vercel.ingest import authorized


def test_wake_signature_requires_a_fresh_timestamp_and_valid_mac():
    key = "synthetic-test-key-that-is-over-32-characters"

    def signature(timestamp):
        return digest(key.encode(), f"{timestamp}:documind-ingestion".encode(), "sha256").hex()

    current = str(int(time()))
    expired = str(int(time()) - 121)
    assert authorized(key, current, signature(current))
    assert not authorized(key, expired, signature(expired))
    assert not authorized(key, current, "wrong")


@pytest.mark.parametrize(("error", "result"), [(None, "processed"), (LeaseLost(), "lease_lost")])
def test_single_serverless_attempt_reuses_pipeline_and_releases_its_slot(monkeypatch, error, result):
    for key, value in {
        "ingestion_execution_mode": "dedicated_worker", "quota_enabled": True,
        "embedding_provider": "bge", "local_ocr_enabled": True,
    }.items():
        monkeypatch.setattr(worker.settings, key, value)
    job = {"attempt_id": "synthetic"}
    repository = Mock()
    repository.claim_serverless.return_value = job
    monkeypatch.setattr(worker, "job_repository", repository)
    orchestrator = Mock()
    orchestrator.run.side_effect = error
    monkeypatch.setattr(worker, "ProcessingOrchestrator", Mock(return_value=orchestrator))

    assert worker.run_one() == result
    assert orchestrator.run.call_args.args == (job,)
    repository.release_serverless.assert_called_once_with(job["attempt_id"])
