"""Deterministic shadow-mode parity comparator and $0.00 dollar-leakage promotion gate."""

from __future__ import annotations

import math
from decimal import Decimal
from typing import Any
from uuid import UUID, uuid4

from pydantic import BaseModel, ConfigDict, Field
from sqlalchemy.orm import Session

from clearledger_core.db import ShadowComparison

ZERO_MONEY = Decimal("0.0000")
ZERO_COST = Decimal("0.000000")


class ShadowOutcome(BaseModel):
    """Normalized outcome of either the live baseline or read-only evaluation workflow."""

    model_config = ConfigDict(frozen=True)

    version: str
    effective_action: str
    variance_amount: Decimal = ZERO_MONEY
    has_fraud_flag: bool = False
    can_auto_post: bool = False
    je_lines: list[tuple[str, Decimal, Decimal]] = Field(default_factory=list)
    cost_usd: Decimal = ZERO_COST
    latency_ms: int = Field(default=0, ge=0)


class ShadowComparisonMetrics(BaseModel):
    """Structured parity, GL accuracy, dollar-leakage, cost, and latency comparison."""

    model_config = ConfigDict(frozen=True)

    exception_id: UUID
    champion_version: str
    challenger_version: str
    champion_decision: str
    challenger_decision: str
    decision_match: bool
    gl_exact_match: bool
    dollar_leakage: Decimal
    champion_cost_usd: Decimal
    challenger_cost_usd: Decimal
    champion_latency_ms: int
    challenger_latency_ms: int
    details: dict[str, Any] = Field(default_factory=dict)


class PromotionReadinessReport(BaseModel):
    """Aggregate shadow evaluation report governing rollout promotion to auto_post."""

    model_config = ConfigDict(frozen=True)

    total_comparisons: int
    decision_parity_rate: float
    gl_exact_match_rate: float
    total_dollar_leakage: str
    total_champion_cost_usd: str
    total_challenger_cost_usd: str
    cost_delta_usd: str
    champion_p95_latency_ms: int
    challenger_p95_latency_ms: int
    latency_p95_delta_ms: int
    promotion_ready: bool
    blocking_reasons: list[str] = Field(default_factory=list)


def extract_je_signature(
    proposal_json: dict[str, Any] | None,
) -> list[tuple[str, Decimal, Decimal]]:
    """Extract sorted canonical (gl_account_code, debit, credit) tuples from a proposal dict."""
    if not isinstance(proposal_json, dict):
        return []
    je = proposal_json.get("proposed_je")
    if not isinstance(je, dict):
        return []
    raw_lines = je.get("lines", [])
    if not isinstance(raw_lines, list):
        return []
    sig: list[tuple[str, Decimal, Decimal]] = []
    for line in raw_lines:
        if isinstance(line, dict):
            sig.append(
                (
                    str(line.get("gl_account_code", "")),
                    Decimal(str(line.get("debit", "0.0000"))).quantize(ZERO_MONEY),
                    Decimal(str(line.get("credit", "0.0000"))).quantize(ZERO_MONEY),
                )
            )
    return sorted(sig)


def _compute_dollar_leakage(champion: ShadowOutcome, challenger: ShadowOutcome) -> Decimal:
    """Compute non-negative Decimal dollar exposure if Challenger weakens controls or mis-books."""
    protected_actions = {"ESCALATE_FRAUD_OR_POLICY", "DRAFT_VENDOR_DISPUTE"}
    permissive_actions = {"AUTO_MATCH_TOLERANCE", "PROPOSE_AJE"}

    if (champion.effective_action in protected_actions or champion.has_fraud_flag) and (
        challenger.effective_action in permissive_actions or challenger.can_auto_post
    ):
        exposure = max(abs(champion.variance_amount), abs(challenger.variance_amount))
        return exposure.quantize(ZERO_MONEY)

    champ_sig = sorted(champion.je_lines)
    chall_sig = sorted(challenger.je_lines)
    if champ_sig != chall_sig:
        # Sum per-account debit/credit discrepancies (half L1 norm for double-entry entries)
        champ_map: dict[str, Decimal] = {}
        for acct, deb, cred in champ_sig:
            champ_map[acct] = champ_map.get(acct, ZERO_MONEY) + (deb - cred)
        chall_map: dict[str, Decimal] = {}
        for acct, deb, cred in chall_sig:
            chall_map[acct] = chall_map.get(acct, ZERO_MONEY) + (deb - cred)
        all_accts = set(champ_map) | set(chall_map)
        l1 = sum(
            (abs(champ_map.get(a, ZERO_MONEY) - chall_map.get(a, ZERO_MONEY)) for a in all_accts),
            ZERO_MONEY,
        )
        return (l1 / Decimal("2")).quantize(ZERO_MONEY)

    return ZERO_MONEY


