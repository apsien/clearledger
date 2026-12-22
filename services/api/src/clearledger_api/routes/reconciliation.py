"""Reconciliation run, exception, journal entry, and SOX audit trail endpoints."""

from __future__ import annotations

import json
from datetime import datetime
from decimal import Decimal
from typing import Annotated, Any, Literal
from uuid import UUID

import httpx
from fastapi import APIRouter, Depends, HTTPException, Query, Request, status
from fastapi.responses import JSONResponse
from pydantic import BaseModel, Field
from sqlalchemy import func, select
from sqlalchemy.orm import Session, selectinload

from clearledger_api.deps import get_current_user, get_db_session, require_roles_dep
from clearledger_core.auth import (
    AuthenticatedUser,
    PermissionDeniedError,
    assert_can_approve_exception,
)
from clearledger_core.aws import ArtifactStore
from clearledger_core.db import (
    AuditEvent,
    Entity,
    Invoice,
    JournalEntry,
    ReconciliationException,
    ReconciliationRun,
)
from clearledger_core.reconciliation import Tier1Matcher
from clearledger_core.sqs import SqsPublisher
from clearledger_core.telemetry import get_metrics

reconciliation_router = APIRouter(prefix="/api/v1", tags=["reconciliation"])

_RUN_TRIGGER_ROLES = frozenset({"ap_clerk", "controller", "admin"})


class TriggerRunRequest(BaseModel):
    """Optional parameters for triggering a Tier-1 deterministic reconciliation batch."""

    entity_code: str | None = Field(default=None, min_length=1, max_length=32)
    rollout_mode: Literal["shadow", "hitl_copilot", "auto_post"] | None = None
    shadow_enabled: bool | None = None


class Tier1RunSummaryResponse(BaseModel):
    """Per-entity result of a Tier-1 deterministic reconciliation run."""

    run_id: UUID
    entity_code: str
    invoices_evaluated: int
    reconciled_count: int
    exceptions_created: int
    lump_sum_exceptions_created: int
    sqs_enqueued: int
    llm_cost_usd: str
    exception_breakdown: dict[str, int]


class TriggerRunResponse(BaseModel):
    """Aggregated response for a triggered Tier-1 reconciliation batch."""

    runs: list[Tier1RunSummaryResponse]
    total_invoices_evaluated: int
    total_reconciled: int
    total_exceptions: int
    total_sqs_enqueued: int


class ReconciliationRunItem(BaseModel):
    """Stored reconciliation run metadata and summary statistics."""

    run_id: UUID
    entity_code: str
    run_mode: str
    graph_version: str
    status: str
    started_at: datetime
    completed_at: datetime | None
    stats_json: dict[str, Any]


class ReconciliationExceptionItem(BaseModel):
    """Stored reconciliation exception awaiting or completing review."""

    exception_id: UUID
    run_id: UUID | None
    entity_code: str
    invoice_id: UUID | None
    bank_tx_id: UUID | None
    exception_type: str
    variance_amount: str
    currency_code: str
    status: str
    rollout_mode: str
    langgraph_thread_id: str | None
    resolution_json: dict[str, Any]
    created_at: datetime
    updated_at: datetime


class AuditEventItem(BaseModel):
    """Immutable SOX audit trail record."""

    event_id: UUID
    exception_id: UUID | None
    entity_code: str
    actor_id: str
    actor_role: str
    action: str
    evidence_hash: str
    s3_bundle_key: str | None
    langsmith_trace_id: str | None
    payload_json: dict[str, Any]
    created_at: datetime


class ExceptionDetailResponse(BaseModel):
    """Exception details together with its ordered SOX audit history."""

    exception: ReconciliationExceptionItem
    audit_events: list[AuditEventItem]


class JournalEntryLineItem(BaseModel):
    """Single debit or credit line on a journal entry."""

    je_line_id: UUID
    line_number: int
    gl_account_code: str
    debit: str
    credit: str
    memo: str


class JournalEntryItem(BaseModel):
    """Adjusting journal entry with its balanced lines."""

    je_id: UUID
    exception_id: UUID | None
    entity_code: str
    period_code: str
    description: str
    status: str
    created_by: str
    approved_by: str | None
    posted_at: datetime | None
    created_at: datetime
    lines: list[JournalEntryLineItem]


