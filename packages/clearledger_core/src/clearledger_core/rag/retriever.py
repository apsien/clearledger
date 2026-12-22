"""Two-stage Hybrid Temporal Retriever: SQL/pgvector -> stateless bm25s + RRF -> rerank."""

from __future__ import annotations

import re
import time
from typing import Literal
from uuid import UUID

import bm25s

from clearledger_core.gateway_client import (
    EmbedRequest,
    GatewayClient,
    GatewayTraceMetadata,
    RerankRequest,
)
from clearledger_core.rag.ingest import deterministic_local_embed
from clearledger_core.rag.models import (
    RagSettings,
    RetrievalResponse,
    RetrievedClause,
    TemporalScopeFilter,
)
from clearledger_core.rag.store import PgVectorStore, VectorStore


def score_candidates_bm25(query: str, candidates: list[RetrievedClause]) -> dict[UUID, float]:
    """Run stateless in-process Okapi BM25 over a pre-filtered temporal candidate pool."""
    if not candidates:
        return {}

    corpus = [f"{c.title} {c.section_ref} {c.content}" for c in candidates]
    corpus_tokens = bm25s.tokenize(corpus, stopwords="en", show_progress=False)
    retriever = bm25s.BM25()
    retriever.index(corpus_tokens, show_progress=False)

    query_tokens = bm25s.tokenize([query], stopwords="en", show_progress=False)
    # Fall back to no stopword stripping if the query contained only stopwords
    if not query_tokens.ids or not query_tokens.ids[0]:
        query_tokens = bm25s.tokenize([query], stopwords=None, show_progress=False)

    doc_indices, raw_scores = retriever.retrieve(
        query_tokens,
        k=len(candidates),
        show_progress=False,
    )
    scores: dict[UUID, float] = {}
    for pos, raw_idx in enumerate(doc_indices[0]):
        idx = int(raw_idx)
        scores[candidates[idx].chunk_id] = round(float(raw_scores[0][pos]), 6)
    return scores


def reciprocal_rank_fusion(
    *ranked_lists: list[UUID],
    k: int = 60,
) -> dict[UUID, float]:
    """Fuse multiple ordered chunk ID lists using Reciprocal Rank Fusion (1 / (k + rank))."""
    fused: dict[UUID, float] = {}
    for ranking in ranked_lists:
        for rank_0, chunk_id in enumerate(ranking):
            fused[chunk_id] = fused.get(chunk_id, 0.0) + (1.0 / (k + rank_0 + 1))
    return {cid: round(score, 6) for cid, score in fused.items()}


def _local_overlap_score(query: str, clause: RetrievedClause) -> float:
    q_tokens = set(re.findall(r"[a-z0-9]+", query.lower()))
    if not q_tokens:
        return 0.0
    doc_tokens = set(
        re.findall(r"[a-z0-9]+", f"{clause.title} {clause.section_ref} {clause.content}".lower())
    )
    return len(q_tokens & doc_tokens) / len(q_tokens)


