"""Hybrid Temporal RAG package (Stage-1 SQL/pgvector -> Stage-2 bm25s + RRF + rerank).

Exports are resolved lazily via PEP 562 ``__getattr__`` so running
``python -m clearledger_core.rag.ingest`` does not eagerly import ``ingest`` before ``runpy``.
"""

from __future__ import annotations

from importlib import import_module
from typing import TYPE_CHECKING, Any

if TYPE_CHECKING:
    from clearledger_core.rag.benchmark import (
        BenchmarkCase,
        BenchmarkMetrics,
        default_clearledger_benchmark_cases,
        run_retrieval_benchmark,
    )
    from clearledger_core.rag.ingest import (
        IndexSummary,
        deterministic_local_embed,
        index_policy_chunks,
    )
    from clearledger_core.rag.models import (
        RagSettings,
        RetrievalResponse,
        RetrievedClause,
        TemporalScopeFilter,
    )
    from clearledger_core.rag.retriever import (
        HybridTemporalRetriever,
        reciprocal_rank_fusion,
        score_candidates_bm25,
    )
    from clearledger_core.rag.store import PgVectorStore, PineconeStore, VectorStore

_EXPORTS: dict[str, tuple[str, str]] = {
    "BenchmarkCase": ("clearledger_core.rag.benchmark", "BenchmarkCase"),
    "BenchmarkMetrics": ("clearledger_core.rag.benchmark", "BenchmarkMetrics"),
    "default_clearledger_benchmark_cases": (
        "clearledger_core.rag.benchmark",
        "default_clearledger_benchmark_cases",
    ),
    "run_retrieval_benchmark": ("clearledger_core.rag.benchmark", "run_retrieval_benchmark"),
    "IndexSummary": ("clearledger_core.rag.ingest", "IndexSummary"),
    "deterministic_local_embed": ("clearledger_core.rag.ingest", "deterministic_local_embed"),
    "index_policy_chunks": ("clearledger_core.rag.ingest", "index_policy_chunks"),
    "RagSettings": ("clearledger_core.rag.models", "RagSettings"),
    "RetrievalResponse": ("clearledger_core.rag.models", "RetrievalResponse"),
    "RetrievedClause": ("clearledger_core.rag.models", "RetrievedClause"),
    "TemporalScopeFilter": ("clearledger_core.rag.models", "TemporalScopeFilter"),
    "HybridTemporalRetriever": ("clearledger_core.rag.retriever", "HybridTemporalRetriever"),
    "reciprocal_rank_fusion": ("clearledger_core.rag.retriever", "reciprocal_rank_fusion"),
    "score_candidates_bm25": ("clearledger_core.rag.retriever", "score_candidates_bm25"),
    "PgVectorStore": ("clearledger_core.rag.store", "PgVectorStore"),
    "PineconeStore": ("clearledger_core.rag.store", "PineconeStore"),
    "VectorStore": ("clearledger_core.rag.store", "VectorStore"),
}

__all__ = [
    "BenchmarkCase",
    "BenchmarkMetrics",
    "HybridTemporalRetriever",
    "IndexSummary",
    "PgVectorStore",
    "PineconeStore",
    "RagSettings",
    "RetrievalResponse",
    "RetrievedClause",
    "TemporalScopeFilter",
    "VectorStore",
    "default_clearledger_benchmark_cases",
    "deterministic_local_embed",
    "index_policy_chunks",
    "reciprocal_rank_fusion",
    "run_retrieval_benchmark",
    "score_candidates_bm25",
]


def __getattr__(name: str) -> Any:
    target = _EXPORTS.get(name)
    if target is None:
        raise AttributeError(f"module {__name__!r} has no attribute {name!r}")
    mod_name, attr_name = target
    value = getattr(import_module(mod_name), attr_name)
    globals()[name] = value
    return value
