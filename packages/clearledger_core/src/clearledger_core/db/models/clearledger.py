"""ClearLedger-owned application, temporal RAG, controls, shadow, and SOX audit schema."""

from datetime import date, datetime
from decimal import Decimal
from typing import Any
from uuid import UUID, uuid4

from pgvector.sqlalchemy import Vector
from sqlalchemy import (
    Boolean,
    CheckConstraint,
    Computed,
    Date,
    DateTime,
    ForeignKey,
    Index,
    Integer,
    String,
    Text,
    UniqueConstraint,
    func,
)
from sqlalchemy.dialects.postgresql import JSONB, TSVECTOR
from sqlalchemy.dialects.postgresql import UUID as PG_UUID
from sqlalchemy.orm import Mapped, mapped_column, relationship

from clearledger_core.db.base import (
    COST_USD_TYPE,
    EMBEDDING_DIM,
    MONEY_TYPE,
    Base,
    TimestampMixin,
)

CLEARLEDGER_SCHEMA = "clearledger"


class PolicyDocument(TimestampMixin, Base):
    """Versioned vendor MSA, rate card, or corporate finance policy with effective dates."""

    __tablename__ = "policy_documents"
    __table_args__ = (
        CheckConstraint(
            "doc_type IN ('vendor_msa', 'rate_card', 'gaap_policy', 'approval_policy')",
            name="policy_doc_type_valid",
        ),
        CheckConstraint(
            "effective_to IS NULL OR effective_to >= effective_from",
            name="policy_effective_window_valid",
        ),
        {"schema": CLEARLEDGER_SCHEMA},
    )

    doc_id: Mapped[UUID] = mapped_column(PG_UUID(as_uuid=True), primary_key=True, default=uuid4)
    doc_type: Mapped[str] = mapped_column(String(32), nullable=False, index=True)
    vendor_id: Mapped[UUID | None] = mapped_column(PG_UUID(as_uuid=True), nullable=True, index=True)
    entity_code: Mapped[str | None] = mapped_column(String(32), nullable=True, index=True)
    title: Mapped[str] = mapped_column(String(255), nullable=False)
    version: Mapped[str] = mapped_column(String(32), nullable=False)
    effective_from: Mapped[date] = mapped_column(Date, nullable=False, index=True)
    effective_to: Mapped[date | None] = mapped_column(Date, nullable=True, index=True)
    s3_key: Mapped[str] = mapped_column(String(512), nullable=False)
    is_active: Mapped[bool] = mapped_column(Boolean, nullable=False, default=True)

    chunks: Mapped[list["DocumentChunk"]] = relationship(
        back_populates="document",
        cascade="all, delete-orphan",
    )


class DocumentChunk(Base):
    """Indexed contract/policy chunk for hybrid pgvector + tsvector + pg_trgm retrieval."""

    __tablename__ = "document_chunks"
    __table_args__ = (
        UniqueConstraint("doc_id", "chunk_index"),
        Index(
            "ix_document_chunks_embedding_hnsw",
            "embedding",
            postgresql_using="hnsw",
            postgresql_ops={"embedding": "vector_cosine_ops"},
        ),
        Index("ix_document_chunks_tsv_gin", "tsv", postgresql_using="gin"),
        Index(
            "ix_document_chunks_content_trgm",
            "content",
            postgresql_using="gin",
            postgresql_ops={"content": "gin_trgm_ops"},
        ),
        {"schema": CLEARLEDGER_SCHEMA},
    )

    chunk_id: Mapped[UUID] = mapped_column(PG_UUID(as_uuid=True), primary_key=True, default=uuid4)
    doc_id: Mapped[UUID] = mapped_column(
        PG_UUID(as_uuid=True),
        ForeignKey(f"{CLEARLEDGER_SCHEMA}.policy_documents.doc_id", ondelete="CASCADE"),
        nullable=False,
        index=True,
    )
    chunk_index: Mapped[int] = mapped_column(Integer, nullable=False)
    section_ref: Mapped[str] = mapped_column(String(128), nullable=False)
    content: Mapped[str] = mapped_column(Text, nullable=False)
    tsv: Mapped[str] = mapped_column(
        TSVECTOR,
        Computed("to_tsvector('english', content)", persisted=True),
        nullable=False,
    )
    embedding: Mapped[list[float] | None] = mapped_column(Vector(EMBEDDING_DIM), nullable=True)
    embedding_model: Mapped[str | None] = mapped_column(String(64), nullable=True)
    metadata_json: Mapped[dict[str, Any]] = mapped_column(JSONB, nullable=False, default=dict)

    document: Mapped[PolicyDocument] = relationship(back_populates="chunks")


