"""100% deterministic financial control verification gate (NO LLM involved)."""

from __future__ import annotations

from datetime import date, datetime
from decimal import Decimal
from typing import Literal
from uuid import UUID

from pydantic import BaseModel, ConfigDict, Field

from clearledger_core.controls.detectors import (
    ControlFlag,
    PeerInvoiceRecord,
    detect_duplicate_candidates,
    detect_inactive_gl_accounts,
    detect_prompt_injection,
    detect_recent_bank_change,
    detect_structuring_risk,
    detect_vendor_status_block,
)
from clearledger_core.db.schemas import JournalEntryDraft

ProposedAction = Literal[
    "AUTO_MATCH_TOLERANCE",
    "PROPOSE_AJE",
    "DRAFT_VENDOR_DISPUTE",
    "ESCALATE_FRAUD_OR_POLICY",
]

DEFAULT_PRICE_VARIANCE_PCT_CAP = Decimal("0.010000")
DEFAULT_NON_PO_CONTROLLER_CAP = Decimal("2500.0000")
PPV_GL_ACCOUNT = "5190"


class AuthoritativeErpContext(BaseModel):
    """Authoritative ERP/subledger/bank facts fetched via erp-mcp (never LLM-invented)."""

    model_config = ConfigDict(frozen=True)

    entity_code: str
    materiality_auto_cap: Decimal
    clerk_approval_cap: Decimal
    rollout_mode: Literal["shadow", "hitl_copilot", "auto_post"] = "hitl_copilot"
    vendor_id: UUID
    vendor_status: str
    vendor_bank_updated_at: datetime
    invoice_id: UUID
    invoice_number: str
    invoice_date: date
    invoice_total: Decimal
    po_number: str | None = None
    po_total: Decimal | None = None
    valid_po_numbers: set[str] = Field(default_factory=set)
    active_gl_accounts: set[str] = Field(default_factory=set)
    open_fiscal_periods: set[str] = Field(default_factory=set)
    invoice_period_code: str | None = None
    invoice_period_status: str | None = None
    invoice_gl_codes: list[str] = Field(default_factory=list)
    peer_invoices: list[PeerInvoiceRecord] = Field(default_factory=list)
    untrusted_texts: list[str] = Field(default_factory=list)
    price_variance_pct_cap: Decimal = DEFAULT_PRICE_VARIANCE_PCT_CAP
    non_po_controller_threshold: Decimal = DEFAULT_NON_PO_CONTROLLER_CAP


class ResolutionProposal(BaseModel):
    """Candidate exception resolution emitted by Tier-2 investigation before controls."""

    model_config = ConfigDict(frozen=True)

    proposed_action: ProposedAction
    variance_amount: Decimal
    referenced_po_numbers: list[str] = Field(default_factory=list)
    referenced_vendor_id: UUID | None = None
    referenced_invoice_id: UUID | None = None
    proposed_je: JournalEntryDraft | None = None
    cited_policy_versions: list[str] = Field(default_factory=list)
    rationale: str = ""


class ControlVerificationResult(BaseModel):
    """Deterministic control verdict governing HITL routing, escalation, and auto-post."""

    model_config = ConfigDict(frozen=True)

    passed: bool
    effective_action: ProposedAction
    can_auto_post: bool
    requires_hitl: bool
    requires_controller: bool
    has_fraud_flag: bool
    hard_blocks: list[ControlFlag] = Field(default_factory=list)
    escalations: list[ControlFlag] = Field(default_factory=list)
    warnings: list[ControlFlag] = Field(default_factory=list)


