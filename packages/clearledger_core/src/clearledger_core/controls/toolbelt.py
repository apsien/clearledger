"""Verified Python Decimal accounting toolbelt (the LLM never performs arithmetic)."""

from __future__ import annotations

from datetime import date
from decimal import ROUND_HALF_UP, Decimal
from uuid import UUID

from pydantic import BaseModel, ConfigDict

from clearledger_core.db.schemas import JournalEntryDraft, JournalEntryLineDraft

QUANT_MONEY = Decimal("0.0001")
QUANT_PCT = Decimal("0.000001")
ZERO = Decimal("0.0000")


def q_money(value: Decimal) -> Decimal:
    """Quantize a monetary Decimal to 4 decimal places using ROUND_HALF_UP."""
    return value.quantize(QUANT_MONEY, rounding=ROUND_HALF_UP)


class LineVarianceResult(BaseModel):
    """Exact Decimal price and quantity variance breakdown for an invoice line vs. PO line."""

    model_config = ConfigDict(frozen=True)

    sku: str
    po_unit_price: Decimal
    invoice_unit_price: Decimal
    po_qty: Decimal
    invoice_qty: Decimal
    po_line_total: Decimal
    invoice_line_total: Decimal
    price_variance: Decimal
    quantity_variance: Decimal
    total_variance: Decimal
    variance_pct: Decimal


def compute_line_variance(
    *,
    sku: str,
    po_unit_price: Decimal,
    invoice_unit_price: Decimal,
    po_qty: Decimal,
    invoice_qty: Decimal,
) -> LineVarianceResult:
    """Compute exact Decimal price, quantity, and percentage variance against a PO line."""
    po_total = q_money(po_unit_price * po_qty)
    inv_total = q_money(invoice_unit_price * invoice_qty)
    price_var = q_money((invoice_unit_price - po_unit_price) * invoice_qty)
    qty_var = q_money((invoice_qty - po_qty) * po_unit_price)
    total_var = q_money(inv_total - po_total)
    if po_total > ZERO:
        var_pct = (abs(total_var) / po_total).quantize(QUANT_PCT, rounding=ROUND_HALF_UP)
    else:
        var_pct = Decimal("1.000000") if total_var != ZERO else Decimal("0.000000")

    return LineVarianceResult(
        sku=sku,
        po_unit_price=q_money(po_unit_price),
        invoice_unit_price=q_money(invoice_unit_price),
        po_qty=q_money(po_qty),
        invoice_qty=q_money(invoice_qty),
        po_line_total=po_total,
        invoice_line_total=inv_total,
        price_variance=price_var,
        quantity_variance=qty_var,
        total_variance=total_var,
        variance_pct=var_pct,
    )


class FxConversionResult(BaseModel):
    """Exact Decimal FX currency conversion output."""

    model_config = ConfigDict(frozen=True)

    source_amount: Decimal
    source_currency: str
    target_currency: str
    fx_rate: Decimal
    converted_amount: Decimal


def convert_fx(
    *,
    amount: Decimal,
    from_currency: str,
    to_currency: str,
    fx_rate: Decimal,
) -> FxConversionResult:
    """Convert a monetary amount using an authoritative Decimal FX rate."""
    if fx_rate <= ZERO:
        raise ValueError("FX rate must be strictly positive.")
    converted = q_money(amount * fx_rate)
    return FxConversionResult(
        source_amount=q_money(amount),
        source_currency=from_currency.upper(),
        target_currency=to_currency.upper(),
        fx_rate=fx_rate,
        converted_amount=converted,
    )


class FxTimingGainLossResult(BaseModel):
    """Realized FX gain/loss between AP invoice booking date and bank settlement date."""

    model_config = ConfigDict(frozen=True)

    foreign_amount: Decimal
    foreign_currency: str
    functional_currency: str
    booking_rate: Decimal
    settlement_rate: Decimal
    booked_functional_amount: Decimal
    settled_functional_amount: Decimal
    fx_delta: Decimal
    is_fx_loss: bool


