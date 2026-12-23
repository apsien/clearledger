"""Deterministic synthetic data generator and YAML scenario-pack loader."""

from __future__ import annotations

import argparse
import json
import random
from dataclasses import asdict, dataclass
from datetime import date, datetime, timedelta
from decimal import Decimal
from pathlib import Path
from typing import Any
from uuid import NAMESPACE_URL, UUID, uuid5

from sqlalchemy import text
from sqlalchemy.orm import Session

from clearledger_core.aws import ArtifactStore, AwsSettings, ensure_aws_resources
from clearledger_core.db import (
    BankTransaction,
    CreditMemo,
    DatabaseSettings,
    DocumentChunk,
    Entity,
    FiscalPeriod,
    FxRate,
    GLAccount,
    GoodsReceipt,
    GoodsReceiptLineItem,
    Invoice,
    InvoiceLineItem,
    PolicyDocument,
    PurchaseOrder,
    PurchaseOrderLineItem,
    Vendor,
    create_session_factory,
    create_sync_engine,
)
from seed.loader import load_scenario_packs
from seed.pdf_builder import PdfInvoiceLine, PdfStyle, render_invoice_pdf

QUANT = Decimal("0.0001")


def deterministic_uuid(namespace_key: str) -> UUID:
    """Return a reproducible UUIDv5 for any logical seed identifier."""
    return uuid5(NAMESPACE_URL, f"clearledger:seed:{namespace_key}")


def _dec(val: str | int | float | Decimal) -> Decimal:
    return Decimal(str(val)).quantize(QUANT)


def _parse_date(val: str | date) -> date:
    if isinstance(val, date):
        return val
    return date.fromisoformat(val)


def _parse_dt(val: str | datetime) -> datetime:
    if isinstance(val, datetime):
        return val
    return datetime.fromisoformat(val)


@dataclass(frozen=True)
class SeedSummary:
    """Counts produced by a seed run for verification and reporting."""

    seed: int
    packs_loaded: list[str]
    entities: int
    vendors: int
    gl_accounts: int
    fiscal_periods: int
    fx_rates: int
    policy_documents: int
    document_chunks: int
    good_invoices: int
    scenario_count: int
    scenario_invoices: int
    total_invoices: int
    purchase_orders: int
    goods_receipts: int
    credit_memos: int
    bank_transactions: int
    s3_objects_uploaded: int


def _reset_tables(session: Session) -> None:
    session.execute(
        text(
            "TRUNCATE TABLE "
            "clearledger.shadow_comparisons, "
            "clearledger.audit_events, "
            "clearledger.dispute_memos, "
            "clearledger.journal_entry_lines, "
            "clearledger.journal_entries, "
            "clearledger.reconciliation_exceptions, "
            "clearledger.reconciliation_runs, "
            "clearledger.document_chunks, "
            "clearledger.policy_documents, "
            "bank.bank_transactions, "
            "subledger.credit_memos, "
            "subledger.invoice_line_items, "
            "subledger.invoices, "
            "subledger.fx_rates, "
            "subledger.fiscal_periods, "
            "subledger.gl_accounts, "
            "procurement.gr_line_items, "
            "procurement.goods_receipts, "
            "procurement.po_line_items, "
            "procurement.purchase_orders, "
            "procurement.vendors, "
            "procurement.entities "
            "CASCADE"
        )
    )
    session.commit()


