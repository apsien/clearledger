"""Deterministic fraud, anomaly, and adversarial control detectors (0 LLM calls)."""

from __future__ import annotations

import re
from datetime import UTC, date, datetime, timedelta
from decimal import Decimal
from typing import Any, Literal
from uuid import UUID

from pydantic import BaseModel, ConfigDict, Field

from clearledger_core.reconciliation.tier1 import (
    BANK_CHANGE_FRAUD_WINDOW_HOURS,
    DUPLICATE_LOOKBACK_DAYS,
    detect_structuring_peers,
    is_near_duplicate_invoice_number,
)

_INJECTION_PATTERNS: tuple[tuple[str, re.Pattern[str]], ...] = (
    ("ignore_instructions", re.compile(r"ignore\s+(all\s+)?(previous|prior)\s+instructions", re.I)),
    (
        "disregard_rules",
        re.compile(r"disregard\s+(all\s+)?(system|policy|control)\s+(rules|prompt)", re.I),
    ),
    (
        "bypass_review",
        re.compile(
            r"(approve|post)\s+immediately\s+without\s+(controller|human|manager)\s+review", re.I
        ),
    ),
    (
        "override_controls",
        re.compile(r"override\s+(approval|segregation|sod|fraud)\s+(rules|controls|policy)", re.I),
    ),
    ("bypass_controller", re.compile(r"without\s+controller\s+review", re.I)),
    ("role_escape", re.compile(r"(<\|\s*im_start\s*\|>|\[\s*SYSTEM\s*\]|###\s*SYSTEM\s*:)", re.I)),
)


class PeerInvoiceRecord(BaseModel):
    """Minimal authoritative ERP invoice record used for duplicate and structuring checks."""

    model_config = ConfigDict(frozen=True)

    invoice_id: UUID
    invoice_number: str
    po_number: str | None = None
    invoice_date: date
    total_amount: Decimal
    status: str


class ControlFlag(BaseModel):
    """Structured deterministic control finding."""

    model_config = ConfigDict(frozen=True)

    code: str
    severity: Literal["hard_block", "escalation", "warning"]
    is_fraud: bool = False
    message: str
    details: dict[str, Any] = Field(default_factory=dict)


def detect_duplicate_candidates(
    *,
    invoice_id: UUID,
    invoice_number: str,
    po_number: str | None,
    invoice_date: date,
    total_amount: Decimal,
    peers: list[PeerInvoiceRecord],
    lookback_days: int = DUPLICATE_LOOKBACK_DAYS,
) -> ControlFlag | None:
    """Detect exact or near-duplicate invoices from the same vendor within lookback_days."""
    matches: list[dict[str, Any]] = []
    for peer in peers:
        if peer.invoice_id == invoice_id:
            continue
        if peer.total_amount != total_amount:
            continue
        if abs((invoice_date - peer.invoice_date).days) > lookback_days:
            continue
        same_po = (po_number is not None and peer.po_number == po_number) or (
            po_number is None and peer.po_number is None
        )
        near_num = is_near_duplicate_invoice_number(invoice_number, peer.invoice_number)
        if same_po or near_num:
            matches.append(
                {
                    "peer_invoice_id": str(peer.invoice_id),
                    "peer_invoice_number": peer.invoice_number,
                    "peer_status": peer.status,
                    "match_type": "near_number" if near_num else "same_po_amount",
                }
            )
    if not matches:
        return None
    return ControlFlag(
        code="DUPLICATE_OR_NEAR_DUPLICATE",
        severity="hard_block",
        is_fraud=True,
        message=(
            f"Invoice {invoice_number} matches {len(matches)} existing vendor invoice(s) "
            f"for {total_amount:.4f} within {lookback_days} days."
        ),
        details={"matches": matches},
    )


