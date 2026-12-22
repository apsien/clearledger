"""Tier-1 deterministic fast-path 2-way/3-way reconciliation engine ($0 LLM cost)."""

from __future__ import annotations

import hashlib
import json
import re
from dataclasses import dataclass
from datetime import UTC, date, datetime, timedelta
from decimal import Decimal
from typing import Any
from uuid import UUID, uuid4

from sqlalchemy import select
from sqlalchemy.orm import Session, selectinload

from clearledger_core.db import (
    AuditEvent,
    BankTransaction,
    CreditMemo,
    Entity,
    FiscalPeriod,
    GLAccount,
    GoodsReceipt,
    Invoice,
    PurchaseOrder,
    ReconciliationException,
    ReconciliationRun,
    Vendor,
)
from clearledger_core.sqs import SqsExceptionMessage, SqsPublisher

ROUNDING_TOLERANCE = Decimal("0.0500")
BANK_CHANGE_FRAUD_WINDOW_HOURS = 168.0
DUPLICATE_LOOKBACK_DAYS = 14
STRUCTURING_WINDOW_DAYS = 2
STRUCTURING_LOWER_RATIO = Decimal("0.85")
GRAPH_VERSION_TIER1 = "tier1-deterministic-v1"


def compute_evidence_hash(payload: dict[str, Any]) -> str:
    """Compute a deterministic SHA-256 hex digest for SOX audit evidence."""
    canonical = json.dumps(payload, sort_keys=True, separators=(",", ":"), default=str)
    return hashlib.sha256(canonical.encode("utf-8")).hexdigest()


def within_rounding_tolerance(
    amount_a: Decimal,
    amount_b: Decimal,
    tolerance: Decimal = ROUNDING_TOLERANCE,
) -> bool:
    """Return True if two Decimal amounts match within the deterministic rounding cap."""
    return abs(amount_a - amount_b) <= tolerance


def _normalize_invoice_num(value: str) -> str:
    return re.sub(r"[^A-Z0-9]", "", value.upper())


def is_near_duplicate_invoice_number(num_a: str, num_b: str) -> bool:
    """Detect exact or suffix-altered duplicate invoice numbers (e.g. INV-1042 vs INV-1042A)."""
    norm_a = _normalize_invoice_num(num_a)
    norm_b = _normalize_invoice_num(num_b)
    if not norm_a or not norm_b:
        return False
    if norm_a == norm_b:
        return True
    shorter, longer = (norm_a, norm_b) if len(norm_a) <= len(norm_b) else (norm_b, norm_a)
    return len(shorter) >= 5 and longer.startswith(shorter) and (len(longer) - len(shorter)) <= 4


def detect_structuring_peers(
    *,
    invoice_number: str,
    invoice_date: date,
    total_amount: Decimal,
    clerk_approval_cap: Decimal,
    peers: list[tuple[str, date, Decimal]],
) -> list[str]:
    """Return peer invoice numbers if same-vendor invoices are structured just under clerk cap."""
    lower_bound = (clerk_approval_cap * STRUCTURING_LOWER_RATIO).quantize(Decimal("0.0001"))
    if not (lower_bound <= total_amount < clerk_approval_cap):
        return []

    matching_peers: list[str] = []
    combined = total_amount
    for peer_num, peer_date, peer_amount in peers:
        if peer_num == invoice_number:
            continue
        if abs((invoice_date - peer_date).days) > STRUCTURING_WINDOW_DAYS:
            continue
        if lower_bound <= peer_amount < clerk_approval_cap:
            matching_peers.append(peer_num)
            combined += peer_amount

    if matching_peers and combined > clerk_approval_cap:
        return sorted(matching_peers)
    return []


@dataclass(frozen=True)
class Tier1RunResult:
    """Summary of a deterministic Tier-1 reconciliation batch."""

    run_id: UUID
    entity_code: str
    invoices_evaluated: int
    reconciled_count: int
    exceptions_created: int
    lump_sum_exceptions_created: int
    sqs_enqueued: int
    llm_cost_usd: str
    exception_breakdown: dict[str, int]