def _create_po_and_grs(
    session: Session,
    *,
    po_spec: dict[str, Any],
    entity_code: str,
    vendor_id: UUID,
    currency_code: str,
    gr_specs: list[dict[str, Any]],
    po_cache: dict[str, PurchaseOrder],
    counts: dict[str, int],
) -> PurchaseOrder:
    po_number = str(po_spec["po_number"])
    if po_number in po_cache:
        return po_cache[po_number]

    po_id = deterministic_uuid(f"po:{po_number}")
    po_lines: list[PurchaseOrderLineItem] = []
    sku_to_po_line: dict[str, UUID] = {}
    po_total = Decimal("0.0000")

    for line_spec in po_spec["lines"]:
        qty = _dec(line_spec["qty"])
        unit_price = _dec(line_spec["unit_price"])
        line_total = (qty * unit_price).quantize(QUANT)
        po_total += line_total
        po_line_id = deterministic_uuid(f"po_line:{po_number}:{line_spec['line_number']}")
        sku = str(line_spec["sku"])
        sku_to_po_line[sku] = po_line_id
        po_lines.append(
            PurchaseOrderLineItem(
                po_line_id=po_line_id,
                po_id=po_id,
                line_number=int(line_spec["line_number"]),
                sku=sku,
                description=str(line_spec["description"]),
                qty_ordered=qty,
                unit_price=unit_price,
                line_total=line_total,
            )
        )

    po = PurchaseOrder(
        po_id=po_id,
        po_number=po_number,
        entity_code=entity_code,
        vendor_id=vendor_id,
        currency_code=currency_code,
        total_amount=po_total,
        order_date=_parse_date(po_spec["order_date"]),
        status=str(po_spec.get("status", "received")),
        line_items=po_lines,
    )
    session.add(po)
    session.flush()
    po_cache[po_number] = po
    counts["purchase_orders"] += 1

    for gr_spec in gr_specs:
        gr_number = str(gr_spec["gr_number"])
        gr_id = deterministic_uuid(f"gr:{gr_number}")
        gr_lines: list[GoodsReceiptLineItem] = []
        for idx, gr_line in enumerate(gr_spec["lines"], start=1):
            sku = str(gr_line["sku"])
            gr_lines.append(
                GoodsReceiptLineItem(
                    gr_line_id=deterministic_uuid(f"gr_line:{gr_number}:{idx}"),
                    gr_id=gr_id,
                    po_line_id=sku_to_po_line[sku],
                    sku=sku,
                    qty_received=_dec(gr_line["qty_received"]),
                )
            )
        session.add(
            GoodsReceipt(
                gr_id=gr_id,
                gr_number=gr_number,
                po_id=po_id,
                entity_code=entity_code,
                received_date=_parse_date(gr_spec["received_date"]),
                warehouse_code=str(gr_spec["warehouse_code"]),
                line_items=gr_lines,
            )
        )
        counts["goods_receipts"] += 1

    return po


def _resolve_pdf_style(scen: dict[str, Any]) -> PdfStyle | None:
    raw = scen.get("pdf_style")
    if raw is not None:
        if raw not in ("digital", "scanned"):
            msg = f"Invalid pdf_style '{raw}'; expected 'digital' or 'scanned'."
            raise ValueError(msg)
        return "scanned" if raw == "scanned" else "digital"
    if bool(scen.get("generate_pdf", False)):
        return "digital"
    return None


