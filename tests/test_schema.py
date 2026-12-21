"""Unit and PostgreSQL integration tests for ClearLedger schemas and migrations."""

import os
from datetime import date
from decimal import Decimal
from pathlib import Path
from uuid import uuid4

import pytest
from alembic import command
from alembic.config import Config
from pydantic import ValidationError
from sqlalchemy import create_engine, inspect, text
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Session

from clearledger_core.db import Base, DocumentChunk, JournalEntry, JournalEntryLine, PolicyDocument
from clearledger_core.db.base import EMBEDDING_DIM
from clearledger_core.db.schemas import (
    JournalEntryDraft,
    JournalEntryLineDraft,
    PolicyDocumentWindow,
)

EXPECTED_SCHEMA_TABLES: dict[str, set[str]] = {
    "procurement": {
        "entities",
        "vendors",
        "purchase_orders",
        "po_line_items",
        "goods_receipts",
        "gr_line_items",
    },
    "subledger": {
        "gl_accounts",
        "fiscal_periods",
        "fx_rates",
        "invoices",
        "invoice_line_items",
        "credit_memos",
    },
    "bank": {"bank_transactions"},
    "clearledger": {
        "policy_documents",
        "document_chunks",
        "reconciliation_runs",
        "reconciliation_exceptions",
        "journal_entries",
        "journal_entry_lines",
        "dispute_memos",
        "audit_events",
        "shadow_comparisons",
    },
}


def test_orm_metadata_contains_all_four_schemas_and_tables() -> None:
    discovered: dict[str, set[str]] = {schema: set() for schema in EXPECTED_SCHEMA_TABLES}
    for table in Base.metadata.tables.values():
        assert table.schema in discovered, f"Unexpected schema: {table.schema}"
        discovered[table.schema].add(table.name)
    assert discovered == EXPECTED_SCHEMA_TABLES


def test_clearledger_schema_has_no_cross_schema_foreign_keys() -> None:
    standin_schemas = {"procurement", "subledger", "bank"}
    for table in Base.metadata.tables.values():
        if table.schema != "clearledger":
            continue
        for fk in table.foreign_keys:
            target_schema = fk.column.table.schema
            assert target_schema not in standin_schemas, (
                f"clearledger.{table.name} must not have FK to {target_schema}.{fk.column.table}"
            )


def test_journal_entry_draft_validates_balance_and_sod() -> None:
    je = JournalEntryDraft(
        entity_code="US-HQ",
        period_code="2026-10",
        description="Price variance within materiality tolerance",
        created_by="alex.clerk",
        approved_by="priya.controller",
        lines=[
            JournalEntryLineDraft(
                line_number=1,
                gl_account_code="5190",
                debit=Decimal("38.0000"),
                memo="Price variance",
            ),
            JournalEntryLineDraft(
                line_number=2,
                gl_account_code="2000",
                credit=Decimal("38.0000"),
                memo="Accounts payable offset",
            ),
        ],
    )
    assert len(je.lines) == 2

    with pytest.raises(ValidationError, match="unbalanced"):
        JournalEntryDraft(
            entity_code="US-HQ",
            period_code="2026-10",
            description="Unbalanced entry",
            created_by="alex.clerk",
            lines=[
                JournalEntryLineDraft(
                    line_number=1, gl_account_code="5190", debit=Decimal("100.00")
                ),
                JournalEntryLineDraft(
                    line_number=2, gl_account_code="2000", credit=Decimal("99.00")
                ),
            ],
        )

    with pytest.raises(ValidationError, match="Segregation of duties"):
        JournalEntryDraft(
            entity_code="US-HQ",
            period_code="2026-10",
            description="Self-approved entry",
            created_by="alex.clerk",
            approved_by="alex.clerk",
            lines=[
                JournalEntryLineDraft(
                    line_number=1, gl_account_code="5190", debit=Decimal("10.00")
                ),
                JournalEntryLineDraft(
                    line_number=2, gl_account_code="2000", credit=Decimal("10.00")
                ),
            ],
        )


def test_journal_entry_line_draft_requires_one_sided_positive_amount() -> None:
    with pytest.raises(ValidationError, match="both debit and credit"):
        JournalEntryLineDraft(
            line_number=1,
            gl_account_code="5190",
            debit=Decimal("10.00"),
            credit=Decimal("10.00"),
        )
    with pytest.raises(ValidationError, match="either debit > 0 or credit > 0"):
        JournalEntryLineDraft(
            line_number=1,
            gl_account_code="5190",
            debit=Decimal("0"),
            credit=Decimal("0"),
        )


def test_policy_document_temporal_window_validation() -> None:
    q1_rate = PolicyDocumentWindow(
        doc_type="rate_card",
        title="Acme Freight Rate Card H1 2026",
        version="1.0",
        effective_from=date(2026, 1, 1),
        effective_to=date(2026, 6, 30),
        s3_key="policies/acme-rate-card-v1.pdf",
    )
    assert q1_rate.is_effective_on(date(2026, 4, 15)) is True
    assert q1_rate.is_effective_on(date(2026, 7, 1)) is False

    with pytest.raises(ValidationError, match="effective_to"):
        PolicyDocumentWindow(
            doc_type="rate_card",
            title="Invalid window",
            version="1.0",
            effective_from=date(2026, 7, 1),
            effective_to=date(2026, 6, 30),
            s3_key="policies/invalid.pdf",
        )


