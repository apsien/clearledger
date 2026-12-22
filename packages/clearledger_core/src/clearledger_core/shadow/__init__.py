"""Shadow-mode comparison and promotion readiness gate."""

from clearledger_core.shadow.comparator import (
    PromotionReadinessReport,
    ShadowComparisonMetrics,
    ShadowOutcome,
    compare_outcomes,
    evaluate_promotion_readiness,
    extract_je_signature,
    persist_shadow_comparison,
)

__all__ = [
    "PromotionReadinessReport",
    "ShadowComparisonMetrics",
    "ShadowOutcome",
    "compare_outcomes",
    "evaluate_promotion_readiness",
    "extract_je_signature",
    "persist_shadow_comparison",
]