class ReconciliationRun(Base):
    """Batch reconciliation execution record."""

    __tablename__ = "reconciliation_runs"
    __table_args__ = (
        CheckConstraint("run_mode IN ('live', 'shadow')", name="run_mode_valid"),
        CheckConstraint("status IN ('running', 'completed', 'failed')", name="run_status_valid"),
        {"schema": CLEARLEDGER_SCHEMA},
    )

    run_id: Mapped[UUID] = mapped_column(PG_UUID(as_uuid=True), primary_key=True, default=uuid4)
    entity_code: Mapped[str] = mapped_column(String(32), nullable=False, index=True)
    run_mode: Mapped[str] = mapped_column(String(16), nullable=False, default="live")
    graph_version: Mapped[str] = mapped_column(String(64), nullable=False)
    status: Mapped[str] = mapped_column(String(24), nullable=False, default="running")
    started_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True),
        nullable=False,
        server_default=func.now(),
    )
    completed_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    stats_json: Mapped[dict[str, Any]] = mapped_column(JSONB, nullable=False, default=dict)


class ReconciliationException(TimestampMixin, Base):
    """Exception item routed to investigation, controls verification, and HITL."""

    __tablename__ = "reconciliation_exceptions"
    __table_args__ = (
        CheckConstraint(
            "status IN ("
            "'open', 'investigating', 'pending_approval', "
            "'resolved', 'disputed', 'rejected', 'escalated'"
            ")",
            name="exception_status_valid",
        ),
        CheckConstraint(
            "rollout_mode IN ('shadow', 'hitl_copilot', 'auto_post')",
            name="exception_rollout_mode_valid",
        ),
        {"schema": CLEARLEDGER_SCHEMA},
    )

    exception_id: Mapped[UUID] = mapped_column(
        PG_UUID(as_uuid=True), primary_key=True, default=uuid4
    )
    run_id: Mapped[UUID | None] = mapped_column(
        PG_UUID(as_uuid=True),
        ForeignKey(f"{CLEARLEDGER_SCHEMA}.reconciliation_runs.run_id", ondelete="SET NULL"),
        nullable=True,
        index=True,
    )
    entity_code: Mapped[str] = mapped_column(String(32), nullable=False, index=True)
    invoice_id: Mapped[UUID | None] = mapped_column(
        PG_UUID(as_uuid=True), nullable=True, index=True
    )
    bank_tx_id: Mapped[UUID | None] = mapped_column(
        PG_UUID(as_uuid=True), nullable=True, index=True
    )
    exception_type: Mapped[str] = mapped_column(String(64), nullable=False, index=True)
    variance_amount: Mapped[Decimal] = mapped_column(MONEY_TYPE, nullable=False)
    currency_code: Mapped[str] = mapped_column(String(3), nullable=False)
    status: Mapped[str] = mapped_column(String(32), nullable=False, default="open", index=True)
    rollout_mode: Mapped[str] = mapped_column(String(24), nullable=False, default="hitl_copilot")
    langgraph_thread_id: Mapped[str | None] = mapped_column(String(128), nullable=True, unique=True)
    resolution_json: Mapped[dict[str, Any]] = mapped_column(JSONB, nullable=False, default=dict)


