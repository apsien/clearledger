"""Shadow-mode comparison inspection and Controller rollout-mode promotion endpoints."""

from __future__ import annotations

from datetime import datetime
from typing import Annotated, Any, Literal
from uuid import UUID, uuid4

from fastapi import APIRouter, Depends, HTTPException, Query, Request, status
from pydantic import BaseModel, Field
from sqlalchemy import select
from sqlalchemy.orm import Session

from clearledger_api.deps import get_current_user, get_db_session, require_roles_dep
from clearledger_core.auth import AuthenticatedUser
from clearledger_core.db import AuditEvent, ReconciliationException, ShadowComparison
from clearledger_core.reconciliation import compute_evidence_hash
from clearledger_core.shadow import PromotionReadinessReport, evaluate_promotion_readiness

shadow_router = APIRouter(prefix="/api/v1/shadow", tags=["shadow"])

_PROMOTION_ROLES = frozenset({"controller", "admin"})


class ShadowComparisonItem(BaseModel):
    """Single persisted shadow comparison row."""

    comparison_id: UUID
    exception_id: UUID
    champion_version: str
    challenger_version: str
    champion_decision: str
    challenger_decision: str
    decision_match: bool
    gl_exact_match: bool
    dollar_leakage: str
    champion_cost_usd: str
    challenger_cost_usd: str
    champion_latency_ms: int
    challenger_latency_ms: int
    details_json: dict[str, Any]
    created_at: datetime


class ShadowSummaryResponse(BaseModel):
    """Aggregate shadow parity metrics, $0.00 dollar-leakage gate, and active rollout mode."""

    current_rollout_mode: str
    shadow_mode_enabled: bool
    readiness: PromotionReadinessReport


class UpdateRolloutModeRequest(BaseModel):
    """Controller/Admin request to promote or adjust the active rollout mode."""

    rollout_mode: Literal["shadow", "hitl_copilot", "auto_post"]
    shadow_mode_enabled: bool | None = None
    min_comparisons: int = Field(default=1, ge=1, le=1000)
    min_parity_rate: float = Field(default=0.95, ge=0.0, le=1.0)


class UpdateRolloutModeResponse(BaseModel):
    """Confirmed rollout-mode update together with the evaluated promotion readiness report."""

    rollout_mode: str
    shadow_mode_enabled: bool
    updated_by: str
    readiness: PromotionReadinessReport


def _query_comparisons(
    session: Session,
    *,
    entity_code: str | None = None,
    limit: int = 500,
) -> list[ShadowComparison]:
    stmt = select(ShadowComparison).order_by(ShadowComparison.created_at.desc()).limit(limit)
    if entity_code is not None:
        stmt = stmt.join(
            ReconciliationException,
            ReconciliationException.exception_id == ShadowComparison.exception_id,
        ).where(ReconciliationException.entity_code == entity_code)
    return list(session.scalars(stmt).all())


@shadow_router.get("/comparisons", response_model=list[ShadowComparisonItem])
def list_shadow_comparisons(
    _user: Annotated[AuthenticatedUser, Depends(get_current_user)],
    session: Annotated[Session, Depends(get_db_session)],
    entity_code: str | None = None,
    limit: Annotated[int, Query(ge=1, le=500)] = 100,
) -> list[ShadowComparisonItem]:
    """List persisted shadow comparison records."""
    rows = _query_comparisons(session, entity_code=entity_code, limit=limit)
    return [
        ShadowComparisonItem(
            comparison_id=r.comparison_id,
            exception_id=r.exception_id,
            champion_version=r.champion_version,
            challenger_version=r.challenger_version,
            champion_decision=r.champion_decision,
            challenger_decision=r.challenger_decision,
            decision_match=r.decision_match,
            gl_exact_match=r.gl_exact_match,
            dollar_leakage=f"{r.dollar_leakage:.4f}",
            champion_cost_usd=f"{r.champion_cost_usd:.6f}",
            challenger_cost_usd=f"{r.challenger_cost_usd:.6f}",
            champion_latency_ms=r.champion_latency_ms,
            challenger_latency_ms=r.challenger_latency_ms,
            details_json=r.details_json,
            created_at=r.created_at,
        )
        for r in rows
    ]


@shadow_router.get("/summary", response_model=ShadowSummaryResponse)
def get_shadow_summary(
    request: Request,
    _user: Annotated[AuthenticatedUser, Depends(get_current_user)],
    session: Annotated[Session, Depends(get_db_session)],
    entity_code: str | None = None,
    min_comparisons: Annotated[int, Query(ge=1, le=1000)] = 1,
    min_parity_rate: Annotated[float, Query(ge=0.0, le=1.0)] = 0.95,
) -> ShadowSummaryResponse:
    """Return aggregate shadow parity, cost/latency deltas, and promotion readiness status."""
    rows = _query_comparisons(session, entity_code=entity_code, limit=500)
    readiness = evaluate_promotion_readiness(
        rows,
        min_comparisons=min_comparisons,
        min_parity_rate=min_parity_rate,
    )
    return ShadowSummaryResponse(
        current_rollout_mode=str(request.app.state.default_rollout_mode),
        shadow_mode_enabled=bool(request.app.state.shadow_mode_enabled),
        readiness=readiness,
    )


@shadow_router.post("/rollout-mode", response_model=UpdateRolloutModeResponse)
def update_rollout_mode(
    body: UpdateRolloutModeRequest,
    request: Request,
    user: Annotated[AuthenticatedUser, Depends(require_roles_dep(_PROMOTION_ROLES))],
    session: Annotated[Session, Depends(get_db_session)],
) -> UpdateRolloutModeResponse:
    """Update active rollout mode; blocks promotion to auto_post unless $0 leakage gate passes."""
    rows = _query_comparisons(session, limit=500)
    readiness = evaluate_promotion_readiness(
        rows,
        min_comparisons=body.min_comparisons,
        min_parity_rate=body.min_parity_rate,
    )
    if body.rollout_mode == "auto_post" and not readiness.promotion_ready:
        raise HTTPException(
            status_code=status.HTTP_409_CONFLICT,
            detail=(
                "Cannot promote rollout mode to 'auto_post': "
                + "; ".join(readiness.blocking_reasons)
            ),
        )

    previous_mode = str(request.app.state.default_rollout_mode)
    request.app.state.default_rollout_mode = body.rollout_mode
    if body.shadow_mode_enabled is not None:
        request.app.state.shadow_mode_enabled = body.shadow_mode_enabled

    payload = {
        "previous_rollout_mode": previous_mode,
        "new_rollout_mode": body.rollout_mode,
        "shadow_mode_enabled": bool(request.app.state.shadow_mode_enabled),
        "total_dollar_leakage": readiness.total_dollar_leakage,
        "decision_parity_rate": readiness.decision_parity_rate,
    }
    session.add(
        AuditEvent(
            event_id=uuid4(),
            exception_id=None,
            entity_code="GLOBAL",
            actor_id=user.username,
            actor_role="controller" if "controller" in user.roles else "admin",
            action="rollout_mode_updated",
            evidence_hash=compute_evidence_hash(payload),
            payload_json=payload,
        )
    )
    session.commit()

    return UpdateRolloutModeResponse(
        rollout_mode=body.rollout_mode,
        shadow_mode_enabled=bool(request.app.state.shadow_mode_enabled),
        updated_by=user.username,
        readiness=readiness,
    )
