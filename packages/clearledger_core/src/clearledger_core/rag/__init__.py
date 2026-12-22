"""Hybrid Temporal RAG package (Stage-1 SQL/pgvector -> Stage-2 bm25s + RRF + rerank)."""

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