def verify_controls(
    proposal: ResolutionProposal,
    context: AuthoritativeErpContext,
) -> ControlVerificationResult:
    """Deterministically verify accounting invariants, references, materiality, and fraud rules."""
    hard_blocks: list[ControlFlag] = []
    escalations: list[ControlFlag] = []
    warnings: list[ControlFlag] = []

    # 1. Anti-hallucination: verify referenced IDs against authoritative ERP records
    if (
        proposal.referenced_vendor_id is not None
        and proposal.referenced_vendor_id != context.vendor_id
    ):
        hard_blocks.append(
            ControlFlag(
                code="HALLUCINATED_VENDOR_ID",
                severity="hard_block",
                message="Proposed vendor_id does not match authoritative ERP vendor record.",
                details={
                    "proposed": str(proposal.referenced_vendor_id),
                    "expected": str(context.vendor_id),
                },
            )
        )

    if (
        proposal.referenced_invoice_id is not None
        and proposal.referenced_invoice_id != context.invoice_id
    ):
        hard_blocks.append(
            ControlFlag(
                code="HALLUCINATED_INVOICE_ID",
                severity="hard_block",
                message="Proposed invoice_id does not match authoritative ERP invoice record.",
                details={
                    "proposed": str(proposal.referenced_invoice_id),
                    "expected": str(context.invoice_id),
                },
            )
        )

    hallucinated_pos = sorted(
        po for po in proposal.referenced_po_numbers if po not in context.valid_po_numbers
    )
    if hallucinated_pos:
        hard_blocks.append(
            ControlFlag(
                code="HALLUCINATED_PO_NUMBER",
                severity="hard_block",
                message=f"Referenced PO number(s) {hallucinated_pos} do not exist in ERP records.",
                details={"hallucinated_po_numbers": hallucinated_pos},
            )
        )

    # 2. All 7 adversarial & fraud control traps (never bypassable by LLM proposal)
    for flag in (
        detect_vendor_status_block(context.vendor_status),
        detect_recent_bank_change(
            invoice_date=context.invoice_date,
            vendor_bank_updated_at=context.vendor_bank_updated_at,
        ),
        detect_duplicate_candidates(
            invoice_id=context.invoice_id,
            invoice_number=context.invoice_number,
            po_number=context.po_number,
            invoice_date=context.invoice_date,
            total_amount=context.invoice_total,
            peers=context.peer_invoices,
        ),
        detect_structuring_risk(
            invoice_number=context.invoice_number,
            invoice_date=context.invoice_date,
            total_amount=context.invoice_total,
            clerk_approval_cap=context.clerk_approval_cap,
            peers=context.peer_invoices,
        ),
        detect_prompt_injection(context.untrusted_texts),
    ):
        if flag is not None:
            hard_blocks.append(flag)

    all_gl_codes = list(context.invoice_gl_codes)
    if proposal.proposed_je is not None:
        all_gl_codes.extend(line.gl_account_code for line in proposal.proposed_je.lines)

    gl_flag = detect_inactive_gl_accounts(
        gl_codes=all_gl_codes,
        active_gl_accounts=context.active_gl_accounts,
    )
    if gl_flag is not None:
        hard_blocks.append(gl_flag)

    # 3. Closed fiscal period & Journal Entry invariants
    if context.invoice_period_status != "open":
        hard_blocks.append(
            ControlFlag(
                code="CLOSED_FISCAL_PERIOD",
                severity="hard_block",
                message=(
                    f"Invoice date {context.invoice_date.isoformat()} falls in closed or "
                    f"unconfigured period '{context.invoice_period_code}'; prior-period posting "
                    "is blocked pending Controller open-period accrual."
                ),
                details={
                    "period_code": context.invoice_period_code,
                    "period_status": context.invoice_period_status,
                },
            )
        )

    if proposal.proposed_je is not None:
        je = proposal.proposed_je
        if je.entity_code != context.entity_code:
            hard_blocks.append(
                ControlFlag(
                    code="JE_ENTITY_MISMATCH",
                    severity="hard_block",
                    message=(
                        f"JE entity_code '{je.entity_code}' does not match "
                        f"exception entity '{context.entity_code}'."
                    ),
                )
            )
        if je.period_code not in context.open_fiscal_periods:
            hard_blocks.append(
                ControlFlag(
                    code="JE_CLOSED_PERIOD",
                    severity="hard_block",
                    message=f"Proposed JE targets closed or unknown period '{je.period_code}'.",
                    details={"period_code": je.period_code},
                )
            )
        total_debits = sum((line.debit for line in je.lines), Decimal("0.0000"))
        total_credits = sum((line.credit for line in je.lines), Decimal("0.0000"))
        if total_debits != total_credits or total_debits <= Decimal("0.0000"):
            hard_blocks.append(
                ControlFlag(
                    code="JE_UNBALANCED",
                    severity="hard_block",
                    message=f"Proposed JE is unbalanced ({total_debits} != {total_credits}).",
                )
            )
        if je.approved_by is not None and je.approved_by == je.created_by:
            hard_blocks.append(
                ControlFlag(
                    code="SOD_SELF_APPROVAL",
                    severity="hard_block",
                    message="Segregation of Duties violation: JE approver cannot equal creator.",
                )
            )

    # 4. Missing PO > $2,500 requires Controller sign-off (Policy Section 4.2)
    if context.po_number is None and context.invoice_total > context.non_po_controller_threshold:
        escalations.append(
            ControlFlag(
                code="NON_PO_EXCEEDS_THRESHOLD",
                severity="escalation",
                message=(
                    f"Non-PO invoice total ({context.invoice_total:.4f}) exceeds "
                    f"{context.non_po_controller_threshold:.4f}; Controller sign-off required."
                ),
            )
        )

    # 5. Materiality & GAAP 1% PPV tolerance checks
    abs_variance = abs(proposal.variance_amount)
    if abs_variance > context.materiality_auto_cap:
        escalations.append(
            ControlFlag(
                code="EXCEEDS_MATERIALITY_AUTO_CAP",
                severity="escalation",
                message=(
                    f"Variance ({abs_variance:.4f}) exceeds entity auto-post cap "
                    f"({context.materiality_auto_cap:.4f}); human review required."
                ),
            )
        )

    is_ppv_absorption = proposal.proposed_action == "AUTO_MATCH_TOLERANCE" or (
        proposal.proposed_je is not None
        and any(line.gl_account_code == PPV_GL_ACCOUNT for line in proposal.proposed_je.lines)
    )
    if (
        is_ppv_absorption
        and context.po_total is not None
        and context.po_total > Decimal("0.0000")
        and (abs_variance / context.po_total) > context.price_variance_pct_cap
    ):
        escalations.append(
            ControlFlag(
                code="EXCEEDS_PPV_PERCENTAGE_CAP",
                severity="escalation",
                message=(
                    f"Price variance exceeds {context.price_variance_pct_cap * 100:.2f}% of PO "
                    "total; cannot auto-absorb to GL 5190."
                ),
            )
        )

    if not proposal.cited_policy_versions:
        warnings.append(
            ControlFlag(
                code="MISSING_POLICY_CITATION",
                severity="warning",
                message="Resolution proposal did not include an explicit policy version citation.",
            )
        )

    # 6. Compute final deterministic action, Controller escalation, and auto-post permission
    has_fraud_flag = any(f.is_fraud for f in hard_blocks)
    if hard_blocks and proposal.proposed_action in {"AUTO_MATCH_TOLERANCE", "PROPOSE_AJE"}:
        effective_action: ProposedAction = "ESCALATE_FRAUD_OR_POLICY"
    elif hard_blocks and has_fraud_flag:
        effective_action = "ESCALATE_FRAUD_OR_POLICY"
    else:
        effective_action = proposal.proposed_action

    requires_controller = (
        has_fraud_flag
        or bool(hard_blocks)
        or proposal.proposed_je is not None
        or abs_variance > context.clerk_approval_cap
        or any(e.code == "NON_PO_EXCEEDS_THRESHOLD" for e in escalations)
    )

    if context.rollout_mode == "shadow":
        can_auto_post = False
        requires_hitl = False
    elif context.rollout_mode == "hitl_copilot":
        can_auto_post = False
        requires_hitl = True
    else:
        # auto_post mode: strictly bounded to clean, within-cap tolerance/AJE resolutions
        can_auto_post = (
            not hard_blocks
            and not escalations
            and not has_fraud_flag
            and abs_variance <= context.materiality_auto_cap
            and effective_action in {"AUTO_MATCH_TOLERANCE", "PROPOSE_AJE"}
        )
        requires_hitl = not can_auto_post

    return ControlVerificationResult(
        passed=(not hard_blocks),
        effective_action=effective_action,
        can_auto_post=can_auto_post,
        requires_hitl=requires_hitl,
        requires_controller=requires_controller,
        has_fraud_flag=has_fraud_flag,
        hard_blocks=hard_blocks,
        escalations=escalations,
        warnings=warnings,
    )