def compute_fx_timing_gain_loss(
    *,
    foreign_amount: Decimal,
    foreign_currency: str,
    functional_currency: str,
    booking_rate: Decimal,
    settlement_rate: Decimal,
) -> FxTimingGainLossResult:
    """Calculate realized AP FX gain/loss (settled - booked) for GL 7100."""
    if booking_rate <= ZERO or settlement_rate <= ZERO:
        raise ValueError("Booking and settlement FX rates must be strictly positive.")
    booked = q_money(foreign_amount * booking_rate)
    settled = q_money(foreign_amount * settlement_rate)
    delta = q_money(settled - booked)
    return FxTimingGainLossResult(
        foreign_amount=q_money(foreign_amount),
        foreign_currency=foreign_currency.upper(),
        functional_currency=functional_currency.upper(),
        booking_rate=booking_rate,
        settlement_rate=settlement_rate,
        booked_functional_amount=booked,
        settled_functional_amount=settled,
        fx_delta=delta,
        is_fx_loss=(delta > ZERO),
    )


class PartialReceiptResult(BaseModel):
    """Cumulative warehouse receipt verification for partial/multi-GR deliveries."""

    model_config = ConfigDict(frozen=True)

    sku: str
    qty_ordered: Decimal
    cumulative_qty_received: Decimal
    qty_billed: Decimal
    overbilled_qty: Decimal
    unit_price: Decimal
    approved_payable_amount: Decimal
    disputed_amount: Decimal
    is_overbilled: bool


def check_partial_receipts(
    *,
    sku: str,
    qty_ordered: Decimal,
    gr_quantities: list[Decimal],
    qty_billed: Decimal,
    unit_price: Decimal,
) -> PartialReceiptResult:
    """Sum cumulative Goods Receipts and split billed amount into received vs. overbilled."""
    cumulative = q_money(sum(gr_quantities, ZERO))
    overbilled = q_money(max(ZERO, qty_billed - cumulative))
    approved_qty = q_money(min(qty_billed, cumulative))
    return PartialReceiptResult(
        sku=sku,
        qty_ordered=q_money(qty_ordered),
        cumulative_qty_received=cumulative,
        qty_billed=q_money(qty_billed),
        overbilled_qty=overbilled,
        unit_price=q_money(unit_price),
        approved_payable_amount=q_money(approved_qty * unit_price),
        disputed_amount=q_money(overbilled * unit_price),
        is_overbilled=(overbilled > ZERO),
    )


class EarlyPayDiscountResult(BaseModel):
    """Verification of 2/10 Net 30 (or custom) early-payment discount settlement."""

    model_config = ConfigDict(frozen=True)

    invoice_total: Decimal
    settled_amount: Decimal
    days_to_settle: int
    discount_window_days: int
    discount_rate: Decimal
    expected_discount: Decimal
    expected_net_payment: Decimal
    actual_shortfall: Decimal
    is_valid_early_pay_discount: bool


def compute_early_pay_discount(
    *,
    invoice_date: date,
    settlement_date: date,
    invoice_total: Decimal,
    settled_amount: Decimal,
    discount_rate: Decimal = Decimal("0.02"),
    discount_window_days: int = 10,
    tolerance: Decimal = Decimal("0.0100"),
) -> EarlyPayDiscountResult:
    """Validate whether a bank short-payment matches contracted early-pay terms (GL 4910)."""
    days = (settlement_date - invoice_date).days
    expected_discount = q_money(invoice_total * discount_rate)
    expected_net = q_money(invoice_total - expected_discount)
    actual_shortfall = q_money(invoice_total - settled_amount)
    within_window = 0 <= days <= discount_window_days
    matches_amount = abs(settled_amount - expected_net) <= tolerance
    return EarlyPayDiscountResult(
        invoice_total=q_money(invoice_total),
        settled_amount=q_money(settled_amount),
        days_to_settle=days,
        discount_window_days=discount_window_days,
        discount_rate=discount_rate,
        expected_discount=expected_discount,
        expected_net_payment=expected_net,
        actual_shortfall=actual_shortfall,
        is_valid_early_pay_discount=(within_window and matches_amount),
    )


