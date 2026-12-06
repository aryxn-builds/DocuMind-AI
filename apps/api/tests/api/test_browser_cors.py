import pytest
from fastapi.testclient import TestClient
from pydantic import ValidationError

from app.core.config import Settings, settings
from app.main import app


@pytest.mark.parametrize("origin", ["*", "https://*.example.test", "https://example.test/path"])
def test_rejects_non_exact_cors_origins(origin):
    with pytest.raises(ValidationError):
        Settings(backend_cors_origins=[origin])


def test_browser_preflight_is_scoped_to_configured_origins_methods_and_headers():
    with TestClient(app) as client:
        headers = {"Origin": settings.backend_cors_origins[0],
                   "Access-Control-Request-Method": "GET",
                   "Access-Control-Request-Headers": "authorization"}
        accepted = client.options("/api/v1/documents/", headers=headers)
        assert accepted.status_code == 200
        assert accepted.headers["access-control-allow-origin"] == headers["Origin"]
        assert set(accepted.headers["access-control-allow-methods"].split(", ")) == {"GET", "POST", "DELETE"}
        for rejected in (
            {"Origin": "https://untrusted.example.test"},
            {"Access-Control-Request-Method": "PUT"},
            {"Access-Control-Request-Headers": "x-unknown-header"},
        ):
            assert client.options("/api/v1/documents/", headers={**headers, **rejected}).status_code == 400
