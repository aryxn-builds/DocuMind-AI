"""Entry point staged only for the synthetic Vercel Preview."""

from functools import partial
from hashlib import sha256
from hmac import compare_digest, digest
import logging
import os
from pathlib import Path
from time import time
from urllib.parse import unquote
from uuid import UUID, uuid4

from fastapi import FastAPI, HTTPException, Request
from fastapi.responses import JSONResponse, Response
from starlette.concurrency import run_in_threadpool

from app.core.config import settings
from app.ocr_canary import (MAX_BYTES, MAX_QUESTION_BYTES, MIME_TYPES, CanaryDenied, CanaryUnavailable,
                            ScopedSupabase, ask, config, run_one)


app = FastAPI(docs_url=None, redoc_url=None, openapi_url=None)
TESSDATA = Path(__file__).resolve().parents[1] / "tessdata"
ASSETS = Path(__file__).resolve().parents[1] / "app" / "canary_web"
COOKIE = "__Secure-documind-ocr-canary"
INSTANCE = uuid4().hex


def authorized_wake(secret: str, stamp: str, signature: str) -> bool:
    if len(secret) < 32 or len(stamp) != 10 or not stamp.isascii() or not stamp.isdecimal():
        return False
    if len(signature) != 64 or not signature.isascii() or not -10 <= time() - int(stamp) <= 120:
        return False
    expected = digest(secret.encode(), f"{stamp}:documind-ocr-canary".encode(), "sha256").hex()
    return compare_digest(expected, signature)


@app.middleware("http")
async def private_response(request: Request, call_next):
    try:
        response = await call_next(request)
    except CanaryDenied:
        response = JSONResponse({"detail": "Canary access denied or budget exhausted."}, 403)
    except Exception as error:
        logging.getLogger(__name__).warning("canary.request_failed error_type=%s", type(error).__name__)
        response = JSONResponse({"detail": "Canary operation unavailable."}, 503)
    response.headers["Cache-Control"] = "no-store"
    response.headers["Referrer-Policy"] = "no-referrer"
    response.headers["X-Content-Type-Options"] = "nosniff"
    response.headers["X-Robots-Tag"] = "noindex, nofollow"
    response.headers["Content-Security-Policy"] = (
        "default-src 'none'; script-src 'self'; style-src 'self'; connect-src 'self'; "
        "base-uri 'none'; form-action 'self'; frame-ancestors 'none'"
    )
    return response


def _token(value: str) -> str:
    if not 20 < len(value) <= 4096 or value.count(".") != 2 or not value.isascii() or any(c.isspace() for c in value):
        raise CanaryDenied
    return value


def _viewer(request: Request, action: str) -> ScopedSupabase:
    if action == "login":
        scheme, _, value = request.headers.get("Authorization", "").partition(" ")
        if scheme.lower() != "bearer":
            raise CanaryDenied
    else:
        value = request.cookies.get(COOKIE, "")
    return ScopedSupabase(config(), _token(value))


def _check_session(viewer: ScopedSupabase) -> None:
    if viewer.rpc("session") is not True:
        raise CanaryDenied


def _require_document(document: UUID | None) -> str:
    if document is None:
        raise HTTPException(400, "A canary document ID is required.")
    return str(document)


@app.get("/api/canary")
def read(request: Request, action: str = "page", document: UUID | None = None):
    with _viewer(request, action="view") as viewer:
        _check_session(viewer)
        assets = {"page": ("index.html", "text/html"), "script": ("canary.js", "text/javascript"),
                  "style": ("canary.css", "text/css")}
        if action in assets:
            name, mime = assets[action]
            return Response((ASSETS / name).read_bytes(), media_type=mime)
        if action == "list":
            return viewer.browser("list")
        if action == "preview":
            result = viewer.browser("preview", _require_document(document))
            if not result:
                raise HTTPException(404, "Canary document unavailable.")
            return Response(viewer.download(result["path"]), media_type="application/pdf",
                            headers={"Content-Disposition": "inline; filename=document.pdf"})
        raise HTTPException(404, "Canary operation unavailable.")


async def _read_body(request: Request, limit: int) -> bytes:
    content = bytearray()
    async for part in request.stream():
        if len(content) + len(part) > limit:
            raise HTTPException(413, "Canary input exceeds the size limit.")
        content.extend(part)
    if not content:
        raise HTTPException(400, "Canary input is empty.")
    return bytes(content)


def _mutation(request: Request, action: str, document: UUID | None, title: str, body: bytes):
    with _viewer(request, action) as viewer:
        _check_session(viewer)
        if action == "login":
            response = Response(status_code=204)
            response.set_cookie(COOKIE, request.headers["Authorization"].split(" ", 1)[1],
                                max_age=2400, httponly=True, secure=True, samesite="strict", path="/api/canary")
            return response
        if action == "upload":
            mime = request.headers.get("Content-Type", "")
            if mime not in MIME_TYPES or not 1 <= len(title.strip()) <= 100:
                raise HTTPException(400, "Provide a PDF or DOCX with a title of up to 100 characters.")
            row = viewer.browser("reserve", title=title.strip(), mime=mime, bytes=len(body), sha256=sha256(body).hexdigest())
            if not row:
                raise CanaryDenied
            try:
                viewer.upload(row["path"], body, mime)
                if not viewer.browser("enqueue", row["id"]):
                    raise CanaryUnavailable
            except Exception:
                viewer.browser("delete", row["id"])
                raise
            return {"id": row["id"]}
        if action == "chat":
            try:
                question = body.decode("utf-8").strip()
            except UnicodeDecodeError:
                raise HTTPException(400, "The question must be UTF-8 text.") from None
            if not question:
                raise HTTPException(400, "Enter a question.")
            return ask(config(), viewer, _require_document(document), question)
        if action in ("cancel", "delete"):
            if not viewer.browser(action, _require_document(document)):
                raise HTTPException(404, "Canary document unavailable.")
            return {"status": "accepted"}
        raise HTTPException(404, "Canary operation unavailable.")


@app.post("/api/canary")
async def write(request: Request, action: str, document: UUID | None = None):
    if action == "wake":
        if not authorized_wake(os.getenv("OCR_CANARY_SIGNING_SECRET", ""),
                               request.headers.get("X-DocuMind-Timestamp", ""),
                               request.headers.get("X-DocuMind-Signature", "")):
            raise HTTPException(401, "Unauthorized wake.")
        cfg = config()
        settings.local_ocr_tessdata_dir = str(TESSDATA)
        return {"status": await run_in_threadpool(run_one, cfg), "instance": INSTANCE}
    if request.headers.get("Origin") != config().frontend:
        raise CanaryDenied
    body = b""
    if action in ("upload", "chat"):
        _token(request.cookies.get(COOKIE, ""))
        body = await _read_body(request, MAX_BYTES if action == "upload" else MAX_QUESTION_BYTES)
    try:
        title = unquote(request.headers.get("X-DocuMind-Title", ""), errors="strict") if action == "upload" else ""
    except UnicodeDecodeError:
        raise HTTPException(400, "The title must be UTF-8 text.") from None
    return await run_in_threadpool(partial(_mutation, request, action, document, title, body))
