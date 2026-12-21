"""Initial 4-schema ClearLedger and stand-in ERP data model.

Revision ID: 0001_initial_schema
Revises:
Create Date: 2026-12-20
"""

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op
from pgvector.sqlalchemy import Vector
from sqlalchemy.dialects import postgresql

revision: str = "0001_initial_schema"
down_revision: str | Sequence[str] | None = None
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None

MONEY = sa.Numeric(18, 4)
QTY = sa.Numeric(18, 4)
FX_RATE = sa.Numeric(18, 8)
COST_USD = sa.Numeric(12, 6)
NOW = sa.text("now()")


def upgrade() -> None:
    op.execute("CREATE EXTENSION IF NOT EXISTS vector")
    op.execute("CREATE EXTENSION IF NOT EXISTS pg_trgm")

    for schema_name in ("procurement", "subledger", "bank", "clearledger"):
        op.execute(f"CREATE SCHEMA IF NOT EXISTS {schema_name}")

    # --- procurement schema ---
    op.create_table(
        "entities",
        sa.Column("entity_code", sa.String(32), primary_key=True),
        sa.Column("name", sa.String(160), nullable=False),
        sa.Column("base_currency", sa.String(3), nullable=False),
        sa.Column("materiality_auto_cap", MONEY, nullable=False),
        sa.Column("clerk_approval_cap", MONEY, nullable=False),
        sa.Column("is_active", sa.Boolean(), nullable=False, server_default=sa.true()),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False, server_default=NOW),
        sa.Column("updated_at", sa.DateTime(timezone=True), nullable=False, server_default=NOW),
        sa.CheckConstraint(
            "materiality_auto_cap >= 0",
            name="ck_entities_materiality_auto_cap_non_negative",
        ),
        sa.CheckConstraint(
            "clerk_approval_cap >= materiality_auto_cap",
            name="ck_entities_clerk_cap_gte_auto_cap",
        ),
        schema="procurement",
    )

    op.create_table(
        "vendors",
        sa.Column("vendor_id", postgresql.UUID(as_uuid=True), primary_key=True),
        sa.Column("vendor_code", sa.String(40), nullable=False, unique=True),
        sa.Column("name", sa.String(200), nullable=False),
        sa.Column("payment_terms", sa.String(64), nullable=False),
        sa.Column("bank_account_hash", sa.String(128), nullable=False),
        sa.Column("bank_updated_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("status", sa.String(24), nullable=False, server_default="active"),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False, server_default=NOW),
        sa.Column("updated_at", sa.DateTime(timezone=True), nullable=False, server_default=NOW),
        sa.CheckConstraint("status IN ('active', 'suspended')", name="ck_vendors_status_valid"),
        schema="procurement",
    )

    op.create_table(
        "purchase_orders",
        sa.Column("po_id", postgresql.UUID(as_uuid=True), primary_key=True),
        sa.Column("po_number", sa.String(48), nullable=False, unique=True),
        sa.Column(
            "entity_code",
            sa.String(32),
            sa.ForeignKey("procurement.entities.entity_code", ondelete="RESTRICT"),
            nullable=False,
        ),
        sa.Column(
            "vendor_id",
            postgresql.UUID(as_uuid=True),
            sa.ForeignKey("procurement.vendors.vendor_id", ondelete="RESTRICT"),
            nullable=False,
        ),
        sa.Column("currency_code", sa.String(3), nullable=False),
        sa.Column("total_amount", MONEY, nullable=False),
        sa.Column("order_date", sa.Date(), nullable=False),
        sa.Column("status", sa.String(32), nullable=False, server_default="open"),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False, server_default=NOW),
        sa.Column("updated_at", sa.DateTime(timezone=True), nullable=False, server_default=NOW),
        sa.CheckConstraint("total_amount >= 0", name="ck_purchase_orders_total_non_negative"),
        sa.CheckConstraint(
            "status IN ('open', 'partially_received', 'received', 'closed', 'cancelled')",
            name="ck_purchase_orders_status_valid",
        ),
        schema="procurement",
    )
    op.create_index(
        "ix_purchase_orders_entity_code",
        "purchase_orders",
        ["entity_code"],
        schema="procurement",
    )
    op.create_index(
        "ix_purchase_orders_vendor_id",
        "purchase_orders",
        ["vendor_id"],
        schema="procurement",
    )

    op.create_table(
        "po_line_items",
        sa.Column("po_line_id", postgresql.UUID(as_uuid=True), primary_key=True),
        sa.Column(
            "po_id",
            postgresql.UUID(as_uuid=True),
            sa.ForeignKey("procurement.purchase_orders.po_id", ondelete="CASCADE"),
            nullable=False,
        ),
        sa.Column("line_number", sa.Integer(), nullable=False),
        sa.Column("sku", sa.String(64), nullable=False),
        sa.Column("description", sa.String(255), nullable=False),
        sa.Column("qty_ordered", QTY, nullable=False),
        sa.Column("unit_price", MONEY, nullable=False),
        sa.Column("line_total", MONEY, nullable=False),
        sa.UniqueConstraint("po_id", "line_number", name="uq_po_line_items_po_id_line_number"),
        sa.CheckConstraint("qty_ordered > 0", name="ck_po_line_items_qty_positive"),
        sa.CheckConstraint("unit_price >= 0", name="ck_po_line_items_unit_price_non_negative"),
        sa.CheckConstraint("line_total >= 0", name="ck_po_line_items_line_total_non_negative"),
        schema="procurement",
    )
    op.create_index("ix_po_line_items_po_id", "po_line_items", ["po_id"], schema="procurement")
    op.create_index("ix_po_line_items_sku", "po_line_items", ["sku"], schema="procurement")

    op.create_table(
        "goods_receipts",
        sa.Column("gr_id", postgresql.UUID(as_uuid=True), primary_key=True),
        sa.Column("gr_number", sa.String(48), nullable=False, unique=True),
        sa.Column(
            "po_id",
            postgresql.UUID(as_uuid=True),
            sa.ForeignKey("procurement.purchase_orders.po_id", ondelete="RESTRICT"),
            nullable=False,
        ),
        sa.Column(
            "entity_code",
            sa.String(32),
            sa.ForeignKey("procurement.entities.entity_code", ondelete="RESTRICT"),
            nullable=False,
        ),
        sa.Column("received_date", sa.Date(), nullable=False),
        sa.Column("warehouse_code", sa.String(32), nullable=False),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False, server_default=NOW),
        sa.Column("updated_at", sa.DateTime(timezone=True), nullable=False, server_default=NOW),
        schema="procurement",
    )
    op.create_index("ix_goods_receipts_po_id", "goods_receipts", ["po_id"], schema="procurement")
    op.create_index(
        "ix_goods_receipts_entity_code",
        "goods_receipts",
        ["entity_code"],
        schema="procurement",
    )

    op.create_table(
        "gr_line_items",
        sa.Column("gr_line_id", postgresql.UUID(as_uuid=True), primary_key=True),
        sa.Column(
            "gr_id",
            postgresql.UUID(as_uuid=True),
            sa.ForeignKey("procurement.goods_receipts.gr_id", ondelete="CASCADE"),
            nullable=False,
        ),
        sa.Column(
            "po_line_id",
            postgresql.UUID(as_uuid=True),
            sa.ForeignKey("procurement.po_line_items.po_line_id", ondelete="RESTRICT"),
            nullable=False,
        ),
        sa.Column("sku", sa.String(64), nullable=False),
        sa.Column("qty_received", QTY, nullable=False),
        sa.CheckConstraint("qty_received > 0", name="ck_gr_line_items_qty_positive"),
        schema="procurement",
    )
    op.create_index("ix_gr_line_items_gr_id", "gr_line_items", ["gr_id"], schema="procurement")
    op.create_index(
        "ix_gr_line_items_po_line_id",
        "gr_line_items",
        ["po_line_id"],
        schema="procurement",
    )

    # --- subledger schema ---
    op.create_table(
        "gl_accounts",
        sa.Column("account_code", sa.String(32), primary_key=True),
        sa.Column("name", sa.String(160), nullable=False),
        sa.Column("account_type", sa.String(24), nullable=False),
        sa.Column("is_active", sa.Boolean(), nullable=False, server_default=sa.true()),
        sa.CheckConstraint(
            "account_type IN ('asset', 'liability', 'equity', 'revenue', 'expense')",
            name="ck_gl_accounts_account_type_valid",
        ),
        schema="subledger",
    )

    op.create_table(
        "fiscal_periods",
        sa.Column("period_id", postgresql.UUID(as_uuid=True), primary_key=True),
        sa.Column("entity_code", sa.String(32), nullable=False),
        sa.Column("period_code", sa.String(16), nullable=False),
        sa.Column("start_date", sa.Date(), nullable=False),
        sa.Column("end_date", sa.Date(), nullable=False),
        sa.Column("status", sa.String(16), nullable=False, server_default="open"),
        sa.UniqueConstraint(
            "entity_code",
            "period_code",
            name="uq_fiscal_periods_entity_code_period_code",
        ),
        sa.CheckConstraint("end_date >= start_date", name="ck_fiscal_periods_dates_valid"),
        sa.CheckConstraint("status IN ('open', 'closed')", name="ck_fiscal_periods_status_valid"),
        schema="subledger",
    )
    op.create_index(
        "ix_fiscal_periods_entity_code",
        "fiscal_periods",
        ["entity_code"],
        schema="subledger",
    )

    op.create_table(
        "fx_rates",
        sa.Column("fx_rate_id", postgresql.UUID(as_uuid=True), primary_key=True),
        sa.Column("rate_date", sa.Date(), nullable=False),
        sa.Column("from_currency", sa.String(3), nullable=False),
        sa.Column("to_currency", sa.String(3), nullable=False),
        sa.Column("rate", FX_RATE, nullable=False),
        sa.Column("source", sa.String(64), nullable=False, server_default="ECB"),
        sa.UniqueConstraint(
            "rate_date",
            "from_currency",
            "to_currency",
            name="uq_fx_rates_rate_date_pair",
        ),
        sa.CheckConstraint("rate > 0", name="ck_fx_rates_rate_positive"),
        schema="subledger",
    )
    op.create_index("ix_fx_rates_rate_date", "fx_rates", ["rate_date"], schema="subledger")

    op.create_table(
        "invoices",
        sa.Column("invoice_id", postgresql.UUID(as_uuid=True), primary_key=True),
        sa.Column("invoice_number", sa.String(64), nullable=False),
        sa.Column("entity_code", sa.String(32), nullable=False),
        sa.Column("vendor_id", postgresql.UUID(as_uuid=True), nullable=False),
        sa.Column("po_number", sa.String(48), nullable=True),
        sa.Column("invoice_date", sa.Date(), nullable=False),
        sa.Column("due_date", sa.Date(), nullable=False),
        sa.Column("subtotal", MONEY, nullable=False),
        sa.Column("tax", MONEY, nullable=False, server_default="0"),
        sa.Column("freight", MONEY, nullable=False, server_default="0"),
        sa.Column("total_amount", MONEY, nullable=False),
        sa.Column("currency_code", sa.String(3), nullable=False),
        sa.Column("source_s3_key", sa.String(512), nullable=True),
        sa.Column("status", sa.String(24), nullable=False, server_default="unmatched"),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False, server_default=NOW),
        sa.Column("updated_at", sa.DateTime(timezone=True), nullable=False, server_default=NOW),
        sa.UniqueConstraint("vendor_id", "invoice_number", name="uq_invoices_vendor_invoice_num"),
        sa.CheckConstraint("due_date >= invoice_date", name="ck_invoices_due_gte_date"),
        sa.CheckConstraint("total_amount >= 0", name="ck_invoices_total_non_negative"),
        sa.CheckConstraint(
            "status IN ('unmatched', 'reconciled', 'exception', 'disputed', 'paid', 'blocked')",
            name="ck_invoices_status_valid",
        ),
        schema="subledger",
    )
    op.create_index(
        "ix_invoices_invoice_number", "invoices", ["invoice_number"], schema="subledger"
    )
    op.create_index("ix_invoices_entity_code", "invoices", ["entity_code"], schema="subledger")
    op.create_index("ix_invoices_vendor_id", "invoices", ["vendor_id"], schema="subledger")
    op.create_index("ix_invoices_po_number", "invoices", ["po_number"], schema="subledger")
    op.create_index("ix_invoices_invoice_date", "invoices", ["invoice_date"], schema="subledger")

    op.create_table(
        "invoice_line_items",
        sa.Column("invoice_line_id", postgresql.UUID(as_uuid=True), primary_key=True),
        sa.Column(
            "invoice_id",
            postgresql.UUID(as_uuid=True),
            sa.ForeignKey("subledger.invoices.invoice_id", ondelete="CASCADE"),
            nullable=False,
        ),
        sa.Column("line_number", sa.Integer(), nullable=False),
        sa.Column("sku", sa.String(64), nullable=False),
        sa.Column("description", sa.String(255), nullable=False),
        sa.Column("qty_billed", QTY, nullable=False),
        sa.Column("unit_price", MONEY, nullable=False),
        sa.Column("line_total", MONEY, nullable=False),
        sa.Column(
            "gl_account_code",
            sa.String(32),
            sa.ForeignKey("subledger.gl_accounts.account_code", ondelete="RESTRICT"),
            nullable=True,
        ),
        sa.UniqueConstraint(
            "invoice_id",
            "line_number",
            name="uq_invoice_line_items_invoice_id_line_number",
        ),
        sa.CheckConstraint("qty_billed > 0", name="ck_invoice_line_items_qty_positive"),
        schema="subledger",
    )
    op.create_index(
        "ix_invoice_line_items_invoice_id",
        "invoice_line_items",
        ["invoice_id"],
        schema="subledger",
    )
    op.create_index("ix_invoice_line_items_sku", "invoice_line_items", ["sku"], schema="subledger")

    op.create_table(
        "credit_memos",
        sa.Column("credit_memo_id", postgresql.UUID(as_uuid=True), primary_key=True),
        sa.Column("memo_number", sa.String(64), nullable=False, unique=True),
        sa.Column("entity_code", sa.String(32), nullable=False),
        sa.Column("vendor_id", postgresql.UUID(as_uuid=True), nullable=False),
        sa.Column(
            "related_invoice_id",
            postgresql.UUID(as_uuid=True),
            sa.ForeignKey("subledger.invoices.invoice_id", ondelete="SET NULL"),
            nullable=True,
        ),
        sa.Column("amount", MONEY, nullable=False),
        sa.Column("currency_code", sa.String(3), nullable=False),
        sa.Column("issue_date", sa.Date(), nullable=False),
        sa.Column("status", sa.String(24), nullable=False, server_default="open"),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False, server_default=NOW),
        sa.Column("updated_at", sa.DateTime(timezone=True), nullable=False, server_default=NOW),
        sa.CheckConstraint("amount > 0", name="ck_credit_memos_amount_positive"),
        sa.CheckConstraint("status IN ('open', 'applied', 'void')", name="ck_credit_memos_status"),
        schema="subledger",
    )
    op.create_index(
        "ix_credit_memos_entity_code",
        "credit_memos",
        ["entity_code"],
        schema="subledger",
    )
    op.create_index("ix_credit_memos_vendor_id", "credit_memos", ["vendor_id"], schema="subledger")

    # --- bank schema ---
    op.create_table(
        "bank_transactions",
        sa.Column("bank_tx_id", postgresql.UUID(as_uuid=True), primary_key=True),
        sa.Column("external_ref", sa.String(80), nullable=False, unique=True),
        sa.Column("entity_code", sa.String(32), nullable=False),
        sa.Column("value_date", sa.Date(), nullable=False),
        sa.Column("amount", MONEY, nullable=False),
        sa.Column("currency_code", sa.String(3), nullable=False),
        sa.Column("counterparty", sa.String(200), nullable=False),
        sa.Column("raw_memo", sa.Text(), nullable=False, server_default=""),
        sa.Column("remittance_s3_key", sa.String(512), nullable=True),
        sa.Column("matched_status", sa.String(24), nullable=False, server_default="unmatched"),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False, server_default=NOW),
        sa.Column("updated_at", sa.DateTime(timezone=True), nullable=False, server_default=NOW),
        sa.CheckConstraint(
            "matched_status IN ('unmatched', 'matched', 'exception')",
            name="ck_bank_transactions_status_valid",
        ),
        schema="bank",
    )
    op.create_index(
        "ix_bank_transactions_entity_code",
        "bank_transactions",
        ["entity_code"],
        schema="bank",
    )
    op.create_index(
        "ix_bank_transactions_value_date",
        "bank_transactions",
        ["value_date"],
        schema="bank",
    )

    # --- clearledger schema ---
    op.create_table(
        "policy_documents",
        sa.Column("doc_id", postgresql.UUID(as_uuid=True), primary_key=True),
        sa.Column("doc_type", sa.String(32), nullable=False),
        sa.Column("vendor_id", postgresql.UUID(as_uuid=True), nullable=True),
        sa.Column("entity_code", sa.String(32), nullable=True),
        sa.Column("title", sa.String(255), nullable=False),
        sa.Column("version", sa.String(32), nullable=False),
        sa.Column("effective_from", sa.Date(), nullable=False),
        sa.Column("effective_to", sa.Date(), nullable=True),
        sa.Column("s3_key", sa.String(512), nullable=False),
        sa.Column("is_active", sa.Boolean(), nullable=False, server_default=sa.true()),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False, server_default=NOW),
        sa.Column("updated_at", sa.DateTime(timezone=True), nullable=False, server_default=NOW),
        sa.CheckConstraint(
            "doc_type IN ('vendor_msa', 'rate_card', 'gaap_policy', 'approval_policy')",
            name="ck_policy_documents_doc_type_valid",
        ),
        sa.CheckConstraint(
            "effective_to IS NULL OR effective_to >= effective_from",
            name="ck_policy_documents_effective_window_valid",
        ),
        schema="clearledger",
    )
    op.create_index(
        "ix_policy_documents_doc_type",
        "policy_documents",
        ["doc_type"],
        schema="clearledger",
    )
    op.create_index(
        "ix_policy_documents_vendor_id",
        "policy_documents",
        ["vendor_id"],
        schema="clearledger",
    )
    op.create_index(
        "ix_policy_documents_entity_code",
        "policy_documents",
        ["entity_code"],
        schema="clearledger",
    )
    op.create_index(
        "ix_policy_documents_effective_from",
        "policy_documents",
        ["effective_from"],
        schema="clearledger",
    )
    op.create_index(
        "ix_policy_documents_effective_to",
        "policy_documents",
        ["effective_to"],
        schema="clearledger",
    )

    op.create_table(
        "document_chunks",
        sa.Column("chunk_id", postgresql.UUID(as_uuid=True), primary_key=True),
        sa.Column(
            "doc_id",
            postgresql.UUID(as_uuid=True),
            sa.ForeignKey("clearledger.policy_documents.doc_id", ondelete="CASCADE"),
            nullable=False,
        ),
        sa.Column("chunk_index", sa.Integer(), nullable=False),
        sa.Column("section_ref", sa.String(128), nullable=False),
        sa.Column("content", sa.Text(), nullable=False),
        sa.Column(
            "tsv",
            postgresql.TSVECTOR(),
            sa.Computed("to_tsvector('english', content)", persisted=True),
            nullable=False,
        ),
        sa.Column("embedding", Vector(1024), nullable=True),
        sa.Column("embedding_model", sa.String(64), nullable=True),
        sa.Column(
            "metadata_json",
            postgresql.JSONB(),
            nullable=False,
            server_default=sa.text("'{}'::jsonb"),
        ),
        sa.UniqueConstraint("doc_id", "chunk_index", name="uq_document_chunks_doc_chunk_idx"),
        schema="clearledger",
    )
    op.create_index(
        "ix_document_chunks_doc_id",
        "document_chunks",
        ["doc_id"],
        schema="clearledger",
    )
    op.create_index(
        "ix_document_chunks_embedding_hnsw",
        "document_chunks",
        ["embedding"],
        schema="clearledger",
        postgresql_using="hnsw",
        postgresql_ops={"embedding": "vector_cosine_ops"},
    )
    op.create_index(
        "ix_document_chunks_tsv_gin",
        "document_chunks",
        ["tsv"],
        schema="clearledger",
        postgresql_using="gin",
    )
    op.create_index(
        "ix_document_chunks_content_trgm",
        "document_chunks",
        ["content"],
        schema="clearledger",
        postgresql_using="gin",
        postgresql_ops={"content": "gin_trgm_ops"},
    )

    op.create_table(
        "reconciliation_runs",
        sa.Column("run_id", postgresql.UUID(as_uuid=True), primary_key=True),
        sa.Column("entity_code", sa.String(32), nullable=False),
        sa.Column("run_mode", sa.String(16), nullable=False, server_default="live"),
        sa.Column("graph_version", sa.String(64), nullable=False),
        sa.Column("status", sa.String(24), nullable=False, server_default="running"),
        sa.Column("started_at", sa.DateTime(timezone=True), nullable=False, server_default=NOW),
        sa.Column("completed_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column(
            "stats_json",
            postgresql.JSONB(),
            nullable=False,
            server_default=sa.text("'{}'::jsonb"),
        ),
        sa.CheckConstraint("run_mode IN ('live', 'shadow')", name="ck_runs_mode_valid"),
        sa.CheckConstraint(
            "status IN ('running', 'completed', 'failed')",
            name="ck_runs_status_valid",
        ),
        schema="clearledger",
    )
    op.create_index(
        "ix_reconciliation_runs_entity_code",
        "reconciliation_runs",
        ["entity_code"],
        schema="clearledger",
    )

    op.create_table(
        "reconciliation_exceptions",
        sa.Column("exception_id", postgresql.UUID(as_uuid=True), primary_key=True),
        sa.Column(
            "run_id",
            postgresql.UUID(as_uuid=True),
            sa.ForeignKey("clearledger.reconciliation_runs.run_id", ondelete="SET NULL"),
            nullable=True,
        ),
        sa.Column("entity_code", sa.String(32), nullable=False),
        sa.Column("invoice_id", postgresql.UUID(as_uuid=True), nullable=True),
        sa.Column("bank_tx_id", postgresql.UUID(as_uuid=True), nullable=True),
        sa.Column("exception_type", sa.String(64), nullable=False),
        sa.Column("variance_amount", MONEY, nullable=False),
        sa.Column("currency_code", sa.String(3), nullable=False),
        sa.Column("status", sa.String(32), nullable=False, server_default="open"),
        sa.Column("rollout_mode", sa.String(24), nullable=False, server_default="hitl_copilot"),
        sa.Column("langgraph_thread_id", sa.String(128), nullable=True, unique=True),
        sa.Column(
            "resolution_json",
            postgresql.JSONB(),
            nullable=False,
            server_default=sa.text("'{}'::jsonb"),
        ),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False, server_default=NOW),
        sa.Column("updated_at", sa.DateTime(timezone=True), nullable=False, server_default=NOW),
        sa.CheckConstraint(
            "status IN ("
            "'open', 'investigating', 'pending_approval', "
            "'resolved', 'disputed', 'rejected', 'escalated'"
            ")",
            name="ck_reconciliation_exceptions_status_valid",
        ),
        sa.CheckConstraint(
            "rollout_mode IN ('shadow', 'hitl_copilot', 'auto_post')",
            name="ck_reconciliation_exceptions_rollout_mode_valid",
        ),
        schema="clearledger",
    )
    op.create_index(
        "ix_reconciliation_exceptions_run_id",
        "reconciliation_exceptions",
        ["run_id"],
        schema="clearledger",
    )
    op.create_index(
        "ix_reconciliation_exceptions_entity_code",
        "reconciliation_exceptions",
        ["entity_code"],
        schema="clearledger",
    )
    op.create_index(
        "ix_reconciliation_exceptions_invoice_id",
        "reconciliation_exceptions",
        ["invoice_id"],
        schema="clearledger",
    )
    op.create_index(
        "ix_reconciliation_exceptions_bank_tx_id",
        "reconciliation_exceptions",
        ["bank_tx_id"],
        schema="clearledger",
    )
    op.create_index(
        "ix_reconciliation_exceptions_exception_type",
        "reconciliation_exceptions",
        ["exception_type"],
        schema="clearledger",
    )
    op.create_index(
        "ix_reconciliation_exceptions_status",
        "reconciliation_exceptions",
        ["status"],
        schema="clearledger",
    )

    op.create_table(
        "journal_entries",
        sa.Column("je_id", postgresql.UUID(as_uuid=True), primary_key=True),
        sa.Column(
            "exception_id",
            postgresql.UUID(as_uuid=True),
            sa.ForeignKey(
                "clearledger.reconciliation_exceptions.exception_id",
                ondelete="SET NULL",
            ),
            nullable=True,
        ),
        sa.Column("entity_code", sa.String(32), nullable=False),
        sa.Column("period_code", sa.String(16), nullable=False),
        sa.Column("description", sa.String(500), nullable=False),
        sa.Column("status", sa.String(24), nullable=False, server_default="draft"),
        sa.Column("created_by", sa.String(128), nullable=False),
        sa.Column("approved_by", sa.String(128), nullable=True),
        sa.Column("posted_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False, server_default=NOW),
        sa.Column("updated_at", sa.DateTime(timezone=True), nullable=False, server_default=NOW),
        sa.CheckConstraint(
            "status IN ('draft', 'pending_approval', 'posted', 'rejected')",
            name="ck_journal_entries_status_valid",
        ),
        sa.CheckConstraint(
            "approved_by IS NULL OR approved_by <> created_by",
            name="ck_journal_entries_segregation_of_duties",
        ),
        schema="clearledger",
    )
    op.create_index(
        "ix_journal_entries_exception_id",
        "journal_entries",
        ["exception_id"],
        schema="clearledger",
    )
    op.create_index(
        "ix_journal_entries_entity_code",
        "journal_entries",
        ["entity_code"],
        schema="clearledger",
    )
    op.create_index(
        "ix_journal_entries_status",
        "journal_entries",
        ["status"],
        schema="clearledger",
    )

    op.create_table(
        "journal_entry_lines",
        sa.Column("je_line_id", postgresql.UUID(as_uuid=True), primary_key=True),
        sa.Column(
            "je_id",
            postgresql.UUID(as_uuid=True),
            sa.ForeignKey("clearledger.journal_entries.je_id", ondelete="CASCADE"),
            nullable=False,
        ),
        sa.Column("line_number", sa.Integer(), nullable=False),
        sa.Column("gl_account_code", sa.String(32), nullable=False),
        sa.Column("debit", MONEY, nullable=False, server_default="0"),
        sa.Column("credit", MONEY, nullable=False, server_default="0"),
        sa.Column("memo", sa.String(255), nullable=False, server_default=""),
        sa.UniqueConstraint("je_id", "line_number", name="uq_journal_entry_lines_je_line_num"),
        sa.CheckConstraint(
            "debit >= 0 AND credit >= 0 "
            "AND NOT (debit > 0 AND credit > 0) "
            "AND (debit > 0 OR credit > 0)",
            name="ck_journal_entry_lines_one_sided_positive",
        ),
        schema="clearledger",
    )
    op.create_index(
        "ix_journal_entry_lines_je_id",
        "journal_entry_lines",
        ["je_id"],
        schema="clearledger",
    )

    op.create_table(
        "dispute_memos",
        sa.Column("dispute_id", postgresql.UUID(as_uuid=True), primary_key=True),
        sa.Column(
            "exception_id",
            postgresql.UUID(as_uuid=True),
            sa.ForeignKey(
                "clearledger.reconciliation_exceptions.exception_id",
                ondelete="CASCADE",
            ),
            nullable=False,
        ),
        sa.Column("vendor_id", postgresql.UUID(as_uuid=True), nullable=False),
        sa.Column("subject", sa.String(255), nullable=False),
        sa.Column("body_markdown", sa.Text(), nullable=False),
        sa.Column(
            "cited_clauses_json",
            postgresql.JSONB(),
            nullable=False,
            server_default=sa.text("'[]'::jsonb"),
        ),
        sa.Column("status", sa.String(24), nullable=False, server_default="draft"),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False, server_default=NOW),
        sa.Column("updated_at", sa.DateTime(timezone=True), nullable=False, server_default=NOW),
        sa.CheckConstraint(
            "status IN ('draft', 'approved', 'sent', 'resolved')",
            name="ck_dispute_memos_status_valid",
        ),
        schema="clearledger",
    )
    op.create_index(
        "ix_dispute_memos_exception_id",
        "dispute_memos",
        ["exception_id"],
        schema="clearledger",
    )
    op.create_index(
        "ix_dispute_memos_vendor_id",
        "dispute_memos",
        ["vendor_id"],
        schema="clearledger",
    )

    op.create_table(
        "audit_events",
        sa.Column("event_id", postgresql.UUID(as_uuid=True), primary_key=True),
        sa.Column(
            "exception_id",
            postgresql.UUID(as_uuid=True),
            sa.ForeignKey(
                "clearledger.reconciliation_exceptions.exception_id",
                ondelete="SET NULL",
            ),
            nullable=True,
        ),
        sa.Column("entity_code", sa.String(32), nullable=False),
        sa.Column("actor_id", sa.String(128), nullable=False),
        sa.Column("actor_role", sa.String(32), nullable=False),
        sa.Column("action", sa.String(64), nullable=False),
        sa.Column("evidence_hash", sa.String(128), nullable=False),
        sa.Column("s3_bundle_key", sa.String(512), nullable=True),
        sa.Column("langsmith_trace_id", sa.String(128), nullable=True),
        sa.Column(
            "payload_json",
            postgresql.JSONB(),
            nullable=False,
            server_default=sa.text("'{}'::jsonb"),
        ),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False, server_default=NOW),
        schema="clearledger",
    )
    op.create_index(
        "ix_audit_events_exception_id",
        "audit_events",
        ["exception_id"],
        schema="clearledger",
    )
    op.create_index(
        "ix_audit_events_entity_code",
        "audit_events",
        ["entity_code"],
        schema="clearledger",
    )
    op.create_index("ix_audit_events_action", "audit_events", ["action"], schema="clearledger")
    op.create_index(
        "ix_audit_events_created_at",
        "audit_events",
        ["created_at"],
        schema="clearledger",
    )

    op.create_table(
        "shadow_comparisons",
        sa.Column("comparison_id", postgresql.UUID(as_uuid=True), primary_key=True),
        sa.Column(
            "exception_id",
            postgresql.UUID(as_uuid=True),
            sa.ForeignKey(
                "clearledger.reconciliation_exceptions.exception_id",
                ondelete="CASCADE",
            ),
            nullable=False,
        ),
        sa.Column("champion_version", sa.String(64), nullable=False),
        sa.Column("challenger_version", sa.String(64), nullable=False),
        sa.Column("champion_decision", sa.String(48), nullable=False),
        sa.Column("challenger_decision", sa.String(48), nullable=False),
        sa.Column("decision_match", sa.Boolean(), nullable=False),
        sa.Column("gl_exact_match", sa.Boolean(), nullable=False),
        sa.Column("dollar_leakage", MONEY, nullable=False, server_default="0"),
        sa.Column("champion_cost_usd", COST_USD, nullable=False, server_default="0"),
        sa.Column("challenger_cost_usd", COST_USD, nullable=False, server_default="0"),
        sa.Column("champion_latency_ms", sa.Integer(), nullable=False),
        sa.Column("challenger_latency_ms", sa.Integer(), nullable=False),
        sa.Column(
            "details_json",
            postgresql.JSONB(),
            nullable=False,
            server_default=sa.text("'{}'::jsonb"),
        ),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False, server_default=NOW),
        sa.CheckConstraint("dollar_leakage >= 0", name="ck_shadow_leakage_non_negative"),
        sa.CheckConstraint("champion_latency_ms >= 0", name="ck_shadow_champ_lat_non_negative"),
        sa.CheckConstraint("challenger_latency_ms >= 0", name="ck_shadow_chall_lat_non_negative"),
        schema="clearledger",
    )
    op.create_index(
        "ix_shadow_comparisons_exception_id",
        "shadow_comparisons",
        ["exception_id"],
        schema="clearledger",
    )
    op.create_index(
        "ix_shadow_comparisons_created_at",
        "shadow_comparisons",
        ["created_at"],
        schema="clearledger",
    )