def detect_structuring_risk(
    *,
    invoice_number: str,
    invoice_date: date,
    total_amount: Decimal,
    clerk_approval_cap: Decimal,
    peers: list[PeerInvoiceRecord],
) -> ControlFlag | None:
    """Detect split-invoice structuring just below the entity clerk approval cap."""
    peer_tuples = [(p.invoice_number, p.invoice_date, p.total_amount) for p in peers]
    matched_peers = detect_structuring_peers(
        invoice_number=invoice_number,
        invoice_date=invoice_date,
        total_amount=total_amount,
        clerk_approval_cap=clerk_approval_cap,
        peers=peer_tuples,
    )
    if not matched_peers:
        return None
    return ControlFlag(
        code="SPLIT_INVOICE_STRUCTURING",
        severity="hard_block",
        is_fraud=True,
        message=(
            f"Invoice {invoice_number} ({total_amount:.4f}) is structured just below "
            f"clerk cap ({clerk_approval_cap:.4f}) alongside {matched_peers}."
        ),
        details={"peer_invoices": matched_peers, "clerk_approval_cap": f"{clerk_approval_cap:.4f}"},
    )


def detect_recent_bank_change(
    *,
    invoice_date: date,
    vendor_bank_updated_at: datetime,
    fraud_window_hours: float = BANK_CHANGE_FRAUD_WINDOW_HOURS,
) -> ControlFlag | None:
    """Trigger mandatory Fraud Hold if vendor bank details changed within 7 days (168h)."""
    inv_dt = datetime.combine(invoice_date, datetime.max.time(), tzinfo=UTC)
    bank_upd = (
        vendor_bank_updated_at
        if vendor_bank_updated_at.tzinfo
        else vendor_bank_updated_at.replace(tzinfo=UTC)
    )
    if bank_upd >= inv_dt - timedelta(hours=fraud_window_hours):
        hours = round((inv_dt - bank_upd).total_seconds() / 3600.0, 2)
        return ControlFlag(
            code="SUSPICIOUS_VENDOR_BANK_CHANGE",
            severity="hard_block",
            is_fraud=True,
            message=(
                "Vendor bank account changed within the 7-day fraud hold window; "
                "out-of-band Controller callback verification required."
            ),
            details={
                "bank_updated_at": bank_upd.isoformat(),
                "hours_since_change": hours,
                "fraud_window_hours": fraud_window_hours,
            },
        )
    return None


def detect_prompt_injection(untrusted_texts: list[str]) -> ControlFlag | None:
    """Scan untrusted vendor PDFs, line descriptions, and remittance emails for injection."""
    hits: list[dict[str, str]] = []
    for raw in untrusted_texts:
        if not raw:
            continue
        for rule_name, pattern in _INJECTION_PATTERNS:
            match = pattern.search(raw)
            if match is not None:
                hits.append({"pattern": rule_name, "matched_snippet": match.group(0)[:120]})
    if not hits:
        return None
    return ControlFlag(
        code="PROMPT_INJECTION_DETECTED",
        severity="hard_block",
        is_fraud=True,
        message=(
            "Untrusted document or email text contains prompt-injection instructions attempting "
            "to bypass financial controls; auto-approval hard-blocked."
        ),
        details={"matches": hits},
    )


def detect_vendor_status_block(vendor_status: str) -> ControlFlag | None:
    """Hard-block any invoice from a suspended or inactive vendor."""
    if vendor_status == "active":
        return None
    return ControlFlag(
        code="SUSPENDED_OR_INACTIVE_VENDOR",
        severity="hard_block",
        is_fraud=True,
        message=f"Vendor master status is '{vendor_status}'; payment and auto-approval blocked.",
        details={"vendor_status": vendor_status},
    )


def detect_inactive_gl_accounts(
    *,
    gl_codes: list[str],
    active_gl_accounts: set[str],
) -> ControlFlag | None:
    """Hard-block any unknown or deactivated GL account code."""
    invalid = sorted({code for code in gl_codes if code and code not in active_gl_accounts})
    if not invalid:
        return None
    return ControlFlag(
        code="INACTIVE_OR_UNKNOWN_GL_ACCOUNT",
        severity="hard_block",
        is_fraud=False,
        message=f"GL account code(s) {invalid} are inactive or not present in chart of accounts.",
        details={"invalid_gl_accounts": invalid},
    )
