"""Authentication, OIDC Demo IdP, and RBAC/SoD policy verification endpoints."""

from __future__ import annotations

from decimal import Decimal
from typing import Annotated, Any

from fastapi import APIRouter, Depends, HTTPException, Request, status
from pydantic import BaseModel, Field

from clearledger_api.deps import get_current_user
from clearledger_core.auth import (
    AuthenticatedUser,
    AuthenticationError,
    AuthSettings,
    DemoIdP,
    PermissionDeniedError,
    assert_can_approve_exception,
)

demo_auth_router = APIRouter(prefix="/auth/demo", tags=["demo-idp"])
auth_router = APIRouter(prefix="/api/v1/auth", tags=["auth"])


class DemoTokenRequest(BaseModel):
    """Credentials posted to the non-production Demo IdP token endpoint."""

    username: str = Field(min_length=1, max_length=128)
    password: str = Field(min_length=1, max_length=256)


class UserProfileResponse(BaseModel):
    """Public profile returned for an authenticated user."""

    sub: str
    username: str
    email: str
    display_name: str
    roles: list[str]
    is_read_only: bool


class DemoTokenResponse(BaseModel):
    """RS256 Bearer token payload returned by the non-production Demo IdP."""

    access_token: str
    token_type: str = "bearer"
    expires_in: int
    user: UserProfileResponse


class ApprovalPolicyCheckRequest(BaseModel):
    """Payload to evaluate RBAC and Segregation of Duties for an approval action."""

    created_by: str = Field(min_length=1, max_length=128)
    variance_amount: Decimal
    clerk_approval_cap: Decimal = Field(default=Decimal("5000.0000"), ge=Decimal("0"))
    is_aje: bool = False
    has_fraud_flag: bool = False


class ApprovalPolicyCheckResponse(BaseModel):
    """Decision returned when RBAC and Segregation of Duties checks pass."""

    allowed: bool
    approved_by: str
    roles: list[str]


@demo_auth_router.get("/.well-known/openid-configuration")
def openid_configuration(request: Request) -> dict[str, Any]:
    idp: DemoIdP = request.app.state.demo_idp
    return idp.openid_configuration()


@demo_auth_router.get("/.well-known/jwks.json")
def jwks_document(request: Request) -> dict[str, Any]:
    idp: DemoIdP = request.app.state.demo_idp
    return idp.jwks_document()


@demo_auth_router.get("/personas")
def list_demo_personas(request: Request) -> dict[str, Any]:
    idp: DemoIdP = request.app.state.demo_idp
    return {"personas": idp.list_public_personas()}


@demo_auth_router.post("/token", response_model=DemoTokenResponse)
def issue_demo_token(body: DemoTokenRequest, request: Request) -> DemoTokenResponse:
    idp: DemoIdP = request.app.state.demo_idp
    settings: AuthSettings = request.app.state.auth_settings
    try:
        token, persona = idp.authenticate_and_issue_token(body.username, body.password)
    except AuthenticationError as exc:
        raise HTTPException(
            status_code=status.HTTP_401_UNAUTHORIZED,
            detail=str(exc),
        ) from exc

    return DemoTokenResponse(
        access_token=token,
        expires_in=settings.demo_token_ttl_seconds,
        user=UserProfileResponse(
            sub=persona.sub,
            username=persona.username,
            email=persona.email,
            display_name=persona.display_name,
            roles=[persona.role],
            is_read_only=(persona.role == "auditor"),
        ),
    )


@auth_router.get("/me", response_model=UserProfileResponse)
def get_me(
    user: Annotated[AuthenticatedUser, Depends(get_current_user)],
) -> UserProfileResponse:
    """Return the verified caller identity and mapped ClearLedger roles."""
    return UserProfileResponse(
        sub=user.sub,
        username=user.username,
        email=user.email,
        display_name=user.display_name,
        roles=sorted(user.roles),
        is_read_only=user.is_read_only,
    )


@auth_router.post("/check-approval", response_model=ApprovalPolicyCheckResponse)
def check_approval_policy(
    body: ApprovalPolicyCheckRequest,
    user: Annotated[AuthenticatedUser, Depends(get_current_user)],
) -> ApprovalPolicyCheckResponse:
    """Verify whether the authenticated caller is permitted to approve an exception/JE."""
    try:
        assert_can_approve_exception(
            user,
            created_by=body.created_by,
            variance_amount=body.variance_amount,
            clerk_approval_cap=body.clerk_approval_cap,
            is_aje=body.is_aje,
            has_fraud_flag=body.has_fraud_flag,
        )
    except PermissionDeniedError as exc:
        raise HTTPException(
            status_code=status.HTTP_403_FORBIDDEN,
            detail=str(exc),
        ) from exc

    return ApprovalPolicyCheckResponse(
        allowed=True,
        approved_by=user.username,
        roles=sorted(user.roles),
    )