def _serialize_exception(row: ReconciliationException) -> ReconciliationExceptionItem:
    return ReconciliationExceptionItem(
        exception_id=row.exception_id,
        run_id=row.run_id,
        entity_code=row.entity_code,
        invoice_id=row.invoice_id,
        bank_tx_id=row.bank_tx_id,
        exception_type=row.exception_type,
        variance_amount=f"{row.variance_amount:.4f}",
        currency_code=row.currency_code,
        status=row.status,
        rollout_mode=row.rollout_mode,
        langgraph_thread_id=row.langgraph_thread_id,
        resolution_json=row.resolution_json,
        created_at=row.created_at,
        updated_at=row.updated_at,
    )


def _serialize_audit_event(row: AuditEvent) -> AuditEventItem:
    return AuditEventItem(
        event_id=row.event_id,
        exception_id=row.exception_id,
        entity_code=row.entity_code,
        actor_id=row.actor_id,
        actor_role=row.actor_role,
        action=row.action,
        evidence_hash=row.evidence_hash,
        s3_bundle_key=row.s3_bundle_key,
        langsmith_trace_id=row.langsmith_trace_id,
        payload_json=row.payload_json,
        created_at=row.created_at,
    )


@reconciliation_router.post("/reconciliation/runs", response_model=TriggerRunResponse)
def trigger_reconciliation_run(
    request: Request,
    user: Annotated[AuthenticatedUser, Depends(require_roles_dep(_RUN_TRIGGER_ROLES))],
    session: Annotated[Session, Depends(get_db_session)],
    body: TriggerRunRequest | None = None,
) -> TriggerRunResponse:
    """Run deterministic Tier-1 reconciliation and enqueue exceptions to SQS."""
    req = body or TriggerRunRequest()
    if req.entity_code is not None:
        entity = session.get(Entity, req.entity_code)
        if entity is None:
            raise HTTPException(
                status_code=status.HTTP_404_NOT_FOUND,
                detail=f"Unknown entity_code: {req.entity_code}",
            )
        entity_codes = [entity.entity_code]
    else:
        entity_codes = list(
            session.scalars(select(Entity.entity_code).order_by(Entity.entity_code.asc())).all()
        )

    rollout_mode: str = req.rollout_mode or request.app.state.default_rollout_mode
    shadow_enabled: bool = (
        req.shadow_enabled
        if req.shadow_enabled is not None
        else request.app.state.shadow_mode_enabled
    )
    sqs_publisher: SqsPublisher | None = request.app.state.sqs_publisher
    matcher = Tier1Matcher()
    actor_role = sorted(user.roles)[0]

    summaries: list[Tier1RunSummaryResponse] = []
    for code in entity_codes:
        res = matcher.run(
            session,
            entity_code=code,
            actor_id=user.username,
            actor_role=actor_role,
            rollout_mode=rollout_mode,
            sqs_publisher=sqs_publisher,
            shadow_enabled=shadow_enabled,
        )
        get_metrics().record_reconciliation_run(
            entity_code=res.entity_code,
            reconciled_count=res.reconciled_count,
            exceptions_count=res.exceptions_created + res.lump_sum_exceptions_created,
        )
        summaries.append(
            Tier1RunSummaryResponse(
                run_id=res.run_id,
                entity_code=res.entity_code,
                invoices_evaluated=res.invoices_evaluated,
                reconciled_count=res.reconciled_count,
                exceptions_created=res.exceptions_created,
                lump_sum_exceptions_created=res.lump_sum_exceptions_created,
                sqs_enqueued=res.sqs_enqueued,
                llm_cost_usd=res.llm_cost_usd,
                exception_breakdown=res.exception_breakdown,
            )
        )

    return TriggerRunResponse(
        runs=summaries,
        total_invoices_evaluated=sum(r.invoices_evaluated for r in summaries),
        total_reconciled=sum(r.reconciled_count for r in summaries),
        total_exceptions=sum(
            r.exceptions_created + r.lump_sum_exceptions_created for r in summaries
        ),
        total_sqs_enqueued=sum(r.sqs_enqueued for r in summaries),
    )


@reconciliation_router.get("/reconciliation/runs", response_model=list[ReconciliationRunItem])
def list_reconciliation_runs(
    _user: Annotated[AuthenticatedUser, Depends(get_current_user)],
    session: Annotated[Session, Depends(get_db_session)],
    entity_code: str | None = None,
    limit: Annotated[int, Query(ge=1, le=200)] = 50,
) -> list[ReconciliationRunItem]:
    """List recent reconciliation runs across entities."""
    stmt = select(ReconciliationRun).order_by(ReconciliationRun.started_at.desc()).limit(limit)
    if entity_code is not None:
        stmt = stmt.where(ReconciliationRun.entity_code == entity_code)
    rows = session.scalars(stmt).all()
    return [
        ReconciliationRunItem(
            run_id=r.run_id,
            entity_code=r.entity_code,
            run_mode=r.run_mode,
            graph_version=r.graph_version,
            status=r.status,
            started_at=r.started_at,
            completed_at=r.completed_at,
            stats_json=r.stats_json,
        )
        for r in rows
    ]


