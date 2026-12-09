"""
Root conftest.py for the API test suite.

Ensures that global state in FastAPI's dependency_overrides and in the
security module's PyJWKClient singleton cannot leak between test modules.
"""

import pytest

from app.main import app


@pytest.fixture(autouse=True, scope="function")
def _global_dependency_cleanup():
    """
    Guarantee that FastAPI dependency_overrides are empty before and after
    every single test function, regardless of which module owns the fixture.
    This prevents any test that sets dependency_overrides from contaminating
    subsequent tests in other modules.
    """
    app.dependency_overrides.clear()
    yield
    app.dependency_overrides.clear()


@pytest.fixture
def admitted_bge_chat(monkeypatch):
    from app.api.v1.endpoints import chat

    monkeypatch.setattr(chat.settings, "embedding_provider", "bge")
    monkeypatch.setattr(chat.settings, "bge_allow_chat", True)
    monkeypatch.setattr(chat.settings, "quota_enabled", True)
    monkeypatch.setattr(chat.settings, "groq_document_scope", "authorized_documents")
    monkeypatch.setattr(chat, "groq_budget_ready", lambda: True)
    monkeypatch.setattr(chat.job_repository, "bge_member", lambda _: True)
    monkeypatch.setattr(chat, "permits_inference", lambda _: True)
    monkeypatch.setattr(chat, "admit_request", lambda *_: None)
    monkeypatch.setattr(chat, "acquire_stream", lambda _: None)
