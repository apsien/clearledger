"""Stand-in AP/AR Subledger schema (NetSuite-style): GL, fiscal periods, FX, invoices."""

from datetime import date
from decimal import Decimal
from uuid import UUID, uuid4

from sqlalchemy import (
    Boolean,
    CheckConstraint,
    Date,
    ForeignKey,
    Integer,
    String,
    UniqueConstraint,
)
from sqlalchemy.dialects.postgresql import UUID as PG_UUID
from sqlalchemy.orm import Mapped, mapped_column, relationship

from clearledger_core.db.base import FX_RATE_TYPE, MONEY_TYPE, QUANTITY_TYPE, Base, TimestampMixin

SUBLEDGER_SCHEMA = "subledger"


class GLAccount(Base):
    """General Ledger chart of accounts entry."""

    __tablename__ = "gl_accounts"
    __table_args__ = (
        CheckConstraint(
            "account_type IN ('asset', 'liability', 'equity', 'revenue', 'expense')",
            name="gl_account_type_valid",
        ),
        {"schema": SUBLEDGER_SCHEMA},
    )

    account_code: Mapped[str] = mapped_column(String(32), primary_key=True)
    name: Mapped[str] = mapped_column(String(160), nullable=False)
    account_type: Mapped[str] = mapped_column(String(24), nullable=False)
    is_active: Mapped[bool] = mapped_column(Boolean, nullable=False, default=True)


class FiscalPeriod(Base):
    """Accounting fiscal period scoped to a legal entity."""

    __tablename__ = "fiscal_periods"
    __table_args__ = (
        UniqueConstraint("entity_code", "period_code"),
        CheckConstraint("end_date >= start_date", name="fiscal_period_dates_valid"),
        CheckConstraint("status IN ('open', 'closed')", name="fiscal_period_status_valid"),
        {"schema": SUBLEDGER_SCHEMA},
    )

    period_id: Mapped[UUID] = mapped_column(PG_UUID(as_uuid=True), primary_key=True, default=uuid4)
    entity_code: Mapped[str] = mapped_column(String(32), nullable=False, index=True)
    period_code: Mapped[str] = mapped_column(String(16), nullable=False)
    start_date: Mapped[date] = mapped_column(Date, nullable=False)
    end_date: Mapped[date] = mapped_column(Date, nullable=False)
    status: Mapped[str] = mapped_column(String(16), nullable=False, default="open")


class FxRate(Base):
    """Daily foreign-exchange conversion rate."""

    __tablename__ = "fx_rates"
    __table_args__ = (
        UniqueConstraint("rate_date", "from_currency", "to_currency"),
        CheckConstraint("rate > 0", name="fx_rate_positive"),
        {"schema": SUBLEDGER_SCHEMA},
    )

    fx_rate_id: Mapped[UUID] = mapped_column(PG_UUID(as_uuid=True), primary_key=True, default=uuid4)
    rate_date: Mapped[date] = mapped_column(Date, nullable=False, index=True)
    from_currency: Mapped[str] = mapped_column(String(3), nullable=False)
    to_currency: Mapped[str] = mapped_column(String(3), nullable=False)
    rate: Mapped[Decimal] = mapped_column(FX_RATE_TYPE, nullable=False)
    source: Mapped[str] = mapped_column(String(64), nullable=False, default="ECB")