def test_postgres_migration_roundtrip_and_constraints() -> None:
    """Live PostgreSQL integration check against a throwaway DB URL."""
    test_db_url = os.environ.get("CLEARLEDGER_TEST_DATABASE_URL")
    if not test_db_url:
        pytest.skip("Set CLEARLEDGER_TEST_DATABASE_URL to run live PostgreSQL migration tests.")

    repo_root = Path(__file__).resolve().parents[1]
    alembic_cfg = Config(str(repo_root / "alembic.ini"))
    alembic_cfg.set_main_option("script_location", str(repo_root / "migrations"))
    alembic_cfg.set_main_option("sqlalchemy.url", test_db_url)

    command.downgrade(alembic_cfg, "base")
    command.upgrade(alembic_cfg, "head")

    engine = create_engine(test_db_url)
    try:
        inspector = inspect(engine)
        for schema_name, expected_tables in EXPECTED_SCHEMA_TABLES.items():
            actual_tables = set(inspector.get_table_names(schema=schema_name))
            assert actual_tables == expected_tables

        chunk_indexes = {
            idx["name"] for idx in inspector.get_indexes("document_chunks", schema="clearledger")
        }
        assert {
            "ix_document_chunks_embedding_hnsw",
            "ix_document_chunks_tsv_gin",
            "ix_document_chunks_content_trgm",
        }.issubset(chunk_indexes)

        # Verify pgvector(1024), generated tsvector, and pg_trgm queries work end-to-end
        vec = [0.0] * EMBEDDING_DIM
        vec[0] = 1.0
        with Session(engine) as session:
            doc = PolicyDocument(
                doc_id=uuid4(),
                doc_type="rate_card",
                title="Acme Rate Card v2",
                version="2.0",
                effective_from=date(2026, 7, 1),
                effective_to=None,
                s3_key="policies/acme-v2.pdf",
            )
            chunk = DocumentChunk(
                chunk_id=uuid4(),
                doc_id=doc.doc_id,
                chunk_index=0,
                section_ref="Section 4.2(b)",
                content="SKU-9482-B contracted unit rate is 115.00 USD under Net 30 terms.",
                embedding=vec,
                embedding_model="voyage-finance-2",
                metadata_json={"currency": "USD"},
            )
            session.add_all([doc, chunk])
            session.commit()

            row = session.execute(
                text(
                    "SELECT section_ref, (embedding <=> CAST(:q AS vector)) AS dist, "
                    "similarity(content, 'SKU-9482-B') AS trgm_sim "
                    "FROM clearledger.document_chunks "
                    "WHERE tsv @@ plainto_tsquery('english', 'SKU-9482-B contracted')"
                ),
                {"q": str(vec)},
            ).one()
            assert row.section_ref == "Section 4.2(b)"
            assert float(row.dist) == pytest.approx(0.0, abs=1e-6)
            assert float(row.trgm_sim) > 0.0

        # Verify DB-enforced Segregation of Duties constraint rejects self-approval
        with Session(engine) as session:
            session.add(
                JournalEntry(
                    je_id=uuid4(),
                    entity_code="US-HQ",
                    period_code="2026-10",
                    description="Invalid self-approval",
                    status="posted",
                    created_by="alex.clerk",
                    approved_by="alex.clerk",
                )
            )
            with pytest.raises(IntegrityError):
                session.commit()
            session.rollback()

        # Verify DB-enforced one-sided JE line constraint rejects debit + credit > 0
        with Session(engine) as session:
            je = JournalEntry(
                je_id=uuid4(),
                entity_code="US-HQ",
                period_code="2026-10",
                description="Valid header",
                status="draft",
                created_by="alex.clerk",
            )
            session.add(je)
            session.flush()
            session.add(
                JournalEntryLine(
                    je_line_id=uuid4(),
                    je_id=je.je_id,
                    line_number=1,
                    gl_account_code="5190",
                    debit=Decimal("10.0000"),
                    credit=Decimal("10.0000"),
                )
            )
            with pytest.raises(IntegrityError):
                session.commit()
            session.rollback()

        # Verify DB-enforced temporal effective window rejects effective_to < effective_from
        with Session(engine) as session:
            session.add(
                PolicyDocument(
                    doc_id=uuid4(),
                    doc_type="gaap_policy",
                    title="Invalid date window",
                    version="1.0",
                    effective_from=date(2026, 7, 1),
                    effective_to=date(2026, 6, 30),
                    s3_key="policies/bad.pdf",
                )
            )
            with pytest.raises(IntegrityError):
                session.commit()
            session.rollback()

        # Verify clean downgrade -> upgrade round-trip
        command.downgrade(alembic_cfg, "base")
        inspector_after_down = inspect(engine)
        for schema_name in EXPECTED_SCHEMA_TABLES:
            assert schema_name not in inspector_after_down.get_schema_names()

        command.upgrade(alembic_cfg, "head")
        inspector_after_reup = inspect(engine)
        for schema_name, expected_tables in EXPECTED_SCHEMA_TABLES.items():
            assert set(inspector_after_reup.get_table_names(schema=schema_name)) == expected_tables
    finally:
        engine.dispose()