@reconciliation_router.get("/exceptions", response_model=list[ReconciliationExceptionItem])
def list_exceptions(
    _user: Annotated[AuthenticatedUser, Depends(get_current_user)],
    session: Annotated[Session, Depends(get_db_session)],
    entity_code: str | None = None,
    status_filter: Annotated[str | None, Query(alias="status")] = None,
    exception_type: str | None = None,
    limit: Annotated[int, Query(ge=1, le=500)] = 100,
) -> list[ReconciliationExceptionItem]:
    """List reconciliation exceptions with optional entity, status, and type filters."""
    stmt = (
        select(ReconciliationException)
        .order_by(ReconciliationException.created_at.desc())
        .limit(limit)
    )
    if entity_code is not None:
        stmt = stmt.where(ReconciliationException.entity_code == entity_code)
    if status_filter is not None:
        stmt = stmt.where(ReconciliationException.status == status_filter)
    if exception_type is not None:
        stmt = stmt.where(ReconciliationException.exception_type == exception_type)
    rows = session.scalars(stmt).all()
    return [_serialize_exception(row) for row in rows]


@reconciliation_router.get("/exceptions/{exception_id}", response_model=ExceptionDetailResponse)
def get_exception_detail(
    exception_id: UUID,
    _user: Annotated[AuthenticatedUser, Depends(get_current_user)],
    session: Annotated[Session, Depends(get_db_session)],
) -> ExceptionDetailResponse:
    """Fetch a single reconciliation exception with its ordered SOX audit events."""
    exc = session.get(ReconciliationException, exception_id)
    if exc is None:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail=f"Exception not found: {exception_id}",
        )
    events = session.scalars(
        select(AuditEvent)
        .where(AuditEvent.exception_id == exception_id)
        .order_by(AuditEvent.created_at.asc())
    ).all()
    return ExceptionDetailResponse(
        exception=_serialize_exception(exc),
        audit_events=[_serialize_audit_event(ev) for ev in events],
    )


@reconciliation_router.get("/journal-entries", response_model=list[JournalEntryItem])
def list_journal_entries(
    _user: Annotated[AuthenticatedUser, Depends(get_current_user)],
    session: Annotated[Session, Depends(get_db_session)],
    entity_code: str | None = None,
    status_filter: Annotated[str | None, Query(alias="status")] = None,
    limit: Annotated[int, Query(ge=1, le=500)] = 100,
) -> list[JournalEntryItem]:
    """List adjusting journal entries with their debit/credit lines."""
    stmt = (
        select(JournalEntry)
        .options(selectinload(JournalEntry.lines))
        .order_by(JournalEntry.created_at.desc())
        .limit(limit)
    )
    if entity_code is not None:
        stmt = stmt.where(JournalEntry.entity_code == entity_code)
    if status_filter is not None:
        stmt = stmt.where(JournalEntry.status == status_filter)
    rows = session.scalars(stmt).all()
    return [
        JournalEntryItem(
            je_id=je.je_id,
            exception_id=je.exception_id,
            entity_code=je.entity_code,
            period_code=je.period_code,
            description=je.description,
            status=je.status,
            created_by=je.created_by,
            approved_by=je.approved_by,
            posted_at=je.posted_at,
            created_at=je.created_at,
            lines=[
                JournalEntryLineItem(
                    je_line_id=ln.je_line_id,
                    line_number=ln.line_number,
                    gl_account_code=ln.gl_account_code,
                    debit=f"{ln.debit:.4f}",
                    credit=f"{ln.credit:.4f}",
                    memo=ln.memo,
                )
                for ln in sorted(je.lines, key=lambda item: item.line_number)
            ],
        )
        for je in rows
    ]