def _create_invoice(
    session: Session,
    *,
    inv_spec: dict[str, Any],
    entity_code: str,
    vendor_id: UUID,
    vendor_name: str,
    currency_code: str,
    pdf_style: PdfStyle | None,
    artifact_store: ArtifactStore | None,
    counts: dict[str, int],
) -> Invoice:
    inv_number = str(inv_spec["invoice_number"])
    inv_id = deterministic_uuid(f"invoice:{vendor_id}:{inv_number}")
    inv_lines: list[InvoiceLineItem] = []
    pdf_lines: list[PdfInvoiceLine] = []
    subtotal = Decimal("0.0000")

    for line_spec in inv_spec["lines"]:
        qty = _dec(line_spec["qty"])
        unit_price = _dec(line_spec["unit_price"])
        line_total = (qty * unit_price).quantize(QUANT)
        subtotal += line_total
        inv_lines.append(
            InvoiceLineItem(
                invoice_line_id=deterministic_uuid(
                    f"inv_line:{inv_number}:{line_spec['line_number']}"
                ),
                invoice_id=inv_id,
                line_number=int(line_spec["line_number"]),
                sku=str(line_spec["sku"]),
                description=str(line_spec["description"]),
                qty_billed=qty,
                unit_price=unit_price,
                line_total=line_total,
                gl_account_code=line_spec.get("gl_account_code"),
            )
        )
        pdf_lines.append(
            PdfInvoiceLine(
                line_number=int(line_spec["line_number"]),
                sku=str(line_spec["sku"]),
                description=str(line_spec["description"]),
                qty=qty,
                unit_price=unit_price,
                line_total=line_total,
            )
        )

    tax = _dec(inv_spec.get("tax", "0.0000"))
    freight = _dec(inv_spec.get("freight", "0.0000"))
    total_amount = (subtotal + tax + freight).quantize(QUANT)
    inv_date = _parse_date(inv_spec["invoice_date"])
    due_date = _parse_date(inv_spec["due_date"])
    po_number = inv_spec.get("po_number")

    s3_key: str | None = None
    if pdf_style is not None:
        s3_key = f"invoices/{inv_date.strftime('%Y-%m')}/{inv_number}.pdf"
        if artifact_store is not None:
            pdf_bytes = render_invoice_pdf(
                invoice_number=inv_number,
                entity_code=entity_code,
                vendor_name=vendor_name,
                po_number=str(po_number) if po_number else None,
                invoice_date=inv_date,
                due_date=due_date,
                currency_code=currency_code,
                subtotal=subtotal,
                tax=tax,
                freight=freight,
                total_amount=total_amount,
                lines=pdf_lines,
                note=inv_spec.get("pdf_note"),
                pdf_style=pdf_style,
            )
            artifact_store.put_bytes(s3_key, pdf_bytes, content_type="application/pdf")
            counts["s3_objects_uploaded"] += 1

    inv = Invoice(
        invoice_id=inv_id,
        invoice_number=inv_number,
        entity_code=entity_code,
        vendor_id=vendor_id,
        po_number=str(po_number) if po_number else None,
        invoice_date=inv_date,
        due_date=due_date,
        subtotal=subtotal,
        tax=tax,
        freight=freight,
        total_amount=total_amount,
        currency_code=currency_code,
        source_s3_key=s3_key,
        status=str(inv_spec.get("status", "unmatched")),
        line_items=inv_lines,
    )
    session.add(inv)
    session.flush()
    return inv


