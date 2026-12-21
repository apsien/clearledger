"""Stand-in Bank & Remittance Feed schema."""

from datetime import date
from decimal import Decimal
from uuid import UUID, uuid4

from sqlalchemy import CheckConstraint, Date, String, Text
from sqlalchemy.dialects.postgresql import UUID as PG_UUID
from sqlalchemy.orm import Mapped, mapped_column

from clearledger_core.db.base import MONEY_TYPE, Base, TimestampMixin

BANK_SCHEMA = "bank"


class BankTransaction(TimestampMixin, Base):
    """Bank settlement row with optional S3 pointer to unstructured remittance advice."""

    __tablename__ = "bank_transactions"
    __table_args__ = (
        CheckConstraint(
            "matched_status IN ('unmatched', 'matched', 'exception')",
            name="bank_tx_status_valid",
        ),
        {"schema": BANK_SCHEMA},
    )

    bank_tx_id: Mapped[UUID] = mapped_column(PG_UUID(as_uuid=True), primary_key=True, default=uuid4)
    external_ref: Mapped[str] = mapped_column(String(80), nullable=False, unique=True)
    entity_code: Mapped[str] = mapped_column(String(32), nullable=False, index=True)
    value_date: Mapped[date] = mapped_column(Date, nullable=False, index=True)
    amount: Mapped[Decimal] = mapped_column(MONEY_TYPE, nullable=False)
    currency_code: Mapped[str] = mapped_column(String(3), nullable=False)
    counterparty: Mapped[str] = mapped_column(String(200), nullable=False)
    raw_memo: Mapped[str] = mapped_column(Text, nullable=False, default="")
    remittance_s3_key: Mapped[str | None] = mapped_column(String(512), nullable=True)
    matched_status: Mapped[str] = mapped_column(String(24), nullable=False, default="unmatched")