@reconciliation_router.get("/audit-events", response_model=list[AuditEventItem])
def list_audit_events(
    _user: Annotated[AuthenticatedUser, Depends(get_current_user)],
    session: Annotated[Session, Depends(get_db_session)],
    entity_code: str | None = None,
    exception_id: UUID | None = None,
    action: str | None = None,
    limit: Annotated[int, Query(ge=1, le=500)] = 100,
) -> list[AuditEventItem]:
    """List immutable SOX audit events with optional entity, exception, and action filters."""
    stmt = select(AuditEvent).order_by(AuditEvent.created_at.desc()).limit(limit)
    if entity_code is not None:
        stmt = stmt.where(AuditEvent.entity_code == entity_code)
    if exception_id is not None:
        stmt = stmt.where(AuditEvent.exception_id == exception_id)
    if action is not None:
        stmt = stmt.where(AuditEvent.action == action)
    rows = session.scalars(stmt).all()
    return [_serialize_audit_event(ev) for ev in rows]


class ExceptionDecisionRequest(BaseModel):
    """Controller or AP Clerk decision resuming a paused Tier-2 HITL exception."""

    decision: Literal["approve", "reject", "escalate"]
    notes: str = Field(default="", max_length=1000)


class ExceptionDecisionResponse(BaseModel):
    """Result returned after resuming a paused HITL LangGraph checkpoint."""

    exception_id: str
    thread_id: str
    status: str
    effective_action: str | None = None
    posted_je_id: str | None = None
    dispute_memo_id: str | None = None
    s3_bundle_key: str | None = None
    evidence_hash: str | None = None
    decided_by: str


@reconciliation_router.post(
    "/exceptions/{exception_id}/decision",
    response_model=ExceptionDecisionResponse,
)
async def submit_exception_decision(
    exception_id: UUID,
    body: ExceptionDecisionRequest,
    request: Request,
    user: Annotated[AuthenticatedUser, Depends(require_roles_dep(_RUN_TRIGGER_ROLES))],
    session: Annotated[Session, Depends(get_db_session)],
) -> ExceptionDecisionResponse:
    """Enforce RBAC + Segregation of Duties and resume a paused LangGraph HITL exception."""
    exc = session.get(ReconciliationException, exception_id)
    if exc is None:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail=f"Exception not found: {exception_id}",
        )
    if exc.status != "pending_approval":
        raise HTTPException(
            status_code=status.HTTP_409_CONFLICT,
            detail=f"Exception {exception_id} is '{exc.status}', not 'pending_approval'.",
        )

    entity = session.get(Entity, exc.entity_code)
    clerk_cap = entity.clerk_approval_cap if entity else Decimal("5000.0000")
    res_json = exc.resolution_json or {}
    proposal = res_json.get("proposal", {})
    verdict = res_json.get("control_verdict", {})
    proposed_je = proposal.get("proposed_je")
    created_by = str(proposed_je.get("created_by")) if isinstance(proposed_je, dict) else "system"
    is_aje = proposed_je is not None
    has_fraud_flag = bool(verdict.get("has_fraud_flag", False))
    requires_controller = bool(verdict.get("requires_controller", False))

    if body.decision == "approve":
        try:
            assert_can_approve_exception(
                user,
                created_by=created_by,
                variance_amount=abs(exc.variance_amount),
                clerk_approval_cap=clerk_cap,
                is_aje=is_aje,
                has_fraud_flag=has_fraud_flag,
            )
        except PermissionDeniedError as exc_err:
            raise HTTPException(
                status_code=status.HTTP_403_FORBIDDEN,
                detail=str(exc_err),
            ) from exc_err

        if requires_controller and "controller" not in user.roles and "admin" not in user.roles:
            raise HTTPException(
                status_code=status.HTTP_403_FORBIDDEN,
                detail="This exception requires Controller sign-off.",
            )

    approver_role = (
        "controller"
        if "controller" in user.roles
        else ("admin" if "admin" in user.roles else sorted(user.roles)[0])
    )
    worker_url: str = request.app.state.worker_url.rstrip("/")
    worker_key: str = request.app.state.worker_api_key
    worker_payload = {
        "decision": body.decision,
        "approver": user.username,
        "approver_role": approver_role,
        "notes": body.notes,
    }
    headers = {"X-Worker-Key": worker_key}
    external_client: httpx.AsyncClient | None = request.app.state.worker_http_client

    try:
        if external_client is not None:
            resp = await external_client.post(
                f"{worker_url}/internal/exceptions/{exception_id}/resume",
                json=worker_payload,
                headers=headers,
            )
        else:
            async with httpx.AsyncClient(timeout=60.0) as client:
                resp = await client.post(
                    f"{worker_url}/internal/exceptions/{exception_id}/resume",
                    json=worker_payload,
                    headers=headers,
                )
    except httpx.HTTPError as exc_err:
        raise HTTPException(
            status_code=status.HTTP_502_BAD_GATEWAY,
            detail=f"Failed contacting worker resume endpoint: {exc_err}",
        ) from exc_err

    if resp.status_code >= 400:
        raise HTTPException(status_code=resp.status_code, detail=resp.text)

    data: dict[str, Any] = resp.json()
    get_metrics().record_exception_decision(
        decision=body.decision,
        approver_role=approver_role,
    )
    return ExceptionDecisionResponse(
        exception_id=str(data["exception_id"]),
        thread_id=str(data["thread_id"]),
        status=str(data["status"]),
        effective_action=data.get("effective_action"),
        posted_je_id=data.get("posted_je_id"),
        dispute_memo_id=data.get("dispute_memo_id"),
        s3_bundle_key=data.get("s3_bundle_key"),
        evidence_hash=data.get("evidence_hash"),
        decided_by=user.username,
    )