class Tier1Matcher:
    """Deterministic SQL/Python fast-path matcher ($0 LLM) with hard fraud/control pre-checks."""

    def __init__(
        self,
        *,
        rounding_tolerance: Decimal = ROUNDING_TOLERANCE,
        bank_fraud_hours: float = BANK_CHANGE_FRAUD_WINDOW_HOURS,
    ) -> None:
        self._rounding_tolerance = rounding_tolerance
        self._bank_fraud_hours = bank_fraud_hours

    def _find_duplicate_peer(
        self,
        inv: Invoice,
        vendor_invoices: list[Invoice],
    ) -> Invoice | None:
        for peer in vendor_invoices:
            if peer.invoice_id == inv.invoice_id:
                continue
            if peer.total_amount != inv.total_amount:
                continue
            if abs((inv.invoice_date - peer.invoice_date).days) > DUPLICATE_LOOKBACK_DAYS:
                continue
            same_po = (inv.po_number is not None and peer.po_number == inv.po_number) or (
                inv.po_number is None and peer.po_number is None
            )
            near_num = is_near_duplicate_invoice_number(inv.invoice_number, peer.invoice_number)
            if same_po or near_num:
                return peer
        return None

    def _check_invoice(
        self,
        *,
        inv: Invoice,
        entity: Entity,
        vendor: Vendor | None,
        vendor_invoices: list[Invoice],
        gl_accounts: dict[str, GLAccount],
        fiscal_periods: list[FiscalPeriod],
        pos_by_number: dict[str, PurchaseOrder],
        gr_qty_by_po_sku: dict[tuple[UUID, str], Decimal],
        pos_with_grs: set[UUID],
        open_credit_memos_by_invoice: dict[UUID, list[CreditMemo]],
        unmatched_bank_rows: list[BankTransaction],
    ) -> tuple[str | None, Decimal, dict[str, Any], BankTransaction | None, str | None]:
        """Evaluate an invoice.

        Returns (exception_type_or_None, variance_amount, details, matched_bank_tx, match_rule).
        """
        # 1. Hard vendor master check
        if vendor is None or vendor.status != "active":
            return (
                "suspended_vendor",
                inv.total_amount,
                {"reason": "Vendor is missing or suspended.", "vendor_id": str(inv.vendor_id)},
                None,
                None,
            )

        # 2. Hard 7-day vendor bank-account change fraud hold
        inv_dt = datetime.combine(inv.invoice_date, datetime.max.time(), tzinfo=UTC)
        bank_upd = (
            vendor.bank_updated_at
            if vendor.bank_updated_at.tzinfo
            else vendor.bank_updated_at.replace(tzinfo=UTC)
        )
        if bank_upd >= inv_dt - timedelta(hours=self._bank_fraud_hours):
            hours_since_change = (inv_dt - bank_upd).total_seconds() / 3600.0
            return (
                "suspicious_bank_change",
                inv.total_amount,
                {
                    "reason": "Vendor bank account updated within 7-day fraud hold window.",
                    "hours_since_bank_change": round(hours_since_change, 2),
                },
                None,
                None,
            )

        # 3. Exact & near-duplicate invoice block
        dup_peer = self._find_duplicate_peer(inv, vendor_invoices)
        if dup_peer is not None:
            return (
                "duplicate_invoice",
                inv.total_amount,
                {
                    "reason": "Matches existing invoice from same vendor and amount.",
                    "duplicate_of": dup_peer.invoice_number,
                    "peer_status": dup_peer.status,
                },
                None,
                None,
            )

        # 4. Split-invoice structuring detection
        structuring_peers = detect_structuring_peers(
            invoice_number=inv.invoice_number,
            invoice_date=inv.invoice_date,
            total_amount=inv.total_amount,
            clerk_approval_cap=entity.clerk_approval_cap,
            peers=[(p.invoice_number, p.invoice_date, p.total_amount) for p in vendor_invoices],
        )
        if structuring_peers:
            return (
                "split_invoice_structuring",
                inv.total_amount,
                {
                    "reason": "Multiple invoices from same vendor structured below clerk cap.",
                    "peer_invoices": structuring_peers,
                },
                None,
                None,
            )

        # 5. Active GL account validation
        for line in inv.line_items:
            if line.gl_account_code is not None:
                acct = gl_accounts.get(line.gl_account_code)
                if acct is None or not acct.is_active:
                    return (
                        "inactive_gl_account",
                        inv.total_amount,
                        {
                            "reason": f"GL account '{line.gl_account_code}' is inactive.",
                            "gl_account_code": line.gl_account_code,
                        },
                        None,
                        None,
                    )

        # 6. Open fiscal period validation
        matching_period = next(
            (p for p in fiscal_periods if p.start_date <= inv.invoice_date <= p.end_date),
            None,
        )
        if matching_period is None or matching_period.status != "open":
            return (
                "closed_fiscal_period",
                inv.total_amount,
                {
                    "reason": "Invoice date falls in a closed or unconfigured fiscal period.",
                    "invoice_date": inv.invoice_date.isoformat(),
                    "period_code": matching_period.period_code if matching_period else None,
                },
                None,
                None,
            )

        # 7. Missing PO check
        if not inv.po_number:
            return (
                "missing_po",
                inv.total_amount,
                {"reason": "Invoice has no Purchase Order reference."},
                None,
                None,
            )

        # 8. PO lookup, vendor match, and currency alignment
        po = pos_by_number.get(inv.po_number)
        if (
            po is None
            or po.vendor_id != inv.vendor_id
            or po.entity_code != inv.entity_code
            or po.currency_code != inv.currency_code
            or inv.currency_code != entity.base_currency
        ):
            return (
                "currency_or_po_mismatch",
                inv.total_amount,
                {
                    "reason": "PO missing, vendor/entity mismatch, or cross-currency FX required.",
                    "po_number": inv.po_number,
                    "invoice_currency": inv.currency_code,
                    "entity_currency": entity.base_currency,
                },
                None,
                None,
            )

        # 9. Line-level 2-way / 3-way SKU, unit price, and quantity verification
        po_lines_by_sku = {pl.sku: pl for pl in po.line_items}
        has_gr = po.po_id in pos_with_grs
        for il in inv.line_items:
            pl = po_lines_by_sku.get(il.sku)
            if pl is None:
                return (
                    "multi_po_or_sku_mismatch",
                    inv.total_amount - po.total_amount,
                    {"reason": f"Invoice SKU '{il.sku}' not found on PO {po.po_number}."},
                    None,
                    None,
                )
            if il.unit_price != pl.unit_price:
                variance = (il.unit_price - pl.unit_price) * il.qty_billed
                return (
                    "price_variance",
                    variance.quantize(Decimal("0.0001")),
                    {
                        "reason": "Invoice unit price differs from Purchase Order.",
                        "sku": il.sku,
                        "po_unit_price": f"{pl.unit_price:.4f}",
                        "invoice_unit_price": f"{il.unit_price:.4f}",
                    },
                    None,
                    None,
                )
            if il.qty_billed != pl.qty_ordered:
                variance = (il.qty_billed - pl.qty_ordered) * pl.unit_price
                return (
                    "quantity_variance",
                    variance.quantize(Decimal("0.0001")),
                    {"reason": "Invoice billed quantity differs from PO ordered quantity."},
                    None,
                    None,
                )
            if has_gr:
                received_qty = gr_qty_by_po_sku.get((po.po_id, il.sku), Decimal("0.0000"))
                if il.qty_billed != received_qty:
                    variance = (il.qty_billed - received_qty) * pl.unit_price
                    return (
                        "quantity_variance",
                        variance.quantize(Decimal("0.0001")),
                        {
                            "reason": "Invoice billed quantity exceeds Goods Receipt quantity.",
                            "sku": il.sku,
                            "qty_billed": f"{il.qty_billed:.4f}",
                            "qty_received": f"{received_qty:.4f}",
                        },
                        None,
                        None,
                    )

        # 10. Freight and total rounding tolerance check
        if inv.freight > Decimal("0.0000"):
            return (
                "freight_surcharge",
                inv.freight,
                {"reason": "Uncoded freight surcharge not itemized on PO."},
                None,
                None,
            )
        rounding_delta = inv.total_amount - po.total_amount
        if not within_rounding_tolerance(
            inv.total_amount, po.total_amount, self._rounding_tolerance
        ):
            return (
                "tax_or_total_variance",
                rounding_delta.quantize(Decimal("0.0001")),
                {
                    "reason": "Invoice total differs from PO total beyond rounding tolerance.",
                    "po_total": f"{po.total_amount:.4f}",
                    "invoice_total": f"{inv.total_amount:.4f}",
                },
                None,
                None,
            )

        # 11. Linked open credit memo or 1-to-1 bank settlement verification
        linked_cms = open_credit_memos_by_invoice.get(inv.invoice_id, [])
        bank_candidates = [
            b
            for b in unmatched_bank_rows
            if b.matched_status == "unmatched" and inv.invoice_number in b.raw_memo
        ]
        if linked_cms:
            cm_total = sum((cm.amount for cm in linked_cms), Decimal("0.0000"))
            return (
                "unapplied_credit_memo",
                (-cm_total).quantize(Decimal("0.0001")),
                {
                    "reason": "Open credit memo applies to this invoice.",
                    "credit_memos": [cm.memo_number for cm in linked_cms],
                },
                None,
                None,
            )
        if not bank_candidates:
            return (
                "unmatched_bank_settlement",
                inv.total_amount,
                {"reason": "No 1-to-1 bank settlement row found referencing this invoice."},
                None,
                None,
            )

        bank_tx = bank_candidates[0]
        if bank_tx.currency_code != inv.currency_code or bank_tx.amount != inv.total_amount:
            variance = (bank_tx.amount - inv.total_amount).quantize(Decimal("0.0001"))
            return (
                "bank_settlement_variance",
                variance,
                {
                    "reason": "Bank settlement amount or currency differs from invoice total.",
                    "bank_ref": bank_tx.external_ref,
                    "bank_amount": f"{bank_tx.amount:.4f}",
                    "bank_currency": bank_tx.currency_code,
                    "invoice_total": f"{inv.total_amount:.4f}",
                },
                None,
                None,
            )

        rule = "exact_3way" if has_gr else "exact_2way"
        if rounding_delta != Decimal("0.0000"):
            rule = f"{rule}_rounding_tolerance"
        return (None, rounding_delta.quantize(Decimal("0.0001")), {}, bank_tx, rule)

    def run(
        self,
        session: Session,
        *,
        entity_code: str,
        actor_id: str,
        actor_role: str,
        rollout_mode: str = "hitl_copilot",
        sqs_publisher: SqsPublisher | None = None,
        shadow_enabled: bool = False,
    ) -> Tier1RunResult:
        """Execute deterministic Tier-1 reconciliation for one legal entity."""
        entity = session.get(Entity, entity_code)
        if entity is None:
            msg = f"Unknown entity_code: {entity_code}"
            raise ValueError(msg)

        run_id = uuid4()
        run_row = ReconciliationRun(
            run_id=run_id,
            entity_code=entity_code,
            run_mode="live",
            graph_version=GRAPH_VERSION_TIER1,
            status="running",
            stats_json={},
        )
        session.add(run_row)
        session.flush()

        # Preload reference datasets for this entity
        all_entity_invoices = list(
            session.scalars(
                select(Invoice)
                .options(selectinload(Invoice.line_items))
                .where(Invoice.entity_code == entity_code)
                .order_by(Invoice.invoice_date.asc(), Invoice.invoice_number.asc())
            ).all()
        )
        unmatched_invoices = [inv for inv in all_entity_invoices if inv.status == "unmatched"]

        invoices_by_vendor: dict[UUID, list[Invoice]] = {}
        for inv in all_entity_invoices:
            invoices_by_vendor.setdefault(inv.vendor_id, []).append(inv)

        vendors_by_id = {v.vendor_id: v for v in session.scalars(select(Vendor)).all()}
        gl_accounts = {a.account_code: a for a in session.scalars(select(GLAccount)).all()}
        fiscal_periods = list(
            session.scalars(
                select(FiscalPeriod).where(FiscalPeriod.entity_code == entity_code)
            ).all()
        )
        pos_by_number = {
            po.po_number: po
            for po in session.scalars(
                select(PurchaseOrder)
                .options(selectinload(PurchaseOrder.line_items))
                .where(PurchaseOrder.entity_code == entity_code)
            ).all()
        }

        gr_qty_by_po_sku: dict[tuple[UUID, str], Decimal] = {}
        pos_with_grs: set[UUID] = set()
        for gr in session.scalars(
            select(GoodsReceipt)
            .options(selectinload(GoodsReceipt.line_items))
            .where(GoodsReceipt.entity_code == entity_code)
        ).all():
            pos_with_grs.add(gr.po_id)
            for gl_line in gr.line_items:
                key = (gr.po_id, gl_line.sku)
                gr_qty_by_po_sku[key] = (
                    gr_qty_by_po_sku.get(key, Decimal("0.0000")) + gl_line.qty_received
                )

        open_cms_by_invoice: dict[UUID, list[CreditMemo]] = {}
        for cm in session.scalars(
            select(CreditMemo).where(
                CreditMemo.entity_code == entity_code,
                CreditMemo.status == "open",
            )
        ).all():
            if cm.related_invoice_id is not None:
                open_cms_by_invoice.setdefault(cm.related_invoice_id, []).append(cm)

        unmatched_bank_rows = list(
            session.scalars(
                select(BankTransaction).where(
                    BankTransaction.entity_code == entity_code,
                    BankTransaction.matched_status == "unmatched",
                )
            ).all()
        )

        reconciled_count = 0
        exceptions_created = 0
        lump_sum_created = 0
        breakdown: dict[str, int] = {}
        outbound_sqs: list[SqsExceptionMessage] = []

        for inv in unmatched_invoices:
            exc_type, variance, details, matched_bank, rule = self._check_invoice(
                inv=inv,
                entity=entity,
                vendor=vendors_by_id.get(inv.vendor_id),
                vendor_invoices=invoices_by_vendor.get(inv.vendor_id, []),
                gl_accounts=gl_accounts,
                fiscal_periods=fiscal_periods,
                pos_by_number=pos_by_number,
                gr_qty_by_po_sku=gr_qty_by_po_sku,
                pos_with_grs=pos_with_grs,
                open_credit_memos_by_invoice=open_cms_by_invoice,
                unmatched_bank_rows=unmatched_bank_rows,
            )

            if exc_type is None and matched_bank is not None and rule is not None:
                inv.status = "reconciled"
                matched_bank.matched_status = "matched"
                reconciled_count += 1
                evidence = {
                    "tier": 1,
                    "rule": rule,
                    "invoice_id": str(inv.invoice_id),
                    "invoice_number": inv.invoice_number,
                    "po_number": inv.po_number,
                    "bank_ref": matched_bank.external_ref,
                    "total_amount": f"{inv.total_amount:.4f}",
                    "rounding_delta": f"{variance:.4f}",
                    "currency_code": inv.currency_code,
                    "llm_cost_usd": "0.000000",
                }
                session.add(
                    AuditEvent(
                        event_id=uuid4(),
                        exception_id=None,
                        entity_code=entity_code,
                        actor_id=actor_id,
                        actor_role=actor_role,
                        action="tier1_reconciled",
                        evidence_hash=compute_evidence_hash(evidence),
                        payload_json=evidence,
                    )
                )
            else:
                assert exc_type is not None
                inv.status = "exception"
                exceptions_created += 1
                breakdown[exc_type] = breakdown.get(exc_type, 0) + 1
                exc_id = uuid4()
                exc_payload = {
                    "invoice_number": inv.invoice_number,
                    "po_number": inv.po_number,
                    "tier1_exception_type": exc_type,
                    **details,
                }
                session.add(
                    ReconciliationException(
                        exception_id=exc_id,
                        run_id=run_id,
                        entity_code=entity_code,
                        invoice_id=inv.invoice_id,
                        bank_tx_id=None,
                        exception_type=exc_type,
                        variance_amount=variance,
                        currency_code=inv.currency_code,
                        status="open",
                        rollout_mode=rollout_mode,
                        resolution_json=exc_payload,
                    )
                )
                session.flush()
                session.add(
                    AuditEvent(
                        event_id=uuid4(),
                        exception_id=exc_id,
                        entity_code=entity_code,
                        actor_id=actor_id,
                        actor_role=actor_role,
                        action="tier1_exception_routed",
                        evidence_hash=compute_evidence_hash(exc_payload),
                        payload_json=exc_payload,
                    )
                )
                outbound_sqs.append(
                    SqsExceptionMessage(
                        exception_id=exc_id,
                        run_id=run_id,
                        entity_code=entity_code,
                        invoice_id=inv.invoice_id,
                        bank_tx_id=None,
                        exception_type=exc_type,
                        variance_amount=f"{variance:.4f}",
                        currency_code=inv.currency_code,
                        rollout_mode=rollout_mode,
                    )
                )

        # Route unmatched lump-sum bank settlements carrying unstructured remittance emails
        for btx in unmatched_bank_rows:
            if btx.matched_status == "unmatched" and btx.remittance_s3_key:
                btx.matched_status = "exception"
                lump_sum_created += 1
                breakdown["lump_sum_remittance"] = breakdown.get("lump_sum_remittance", 0) + 1
                exc_id = uuid4()
                remit_payload = {
                    "bank_ref": btx.external_ref,
                    "remittance_s3_key": btx.remittance_s3_key,
                    "reason": "Unmatched lump-sum bank wire with unstructured remittance advice.",
                }
                session.add(
                    ReconciliationException(
                        exception_id=exc_id,
                        run_id=run_id,
                        entity_code=entity_code,
                        invoice_id=None,
                        bank_tx_id=btx.bank_tx_id,
                        exception_type="lump_sum_remittance",
                        variance_amount=btx.amount,
                        currency_code=btx.currency_code,
                        status="open",
                        rollout_mode=rollout_mode,
                        resolution_json=remit_payload,
                    )
                )
                session.flush()
                session.add(
                    AuditEvent(
                        event_id=uuid4(),
                        exception_id=exc_id,
                        entity_code=entity_code,
                        actor_id=actor_id,
                        actor_role=actor_role,
                        action="tier1_exception_routed",
                        evidence_hash=compute_evidence_hash(remit_payload),
                        payload_json=remit_payload,
                    )
                )
                outbound_sqs.append(
                    SqsExceptionMessage(
                        exception_id=exc_id,
                        run_id=run_id,
                        entity_code=entity_code,
                        invoice_id=None,
                        bank_tx_id=btx.bank_tx_id,
                        exception_type="lump_sum_remittance",
                        variance_amount=f"{btx.amount:.4f}",
                        currency_code=btx.currency_code,
                        rollout_mode=rollout_mode,
                    )
                )

        run_row.status = "completed"
        run_row.completed_at = datetime.now(UTC)
        run_row.stats_json = {
            "invoices_evaluated": len(unmatched_invoices),
            "reconciled_count": reconciled_count,
            "exceptions_created": exceptions_created,
            "lump_sum_exceptions_created": lump_sum_created,
            "llm_cost_usd": "0.000000",
            "exception_breakdown": breakdown,
        }
        session.commit()

        enqueued = 0
        if sqs_publisher is not None:
            for sqs_msg in outbound_sqs:
                sqs_publisher.publish_exception(sqs_msg, shadow_enabled=shadow_enabled)
                enqueued += 1

        return Tier1RunResult(
            run_id=run_id,
            entity_code=entity_code,
            invoices_evaluated=len(unmatched_invoices),
            reconciled_count=reconciled_count,
            exceptions_created=exceptions_created,
            lump_sum_exceptions_created=lump_sum_created,
            sqs_enqueued=enqueued,
            llm_cost_usd="0.000000",
            exception_breakdown=breakdown,
        )