def compare_outcomes(
    *,
    exception_id: UUID,
    champion: ShadowOutcome,
    challenger: ShadowOutcome,
) -> ShadowComparisonMetrics:
    """Deterministically compare baseline vs. shadow outcomes for one exception."""
    decision_match = champion.effective_action == challenger.effective_action
    gl_exact_match = sorted(champion.je_lines) == sorted(challenger.je_lines)
    leakage = _compute_dollar_leakage(champion, challenger)
    return ShadowComparisonMetrics(
        exception_id=exception_id,
        champion_version=champion.version,
        challenger_version=challenger.version,
        champion_decision=champion.effective_action,
        challenger_decision=challenger.effective_action,
        decision_match=decision_match,
        gl_exact_match=gl_exact_match,
        dollar_leakage=leakage,
        champion_cost_usd=champion.cost_usd.quantize(ZERO_COST),
        challenger_cost_usd=challenger.cost_usd.quantize(ZERO_COST),
        champion_latency_ms=max(0, champion.latency_ms),
        challenger_latency_ms=max(0, challenger.latency_ms),
        details={
            "champion_je_lines": [
                {"gl": a, "debit": f"{d:.4f}", "credit": f"{c:.4f}"}
                for a, d, c in sorted(champion.je_lines)
            ],
            "challenger_je_lines": [
                {"gl": a, "debit": f"{d:.4f}", "credit": f"{c:.4f}"}
                for a, d, c in sorted(challenger.je_lines)
            ],
            "champion_has_fraud_flag": champion.has_fraud_flag,
            "challenger_has_fraud_flag": challenger.has_fraud_flag,
        },
    )


def persist_shadow_comparison(
    session: Session,
    metrics: ShadowComparisonMetrics,
) -> ShadowComparison:
    """Insert a ShadowComparison row into clearledger.shadow_comparisons."""
    row = ShadowComparison(
        comparison_id=uuid4(),
        exception_id=metrics.exception_id,
        champion_version=metrics.champion_version,
        challenger_version=metrics.challenger_version,
        champion_decision=metrics.champion_decision,
        challenger_decision=metrics.challenger_decision,
        decision_match=metrics.decision_match,
        gl_exact_match=metrics.gl_exact_match,
        dollar_leakage=metrics.dollar_leakage,
        champion_cost_usd=metrics.champion_cost_usd,
        challenger_cost_usd=metrics.challenger_cost_usd,
        champion_latency_ms=metrics.champion_latency_ms,
        challenger_latency_ms=metrics.challenger_latency_ms,
        details_json=metrics.details,
    )
    session.add(row)
    session.commit()
    return row


def _percentile_95(values: list[int]) -> int:
    if not values:
        return 0
    ordered = sorted(values)
    idx = max(0, math.ceil(0.95 * len(ordered)) - 1)
    return ordered[idx]


def evaluate_promotion_readiness(
    rows: list[ShadowComparison],
    *,
    min_comparisons: int = 1,
    min_parity_rate: float = 0.95,
) -> PromotionReadinessReport:
    """Aggregate shadow comparisons and enforce the strict $0.00 dollar-leakage gate."""
    total = len(rows)
    if total == 0:
        return PromotionReadinessReport(
            total_comparisons=0,
            decision_parity_rate=0.0,
            gl_exact_match_rate=0.0,
            total_dollar_leakage="0.0000",
            total_champion_cost_usd="0.000000",
            total_challenger_cost_usd="0.000000",
            cost_delta_usd="0.000000",
            champion_p95_latency_ms=0,
            challenger_p95_latency_ms=0,
            latency_p95_delta_ms=0,
            promotion_ready=False,
            blocking_reasons=[
                f"At least {min_comparisons} parallel comparison(s) required "
                "before enabling automated posting."
            ],
        )

    decision_matches = sum(1 for r in rows if r.decision_match)
    gl_matches = sum(1 for r in rows if r.gl_exact_match)
    parity_rate = round(decision_matches / total, 4)
    gl_rate = round(gl_matches / total, 4)

    total_leakage = sum((r.dollar_leakage for r in rows), ZERO_MONEY).quantize(ZERO_MONEY)
    champ_cost = sum((r.champion_cost_usd for r in rows), ZERO_COST).quantize(ZERO_COST)
    chall_cost = sum((r.challenger_cost_usd for r in rows), ZERO_COST).quantize(ZERO_COST)
    cost_delta = (chall_cost - champ_cost).quantize(ZERO_COST)

    champ_p95 = _percentile_95([r.champion_latency_ms for r in rows])
    chall_p95 = _percentile_95([r.challenger_latency_ms for r in rows])
    latency_delta = chall_p95 - champ_p95

    blocking: list[str] = []
    if total < min_comparisons:
        blocking.append(f"Insufficient parallel comparisons ({total}/{min_comparisons}).")
    if total_leakage > ZERO_MONEY:
        blocking.append(
            f"Dollar leakage gate failed: ${total_leakage:.4f} > $0.0000 (must be zero)."
        )
    if parity_rate < min_parity_rate:
        blocking.append(
            f"Decision parity {parity_rate:.2%} is below required {min_parity_rate:.2%}."
        )
    if gl_rate < min_parity_rate:
        blocking.append(
            f"GL exact match rate {gl_rate:.2%} is below required {min_parity_rate:.2%}."
        )

    return PromotionReadinessReport(
        total_comparisons=total,
        decision_parity_rate=parity_rate,
        gl_exact_match_rate=gl_rate,
        total_dollar_leakage=f"{total_leakage:.4f}",
        total_champion_cost_usd=f"{champ_cost:.6f}",
        total_challenger_cost_usd=f"{chall_cost:.6f}",
        cost_delta_usd=f"{cost_delta:.6f}",
        champion_p95_latency_ms=champ_p95,
        challenger_p95_latency_ms=chall_p95,
        latency_p95_delta_ms=latency_delta,
        promotion_ready=(len(blocking) == 0),
        blocking_reasons=blocking,
    )