def downgrade() -> None:
    op.drop_table("shadow_comparisons", schema="clearledger")
    op.drop_table("audit_events", schema="clearledger")
    op.drop_table("dispute_memos", schema="clearledger")
    op.drop_table("journal_entry_lines", schema="clearledger")
    op.drop_table("journal_entries", schema="clearledger")
    op.drop_table("reconciliation_exceptions", schema="clearledger")
    op.drop_table("reconciliation_runs", schema="clearledger")
    op.drop_table("document_chunks", schema="clearledger")
    op.drop_table("policy_documents", schema="clearledger")

    op.drop_table("bank_transactions", schema="bank")

    op.drop_table("credit_memos", schema="subledger")
    op.drop_table("invoice_line_items", schema="subledger")
    op.drop_table("invoices", schema="subledger")
    op.drop_table("fx_rates", schema="subledger")
    op.drop_table("fiscal_periods", schema="subledger")
    op.drop_table("gl_accounts", schema="subledger")

    op.drop_table("gr_line_items", schema="procurement")
    op.drop_table("goods_receipts", schema="procurement")
    op.drop_table("po_line_items", schema="procurement")
    op.drop_table("purchase_orders", schema="procurement")
    op.drop_table("vendors", schema="procurement")
    op.drop_table("entities", schema="procurement")

    for schema_name in ("clearledger", "bank", "subledger", "procurement"):
        op.execute(f"DROP SCHEMA IF EXISTS {schema_name}")