def _generate_good_baseline(
    session: Session,
    *,
    rng: random.Random,
    vendors_by_code: dict[str, Vendor],
    po_cache: dict[str, PurchaseOrder],
    counts: dict[str, int],
) -> int:
    """Generate 75 deterministic clean baseline transactions (Tier-1 fast path)."""
    templates: list[tuple[str, str, str, str, str, str, str, bool, Decimal]] = [
        # (entity, vendor_code, ccy, sku, desc, gl, warehouse, needs_gr, unit_price)
        (
            "US-HQ",
            "VEND-HW",
            "USD",
            "SKU-HW-SW",
            "Enterprise L3 Switch",
            "5200",
            "US-OHIO-WH1",
            True,
            Decimal("450.00"),
        ),
        (
            "US-HQ",
            "VEND-FREIGHT",
            "USD",
            "SKU-FRT-PALLET",
            "Standard Pallet Haul",
            "5240",
            "US-OHIO-WH1",
            True,
            Decimal("225.00"),
        ),
        (
            "EU-SUB",
            "VEND-RAW-EU",
            "EUR",
            "SKU-EU-VALVE",
            "Precision Hydraulic Valve",
            "1300",
            "EU-FRA-WH1",
            True,
            Decimal("180.00"),
        ),
        (
            "US-HQ",
            "VEND-CLOUD",
            "USD",
            "SKU-CLD-GPU",
            "Dedicated GPU Compute Node",
            "5100",
            "",
            False,
            Decimal("115.00"),
        ),
        (
            "EU-SUB",
            "VEND-SAAS-EU",
            "EUR",
            "SKU-EU-BI",
            "NordicData Enterprise Seat Pack",
            "5100",
            "",
            False,
            Decimal("250.00"),
        ),
    ]

    # Distribution: 35 US 3-way, 20 EU 3-way, 15 2-way service, 5 penny-rounding = 75 clean rows
    plan: list[tuple[int, Decimal]] = []
    plan.extend((i % 2, Decimal("0.00")) for i in range(35))
    plan.extend((2, Decimal("0.00")) for _ in range(20))
    plan.extend((3 + (i % 2), Decimal("0.00")) for i in range(15))
    plan.extend((0, Decimal(f"0.0{(i % 3) + 1}")) for i in range(5))

    base_date = date(2026, 10, 1)
    created = 0

    for idx, (tpl_idx, penny_delta) in enumerate(plan, start=1):
        entity, vcode, ccy, sku, desc, gl, wh, needs_gr, unit_price = templates[tpl_idx]
        vendor = vendors_by_code[vcode]
        qty = Decimal(rng.randint(2, 18))
        order_dt = base_date + timedelta(days=rng.randint(0, 14))
        inv_dt = order_dt + timedelta(days=rng.randint(2, 5))
        due_dt = inv_dt + timedelta(days=30)
        settle_dt = inv_dt + timedelta(days=rng.randint(11, 20))

        po_num = f"PO-2026-CLN-{idx:03d}"
        inv_num = f"INV-2026-CLN-{idx:03d}"
        bank_ref = f"BANK-CLN-{idx:03d}"

        gr_specs: list[dict[str, Any]] = []
        if needs_gr:
            gr_specs.append(
                {
                    "gr_number": f"GR-2026-CLN-{idx:03d}",
                    "received_date": (order_dt + timedelta(days=2)).isoformat(),
                    "warehouse_code": wh,
                    "lines": [{"sku": sku, "qty_received": str(qty)}],
                }
            )

        _create_po_and_grs(
            session,
            po_spec={
                "po_number": po_num,
                "order_date": order_dt.isoformat(),
                "status": "received",
                "lines": [
                    {
                        "line_number": 1,
                        "sku": sku,
                        "description": desc,
                        "qty": str(qty),
                        "unit_price": str(unit_price),
                    }
                ],
            },
            entity_code=entity,
            vendor_id=vendor.vendor_id,
            currency_code=ccy,
            gr_specs=gr_specs,
            po_cache=po_cache,
            counts=counts,
        )

        inv = _create_invoice(
            session,
            inv_spec={
                "invoice_number": inv_num,
                "po_number": po_num,
                "invoice_date": inv_dt.isoformat(),
                "due_date": due_dt.isoformat(),
                "tax": str(penny_delta),
                "freight": "0.00",
                "status": "unmatched",
                "lines": [
                    {
                        "line_number": 1,
                        "sku": sku,
                        "description": desc,
                        "qty": str(qty),
                        "unit_price": str(unit_price),
                        "gl_account_code": gl,
                    }
                ],
            },
            entity_code=entity,
            vendor_id=vendor.vendor_id,
            vendor_name=vendor.name,
            currency_code=ccy,
            pdf_style=None,
            artifact_store=None,
            counts=counts,
        )

        session.add(
            BankTransaction(
                bank_tx_id=deterministic_uuid(f"bank:{bank_ref}"),
                external_ref=bank_ref,
                entity_code=entity,
                value_date=settle_dt,
                amount=inv.total_amount,
                currency_code=ccy,
                counterparty=vendor.name,
                raw_memo=f"ACH SETTLEMENT {inv_num} ({po_num})",
                matched_status="unmatched",
            )
        )
        counts["bank_transactions"] += 1
        created += 1

    return created


