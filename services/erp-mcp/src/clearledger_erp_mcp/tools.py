"""Typed tool implementations backing the ClearLedger ERP & Bank MCP Server."""

from __future__ import annotations

from datetime import UTC, date, datetime, timedelta
from decimal import Decimal
from typing import Any
from uuid import UUID, uuid4

from sqlalchemy import and_, desc, or_, select
from sqlalchemy.orm import Session, selectinload, sessionmaker

from clearledger_core.aws import ArtifactStore
from clearledger_core.db import (
    BankTransaction,
    CreditMemo,
    Entity,
    FiscalPeriod,
    FxRate,
    GLAccount,
    GoodsReceipt,
    Invoice,
    JournalEntry,
    JournalEntryLine,
    PurchaseOrder,
    Vendor,
)
from clearledger_core.db.schemas import JournalEntryDraft
from clearledger_core.mcp_auth import verify_je_approval_token


def _try_uuid(value: str) -> UUID | None:
    try:
        return UUID(value)
    except ValueError:
        return None


def _fmt_dec(val: Decimal) -> str:
    return f"{val:.4f}"


class ErpToolset:
    """Implements all 13 Procurement, Subledger, and Bank Feed MCP tools."""

    def __init__(
        self,
        *,
        session_factory: sessionmaker[Session],
        artifact_store: ArtifactStore | None,
        approval_secret: str,
        bank_change_fraud_window_hours: int = 168,
    ) -> None:
        self._session_factory = session_factory
        self._artifact_store = artifact_store
        self._approval_secret = approval_secret
        self._bank_fraud_hours = bank_change_fraud_window_hours

    def _resolve_vendor(self, session: Session, vendor_id_or_code: str) -> Vendor | None:
        parsed_uuid = _try_uuid(vendor_id_or_code)
        if parsed_uuid is not None:
            return session.get(Vendor, parsed_uuid)
        return session.scalar(select(Vendor).where(Vendor.vendor_code == vendor_id_or_code))

    # --- Procurement tools ---

    def get_purchase_order(self, po_number: str) -> dict[str, Any]:
        """Fetch a Purchase Order header, line items, and legal entity caps."""
        with self._session_factory() as session:
            po = session.scalar(
                select(PurchaseOrder)
                .options(selectinload(PurchaseOrder.line_items))
                .where(PurchaseOrder.po_number == po_number)
            )
            if po is None:
                return {"found": False, "po_number": po_number}

            entity = session.get(Entity, po.entity_code)
            vendor = session.get(Vendor, po.vendor_id)
            return {
                "found": True,
                "po_id": str(po.po_id),
                "po_number": po.po_number,
                "entity_code": po.entity_code,
                "entity_base_currency": entity.base_currency if entity else None,
                "entity_materiality_auto_cap": (
                    _fmt_dec(entity.materiality_auto_cap) if entity else None
                ),
                "entity_clerk_approval_cap": (
                    _fmt_dec(entity.clerk_approval_cap) if entity else None
                ),
                "vendor_id": str(po.vendor_id),
                "vendor_code": vendor.vendor_code if vendor else None,
                "vendor_name": vendor.name if vendor else None,
                "currency_code": po.currency_code,
                "total_amount": _fmt_dec(po.total_amount),
                "order_date": po.order_date.isoformat(),
                "status": po.status,
                "line_items": [
                    {
                        "po_line_id": str(line.po_line_id),
                        "line_number": line.line_number,
                        "sku": line.sku,
                        "description": line.description,
                        "qty_ordered": _fmt_dec(line.qty_ordered),
                        "unit_price": _fmt_dec(line.unit_price),
                        "line_total": _fmt_dec(line.line_total),
                    }
                    for line in sorted(po.line_items, key=lambda item: item.line_number)
                ],
            }

    def list_goods_receipts(self, po_number: str) -> dict[str, Any]:
        """List all Goods Receipts for a PO and cumulative received quantity by SKU."""
        with self._session_factory() as session:
            po = session.scalar(select(PurchaseOrder).where(PurchaseOrder.po_number == po_number))
            if po is None:
                return {"found": False, "po_number": po_number, "receipts": []}

            receipts = session.scalars(
                select(GoodsReceipt)
                .options(selectinload(GoodsReceipt.line_items))
                .where(GoodsReceipt.po_id == po.po_id)
                .order_by(GoodsReceipt.received_date.asc())
            ).all()

            cumulative_by_sku: dict[str, Decimal] = {}
            receipt_dicts: list[dict[str, Any]] = []
            for gr in receipts:
                lines_out: list[dict[str, Any]] = []
                for line in gr.line_items:
                    cumulative_by_sku[line.sku] = (
                        cumulative_by_sku.get(line.sku, Decimal("0.0000")) + line.qty_received
                    )
                    lines_out.append(
                        {
                            "gr_line_id": str(line.gr_line_id),
                            "po_line_id": str(line.po_line_id),
                            "sku": line.sku,
                            "qty_received": _fmt_dec(line.qty_received),
                        }
                    )
                receipt_dicts.append(
                    {
                        "gr_id": str(gr.gr_id),
                        "gr_number": gr.gr_number,
                        "received_date": gr.received_date.isoformat(),
                        "warehouse_code": gr.warehouse_code,
                        "line_items": lines_out,
                    }
                )

            return {
                "found": True,
                "po_number": po_number,
                "receipt_count": len(receipt_dicts),
                "cumulative_qty_by_sku": {
                    sku: _fmt_dec(qty) for sku, qty in sorted(cumulative_by_sku.items())
                },
                "receipts": receipt_dicts,
            }

    def get_vendor_master(self, vendor_id_or_code: str) -> dict[str, Any]:
        """Fetch vendor master status, payment terms, and bank metadata."""
        with self._session_factory() as session:
            vendor = self._resolve_vendor(session, vendor_id_or_code)
            if vendor is None:
                return {"found": False, "query": vendor_id_or_code}
            return {
                "found": True,
                "vendor_id": str(vendor.vendor_id),
                "vendor_code": vendor.vendor_code,
                "name": vendor.name,
                "payment_terms": vendor.payment_terms,
                "bank_account_hash": vendor.bank_account_hash,
                "bank_updated_at": vendor.bank_updated_at.isoformat(),
                "status": vendor.status,
            }

    def get_vendor_bank_history(
        self,
        vendor_id_or_code: str,
        reference_date: str | None = None,
    ) -> dict[str, Any]:
        """Evaluate whether a vendor's bank account changed within the 7-day fraud hold window."""
        with self._session_factory() as session:
            vendor = self._resolve_vendor(session, vendor_id_or_code)
            if vendor is None:
                return {"found": False, "query": vendor_id_or_code}

            if reference_date:
                parsed = (
                    datetime.fromisoformat(reference_date)
                    if "T" in reference_date
                    else datetime.combine(
                        date.fromisoformat(reference_date),
                        datetime.min.time(),
                        tzinfo=UTC,
                    )
                )
                ref_dt = parsed if parsed.tzinfo else parsed.replace(tzinfo=UTC)
            else:
                ref_dt = datetime.now(UTC)

            updated_at = (
                vendor.bank_updated_at
                if vendor.bank_updated_at.tzinfo
                else vendor.bank_updated_at.replace(tzinfo=UTC)
            )
            hours_since = (ref_dt - updated_at).total_seconds() / 3600.0
            within_window = 0.0 <= hours_since <= float(self._bank_fraud_hours)

            return {
                "found": True,
                "vendor_id": str(vendor.vendor_id),
                "vendor_code": vendor.vendor_code,
                "bank_account_hash": vendor.bank_account_hash,
                "bank_updated_at": updated_at.isoformat(),
                "reference_timestamp": ref_dt.isoformat(),
                "hours_since_bank_change": round(hours_since, 2),
                "fraud_window_hours": self._bank_fraud_hours,
                "within_fraud_window": within_window,
            }

    # --- Subledger tools ---

    def get_invoice(self, invoice_id_or_number: str) -> dict[str, Any]:
        """Fetch an AP invoice header, line items, and S3 document pointer."""
        with self._session_factory() as session:
            parsed_uuid = _try_uuid(invoice_id_or_number)
            stmt = select(Invoice).options(selectinload(Invoice.line_items))
            if parsed_uuid is not None:
                stmt = stmt.where(Invoice.invoice_id == parsed_uuid)
            else:
                stmt = stmt.where(Invoice.invoice_number == invoice_id_or_number)

            inv = session.scalar(stmt)
            if inv is None:
                return {"found": False, "query": invoice_id_or_number}

            return {
                "found": True,
                "invoice_id": str(inv.invoice_id),
                "invoice_number": inv.invoice_number,
                "entity_code": inv.entity_code,
                "vendor_id": str(inv.vendor_id),
                "po_number": inv.po_number,
                "invoice_date": inv.invoice_date.isoformat(),
                "due_date": inv.due_date.isoformat(),
                "subtotal": _fmt_dec(inv.subtotal),
                "tax": _fmt_dec(inv.tax),
                "freight": _fmt_dec(inv.freight),
                "total_amount": _fmt_dec(inv.total_amount),
                "currency_code": inv.currency_code,
                "source_s3_key": inv.source_s3_key,
                "has_source_pdf": bool(inv.source_s3_key),
                "status": inv.status,
                "line_items": [
                    {
                        "invoice_line_id": str(line.invoice_line_id),
                        "line_number": line.line_number,
                        "sku": line.sku,
                        "description": line.description,
                        "qty_billed": _fmt_dec(line.qty_billed),
                        "unit_price": _fmt_dec(line.unit_price),
                        "line_total": _fmt_dec(line.line_total),
                        "gl_account_code": line.gl_account_code,
                    }
                    for line in sorted(inv.line_items, key=lambda item: item.line_number)
                ],
            }

    def list_vendor_invoices(
        self,
        vendor_id_or_code: str,
        entity_code: str | None = None,
        days_window: int = 30,
        reference_date: str | None = None,
    ) -> dict[str, Any]:
        """List recent invoices for a vendor (supports duplicate & structuring detection)."""
        with self._session_factory() as session:
            vendor = self._resolve_vendor(session, vendor_id_or_code)
            if vendor is None:
                return {"found": False, "query": vendor_id_or_code, "invoices": []}

            stmt = select(Invoice).where(Invoice.vendor_id == vendor.vendor_id)
            if entity_code:
                stmt = stmt.where(Invoice.entity_code == entity_code)
            if reference_date:
                ref = date.fromisoformat(reference_date)
                start = ref - timedelta(days=days_window)
                end = ref + timedelta(days=days_window)
                stmt = stmt.where(and_(Invoice.invoice_date >= start, Invoice.invoice_date <= end))

            rows = session.scalars(stmt.order_by(Invoice.invoice_date.desc())).all()
            return {
                "found": True,
                "vendor_id": str(vendor.vendor_id),
                "vendor_code": vendor.vendor_code,
                "count": len(rows),
                "invoices": [
                    {
                        "invoice_id": str(r.invoice_id),
                        "invoice_number": r.invoice_number,
                        "entity_code": r.entity_code,
                        "po_number": r.po_number,
                        "invoice_date": r.invoice_date.isoformat(),
                        "total_amount": _fmt_dec(r.total_amount),
                        "currency_code": r.currency_code,
                        "status": r.status,
                    }
                    for r in rows
                ],
            }

    def list_credit_memos(
        self,
        vendor_id_or_code: str,
        status: str | None = "open",
    ) -> dict[str, Any]:
        """List vendor credit memos available to offset open invoices."""
        with self._session_factory() as session:
            vendor = self._resolve_vendor(session, vendor_id_or_code)
            if vendor is None:
                return {"found": False, "query": vendor_id_or_code, "credit_memos": []}

            stmt = select(CreditMemo).where(CreditMemo.vendor_id == vendor.vendor_id)
            if status:
                stmt = stmt.where(CreditMemo.status == status)
            memos = session.scalars(stmt.order_by(CreditMemo.issue_date.desc())).all()
            return {
                "found": True,
                "vendor_code": vendor.vendor_code,
                "count": len(memos),
                "credit_memos": [
                    {
                        "credit_memo_id": str(m.credit_memo_id),
                        "memo_number": m.memo_number,
                        "entity_code": m.entity_code,
                        "related_invoice_id": (
                            str(m.related_invoice_id) if m.related_invoice_id else None
                        ),
                        "amount": _fmt_dec(m.amount),
                        "currency_code": m.currency_code,
                        "issue_date": m.issue_date.isoformat(),
                        "status": m.status,
                    }
                    for m in memos
                ],
            }

    def check_fiscal_period(
        self,
        entity_code: str,
        period_code_or_date: str,
    ) -> dict[str, Any]:
        """Check whether a fiscal period (by code 'YYYY-MM' or ISO date) is open or closed."""
        with self._session_factory() as session:
            period: FiscalPeriod | None = None
            if len(period_code_or_date) == 7 and period_code_or_date[4] == "-":
                period = session.scalar(
                    select(FiscalPeriod).where(
                        FiscalPeriod.entity_code == entity_code,
                        FiscalPeriod.period_code == period_code_or_date,
                    )
                )
            else:
                tx_date = date.fromisoformat(period_code_or_date)
                period = session.scalar(
                    select(FiscalPeriod).where(
                        FiscalPeriod.entity_code == entity_code,
                        FiscalPeriod.start_date <= tx_date,
                        FiscalPeriod.end_date >= tx_date,
                    )
                )

            if period is None:
                return {
                    "found": False,
                    "entity_code": entity_code,
                    "query": period_code_or_date,
                    "is_open": False,
                }

            return {
                "found": True,
                "entity_code": period.entity_code,
                "period_code": period.period_code,
                "start_date": period.start_date.isoformat(),
                "end_date": period.end_date.isoformat(),
                "status": period.status,
                "is_open": period.status == "open",
            }

    def get_gl_account(self, account_code: str) -> dict[str, Any]:
        """Look up a GL account in the chart of accounts and verify whether it is active."""
        with self._session_factory() as session:
            acct = session.get(GLAccount, account_code)
            if acct is None:
                return {"found": False, "account_code": account_code, "is_active": False}
            return {
                "found": True,
                "account_code": acct.account_code,
                "name": acct.name,
                "account_type": acct.account_type,
                "is_active": acct.is_active,
            }

    def get_fx_rate(
        self,
        from_currency: str,
        to_currency: str,
        rate_date: str,
    ) -> dict[str, Any]:
        """Return exact FX rate for the requested date (or latest prior ECB fixing)."""
        frm = from_currency.upper()
        to = to_currency.upper()
        target_date = date.fromisoformat(rate_date)
        if frm == to:
            return {
                "found": True,
                "from_currency": frm,
                "to_currency": to,
                "rate_date": target_date.isoformat(),
                "rate": "1.00000000",
                "source": "IDENTITY",
            }

        with self._session_factory() as session:
            fx = session.scalar(
                select(FxRate)
                .where(
                    FxRate.from_currency == frm,
                    FxRate.to_currency == to,
                    FxRate.rate_date <= target_date,
                )
                .order_by(desc(FxRate.rate_date))
                .limit(1)
            )
            if fx is None:
                return {
                    "found": False,
                    "from_currency": frm,
                    "to_currency": to,
                    "requested_date": target_date.isoformat(),
                }
            return {
                "found": True,
                "from_currency": fx.from_currency,
                "to_currency": fx.to_currency,
                "rate_date": fx.rate_date.isoformat(),
                "rate": f"{fx.rate:.8f}",
                "source": fx.source,
            }

    def post_journal_entry(
        self,
        entry_payload: dict[str, Any],
        approval_token: str,
    ) -> dict[str, Any]:
        """Post a balanced JE after verifying Controller approval, SoD, GLs, and period."""
        draft = JournalEntryDraft.model_validate(entry_payload)
        verified = verify_je_approval_token(
            approval_token,
            draft,
            secret=self._approval_secret,
        )

        with self._session_factory() as session:
            # 1. Verify target fiscal period exists and is OPEN
            period = session.scalar(
                select(FiscalPeriod).where(
                    FiscalPeriod.entity_code == draft.entity_code,
                    FiscalPeriod.period_code == draft.period_code,
                )
            )
            if period is None or period.status != "open":
                msg = (
                    f"Fiscal period '{draft.period_code}' for entity '{draft.entity_code}' "
                    "is closed or does not exist."
                )
                raise ValueError(msg)

            # 2. Verify every referenced GL account exists and is ACTIVE
            for line in draft.lines:
                acct = session.get(GLAccount, line.gl_account_code)
                if acct is None or not acct.is_active:
                    msg = f"GL account '{line.gl_account_code}' does not exist or is inactive."
                    raise ValueError(msg)

            now = datetime.now(UTC)
            je_id = uuid4()
            je = JournalEntry(
                je_id=je_id,
                exception_id=draft.exception_id,
                entity_code=draft.entity_code,
                period_code=draft.period_code,
                description=draft.description,
                status="posted",
                created_by=draft.created_by,
                approved_by=verified.approved_by,
                posted_at=now,
                lines=[
                    JournalEntryLine(
                        je_line_id=uuid4(),
                        je_id=je_id,
                        line_number=line.line_number,
                        gl_account_code=line.gl_account_code,
                        debit=line.debit,
                        credit=line.credit,
                        memo=line.memo,
                    )
                    for line in draft.lines
                ],
            )
            session.add(je)
            session.commit()

            total_debits = sum((line.debit for line in draft.lines), Decimal("0.0000"))
            return {
                "posted": True,
                "je_id": str(je_id),
                "entity_code": draft.entity_code,
                "period_code": draft.period_code,
                "status": "posted",
                "approved_by": verified.approved_by,
                "total_debits": _fmt_dec(total_debits),
                "total_credits": _fmt_dec(total_debits),
                "posted_at": now.isoformat(),
            }

    # --- Bank Feed tools ---

    def search_bank_transactions(
        self,
        entity_code: str,
        counterparty_or_ref: str | None = None,
        amount: str | None = None,
        currency_code: str | None = None,
        limit: int = 20,
    ) -> dict[str, Any]:
        """Search bank settlement rows by entity, counterparty/memo/ref, amount, or currency."""
        with self._session_factory() as session:
            stmt = select(BankTransaction).where(BankTransaction.entity_code == entity_code)
            if counterparty_or_ref:
                pattern = f"%{counterparty_or_ref}%"
                stmt = stmt.where(
                    or_(
                        BankTransaction.counterparty.ilike(pattern),
                        BankTransaction.external_ref.ilike(pattern),
                        BankTransaction.raw_memo.ilike(pattern),
                    )
                )
            if amount is not None:
                stmt = stmt.where(BankTransaction.amount == Decimal(amount))
            if currency_code:
                stmt = stmt.where(BankTransaction.currency_code == currency_code.upper())

            rows = session.scalars(
                stmt.order_by(BankTransaction.value_date.desc()).limit(limit)
            ).all()
            return {
                "entity_code": entity_code,
                "count": len(rows),
                "transactions": [
                    {
                        "bank_tx_id": str(r.bank_tx_id),
                        "external_ref": r.external_ref,
                        "value_date": r.value_date.isoformat(),
                        "amount": _fmt_dec(r.amount),
                        "currency_code": r.currency_code,
                        "counterparty": r.counterparty,
                        "raw_memo": r.raw_memo,
                        "remittance_s3_key": r.remittance_s3_key,
                        "matched_status": r.matched_status,
                    }
                    for r in rows
                ],
            }

    def get_remittance_advice(self, bank_tx_id_or_ref: str) -> dict[str, Any]:
        """Fetch bank settlement details plus any unstructured remittance email stored in S3."""
        with self._session_factory() as session:
            parsed_uuid = _try_uuid(bank_tx_id_or_ref)
            if parsed_uuid is not None:
                tx = session.get(BankTransaction, parsed_uuid)
            else:
                tx = session.scalar(
                    select(BankTransaction).where(BankTransaction.external_ref == bank_tx_id_or_ref)
                )

            if tx is None:
                return {"found": False, "query": bank_tx_id_or_ref}

            remittance_text: str | None = None
            if tx.remittance_s3_key and self._artifact_store is not None:
                remittance_text = self._artifact_store.get_bytes(tx.remittance_s3_key).decode(
                    "utf-8", errors="replace"
                )

            return {
                "found": True,
                "bank_tx_id": str(tx.bank_tx_id),
                "external_ref": tx.external_ref,
                "entity_code": tx.entity_code,
                "value_date": tx.value_date.isoformat(),
                "amount": _fmt_dec(tx.amount),
                "currency_code": tx.currency_code,
                "counterparty": tx.counterparty,
                "raw_memo": tx.raw_memo,
                "remittance_s3_key": tx.remittance_s3_key,
                "remittance_text": remittance_text,
            }
