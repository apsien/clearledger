"""Stand-in Procurement ERP schema (SAP-style): entities, vendors, POs, goods receipts."""

from datetime import date, datetime
from decimal import Decimal
from uuid import UUID, uuid4

from sqlalchemy import (
    Boolean,
    CheckConstraint,
    Date,
    DateTime,
    ForeignKey,
    Integer,
    String,
    UniqueConstraint,
)
from sqlalchemy.dialects.postgresql import UUID as PG_UUID
from sqlalchemy.orm import Mapped, mapped_column, relationship

from clearledger_core.db.base import MONEY_TYPE, QUANTITY_TYPE, Base, TimestampMixin

PROCUREMENT_SCHEMA = "procurement"


class Entity(TimestampMixin, Base):
    """Legal entity (Company Code / Subsidiary) with currency and approval caps."""

    __tablename__ = "entities"
    __table_args__ = (
        CheckConstraint("materiality_auto_cap >= 0", name="materiality_auto_cap_non_negative"),
        CheckConstraint(
            "clerk_approval_cap >= materiality_auto_cap",
            name="clerk_cap_gte_auto_cap",
        ),
        {"schema": PROCUREMENT_SCHEMA},
    )

    entity_code: Mapped[str] = mapped_column(String(32), primary_key=True)
    name: Mapped[str] = mapped_column(String(160), nullable=False)
    base_currency: Mapped[str] = mapped_column(String(3), nullable=False)
    materiality_auto_cap: Mapped[Decimal] = mapped_column(MONEY_TYPE, nullable=False)
    clerk_approval_cap: Mapped[Decimal] = mapped_column(MONEY_TYPE, nullable=False)
    is_active: Mapped[bool] = mapped_column(Boolean, nullable=False, default=True)


class Vendor(TimestampMixin, Base):
    """Vendor master record including bank-account update timestamp for fraud controls."""

    __tablename__ = "vendors"
    __table_args__ = (
        CheckConstraint("status IN ('active', 'suspended')", name="vendor_status_valid"),
        {"schema": PROCUREMENT_SCHEMA},
    )

    vendor_id: Mapped[UUID] = mapped_column(PG_UUID(as_uuid=True), primary_key=True, default=uuid4)
    vendor_code: Mapped[str] = mapped_column(String(40), nullable=False, unique=True)
    name: Mapped[str] = mapped_column(String(200), nullable=False)
    payment_terms: Mapped[str] = mapped_column(String(64), nullable=False)
    bank_account_hash: Mapped[str] = mapped_column(String(128), nullable=False)
    bank_updated_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False)
    status: Mapped[str] = mapped_column(String(24), nullable=False, default="active")


class PurchaseOrder(TimestampMixin, Base):
    """Procurement purchase order header."""

    __tablename__ = "purchase_orders"
    __table_args__ = (
        CheckConstraint("total_amount >= 0", name="po_total_non_negative"),
        CheckConstraint(
            "status IN ('open', 'partially_received', 'received', 'closed', 'cancelled')",
            name="po_status_valid",
        ),
        {"schema": PROCUREMENT_SCHEMA},
    )

    po_id: Mapped[UUID] = mapped_column(PG_UUID(as_uuid=True), primary_key=True, default=uuid4)
    po_number: Mapped[str] = mapped_column(String(48), nullable=False, unique=True)
    entity_code: Mapped[str] = mapped_column(
        String(32),
        ForeignKey(f"{PROCUREMENT_SCHEMA}.entities.entity_code", ondelete="RESTRICT"),
        nullable=False,
        index=True,
    )
    vendor_id: Mapped[UUID] = mapped_column(
        PG_UUID(as_uuid=True),
        ForeignKey(f"{PROCUREMENT_SCHEMA}.vendors.vendor_id", ondelete="RESTRICT"),
        nullable=False,
        index=True,
    )
    currency_code: Mapped[str] = mapped_column(String(3), nullable=False)
    total_amount: Mapped[Decimal] = mapped_column(MONEY_TYPE, nullable=False)
    order_date: Mapped[date] = mapped_column(Date, nullable=False)
    status: Mapped[str] = mapped_column(String(32), nullable=False, default="open")

    line_items: Mapped[list["PurchaseOrderLineItem"]] = relationship(
        back_populates="purchase_order",
        cascade="all, delete-orphan",
    )