class HybridTemporalRetriever:
    """Two-stage effective-date-enforced hybrid retriever for accounting policies and MSAs."""

    def __init__(
        self,
        store: VectorStore,
        *,
        gateway_client: GatewayClient | None = None,
        settings: RagSettings | None = None,
    ) -> None:
        self._store = store
        self._gateway = gateway_client
        self._settings = settings or RagSettings()

    async def _embed_query(
        self,
        query: str,
        metadata: GatewayTraceMetadata | None,
    ) -> list[float]:
        if self._gateway is not None:
            resp = await self._gateway.embed(
                EmbedRequest(
                    texts=[query],
                    input_type="query",
                    metadata=metadata or GatewayTraceMetadata(step_name="policy_rag"),
                )
            )
            return resp.embeddings[0]
        return deterministic_local_embed(query)

    async def retrieve(
        self,
        *,
        query: str,
        scope: TemporalScopeFilter,
        top_k: int = 5,
        mode: Literal["hybrid_rerank", "hybrid_rrf", "tsvector_only"] = "hybrid_rerank",
        metadata: GatewayTraceMetadata | None = None,
    ) -> RetrievalResponse:
        """Retrieve top-k effective-dated clauses with citation metadata."""
        start = time.perf_counter()

        if mode == "tsvector_only" and isinstance(self._store, PgVectorStore):
            clauses = self._store.search_tsvector_only(
                query_text=query,
                scope=scope,
                top_k=top_k,
            )
            return RetrievalResponse(
                query=query,
                tx_date=scope.tx_date,
                backend=self._store.backend_name,
                mode=mode,
                stage1_candidates=len(clauses),
                clauses=clauses,
                latency_ms=int((time.perf_counter() - start) * 1000),
            )

        query_vec = await self._embed_query(query, metadata)

        # Stage 1: Hard temporal SQL + scope filter + pgvector/tsvector/pg_trgm candidate pool
        candidates = self._store.search_temporal_candidates(
            query_text=query,
            query_embedding=query_vec,
            scope=scope,
            top_k=max(self._settings.stage1_candidate_limit, top_k * 3),
        )
        if not candidates:
            return RetrievalResponse(
                query=query,
                tx_date=scope.tx_date,
                backend=self._store.backend_name,
                mode=mode,
                stage1_candidates=0,
                clauses=[],
                latency_ms=int((time.perf_counter() - start) * 1000),
            )

        # Stage 2A: Stateless in-process Okapi BM25 over the filtered candidate pool
        bm25_scores = score_candidates_bm25(query, candidates)
        dense_rank = [
            c.chunk_id for c in sorted(candidates, key=lambda x: (-x.vector_score, str(x.chunk_id)))
        ]
        bm25_rank = [
            c.chunk_id
            for c in sorted(
                candidates,
                key=lambda x: (-bm25_scores.get(x.chunk_id, 0.0), str(x.chunk_id)),
            )
        ]
        trigram_rank = [
            c.chunk_id
            for c in sorted(candidates, key=lambda x: (-x.trigram_score, str(x.chunk_id)))
        ]
        rrf_scores = reciprocal_rank_fusion(
            dense_rank,
            bm25_rank,
            trigram_rank,
            k=self._settings.rrf_k,
        )

        enriched: list[RetrievedClause] = []
        for clause in candidates:
            bm25_val = bm25_scores.get(clause.chunk_id, 0.0)
            rrf_val = rrf_scores.get(clause.chunk_id, 0.0)
            enriched.append(
                clause.model_copy(
                    update={
                        "bm25_score": bm25_val,
                        "rrf_score": rrf_val,
                        "final_score": rrf_val,
                    }
                )
            )
        enriched.sort(key=lambda c: (-c.rrf_score, -c.bm25_score, -c.vector_score))

        # Stage 2B: Rerank top candidate slice via Gateway (or $0 local overlap blend when offline)
        if mode == "hybrid_rerank":
            rerank_pool = enriched[: max(top_k * 3, 12)]
            if self._gateway is not None:
                rerank_docs = [
                    f"{c.title} (v{c.version}) {c.section_ref}: {c.content}" for c in rerank_pool
                ]
                rerank_resp = await self._gateway.rerank(
                    RerankRequest(
                        query=query,
                        documents=rerank_docs,
                        top_k=min(top_k, len(rerank_pool)),
                        metadata=metadata or GatewayTraceMetadata(step_name="policy_rag_rerank"),
                    )
                )
                reranked: list[RetrievedClause] = []
                for item in rerank_resp.results:
                    base = rerank_pool[item.index]
                    reranked.append(
                        base.model_copy(
                            update={
                                "rerank_score": round(item.relevance_score, 6),
                                "final_score": round(item.relevance_score, 6),
                            }
                        )
                    )
                final_clauses = reranked[:top_k]
            else:
                rescored: list[RetrievedClause] = []
                for clause in rerank_pool:
                    overlap = _local_overlap_score(query, clause)
                    blended = round(0.65 * overlap + 0.35 * min(1.0, clause.rrf_score * 20.0), 6)
                    rescored.append(
                        clause.model_copy(
                            update={
                                "rerank_score": blended,
                                "final_score": blended,
                            }
                        )
                    )
                rescored.sort(key=lambda c: (-c.final_score, -c.rrf_score))
                final_clauses = rescored[:top_k]
        else:
            final_clauses = enriched[:top_k]

        return RetrievalResponse(
            query=query,
            tx_date=scope.tx_date,
            backend=self._store.backend_name,
            mode=mode,
            stage1_candidates=len(candidates),
            clauses=final_clauses,
            latency_ms=int((time.perf_counter() - start) * 1000),
        )
