from unittest.mock import Mock

import pytest
from fastapi import HTTPException

from app.services import quota_service


def test_admission_fails_closed_when_ledger_unavailable(monkeypatch):
    monkeypatch.setattr(quota_service.settings, "quota_enabled", True)
    monkeypatch.setattr(quota_service, "backend_client", Mock(side_effect=TimeoutError))
    with pytest.raises(HTTPException) as failure:
        quota_service.admit_request("search", "test-user")
    assert failure.value.status_code == 503


def test_exhausted_window_reports_retry_after(monkeypatch):
    monkeypatch.setattr(quota_service.settings, "quota_enabled", True)
    monkeypatch.setattr(quota_service, "_reserve", Mock(side_effect=quota_service.QuotaDenied(17)))
    with pytest.raises(HTTPException) as failure:
        quota_service.admit_request("chat", "test-user")
    assert failure.value.status_code == 429
    assert failure.value.headers == {"Retry-After": "17"}


def test_missing_provider_policy_prevents_upstream_call(monkeypatch):
    monkeypatch.setattr(quota_service.settings, "quota_enabled", True)
    monkeypatch.setattr(quota_service.settings, "provider_free_budgets", {})
    reserve = Mock()
    monkeypatch.setattr(quota_service, "_reserve", reserve)
    with pytest.raises(quota_service.QuotaDenied):
        quota_service.reserve_provider("gemini", "fixture", 1)
    reserve.assert_not_called()


def test_bge_reserves_user_and_shared_limits_together(monkeypatch):
    model = quota_service.QUALIFIED_GROQ_MODEL
    policy = quota_service.GROQ_FREE_BUDGET
    monkeypatch.setattr(quota_service.settings, "quota_enabled", True)
    monkeypatch.setattr(quota_service.settings, "embedding_provider", "bge")
    monkeypatch.setattr(quota_service.settings, "provider_free_budgets", {
        f"groq/{model}": policy,
        "groq/*": {**policy, "tokens_per_day": 120_000},
    })
    reserve = Mock()
    monkeypatch.setattr(quota_service, "_reserve", reserve)

    with pytest.raises(quota_service.QuotaDenied):
        quota_service.reserve_provider("groq", model, 3400)
    reserve.assert_not_called()

    for number in range(5):
        quota_service.reserve_provider("groq", model, 3400, user_id=f"owner-{number}")
    batches = [call.args[0] for call in reserve.call_args_list]
    first = batches[0]
    assert all(batch[:-2] == first[:-2] for batch in batches)
    assert len(first) == 10
    assert first[-2]["ceiling"] == 20
    assert first[-1]["ceiling"] == 24_000
    assert first[-1]["units"] == 3400
    assert len({batch[-1]["key"] for batch in batches}) == 5
    assert "owner-0" not in first[-1]["key"]
    assert len({call.kwargs["reservation_id"] for call in reserve.call_args_list}) == 5
