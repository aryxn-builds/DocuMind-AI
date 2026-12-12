"""Atomic application reservations behind the server-only Data API."""

import hashlib
import logging
from dataclasses import dataclass
from uuid import uuid4

from fastapi import HTTPException

from app.core.backend_io import backend_client
from app.core.config import settings

logger = logging.getLogger(__name__)

QUALIFIED_GROQ_MODEL = "qwen/qwen3.8-27b"
GROQ_FREE_BUDGET = {
    "requests_per_minute": 24,
    "requests_per_day": 800,
    "tokens_per_minute": 6400,
    "tokens_per_day": 160_000,
}


def groq_minute_token_budget(model: str) -> int:
    budgets = settings.provider_free_budgets
    model_limit = budgets.get(f"groq/{model}", {}).get("tokens_per_minute", 0)
    shared = budgets.get("groq/*")
    return min(model_limit, shared.get("tokens_per_minute", 0)) if shared is not None else model_limit


def groq_budget_ready() -> bool:
    policy = settings.provider_free_budgets.get(f"groq/{QUALIFIED_GROQ_MODEL}", {})
    return (settings.quota_enabled and bool(settings.groq_api_key) and settings.default_llm_provider == "groq"
            and settings.groq_model == QUALIFIED_GROQ_MODEL and not settings.groq_fallback_model
            and settings.generation_output_tokens <= 2500
            and all(0 < policy.get(key, 0) <= maximum for key, maximum in GROQ_FREE_BUDGET.items()))


@dataclass
class QuotaDenied(Exception):
    retry_after: int = 0
    daily: bool = False


def _item(key: str, period: int, units: int, ceiling: int) -> dict:
    return {"key": key, "period": period, "units": units, "ceiling": ceiling}


def _reserve(items: list[dict], *, reservation_id: str | None = None) -> None:
    try:
        name = "reserve_resources"
        params = {"p_items": items}
        if reservation_id is not None:
            name = "reserve_generation_resources"
            params["p_id"] = reservation_id
        outcome = backend_client().rpc(name, params).execute().data
    except Exception as error:
        logger.warning("quota.unavailable error_type=%s", type(error).__name__)
        raise QuotaDenied from error
    if not outcome["allowed"]:
        logger.info("quota.exhausted retry_after=%s", outcome["retry_after"])
        raise QuotaDenied(outcome["retry_after"], outcome.get("daily", False))
    if outcome.get("near_limit"):
        logger.info("quota.near_limit")


def admit_request(operation: str, user: str, upload_bytes: int = 0) -> None:
    if not settings.quota_enabled:
        return
    try:
        owner = hashlib.sha256(user.encode()).hexdigest()
        per_user, global_limit = settings.request_limits[operation]
        items = [
            _item(f"http:{operation}:all", 60, 1, global_limit),
            _item(f"http:{operation}:{owner}", 60, 1, per_user),
        ]
        if upload_bytes:
            items.append(
                _item(
                    f"upload:bytes:{owner}",
                    86400,
                    upload_bytes,
                    settings.daily_upload_bytes_per_user,
                )
            )
        _reserve(items)
    except (QuotaDenied, KeyError) as error:
        delay = getattr(error, "retry_after", 0)
        if delay:
            raise HTTPException(
                429, "Request quota reached.", headers={"Retry-After": str(delay)}
            ) from error
        raise HTTPException(503, "Resource admission is temporarily unavailable.") from error


def reserve_provider(provider: str, model: str, estimated_tokens: int, *, user_id: str | None = None) -> str | None:
    if not settings.quota_enabled:
        return
    policy = settings.provider_free_budgets.get(f"{provider}/{model}", {})
    keys = ("requests_per_minute", "requests_per_day", "tokens_per_minute", "tokens_per_day")
    if not all(policy.get(k, 0) > 0 for k in keys):
        raise QuotaDenied

    def items(scope: str, limits: dict[str, int]) -> list[dict]:
        prefix = f"ai:{provider}:{scope}"
        return [
            _item(prefix + ":requests", 60, 1, limits[keys[0]]),
            _item(prefix + ":requests", 86400, 1, limits[keys[1]]),
            _item(prefix + ":tokens", 60, max(1, estimated_tokens), limits[keys[2]]),
            _item(prefix + ":tokens", 86400, max(1, estimated_tokens), limits[keys[3]]),
        ]

    reservation = items(model, policy)
    aggregate = settings.provider_free_budgets.get(f"{provider}/*")
    if aggregate is not None:
        if not all(aggregate.get(k, 0) > 0 for k in keys):
            raise QuotaDenied
        reservation.extend(items("*", aggregate))
    if provider == "groq" and settings.embedding_provider == "bge":
        if not user_id:
            raise QuotaDenied
        owner = hashlib.sha256(user_id.encode()).hexdigest()
        daily_requests = min(policy[keys[1]], (aggregate or policy)[keys[1]])
        daily_tokens = min(policy[keys[3]], (aggregate or policy)[keys[3]])
        prefix = f"ai:groq:user:{owner}"
        reservation.extend((
            _item(prefix + ":requests", 86400, 1, max(1, min(20, daily_requests // 5))),
            _item(prefix + ":tokens", 86400, max(1, estimated_tokens), max(1, daily_tokens // 5)),
        ))
        reservation_id = str(uuid4())
        _reserve(reservation, reservation_id=reservation_id)
        return reservation_id
    _reserve(reservation)
    return None


def settle_provider(
    reservation_id: str | None, used_tokens: int, *, rejected: bool = False, dispatched: bool = True,
) -> None:
    if reservation_id is None:
        return
    try:
        backend_client().rpc("settle_generation_resources", {
            "p_id": reservation_id, "p_used": used_tokens, "p_rejected": rejected, "p_dispatched": dispatched,
        }).execute()
    except Exception as error:
        # Missing settlement retains the full reservation.
        logger.warning("quota.settlement_unavailable error_type=%s", type(error).__name__)


def acquire_stream(user: str) -> str | None:
    if not settings.quota_enabled:
        return None
    lease = str(uuid4())
    try:
        allowed = (
            backend_client()
            .rpc(
                "acquire_resource_stream",
                {
                    "p_user": user,
                    "p_id": lease,
                    "p_seconds": settings.chat_deadline_seconds + 60,
                    "p_user_limit": settings.user_active_streams,
                    "p_global_limit": settings.global_active_streams,
                },
            )
            .execute()
            .data
        )
    except Exception as error:
        raise HTTPException(503, "Stream admission is temporarily unavailable.") from error
    if allowed is not True:
        raise HTTPException(429, "Too many active streams.", headers={"Retry-After": "2"})
    return lease


def release_stream(lease: str) -> None:
    try:
        backend_client().table("resource_streams").delete().eq("id", lease).execute()
    except Exception:
        logger.warning("quota.stream_release_deferred")
