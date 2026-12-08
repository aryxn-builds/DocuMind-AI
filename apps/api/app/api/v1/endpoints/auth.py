from typing import Any

from fastapi import APIRouter, Depends, HTTPException, Response
from pydantic import BaseModel, ConfigDict, StrictBool

from app.core.security import get_current_user
from app.services import inference_authorization

router = APIRouter()

class UserResponse(BaseModel):
    id: str
    message: str

@router.get("/me", response_model=UserResponse)
def get_me(user_id: str = Depends(get_current_user)) -> Any:
    """
    Returns the authenticated user's ID.
    In a full implementation, this might fetch the profile from the database.
    """
    return {"id": user_id, "message": "Authenticated successfully"}


class InferenceAuthorization(BaseModel):
    version: str
    notice: str
    eligible: bool
    authorized: bool
    can_revoke: bool


class InferenceAuthorizationChange(BaseModel):
    model_config = ConfigDict(extra="forbid")
    version: str
    authorized: StrictBool


@router.get("/me/inference-authorization", response_model=InferenceAuthorization)
def get_inference_authorization(response: Response, user_id: str = Depends(get_current_user)):
    response.headers["Cache-Control"] = "no-store"
    try:
        eligible = inference_authorization.eligible(user_id)
        authorized, can_revoke = inference_authorization.authorization_state(user_id)
    except Exception:
        raise HTTPException(503, "Inference authorization is temporarily unavailable.") from None
    return InferenceAuthorization(
        version=inference_authorization.POLICY_VERSION, notice=inference_authorization.POLICY_NOTICE,
        eligible=eligible, authorized=authorized, can_revoke=can_revoke,
    )


@router.post("/me/inference-authorization", response_model=InferenceAuthorization)
def update_inference_authorization(
    change: InferenceAuthorizationChange, response: Response, user_id: str = Depends(get_current_user),
):
    if change.authorized:
        try:
            eligible = inference_authorization.eligible(user_id)
        except Exception:
            raise HTTPException(503, "Inference authorization is temporarily unavailable.") from None
        if not eligible:
            raise HTTPException(403, "Document chat is unavailable for this account.")
        if change.version != inference_authorization.POLICY_VERSION:
            raise HTTPException(409, "The inference notice changed. Read the current notice and try again.")
    try:
        inference_authorization.save_authorization(user_id, change.authorized)
    except Exception:
        raise HTTPException(503, "Inference authorization is temporarily unavailable.") from None
    return get_inference_authorization(response, user_id)
