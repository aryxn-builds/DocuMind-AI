from hashlib import sha256
from hmac import digest
from time import time
from unittest.mock import Mock

import httpx
import jwt
import pytest
from fastapi.testclient import TestClient

from app import ocr_canary as canary
from vercel import canary as entry


@pytest.fixture
def config():
    return canary.Config("https://fixture.supabase.co", "sb_publishable_fixture", "fixture-worker-token",
                         "https://fixture.cloud.qdrant.io", "fixture-qdrant-token",
                         "https://fixture.vercel.app")


def test_cross_origin_and_invalid_signatures_never_call_the_worker(monkeypatch, config):
    monkeypatch.setattr(entry, "config", lambda: config)
    monkeypatch.setattr(entry.settings, "local_ocr_tessdata_dir", entry.settings.local_ocr_tessdata_dir)
    monkeypatch.setenv("OCR_CANARY_SIGNING_SECRET", "synthetic-signing-fixture-with-32-characters")
    worker = Mock(return_value="processed")
    monkeypatch.setattr(entry, "run_one", worker)
    stamp = str(int(time()))
    with TestClient(entry.app, base_url=config.frontend) as client:
        assert client.get("/api/canary").status_code == 403
        assert client.post("/api/canary?action=upload", headers={"Origin": "https://other.invalid"}).status_code == 403
        assert client.post("/api/canary?action=wake").status_code == 401
        worker.assert_not_called()
        mac = digest(b"synthetic-signing-fixture-with-32-characters", f"{stamp}:documind-ocr-canary".encode(), "sha256").hex()
        response = client.post("/api/canary?action=wake", headers={"X-DocuMind-Timestamp": stamp, "X-DocuMind-Signature": mac})
        assert response.json() == {"status": "processed", "instance": entry.INSTANCE}
        worker.assert_called_once_with(config)


def test_only_canary_jwt_gets_http_only_session_and_private_page(monkeypatch, config):
    monkeypatch.setattr(entry, "config", lambda: config)
    token = "synthetic.browser_user.signature"

    def scoped(_config, presented):
        viewer = Mock()
        viewer.__enter__ = Mock(return_value=viewer)
        viewer.__exit__ = Mock(return_value=False)
        viewer.rpc.return_value = presented == token
        return viewer

    monkeypatch.setattr(entry, "ScopedSupabase", scoped)
    with TestClient(entry.app, base_url=config.frontend) as client:
        route = "/api/canary?action=login"
        headers = {"Origin": config.frontend}
        assert client.post(route, headers={**headers, "Authorization": "Bearer regular.user_fixture.token"}).status_code == 403
        response = client.post(route, headers={**headers, "Authorization": f"Bearer {token}"})
        assert response.status_code == 204
        cookie = response.headers["set-cookie"].lower()
        assert all(flag in cookie for flag in ("httponly", "secure", "samesite=strict", "path=/api/canary"))
        page = client.get("/api/canary")
        assert page.status_code == 200 and page.headers["cache-control"] == "no-store"
        assert token not in page.text and config.worker_jwt not in page.text


def test_scoped_worker_sends_no_elevated_key_and_bounds_private_download(config):
    seen = []

    def supabase(request):
        seen.append(request.url.path)
        assert request.headers["apikey"] == config.public_key
        assert request.headers["Authorization"] == f"Bearer {config.worker_jwt}"
        return httpx.Response(200, content=b"fixture")

    with canary.ScopedSupabase(config, config.worker_jwt) as service:
        service.http.close()
        service.http = httpx.Client(base_url=config.supabase, headers={"apikey": config.public_key,
                                   "Authorization": f"Bearer {config.worker_jwt}"}, transport=httpx.MockTransport(supabase))
        jobs = canary.CanaryJobStore(service)
        owner = "00000000-0000-0000-0000-000000000001"
        document = "00000000-0000-0000-0000-000000000002"
        path = f"{owner}/{document}/document.pdf"
        job = {"user_id": owner, "document_id": document, "file_path": path, "file_type": canary.MIME_TYPES[0],
               "file_size_bytes": 7, "sha256": sha256(b"fixture").hexdigest()}
        assert jobs.download(job) == b"fixture"
        assert seen == [f"/storage/v1/object/authenticated/{canary.BUCKET}/{path}"]
        with pytest.raises(canary.InvalidDocument):
            jobs.download({**job, "sha256": "0" * 64})


def test_config_rejects_broad_or_non_expiring_vector_credentials():
    key = "synthetic-only-32-character-signing-material"
    exp = int(time()) + 1800
    worker = jwt.encode({"role": "authenticated", "exp": exp}, key, algorithm="HS256")
    allowed = [{"collection": canary.COLLECTION, "access": "rw"}]
    canary._check_scopes(worker, jwt.encode({"exp": exp, "access": allowed}, key, algorithm="HS256"))
    for payload in ({"access": allowed}, {"exp": exp, "access": "m"},
                    {"exp": exp, "access": allowed + [{"collection": "production", "access": "r"}]}):
        with pytest.raises(canary.CanaryUnavailable):
            canary._check_scopes(worker, jwt.encode(payload, key, algorithm="HS256"))


def test_citation_uses_the_published_physical_page_and_verbatim_excerpt():
    excerpt = "The synthetic valve number is WILLOW 4827."
    evidence = [{"page_number": 2}]
    answer = canary.validate_answer('{"answer":"WILLOW 4827","source":1,"quote":"WILLOW 4827."}', evidence, [excerpt])
    assert answer == {"answer": "WILLOW 4827", "quote": "WILLOW 4827.", "page": 2}
    with pytest.raises(canary.CanaryUnavailable):
        canary.validate_answer('{"answer":"wrong","source":1,"quote":"This was invented"}', evidence, [excerpt])
