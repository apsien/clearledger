"""Signed Controller approval tokens binding journal-entry writes across API -> ERP MCP."""

from __future__ import annotations

import hashlib
import json
import time
from dataclasses import dataclass
from typing import Any

import jwt
from jwt import PyJWTError

from clearledger_core.auth.models import PermissionDeniedError
from clearledger_core.db.schemas import JournalEntryDraft

APPROVAL_ISSUER = "clearledger-api"
APPROVAL_AUDIENCE = "clearledger-erp-mcp"


@dataclass(frozen=True)
class VerifiedApproval:
    """Verified Controller approval claims extracted from a signed approval token."""

    approved_by: str
    approver_role: str
    created_by: str
    je_hash: str


def compute_je_payload_hash(draft: JournalEntryDraft) -> str:
    """Compute a canonical SHA-256 hash of a journal entry draft's financial content."""
    canonical = {
        "entity_code": draft.entity_code,
        "period_code": draft.period_code,
        "description": draft.description,
        "created_by": draft.created_by,
        "exception_id": str(draft.exception_id) if draft.exception_id else None,
        "lines": [
            {
                "line_number": line.line_number,
                "gl_account_code": line.gl_account_code,
                "debit": f"{line.debit:.4f}",
                "credit": f"{line.credit:.4f}",
                "memo": line.memo,
            }
            for line in sorted(draft.lines, key=lambda item: item.line_number)
        ],
    }
    encoded = json.dumps(canonical, sort_keys=True, separators=(",", ":")).encode("utf-8")
    return hashlib.sha256(encoded).hexdigest()


def mint_je_approval_token(
    draft: JournalEntryDraft,
    *,
    approved_by: str,
    approver_role: str,
    secret: str,
    ttl_seconds: int = 300,
) -> str:
    """Mint a short-lived HS256 token cryptographically bound to a specific balanced JE draft."""
    if not secret or len(secret) < 16:
        msg = "Approval signing secret must be at least 16 characters."
        raise ValueError(msg)
    if approver_role != "controller":
        raise PermissionDeniedError("Only a Controller may sign journal-entry approval tokens.")
    if approved_by.strip().lower() == draft.created_by.strip().lower():
        raise PermissionDeniedError(
            "Segregation of duties violation: approver cannot equal creator."
        )

    now = int(time.time())
    payload: dict[str, Any] = {
        "iss": APPROVAL_ISSUER,
        "aud": APPROVAL_AUDIENCE,
        "je_hash": compute_je_payload_hash(draft),
        "created_by": draft.created_by,
        "approved_by": approved_by,
        "approver_role": approver_role,
        "iat": now,
        "exp": now + ttl_seconds,
    }
    return jwt.encode(payload, secret, algorithm="HS256")


def verify_je_approval_token(
    token: str,
    draft: JournalEntryDraft,
    *,
    secret: str,
) -> VerifiedApproval:
    """Verify approval token signature, expiry, SoD, Controller role, and exact JE payload hash."""
    if not token or not token.strip():
        raise PermissionDeniedError("Missing signed Controller approval token.")

    try:
        claims: dict[str, Any] = jwt.decode(
            token.strip(),
            secret,
            algorithms=["HS256"],
            audience=APPROVAL_AUDIENCE,
            issuer=APPROVAL_ISSUER,
            options={"require": ["exp", "iat", "iss", "aud", "je_hash", "approved_by"]},
        )
    except PyJWTError as exc:
        raise PermissionDeniedError(f"Invalid or expired approval token: {exc}") from exc

    approved_by = str(claims.get("approved_by", "")).strip()
    approver_role = str(claims.get("approver_role", "")).strip()
    created_by = str(claims.get("created_by", "")).strip()
    token_hash = str(claims.get("je_hash", "")).strip()

    if approver_role != "controller":
        raise PermissionDeniedError("Approval token must be signed by a Controller.")
    if not approved_by or approved_by.lower() == draft.created_by.strip().lower():
        raise PermissionDeniedError(
            "Segregation of duties violation: approver cannot equal creator."
        )
    if created_by != draft.created_by:
        raise PermissionDeniedError("Approval token creator does not match journal entry creator.")

    expected_hash = compute_je_payload_hash(draft)
    if token_hash != expected_hash:
        raise PermissionDeniedError(
            "Approval token payload hash mismatch: journal entry was altered after approval."
        )

    return VerifiedApproval(
        approved_by=approved_by,
        approver_role=approver_role,
        created_by=created_by,
        je_hash=token_hash,
    )
