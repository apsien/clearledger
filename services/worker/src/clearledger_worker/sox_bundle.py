"""Immutable SOX Audit Bundle schema and S3/Moto artifact writer."""

from __future__ import annotations

import json
from datetime import UTC, datetime
from typing import Any
from uuid import UUID, uuid4

from pydantic import BaseModel, Field

from clearledger_core.aws import ArtifactStore
from clearledger_core.reconciliation import compute_evidence_hash


class SoxAuditBundle(BaseModel):
    """Self-contained JSON audit bundle persisted to S3 for external SOX inspection."""

    schema_version: str = "1.0"
    bundle_id: UUID = Field(default_factory=uuid4)
    exception_id: UUID
    entity_code: str
    graph_version: str
    thread_id: str
    rollout_mode: str
    effective_action: str
    resolution_status: str
    human_decision: str | None = None
    approver: str | None = None
    approver_role: str | None = None
    decision_notes: str | None = None
    posted_je_id: str | None = None
    dispute_memo_id: str | None = None
    erp_evidence: dict[str, Any] = Field(default_factory=dict)
    policy_citations: list[dict[str, Any]] = Field(default_factory=list)
    toolbelt_calculations: dict[str, Any] = Field(default_factory=dict)
    control_verdict: dict[str, Any] = Field(default_factory=dict)
    llm_usage: dict[str, Any] = Field(default_factory=dict)
    created_at: str = Field(default_factory=lambda: datetime.now(UTC).isoformat())


def write_sox_audit_bundle(
    bundle: SoxAuditBundle,
    *,
    artifact_store: ArtifactStore | None,
) -> tuple[str | None, str]:
    """Compute canonical SHA-256 evidence_hash and persist immutable JSON bundle to S3."""
    payload = bundle.model_dump(mode="json")
    evidence_hash = compute_evidence_hash(payload)
    s3_key: str | None = None
    if artifact_store is not None:
        s3_key = f"audit-bundles/{bundle.entity_code}/{bundle.exception_id}.json"
        body = json.dumps(
            {"evidence_hash": evidence_hash, **payload},
            sort_keys=True,
            indent=2,
        ).encode("utf-8")
        artifact_store.put_bytes(s3_key, body, content_type="application/json")
    return s3_key, evidence_hash
