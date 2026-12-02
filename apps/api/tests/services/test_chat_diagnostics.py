import pytest
from postgrest.exceptions import APIError

from app.core.chat_diagnostics import chat_stage
from app.core.request_timing import request_id_context


@pytest.mark.parametrize(
    ("code", "expected"),
    [("23503", "code=23503 status=-"), ("501", "code=- status=501"),
     ("unexpected-private-code", "code=- status=-")],
)
def test_chat_stage_keeps_only_allowlisted_details(caplog, code, expected):
    token = request_id_context.set("0" * 32)
    try:
        with pytest.raises(APIError):
            with chat_stage("conversation_update"):
                raise APIError({"code": code, "message": "private-message", "details": "private-row"})
    finally:
        request_id_context.reset(token)

    assert "chat.stage_failed operation=conversation_update error_type=APIError" in caplog.text
    assert expected in caplog.text
    assert "correlation_id=" + "0" * 32 in caplog.text
    assert "private" not in caplog.text
