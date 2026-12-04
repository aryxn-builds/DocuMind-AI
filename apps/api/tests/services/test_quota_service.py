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