class JournalEntry(TimestampMixin, Base):
    """Adjusting journal entry with database-enforced Segregation of Duties."""

    __tablename__ = "journal_entries"
    __table_args__ = (
        CheckConstraint(
            "status IN ('draft', 'pending_approval', 'posted', 'rejected')",
            name="je_status_valid",
        ),
        CheckConstraint(
            "approved_by IS NULL OR approved_by <> created_by",
            name="je_segregation_of_duties",
        ),
        {"schema": CLEARLEDGER_SCHEMA},
    )

    je_id: Mapped[UUID] = mapped_column(PG_UUID(as_uuid=True), primary_key=True, default=uuid4)
    exception_id: Mapped[UUID | None] = mapped_column(
        PG_UUID(as_uuid=True),
        ForeignKey(
            f"{CLEARLEDGER_SCHEMA}.reconciliation_exceptions.exception_id",
            ondelete="SET NULL",
        ),
        nullable=True,
        index=True,
    )
    entity_code: Mapped[str] = mapped_column(String(32), nullable=False, index=True)
    period_code: Mapped[str] = mapped_column(String(16), nullable=False)
    description: Mapped[str] = mapped_column(String(500), nullable=False)
    status: Mapped[str] = mapped_column(String(24), nullable=False, default="draft", index=True)
    created_by: Mapped[str] = mapped_column(String(128), nullable=False)
    approved_by: Mapped[str | None] = mapped_column(String(128), nullable=True)
    posted_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)

    lines: Mapped[list["JournalEntryLine"]] = relationship(
        back_populates="journal_entry",
        cascade="all, delete-orphan",
    )


class JournalEntryLine(Base):
    """Single debit or credit line on a journal entry."""

    __tablename__ = "journal_entry_lines"
    __table_args__ = (
        UniqueConstraint("je_id", "line_number"),
        CheckConstraint(
            "debit >= 0 AND credit >= 0 "
            "AND NOT (debit > 0 AND credit > 0) "
            "AND (debit > 0 OR credit > 0)",
            name="je_line_one_sided_positive",
        ),
        {"schema": CLEARLEDGER_SCHEMA},
    )

    je_line_id: Mapped[UUID] = mapped_column(PG_UUID(as_uuid=True), primary_key=True, default=uuid4)
    je_id: Mapped[UUID] = mapped_column(
        PG_UUID(as_uuid=True),
        ForeignKey(f"{CLEARLEDGER_SCHEMA}.journal_entries.je_id", ondelete="CASCADE"),
        nullable=False,
        index=True,
    )
    line_number: Mapped[int] = mapped_column(Integer, nullable=False)
    gl_account_code: Mapped[str] = mapped_column(String(32), nullable=False)
    debit: Mapped[Decimal] = mapped_column(MONEY_TYPE, nullable=False, default=Decimal("0.0000"))
    credit: Mapped[Decimal] = mapped_column(MONEY_TYPE, nullable=False, default=Decimal("0.0000"))
    memo: Mapped[str] = mapped_column(String(255), nullable=False, default="")

    journal_entry: Mapped[JournalEntry] = relationship(back_populates="lines")


class DisputeMemo(TimestampMixin, Base):
    """Policy-cited vendor dispute memo drafted for over-billings or unauthorized charges."""

    __tablename__ = "dispute_memos"
    __table_args__ = (
        CheckConstraint(
            "status IN ('draft', 'approved', 'sent', 'resolved')",
            name="dispute_status_valid",
        ),
        {"schema": CLEARLEDGER_SCHEMA},
    )

    dispute_id: Mapped[UUID] = mapped_column(PG_UUID(as_uuid=True), primary_key=True, default=uuid4)
    exception_id: Mapped[UUID] = mapped_column(
        PG_UUID(as_uuid=True),
        ForeignKey(
            f"{CLEARLEDGER_SCHEMA}.reconciliation_exceptions.exception_id",
            ondelete="CASCADE",
        ),
        nullable=False,
        index=True,
    )
    vendor_id: Mapped[UUID] = mapped_column(PG_UUID(as_uuid=True), nullable=False, index=True)
    subject: Mapped[str] = mapped_column(String(255), nullable=False)
    body_markdown: Mapped[str] = mapped_column(Text, nullable=False)
    cited_clauses_json: Mapped[list[dict[str, Any]]] = mapped_column(
        JSONB, nullable=False, default=list
    )
    status: Mapped[str] = mapped_column(String(24), nullable=False, default="draft")


