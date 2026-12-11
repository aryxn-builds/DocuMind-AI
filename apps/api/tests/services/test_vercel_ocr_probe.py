from unittest.mock import Mock

import pytest

from benchmarks import vercel_ocr_probe as probe


@pytest.mark.parametrize(
    ("secret", "authorization"),
    [("", "Bearer "), ("synthetic-key", ""), ("synthetic-key", "Bearer wrong")],
)
def test_probe_rejects_unauthorized_before_running_ocr(monkeypatch, secret, authorization):
    monkeypatch.setenv("OCR_PROBE_TOKEN", secret)
    qualify = Mock()
    monkeypatch.setattr(probe, "qualify", qualify)
    request = Mock(headers={"Authorization": authorization})

    probe.handler.do_POST(request)

    request._respond.assert_called_once_with(401, {"status": "unauthorized"})
    qualify.assert_not_called()


def test_probe_releases_lock_and_redacts_failed_processing(monkeypatch):
    monkeypatch.setenv("OCR_PROBE_TOKEN", "synthetic-key")
    monkeypatch.setattr(probe, "qualify", Mock(side_effect=[ValueError("private"), {"reference_pages": [2]}]))
    request = Mock(headers={"Authorization": "Bearer synthetic-key"})

    probe.handler.do_POST(request)
    status, failure = request._respond.call_args.args
    assert status == 500
    assert failure["status"] == "probe_failed"
    assert failure["error_type"] == "ValueError"
    assert "private" not in str(failure)
    request.reset_mock()
    probe.handler.do_POST(request)
    request._respond.assert_called_once_with(200, {"reference_pages": [2]})


def test_probe_does_not_start_second_job_in_same_process(monkeypatch):
    monkeypatch.setenv("OCR_PROBE_TOKEN", "synthetic-key")
    qualify = Mock()
    monkeypatch.setattr(probe, "qualify", qualify)
    request = Mock(headers={"Authorization": "Bearer synthetic-key"})

    with probe.PROBE_LOCK:
        probe.handler.do_POST(request)

    request._respond.assert_called_once_with(409, {"status": "busy"})
    qualify.assert_not_called()


def test_probe_only_accepts_predefined_synthetic_inputs(monkeypatch):
    monkeypatch.setenv("OCR_PROBE_TOKEN", "synthetic-key")
    qualify = Mock()
    monkeypatch.setattr(probe, "qualify", qualify)
    request = Mock(headers={"Authorization": "Bearer synthetic-key", "X-Probe-Fixture": "arbitrary.pdf"})

    probe.handler.do_POST(request)

    request._respond.assert_called_once_with(400, {"status": "invalid_fixture"})
    qualify.assert_not_called()
