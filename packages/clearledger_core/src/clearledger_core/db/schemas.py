"""Pydantic v2 domain schemas with exact Decimal and accounting invariant validation."""

from datetime import date
from decimal import Decimal
from typing import Literal
from uuid import UUID

from pydantic import BaseModel, ConfigDict, Field, model_validator


class JournalEntryLineDraft(BaseModel):
    """Single validated debit or credit journal entry line."""

    model_config = ConfigDict(strict=False, extra="forbid")

    line_number: int = Field(ge=1)
    gl_account_code: str = Field(min_length=1, max_length=32)
    debit: Decimal = Field(default=Decimal("0.0000"), ge=Decimal("0"))
    credit: Decimal = Field(default=Decimal("0.0000"), ge=Decimal("0"))
    memo: str = Field(default="", max_length=255)

    @model_validator(mode="after")
    def _validate_one_sided(self) -> "JournalEntryLineDraft":
        if self.debit > 0 and self.credit > 0:
            raise ValueError("A journal entry line cannot have both debit and credit > 0.")
        if self.debit == 0 and self.credit == 0:
            raise ValueError("A journal entry line must have either debit > 0 or credit > 0.")
        return self


class JournalEntryDraft(BaseModel):
    """Balanced adjusting journal entry with Segregation of Duties validation."""

    model_config = ConfigDict(strict=False, extra="forbid")

    entity_code: str = Field(min_length=1, max_length=32)
    period_code: str = Field(min_length=1, max_length=16)
    description: str = Field(min_length=1, max_length=500)
    created_by: str = Field(min_length=1, max_length=128)
    approved_by: str | None = Field(default=None, max_length=128)
    exception_id: UUID | None = None
    lines: list[JournalEntryLineDraft] = Field(min_length=2)

    @model_validator(mode="after")
    def _validate_invariants(self) -> "JournalEntryDraft":
        total_debits = sum((line.debit for line in self.lines), Decimal("0"))
        total_credits = sum((line.credit for line in self.lines), Decimal("0"))
        if total_debits != total_credits:
            msg = (
                f"Journal entry is unbalanced: debits ({total_debits}) != credits ({total_credits})"
            )
            raise ValueError(msg)
        if self.approved_by is not None and self.approved_by == self.created_by:
            raise ValueError("Segregation of duties violation: approver cannot equal creator.")
        return self


class PolicyDocumentWindow(BaseModel):
    """Temporal validity metadata for a vendor MSA, rate card, or corporate policy."""

    model_config = ConfigDict(extra="forbid")

    doc_type: Literal["vendor_msa", "rate_card", "gaap_policy", "approval_policy"]
    title: str = Field(min_length=1, max_length=255)
    version: str = Field(min_length=1, max_length=32)
    effective_from: date
    effective_to: date | None = None
    vendor_id: UUID | None = None
    entity_code: str | None = Field(default=None, max_length=32)
    s3_key: str = Field(min_length=1, max_length=512)

    @model_validator(mode="after")
    def _validate_effective_window(self) -> "PolicyDocumentWindow":
        if self.effective_to is not None and self.effective_to < self.effective_from:
            raise ValueError("effective_to must be on or after effective_from.")
        return self

    def is_effective_on(self, tx_date: date) -> bool:
        """Return True if this document is valid on the given transaction date."""
        if tx_date < self.effective_from:
            return False
        return self.effective_to is None or tx_date <= self.effective_to