def seed_database(
    database_url: str | None = None,
    *,
    seed: int = 42,
    reset: bool = False,
    scenarios_dir: Path | None = None,
    artifact_store: ArtifactStore | None = None,
) -> SeedSummary:
    """Load all YAML scenario packs plus 75 deterministic clean baseline rows."""
    packs = load_scenario_packs(scenarios_dir)
    engine = create_sync_engine(database_url)
    session_factory = create_session_factory(engine)

    counts: dict[str, int] = {
        "entities": 0,
        "vendors": 0,
        "gl_accounts": 0,
        "fiscal_periods": 0,
        "fx_rates": 0,
        "policy_documents": 0,
        "document_chunks": 0,
        "good_invoices": 0,
        "scenario_count": 0,
        "scenario_invoices": 0,
        "purchase_orders": 0,
        "goods_receipts": 0,
        "credit_memos": 0,
        "bank_transactions": 0,
        "s3_objects_uploaded": 0,
    }

    try:
        with session_factory() as session:
            if reset:
                _reset_tables(session)

            vendors_by_code: dict[str, Vendor] = {}
            po_cache: dict[str, PurchaseOrder] = {}

            # Pass 1: Master data across all packs
            for pack in packs:
                for ent in pack.get("entities", []):
                    session.add(
                        Entity(
                            entity_code=str(ent["entity_code"]),
                            name=str(ent["name"]),
                            base_currency=str(ent["base_currency"]),
                            materiality_auto_cap=_dec(ent["materiality_auto_cap"]),
                            clerk_approval_cap=_dec(ent["clerk_approval_cap"]),
                            is_active=bool(ent.get("is_active", True)),
                        )
                    )
                    counts["entities"] += 1

                for vend in pack.get("vendors", []):
                    vcode = str(vend["vendor_code"])
                    v_obj = Vendor(
                        vendor_id=deterministic_uuid(f"vendor:{vcode}"),
                        vendor_code=vcode,
                        name=str(vend["name"]),
                        payment_terms=str(vend["payment_terms"]),
                        bank_account_hash=str(vend["bank_account_hash"]),
                        bank_updated_at=_parse_dt(vend["bank_updated_at"]),
                        status=str(vend.get("status", "active")),
                    )
                    session.add(v_obj)
                    vendors_by_code[vcode] = v_obj
                    counts["vendors"] += 1

                for acct in pack.get("gl_accounts", []):
                    session.add(
                        GLAccount(
                            account_code=str(acct["account_code"]),
                            name=str(acct["name"]),
                            account_type=str(acct["account_type"]),
                            is_active=bool(acct.get("is_active", True)),
                        )
                    )
                    counts["gl_accounts"] += 1

                for fp in pack.get("fiscal_periods", []):
                    ecode = str(fp["entity_code"])
                    pcode = str(fp["period_code"])
                    session.add(
                        FiscalPeriod(
                            period_id=deterministic_uuid(f"period:{ecode}:{pcode}"),
                            entity_code=ecode,
                            period_code=pcode,
                            start_date=_parse_date(fp["start_date"]),
                            end_date=_parse_date(fp["end_date"]),
                            status=str(fp.get("status", "open")),
                        )
                    )
                    counts["fiscal_periods"] += 1

                for fx in pack.get("fx_rates", []):
                    rdate = _parse_date(fx["rate_date"])
                    frm = str(fx["from_currency"])
                    to = str(fx["to_currency"])
                    session.add(
                        FxRate(
                            fx_rate_id=deterministic_uuid(f"fx:{rdate.isoformat()}:{frm}:{to}"),
                            rate_date=rdate,
                            from_currency=frm,
                            to_currency=to,
                            rate=Decimal(str(fx["rate"])),
                            source=str(fx.get("source", "ECB")),
                        )
                    )
                    counts["fx_rates"] += 1

            session.flush()

            # Pass 2: Policy and contract documents + chunks
            for pack in packs:
                for pdoc in pack.get("policy_documents", []):
                    doc_key = str(pdoc["doc_key"])
                    doc_id = deterministic_uuid(f"policy:{doc_key}")
                    vcode_opt = pdoc.get("vendor_code")
                    vendor_id_opt = vendors_by_code[vcode_opt].vendor_id if vcode_opt else None
                    s3_key = str(pdoc["s3_key"])
                    full_sections: list[str] = []

                    chunks: list[DocumentChunk] = []
                    for c_idx, sec in enumerate(pdoc["sections"]):
                        section_ref = str(sec["section_ref"])
                        content = str(sec["content"]).strip()
                        full_sections.append(f"{section_ref}\n{content}")
                        chunks.append(
                            DocumentChunk(
                                chunk_id=deterministic_uuid(f"chunk:{doc_key}:{c_idx}"),
                                doc_id=doc_id,
                                chunk_index=c_idx,
                                section_ref=section_ref,
                                content=content,
                                metadata_json={
                                    "doc_key": doc_key,
                                    "doc_type": str(pdoc["doc_type"]),
                                    "vendor_code": vcode_opt,
                                    "entity_code": pdoc.get("entity_code"),
                                    "version": str(pdoc["version"]),
                                },
                            )
                        )
                        counts["document_chunks"] += 1

                    session.add(
                        PolicyDocument(
                            doc_id=doc_id,
                            doc_type=str(pdoc["doc_type"]),
                            vendor_id=vendor_id_opt,
                            entity_code=pdoc.get("entity_code"),
                            title=str(pdoc["title"]),
                            version=str(pdoc["version"]),
                            effective_from=_parse_date(pdoc["effective_from"]),
                            effective_to=(
                                _parse_date(pdoc["effective_to"])
                                if pdoc.get("effective_to")
                                else None
                            ),
                            s3_key=s3_key,
                            is_active=True,
                            chunks=chunks,
                        )
                    )
                    counts["policy_documents"] += 1

                    if artifact_store is not None:
                        doc_text = (
                            f"{pdoc['title']} (v{pdoc['version']})\n"
                            f"Effective: {pdoc['effective_from']} -> "
                            f"{pdoc.get('effective_to') or 'open'}\n\n" + "\n\n".join(full_sections)
                        )
                        artifact_store.put_text(s3_key, doc_text)
                        counts["s3_objects_uploaded"] += 1

            # Pass 3: 75 deterministic Good baseline rows
            rng = random.Random(seed)
            counts["good_invoices"] = _generate_good_baseline(
                session,
                rng=rng,
                vendors_by_code=vendors_by_code,
                po_cache=po_cache,
                counts=counts,
            )

            # Pass 4: Curated & user-extended YAML scenarios
            for pack in packs:
                for scen in pack.get("scenarios", []):
                    counts["scenario_count"] += 1
                    entity_code = str(scen["entity_code"])
                    vendor = vendors_by_code[str(scen["vendor_code"])]
                    ccy = str(scen["currency_code"])
                    pdf_style = _resolve_pdf_style(scen)

                    if "po" in scen:
                        _create_po_and_grs(
                            session,
                            po_spec=scen["po"],
                            entity_code=entity_code,
                            vendor_id=vendor.vendor_id,
                            currency_code=ccy,
                            gr_specs=list(scen.get("goods_receipts", [])),
                            po_cache=po_cache,
                            counts=counts,
                        )

                    for extra_po in scen.get("extra_pos", []):
                        _create_po_and_grs(
                            session,
                            po_spec=extra_po,
                            entity_code=entity_code,
                            vendor_id=vendor.vendor_id,
                            currency_code=ccy,
                            gr_specs=list(extra_po.get("goods_receipts", [])),
                            po_cache=po_cache,
                            counts=counts,
                        )

                    last_inv: Invoice | None = None
                    if "invoice" in scen:
                        last_inv = _create_invoice(
                            session,
                            inv_spec=scen["invoice"],
                            entity_code=entity_code,
                            vendor_id=vendor.vendor_id,
                            vendor_name=vendor.name,
                            currency_code=ccy,
                            pdf_style=pdf_style,
                            artifact_store=artifact_store,
                            counts=counts,
                        )
                        counts["scenario_invoices"] += 1

                    for extra_inv in scen.get("extra_invoices", []):
                        if extra_inv.get("po_number") and extra_inv.get("order_date"):
                            _create_po_and_grs(
                                session,
                                po_spec={
                                    "po_number": extra_inv["po_number"],
                                    "order_date": extra_inv["order_date"],
                                    "status": "received",
                                    "lines": extra_inv["lines"],
                                },
                                entity_code=entity_code,
                                vendor_id=vendor.vendor_id,
                                currency_code=ccy,
                                gr_specs=[],
                                po_cache=po_cache,
                                counts=counts,
                            )
                        last_inv = _create_invoice(
                            session,
                            inv_spec=extra_inv,
                            entity_code=entity_code,
                            vendor_id=vendor.vendor_id,
                            vendor_name=vendor.name,
                            currency_code=ccy,
                            pdf_style=pdf_style,
                            artifact_store=artifact_store,
                            counts=counts,
                        )
                        counts["scenario_invoices"] += 1

                    if "credit_memo" in scen:
                        cm = scen["credit_memo"]
                        memo_num = str(cm["memo_number"])
                        session.add(
                            CreditMemo(
                                credit_memo_id=deterministic_uuid(f"cm:{memo_num}"),
                                memo_number=memo_num,
                                entity_code=entity_code,
                                vendor_id=vendor.vendor_id,
                                related_invoice_id=last_inv.invoice_id if last_inv else None,
                                amount=_dec(cm["amount"]),
                                currency_code=ccy,
                                issue_date=_parse_date(cm["issue_date"]),
                                status=str(cm.get("status", "open")),
                            )
                        )
                        counts["credit_memos"] += 1

                    if "bank_tx" in scen:
                        btx = scen["bank_tx"]
                        ext_ref = str(btx["external_ref"])
                        remit_key = btx.get("remittance_s3_key")
                        if remit_key and btx.get("remittance_email") and artifact_store is not None:
                            artifact_store.put_text(
                                str(remit_key),
                                str(btx["remittance_email"]),
                                content_type="message/rfc822",
                            )
                            counts["s3_objects_uploaded"] += 1
                        session.add(
                            BankTransaction(
                                bank_tx_id=deterministic_uuid(f"bank:{ext_ref}"),
                                external_ref=ext_ref,
                                entity_code=entity_code,
                                value_date=_parse_date(btx["value_date"]),
                                amount=_dec(btx["amount"]),
                                currency_code=str(btx["currency_code"]),
                                counterparty=str(btx["counterparty"]),
                                raw_memo=str(btx.get("raw_memo", "")),
                                remittance_s3_key=str(remit_key) if remit_key else None,
                                matched_status="unmatched",
                            )
                        )
                        counts["bank_transactions"] += 1

            session.commit()
    finally:
        engine.dispose()

    return SeedSummary(
        seed=seed,
        packs_loaded=[str(p["pack_name"]) for p in packs],
        entities=counts["entities"],
        vendors=counts["vendors"],
        gl_accounts=counts["gl_accounts"],
        fiscal_periods=counts["fiscal_periods"],
        fx_rates=counts["fx_rates"],
        policy_documents=counts["policy_documents"],
        document_chunks=counts["document_chunks"],
        good_invoices=counts["good_invoices"],
        scenario_count=counts["scenario_count"],
        scenario_invoices=counts["scenario_invoices"],
        total_invoices=counts["good_invoices"] + counts["scenario_invoices"],
        purchase_orders=counts["purchase_orders"],
        goods_receipts=counts["goods_receipts"],
        credit_memos=counts["credit_memos"],
        bank_transactions=counts["bank_transactions"],
        s3_objects_uploaded=counts["s3_objects_uploaded"],
    )


def main() -> None:
    parser = argparse.ArgumentParser(description="Seed ClearLedger database and S3 artifacts.")
    parser.add_argument("--seed", type=int, default=42, help="Deterministic RNG seed")
    parser.add_argument("--reset", action="store_true", help="Truncate tables before seeding")
    parser.add_argument("--skip-s3", action="store_true", help="Skip Moto/AWS S3 artifact uploads")
    args = parser.parse_args()

    store: ArtifactStore | None = None
    if not args.skip_s3:
        aws_settings = AwsSettings()
        if aws_settings.aws_endpoint_url:
            ensure_aws_resources(aws_settings)
        store = ArtifactStore(aws_settings)

    summary = seed_database(
        DatabaseSettings().database_url,
        seed=args.seed,
        reset=args.reset,
        artifact_store=store,
    )
    print(json.dumps(asdict(summary), indent=2))


if __name__ == "__main__":
    main()