_HIGH_RISK_EXCEPTION_TYPES = frozenset(
    {
        "duplicate_invoice",
        "split_invoice_structuring",
        "suspicious_bank_change",
        "suspended_vendor",
        "inactive_gl_account",
        "closed_fiscal_period",
    }
)


class OverviewMetricsResponse(BaseModel):
    """Executive reconciliation, control effectiveness, and operating cost metrics."""

    entity_code: str | None
    total_invoices: int
    reconciled_invoices: int
    unmatched_invoices: int
    exception_invoices: int
    disputed_invoices: int
    paid_invoices: int
    straight_through_rate: float
    total_exceptions: int
    open_exceptions: int
    active_control_holds: int
    exceptions_by_status: dict[str, int]
    exceptions_by_type: dict[str, int]
    total_variance_amount: str
    blocked_risk_amount: str
    posted_journal_entries: int
    total_audit_events: int
    total_processing_cost_usd: str
    estimated_manual_hours_saved: float
    current_rollout_mode: str
    shadow_mode_enabled: bool
    recent_runs: list[ReconciliationRunItem]


@reconciliation_router.get("/exceptions/{exception_id}/audit-bundle")
def download_audit_bundle(
    exception_id: UUID,
    request: Request,
    _user: Annotated[AuthenticatedUser, Depends(get_current_user)],
    session: Annotated[Session, Depends(get_db_session)],
) -> JSONResponse:
    """Download the archived JSON audit bundle for a finalized exception."""
    exc = session.get(ReconciliationException, exception_id)
    if exc is None:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail=f"Exception not found: {exception_id}",
        )

    s3_key: str | None = None
    if isinstance(exc.resolution_json, dict) and exc.resolution_json.get("s3_bundle_key"):
        s3_key = str(exc.resolution_json["s3_bundle_key"])
    if not s3_key:
        ev = session.scalar(
            select(AuditEvent)
            .where(
                AuditEvent.exception_id == exception_id,
                AuditEvent.s3_bundle_key.is_not(None),
            )
            .order_by(AuditEvent.created_at.desc())
        )
        if ev is not None:
            s3_key = ev.s3_bundle_key

    if not s3_key:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail="Audit archive bundle is generated once the exception review is finalized.",
        )

    store: ArtifactStore = request.app.state.artifact_store
    try:
        raw = store.get_bytes(s3_key)
        parsed: dict[str, Any] = json.loads(raw.decode("utf-8"))
    except Exception as exc_err:
        raise HTTPException(
            status_code=status.HTTP_502_BAD_GATEWAY,
            detail=f"Unable to read audit bundle '{s3_key}': {exc_err}",
        ) from exc_err

    return JSONResponse(
        content=parsed,
        headers={"Content-Disposition": f'attachment; filename="audit-bundle-{exception_id}.json"'},
    )