class PurchaseOrderLineItem(Base):
    """Line item belonging to a purchase order."""

    __tablename__ = "po_line_items"
    __table_args__ = (
        UniqueConstraint("po_id", "line_number"),
        CheckConstraint("qty_ordered > 0", name="po_qty_positive"),
        CheckConstraint("unit_price >= 0", name="po_unit_price_non_negative"),
        CheckConstraint("line_total >= 0", name="po_line_total_non_negative"),
        {"schema": PROCUREMENT_SCHEMA},
    )

    po_line_id: Mapped[UUID] = mapped_column(PG_UUID(as_uuid=True), primary_key=True, default=uuid4)
    po_id: Mapped[UUID] = mapped_column(
        PG_UUID(as_uuid=True),
        ForeignKey(f"{PROCUREMENT_SCHEMA}.purchase_orders.po_id", ondelete="CASCADE"),
        nullable=False,
        index=True,
    )
    line_number: Mapped[int] = mapped_column(Integer, nullable=False)
    sku: Mapped[str] = mapped_column(String(64), nullable=False, index=True)
    description: Mapped[str] = mapped_column(String(255), nullable=False)
    qty_ordered: Mapped[Decimal] = mapped_column(QUANTITY_TYPE, nullable=False)
    unit_price: Mapped[Decimal] = mapped_column(MONEY_TYPE, nullable=False)
    line_total: Mapped[Decimal] = mapped_column(MONEY_TYPE, nullable=False)

    purchase_order: Mapped[PurchaseOrder] = relationship(back_populates="line_items")


class GoodsReceipt(TimestampMixin, Base):
    """Warehouse goods receipt linked to a purchase order."""

    __tablename__ = "goods_receipts"
    __table_args__ = ({"schema": PROCUREMENT_SCHEMA},)

    gr_id: Mapped[UUID] = mapped_column(PG_UUID(as_uuid=True), primary_key=True, default=uuid4)
    gr_number: Mapped[str] = mapped_column(String(48), nullable=False, unique=True)
    po_id: Mapped[UUID] = mapped_column(
        PG_UUID(as_uuid=True),
        ForeignKey(f"{PROCUREMENT_SCHEMA}.purchase_orders.po_id", ondelete="RESTRICT"),
        nullable=False,
        index=True,
    )
    entity_code: Mapped[str] = mapped_column(
        String(32),
        ForeignKey(f"{PROCUREMENT_SCHEMA}.entities.entity_code", ondelete="RESTRICT"),
        nullable=False,
        index=True,
    )
    received_date: Mapped[date] = mapped_column(Date, nullable=False)
    warehouse_code: Mapped[str] = mapped_column(String(32), nullable=False)

    line_items: Mapped[list["GoodsReceiptLineItem"]] = relationship(
        back_populates="goods_receipt",
        cascade="all, delete-orphan",
    )


class GoodsReceiptLineItem(Base):
    """Received quantity line item on a goods receipt."""

    __tablename__ = "gr_line_items"
    __table_args__ = (
        CheckConstraint("qty_received > 0", name="gr_qty_positive"),
        {"schema": PROCUREMENT_SCHEMA},
    )

    gr_line_id: Mapped[UUID] = mapped_column(PG_UUID(as_uuid=True), primary_key=True, default=uuid4)
    gr_id: Mapped[UUID] = mapped_column(
        PG_UUID(as_uuid=True),
        ForeignKey(f"{PROCUREMENT_SCHEMA}.goods_receipts.gr_id", ondelete="CASCADE"),
        nullable=False,
        index=True,
    )
    po_line_id: Mapped[UUID] = mapped_column(
        PG_UUID(as_uuid=True),
        ForeignKey(f"{PROCUREMENT_SCHEMA}.po_line_items.po_line_id", ondelete="RESTRICT"),
        nullable=False,
        index=True,
    )
    sku: Mapped[str] = mapped_column(String(64), nullable=False)
    qty_received: Mapped[Decimal] = mapped_column(QUANTITY_TYPE, nullable=False)

    goods_receipt: Mapped[GoodsReceipt] = relationship(back_populates="line_items")