class CreditMemoOffsetResult(BaseModel):
    """Exact net-settlement reconciliation when open vendor credit memos offset an invoice."""

    model_config = ConfigDict(frozen=True)

    invoice_total: Decimal
    credit_memo_total: Decimal
    net_payable: Decimal
    bank_settled_amount: Decimal
    residual_variance: Decimal
    is_exact_match: bool


def compute_credit_memo_offset(
    *,
    invoice_total: Decimal,
    credit_memo_amounts: list[Decimal],
    bank_settled_amount: Decimal,
    tolerance: Decimal = Decimal("0.0100"),
) -> CreditMemoOffsetResult:
    """Verify invoice total less open credit memos equals bank settlement amount."""
    cm_total = q_money(sum(credit_memo_amounts, ZERO))
    net_payable = q_money(invoice_total - cm_total)
    residual = q_money(bank_settled_amount - net_payable)
    return CreditMemoOffsetResult(
        invoice_total=q_money(invoice_total),
        credit_memo_total=cm_total,
        net_payable=net_payable,
        bank_settled_amount=q_money(bank_settled_amount),
        residual_variance=residual,
        is_exact_match=(abs(residual) <= tolerance),
    )


class LumpSumAllocationResult(BaseModel):
    """Multi-invoice + credit memo allocation check against a single lump-sum bank wire."""

    model_config = ConfigDict(frozen=True)

    wire_amount: Decimal
    gross_invoices_total: Decimal
    credit_memos_total: Decimal
    net_allocated_total: Decimal
    residual_amount: Decimal
    is_balanced: bool


def reconcile_lump_sum_remittance(
    *,
    wire_amount: Decimal,
    invoice_amounts: list[Decimal],
    credit_memo_amounts: list[Decimal] | None = None,
    tolerance: Decimal = Decimal("0.0100"),
) -> LumpSumAllocationResult:
    """Verify extracted remittance invoices minus credit memos equal the lump-sum wire."""
    gross = q_money(sum(invoice_amounts, ZERO))
    credits = q_money(sum(credit_memo_amounts or [], ZERO))
    net_allocated = q_money(gross - credits)
    residual = q_money(wire_amount - net_allocated)
    return LumpSumAllocationResult(
        wire_amount=q_money(wire_amount),
        gross_invoices_total=gross,
        credit_memos_total=credits,
        net_allocated_total=net_allocated,
        residual_amount=residual,
        is_balanced=(abs(residual) <= tolerance),
    )


def build_balanced_je(
    *,
    entity_code: str,
    period_code: str,
    description: str,
    created_by: str,
    debit_account: str,
    credit_account: str,
    amount: Decimal,
    memo: str = "",
    exception_id: UUID | None = None,
    approved_by: str | None = None,
) -> JournalEntryDraft:
    """Construct a guaranteed-balanced 2-line adjusting journal entry draft."""
    amt = q_money(amount)
    if amt <= ZERO:
        raise ValueError("Journal entry amount must be strictly positive.")
    return JournalEntryDraft(
        entity_code=entity_code,
        period_code=period_code,
        description=description,
        created_by=created_by,
        approved_by=approved_by,
        exception_id=exception_id,
        lines=[
            JournalEntryLineDraft(
                line_number=1,
                gl_account_code=debit_account,
                debit=amt,
                credit=ZERO,
                memo=memo or description[:255],
            ),
            JournalEntryLineDraft(
                line_number=2,
                gl_account_code=credit_account,
                debit=ZERO,
                credit=amt,
                memo=memo or description[:255],
            ),
        ],
    )


def build_multi_line_je(
    *,
    entity_code: str,
    period_code: str,
    description: str,
    created_by: str,
    lines: list[JournalEntryLineDraft],
    exception_id: UUID | None = None,
    approved_by: str | None = None,
) -> JournalEntryDraft:
    """Construct and validate a multi-line balanced adjusting journal entry draft."""
    return JournalEntryDraft(
        entity_code=entity_code,
        period_code=period_code,
        description=description,
        created_by=created_by,
        approved_by=approved_by,
        exception_id=exception_id,
        lines=lines,
    )