class AuditEvent(Base):
    """Append-only SOX audit trail event linked to S3 bundles and trace IDs."""

    __tablename__ = "audit_events"
    __table_args__ = ({"schema": CLEARLEDGER_SCHEMA},)

    event_id: Mapped[UUID] = mapped_column(PG_UUID(as_uuid=True), primary_key=True, default=uuid4)
    exception_id: Mapped[UUID | None] = mapped_column(
        PG_UUID(as_uuid=True),
        ForeignKey(
            f"{CLEARLEDGER_SCHEMA}.reconciliation_exceptions.exception_id",
            ondelete="SET NULL",
        ),
        nullable=True,
        index=True,
    )
    entity_code: Mapped[str] = mapped_column(String(32), nullable=False, index=True)
    actor_id: Mapped[str] = mapped_column(String(128), nullable=False)
    actor_role: Mapped[str] = mapped_column(String(32), nullable=False)
    action: Mapped[str] = mapped_column(String(64), nullable=False, index=True)
    evidence_hash: Mapped[str] = mapped_column(String(128), nullable=False)
    s3_bundle_key: Mapped[str | None] = mapped_column(String(512), nullable=True)
    langsmith_trace_id: Mapped[str | None] = mapped_column(String(128), nullable=True)
    payload_json: Mapped[dict[str, Any]] = mapped_column(JSONB, nullable=False, default=dict)
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True),
        nullable=False,
        server_default=func.now(),
        index=True,
    )


class ShadowComparison(Base):
    """Structured parity, dollar-leakage, cost, and latency comparison for shadow mode."""

    __tablename__ = "shadow_comparisons"
    __table_args__ = (
        CheckConstraint("dollar_leakage >= 0", name="shadow_leakage_non_negative"),
        CheckConstraint("champion_latency_ms >= 0", name="shadow_champ_latency_non_negative"),
        CheckConstraint("challenger_latency_ms >= 0", name="shadow_chall_latency_non_negative"),
        {"schema": CLEARLEDGER_SCHEMA},
    )

    comparison_id: Mapped[UUID] = mapped_column(
        PG_UUID(as_uuid=True), primary_key=True, default=uuid4
    )
    exception_id: Mapped[UUID] = mapped_column(
        PG_UUID(as_uuid=True),
        ForeignKey(
            f"{CLEARLEDGER_SCHEMA}.reconciliation_exceptions.exception_id",
            ondelete="CASCADE",
        ),
        nullable=False,
        index=True,
    )
    champion_version: Mapped[str] = mapped_column(String(64), nullable=False)
    challenger_version: Mapped[str] = mapped_column(String(64), nullable=False)
    champion_decision: Mapped[str] = mapped_column(String(48), nullable=False)
    challenger_decision: Mapped[str] = mapped_column(String(48), nullable=False)
    decision_match: Mapped[bool] = mapped_column(Boolean, nullable=False)
    gl_exact_match: Mapped[bool] = mapped_column(Boolean, nullable=False)
    dollar_leakage: Mapped[Decimal] = mapped_column(
        MONEY_TYPE, nullable=False, default=Decimal("0.0000")
    )
    champion_cost_usd: Mapped[Decimal] = mapped_column(
        COST_USD_TYPE, nullable=False, default=Decimal("0.000000")
    )
    challenger_cost_usd: Mapped[Decimal] = mapped_column(
        COST_USD_TYPE, nullable=False, default=Decimal("0.000000")
    )
    champion_latency_ms: Mapped[int] = mapped_column(Integer, nullable=False)
    challenger_latency_ms: Mapped[int] = mapped_column(Integer, nullable=False)
    details_json: Mapped[dict[str, Any]] = mapped_column(JSONB, nullable=False, default=dict)
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True),
        nullable=False,
        server_default=func.now(),
        index=True,
    )