class Invoice(TimestampMixin, Base):
    """Vendor invoice in the AP subledger."""

    __tablename__ = "invoices"
    __table_args__ = (
        UniqueConstraint("vendor_id", "invoice_number"),
        CheckConstraint("due_date >= invoice_date", name="invoice_due_gte_date"),
        CheckConstraint("total_amount >= 0", name="invoice_total_non_negative"),
        CheckConstraint(
            "status IN ('unmatched', 'reconciled', 'exception', 'disputed', 'paid', 'blocked')",
            name="invoice_status_valid",
        ),
        {"schema": SUBLEDGER_SCHEMA},
    )

    invoice_id: Mapped[UUID] = mapped_column(PG_UUID(as_uuid=True), primary_key=True, default=uuid4)
    invoice_number: Mapped[str] = mapped_column(String(64), nullable=False, index=True)
    entity_code: Mapped[str] = mapped_column(String(32), nullable=False, index=True)
    vendor_id: Mapped[UUID] = mapped_column(PG_UUID(as_uuid=True), nullable=False, index=True)
    po_number: Mapped[str | None] = mapped_column(String(48), nullable=True, index=True)
    invoice_date: Mapped[date] = mapped_column(Date, nullable=False, index=True)
    due_date: Mapped[date] = mapped_column(Date, nullable=False)
    subtotal: Mapped[Decimal] = mapped_column(MONEY_TYPE, nullable=False)
    tax: Mapped[Decimal] = mapped_column(MONEY_TYPE, nullable=False, default=Decimal("0.0000"))
    freight: Mapped[Decimal] = mapped_column(MONEY_TYPE, nullable=False, default=Decimal("0.0000"))
    total_amount: Mapped[Decimal] = mapped_column(MONEY_TYPE, nullable=False)
    currency_code: Mapped[str] = mapped_column(String(3), nullable=False)
    source_s3_key: Mapped[str | None] = mapped_column(String(512), nullable=True)
    status: Mapped[str] = mapped_column(String(24), nullable=False, default="unmatched")

    line_items: Mapped[list["InvoiceLineItem"]] = relationship(
        back_populates="invoice",
        cascade="all, delete-orphan",
    )


class InvoiceLineItem(Base):
    """Line item belonging to a vendor invoice."""

    __tablename__ = "invoice_line_items"
    __table_args__ = (
        UniqueConstraint("invoice_id", "line_number"),
        CheckConstraint("qty_billed > 0", name="invoice_qty_positive"),
        {"schema": SUBLEDGER_SCHEMA},
    )

    invoice_line_id: Mapped[UUID] = mapped_column(
        PG_UUID(as_uuid=True), primary_key=True, default=uuid4
    )
    invoice_id: Mapped[UUID] = mapped_column(
        PG_UUID(as_uuid=True),
        ForeignKey(f"{SUBLEDGER_SCHEMA}.invoices.invoice_id", ondelete="CASCADE"),
        nullable=False,
        index=True,
    )
    line_number: Mapped[int] = mapped_column(Integer, nullable=False)
    sku: Mapped[str] = mapped_column(String(64), nullable=False, index=True)
    description: Mapped[str] = mapped_column(String(255), nullable=False)
    qty_billed: Mapped[Decimal] = mapped_column(QUANTITY_TYPE, nullable=False)
    unit_price: Mapped[Decimal] = mapped_column(MONEY_TYPE, nullable=False)
    line_total: Mapped[Decimal] = mapped_column(MONEY_TYPE, nullable=False)
    gl_account_code: Mapped[str | None] = mapped_column(
        String(32),
        ForeignKey(f"{SUBLEDGER_SCHEMA}.gl_accounts.account_code", ondelete="RESTRICT"),
        nullable=True,
    )

    invoice: Mapped[Invoice] = relationship(back_populates="line_items")


class CreditMemo(TimestampMixin, Base):
    """Vendor credit memo available to offset open invoices."""

    __tablename__ = "credit_memos"
    __table_args__ = (
        CheckConstraint("amount > 0", name="credit_memo_amount_positive"),
        CheckConstraint("status IN ('open', 'applied', 'void')", name="credit_memo_status_valid"),
        {"schema": SUBLEDGER_SCHEMA},
    )

    credit_memo_id: Mapped[UUID] = mapped_column(
        PG_UUID(as_uuid=True), primary_key=True, default=uuid4
    )
    memo_number: Mapped[str] = mapped_column(String(64), nullable=False, unique=True)
    entity_code: Mapped[str] = mapped_column(String(32), nullable=False, index=True)
    vendor_id: Mapped[UUID] = mapped_column(PG_UUID(as_uuid=True), nullable=False, index=True)
    related_invoice_id: Mapped[UUID | None] = mapped_column(
        PG_UUID(as_uuid=True),
        ForeignKey(f"{SUBLEDGER_SCHEMA}.invoices.invoice_id", ondelete="SET NULL"),
        nullable=True,
    )
    amount: Mapped[Decimal] = mapped_column(MONEY_TYPE, nullable=False)
    currency_code: Mapped[str] = mapped_column(String(3), nullable=False)
    issue_date: Mapped[date] = mapped_column(Date, nullable=False)
    status: Mapped[str] = mapped_column(String(24), nullable=False, default="open")
