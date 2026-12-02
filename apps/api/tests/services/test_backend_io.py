from unittest.mock import Mock
from threading import BoundedSemaphore

import pytest
from fastapi import HTTPException

from app.core import backend_io
from app.api.v1.endpoints import chat


def test_connection_transport_reuses_and_closes(monkeypatch):
    transport = Mock()
    construct = Mock(return_value=object())
    monkeypatch.setattr(backend_io, "_transport", None)
    monkeypatch.setattr(backend_io, "_client", None)
    monkeypatch.setattr(backend_io.httpx, "Client", Mock(return_value=transport))
    monkeypatch.setattr(backend_io, "create_client", construct)
    assert backend_io.backend_client() is backend_io.backend_client()
    construct.assert_called_once()
    backend_io.close_backend_client()
    transport.close.assert_called_once()
    assert backend_io._client is None


@pytest.mark.asyncio
async def test_local_stream_slot_is_released_on_close(monkeypatch):
    monkeypatch.setattr(chat, "_streams", BoundedSemaphore(1))
    first = chat.stream_slot("fixture-user")
    await anext(first)
    with pytest.raises(HTTPException) as error:
        await anext(chat.stream_slot("another-user"))
    assert error.value.status_code == 429
    await first.aclose()
    subsequent = chat.stream_slot("fixture-user")
    await anext(subsequent)
    await subsequent.aclose()
