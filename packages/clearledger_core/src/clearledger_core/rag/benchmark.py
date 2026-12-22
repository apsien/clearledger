"""Retrieval quality and temporal-isolation ablation benchmark (tsvector vs RRF vs rerank)."""

from __future__ import annotations

from dataclasses import dataclass
from datetime import date
from typing import Literal
from uuid import UUID

from clearledger_core.rag.models import TemporalScopeFilter
from clearledger_core.rag.retriever import HybridTemporalRetriever


@dataclass(frozen=True)
class BenchmarkCase:
    """Labeled retrieval test query with expected sections and forbidden expired versions."""

    name: str
    query: str
    scope: TemporalScopeFilter
    expected_section_refs: tuple[str, ...]
    expected_version: str | None = None
    forbidden_versions: tuple[str, ...] = ()


@dataclass(frozen=True)
class BenchmarkMetrics:
    """Aggregated Recall@5, MRR, temporal-leakage count, and latency per retrieval mode."""

    mode: Literal["tsvector_only", "hybrid_rrf", "hybrid_rerank"]
    cases: int
    recall_at_5: float
    mrr: float
    temporal_leakage_count: int
    avg_latency_ms: float


def default_clearledger_benchmark_cases(
    vendors_by_code: dict[str, UUID],
) -> list[BenchmarkCase]:
    """Curated 8-case temporal + accounting policy retrieval benchmark on seeded docs."""
    return [
        BenchmarkCase(
            name="cloud_gpu_rate_h1_historical",
            query="SKU-CLD-GPU contracted unit rate node-hour",
            scope=TemporalScopeFilter(
                tx_date=date(2026, 4, 15),
                vendor_id=vendors_by_code.get("VEND-CLOUD"),
                entity_code="US-HQ",
            ),
            expected_section_refs=("Schedule A.1 (H1 2026)",),
            expected_version="1.0",
            forbidden_versions=("2.0",),
        ),
        BenchmarkCase(
            name="cloud_gpu_rate_h2_active",
            query="SKU-CLD-GPU contracted unit rate node-hour overcharge",
            scope=TemporalScopeFilter(
                tx_date=date(2026, 10, 15),
                vendor_id=vendors_by_code.get("VEND-CLOUD"),
                entity_code="US-HQ",
            ),
            expected_section_refs=("Schedule A.1 (H2 2026)",),
            expected_version="2.0",
            forbidden_versions=("1.0",),
        ),
        BenchmarkCase(
            name="freight_fuel_cap_h1_historical",
            query="fuel surcharge accessorial cap without PO amendment",
            scope=TemporalScopeFilter(
                tx_date=date(2026, 5, 20),
                vendor_id=vendors_by_code.get("VEND-FREIGHT"),
                entity_code="US-HQ",
            ),
            expected_section_refs=("Section 4.1 (H1 2026)",),
            expected_version="1.0",
            forbidden_versions=("2.0",),
        ),
        BenchmarkCase(
            name="freight_fuel_cap_h2_active",
            query="uncoded freight fuel surcharge cap GL 5240 NorthStar",
            scope=TemporalScopeFilter(
                tx_date=date(2026, 10, 15),
                vendor_id=vendors_by_code.get("VEND-FREIGHT"),
                entity_code="US-HQ",
            ),
            expected_section_refs=("Section 4.2(b) (H2 2026)",),
            expected_version="2.0",
            forbidden_versions=("1.0",),
        ),
        BenchmarkCase(
            name="early_pay_discount_gl_4910",
            query="2/10 Net 30 early payment discount GL 4910 Purchase Discounts Taken",
            scope=TemporalScopeFilter(tx_date=date(2026, 10, 17), entity_code="US-HQ"),
            expected_section_refs=("Section 3.3",),
        ),
        BenchmarkCase(
            name="fx_gain_loss_ecb_gl_7100",
            query="foreign exchange rate movement settlement date GL 7100 ECB",
            scope=TemporalScopeFilter(tx_date=date(2026, 10, 15), entity_code="EU-SUB"),
            expected_section_refs=("Section 3.4",),
        ),
        BenchmarkCase(
            name="vendor_bank_change_7day_fraud_hold",
            query="vendor bank_updated_at changed within 7 calendar days 168 hours fraud hold",
            scope=TemporalScopeFilter(tx_date=date(2026, 10, 20), entity_code="US-HQ"),
            expected_section_refs=("Section 5.3",),
        ),
        BenchmarkCase(
            name="eu_partial_delivery_cumulative_gr",
            query="partial deliveries multiple Goods Receipts cumulative received quantity",
            scope=TemporalScopeFilter(
                tx_date=date(2026, 10, 12),
                vendor_id=vendors_by_code.get("VEND-RAW-EU"),
                entity_code="EU-SUB",
            ),
            expected_section_refs=("Section 2.3",),
        ),
    ]


async def run_retrieval_benchmark(
    retriever: HybridTemporalRetriever,
    cases: list[BenchmarkCase],
    *,
    modes: tuple[Literal["tsvector_only", "hybrid_rrf", "hybrid_rerank"], ...] = (
        "tsvector_only",
        "hybrid_rrf",
        "hybrid_rerank",
    ),
    top_k: int = 5,
) -> list[BenchmarkMetrics]:
    """Compare Recall@5, MRR, temporal leakage, and latency across retrieval strategies."""
    results: list[BenchmarkMetrics] = []
    for mode in modes:
        hits = 0
        rr_sum = 0.0
        leakage = 0
        latencies: list[int] = []

        for case in cases:
            resp = await retriever.retrieve(
                query=case.query,
                scope=case.scope,
                top_k=top_k,
                mode=mode,
            )
            latencies.append(resp.latency_ms)

            # Check strict temporal isolation (zero forbidden/expired versions returned)
            for clause in resp.clauses:
                if clause.version in case.forbidden_versions:
                    leakage += 1

            first_hit_rank: int | None = None
            for idx, clause in enumerate(resp.clauses, start=1):
                section_match = clause.section_ref in case.expected_section_refs
                version_match = (
                    case.expected_version is None or clause.version == case.expected_version
                )
                if section_match and version_match:
                    first_hit_rank = idx
                    break

            if first_hit_rank is not None:
                hits += 1
                rr_sum += 1.0 / first_hit_rank

        total = max(1, len(cases))
        results.append(
            BenchmarkMetrics(
                mode=mode,
                cases=len(cases),
                recall_at_5=round(hits / total, 4),
                mrr=round(rr_sum / total, 4),
                temporal_leakage_count=leakage,
                avg_latency_ms=round(sum(latencies) / total, 2),
            )
        )
    return results