@reconciliation_router.get("/overview/metrics", response_model=OverviewMetricsResponse)
def get_overview_metrics(
    request: Request,
    _user: Annotated[AuthenticatedUser, Depends(get_current_user)],
    session: Annotated[Session, Depends(get_db_session)],
    entity_code: str | None = None,
) -> OverviewMetricsResponse:
    """Return executive reconciliation KPIs, prevented risk totals, and run history."""
    inv_stmt = select(Invoice.status, func.count(Invoice.invoice_id)).group_by(Invoice.status)
    if entity_code is not None:
        inv_stmt = inv_stmt.where(Invoice.entity_code == entity_code)
    inv_counts = {str(st): int(cnt) for st, cnt in session.execute(inv_stmt).all()}

    reconciled_inv = inv_counts.get("reconciled", 0)
    unmatched_inv = inv_counts.get("unmatched", 0)
    exception_inv = inv_counts.get("exception", 0)
    disputed_inv = inv_counts.get("disputed", 0)
    paid_inv = inv_counts.get("paid", 0)
    total_inv = sum(inv_counts.values())

    processed_inv = reconciled_inv + exception_inv + disputed_inv
    stp_rate = round(reconciled_inv / processed_inv, 4) if processed_inv > 0 else 0.0

    exc_stmt = select(ReconciliationException)
    if entity_code is not None:
        exc_stmt = exc_stmt.where(ReconciliationException.entity_code == entity_code)
    exc_rows = list(session.scalars(exc_stmt).all())

    by_status: dict[str, int] = {}
    by_type: dict[str, int] = {}
    total_var = Decimal("0.0000")
    blocked_risk = Decimal("0.0000")
    total_cost = Decimal("0.000000")
    resolved_excs = 0
    open_excs = 0
    active_holds = 0

    for row in exc_rows:
        by_status[row.status] = by_status.get(row.status, 0) + 1
        by_type[row.exception_type] = by_type.get(row.exception_type, 0) + 1
        abs_var = abs(row.variance_amount)
        total_var += abs_var
        is_closed = row.status in {"resolved", "disputed", "rejected"}
        if is_closed:
            resolved_excs += 1
        else:
            open_excs += 1

        res_json = row.resolution_json or {}
        verdict = res_json.get("control_verdict", {})
        has_fraud = isinstance(verdict, dict) and bool(verdict.get("has_fraud_flag", False))
        is_high_risk = row.exception_type in _HIGH_RISK_EXCEPTION_TYPES or has_fraud
        if is_high_risk:
            blocked_risk += abs_var
            if not is_closed:
                active_holds += 1

        llm_usage = res_json.get("llm_usage", {})
        if isinstance(llm_usage, dict) and llm_usage.get("estimated_cost_usd"):
            total_cost += Decimal(str(llm_usage["estimated_cost_usd"]))

    je_stmt = select(func.count(JournalEntry.je_id)).where(JournalEntry.status == "posted")
    if entity_code is not None:
        je_stmt = je_stmt.where(JournalEntry.entity_code == entity_code)
    posted_jes = int(session.scalar(je_stmt) or 0)

    audit_stmt = select(func.count(AuditEvent.event_id))
    if entity_code is not None:
        audit_stmt = audit_stmt.where(AuditEvent.entity_code == entity_code)
    total_audits = int(session.scalar(audit_stmt) or 0)

    runs_stmt = select(ReconciliationRun).order_by(ReconciliationRun.started_at.desc()).limit(10)
    if entity_code is not None:
        runs_stmt = runs_stmt.where(ReconciliationRun.entity_code == entity_code)
    runs_rows = list(session.scalars(runs_stmt).all())

    hours_saved = round(reconciled_inv * 0.15 + resolved_excs * 0.5, 1)

    return OverviewMetricsResponse(
        entity_code=entity_code,
        total_invoices=total_inv,
        reconciled_invoices=reconciled_inv,
        unmatched_invoices=unmatched_inv,
        exception_invoices=exception_inv,
        disputed_invoices=disputed_inv,
        paid_invoices=paid_inv,
        straight_through_rate=stp_rate,
        total_exceptions=len(exc_rows),
        open_exceptions=open_excs,
        active_control_holds=active_holds,
        exceptions_by_status=by_status,
        exceptions_by_type=by_type,
        total_variance_amount=f"{total_var:.4f}",
        blocked_risk_amount=f"{blocked_risk:.4f}",
        posted_journal_entries=posted_jes,
        total_audit_events=total_audits,
        total_processing_cost_usd=f"{total_cost:.6f}",
        estimated_manual_hours_saved=hours_saved,
        current_rollout_mode=str(request.app.state.default_rollout_mode),
        shadow_mode_enabled=bool(request.app.state.shadow_mode_enabled),
        recent_runs=[
            ReconciliationRunItem(
                run_id=r.run_id,
                entity_code=r.entity_code,
                run_mode=r.run_mode,
                graph_version=r.graph_version,
                status=r.status,
                started_at=r.started_at,
                completed_at=r.completed_at,
                stats_json=r.stats_json,
            )
            for r in runs_rows
        ],
    )
