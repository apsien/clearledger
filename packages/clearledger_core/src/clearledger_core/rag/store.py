"""Swappable VectorStore port with default PgVectorStore and PineconeStore adapter."""

from __future__ import annotations

from typing import Any, Protocol
from uuid import UUID

import httpx
from sqlalchemy import text
from sqlalchemy.orm import Session

from clearledger_core.db import DocumentChunk
from clearledger_core.rag.models import RagSettings, RetrievedClause, TemporalScopeFilter


class VectorStore(Protocol):
    """Swappable storage port for temporal Stage-1 candidate retrieval."""

    backend_name: str

    def upsert_embeddings(
        self,
        chunk_embeddings: list[tuple[UUID, list[float], str]],
    ) -> int: ...

    def search_temporal_candidates(
        self,
        *,
        query_text: str,
        query_embedding: list[float],
        scope: TemporalScopeFilter,
        top_k: int = 30,
    ) -> list[RetrievedClause]: ...


def _vector_literal(vec: list[float]) -> str:
    return "[" + ",".join(f"{v:.6f}" for v in vec) + "]"


class PgVectorStore:
    """PostgreSQL 17 Stage-1 store combining temporal SQL, pgvector HNSW, tsvector, and pg_trgm."""

    backend_name = "pgvector"

    def __init__(self, session: Session) -> None:
        self._session = session

    def upsert_embeddings(
        self,
        chunk_embeddings: list[tuple[UUID, list[float], str]],
    ) -> int:
        updated = 0
        for chunk_id, embedding, model_name in chunk_embeddings:
            row = self._session.get(DocumentChunk, chunk_id)
            if row is not None:
                row.embedding = embedding
                row.embedding_model = model_name
                updated += 1
        self._session.commit()
        return updated

    def _build_scope_clauses(self, scope: TemporalScopeFilter) -> tuple[list[str], dict[str, Any]]:
        where_parts = [
            "pd.is_active = TRUE",
            "pd.effective_from <= :tx_date",
            "(pd.effective_to IS NULL OR :tx_date <= pd.effective_to)",
        ]
        params: dict[str, Any] = {"tx_date": scope.tx_date}
        if scope.vendor_id is not None:
            where_parts.append("(pd.vendor_id IS NULL OR pd.vendor_id = :vendor_id)")
            params["vendor_id"] = str(scope.vendor_id)
        if scope.entity_code is not None:
            where_parts.append("(pd.entity_code IS NULL OR pd.entity_code = :entity_code)")
            params["entity_code"] = scope.entity_code
        if scope.doc_types:
            where_parts.append("pd.doc_type = ANY(:doc_types)")
            params["doc_types"] = list(scope.doc_types)
        return where_parts, params

    def search_temporal_candidates(
        self,
        *,
        query_text: str,
        query_embedding: list[float],
        scope: TemporalScopeFilter,
        top_k: int = 30,
    ) -> list[RetrievedClause]:
        where_parts, params = self._build_scope_clauses(scope)
        params["qtext"] = query_text
        params["qvec"] = _vector_literal(query_embedding)
        params["limit_n"] = top_k

        sql = text(
            f"""
            SELECT
                dc.chunk_id,
                pd.doc_id,
                pd.doc_type,
                pd.title,
                pd.version,
                dc.section_ref,
                dc.content,
                pd.effective_from,
                pd.effective_to,
                pd.vendor_id,
                pd.entity_code,
                pd.s3_key,
                CASE
                    WHEN dc.embedding IS NOT NULL
                    THEN GREATEST(0.0, 1.0 - (dc.embedding <=> CAST(:qvec AS vector)))
                    ELSE 0.0
                END AS vector_score,
                COALESCE(
                    ts_rank_cd(dc.tsv, websearch_to_tsquery('english', :qtext)),
                    0.0
                ) AS tsvector_score,
                COALESCE(similarity(dc.content, :qtext), 0.0) AS trigram_score
            FROM clearledger.document_chunks dc
            JOIN clearledger.policy_documents pd ON pd.doc_id = dc.doc_id
            WHERE {" AND ".join(where_parts)}
            ORDER BY
                GREATEST(
                    CASE
                        WHEN dc.embedding IS NOT NULL
                        THEN GREATEST(0.0, 1.0 - (dc.embedding <=> CAST(:qvec AS vector)))
                        ELSE 0.0
                    END,
                    COALESCE(
                        ts_rank_cd(dc.tsv, websearch_to_tsquery('english', :qtext)),
                        0.0
                    ),
                    COALESCE(similarity(dc.content, :qtext), 0.0)
                ) DESC,
                dc.chunk_index ASC
            LIMIT :limit_n
            """
        )
        rows = self._session.execute(sql, params).mappings().all()
        return [
            RetrievedClause(
                chunk_id=r["chunk_id"],
                doc_id=r["doc_id"],
                doc_type=str(r["doc_type"]),
                title=str(r["title"]),
                version=str(r["version"]),
                section_ref=str(r["section_ref"]),
                content=str(r["content"]),
                effective_from=r["effective_from"],
                effective_to=r["effective_to"],
                vendor_id=r["vendor_id"],
                entity_code=r["entity_code"],
                s3_key=str(r["s3_key"]),
                vector_score=round(float(r["vector_score"]), 6),
                tsvector_score=round(float(r["tsvector_score"]), 6),
                trigram_score=round(float(r["trigram_score"]), 6),
                final_score=round(
                    max(
                        float(r["vector_score"]),
                        float(r["tsvector_score"]),
                        float(r["trigram_score"]),
                    ),
                    6,
                ),
            )
            for r in rows
        ]

    def search_tsvector_only(
        self,
        *,
        query_text: str,
        scope: TemporalScopeFilter,
        top_k: int = 5,
    ) -> list[RetrievedClause]:
        """Baseline lexical-only PostgreSQL tsvector retrieval for ablation benchmarking."""
        where_parts, params = self._build_scope_clauses(scope)
        params["qtext"] = query_text
        params["limit_n"] = top_k

        sql = text(
            f"""
            SELECT
                dc.chunk_id,
                pd.doc_id,
                pd.doc_type,
                pd.title,
                pd.version,
                dc.section_ref,
                dc.content,
                pd.effective_from,
                pd.effective_to,
                pd.vendor_id,
                pd.entity_code,
                pd.s3_key,
                COALESCE(
                    ts_rank_cd(dc.tsv, websearch_to_tsquery('english', :qtext)),
                    0.0
                ) AS tsvector_score
            FROM clearledger.document_chunks dc
            JOIN clearledger.policy_documents pd ON pd.doc_id = dc.doc_id
            WHERE {" AND ".join(where_parts)}
              AND dc.tsv @@ websearch_to_tsquery('english', :qtext)
            ORDER BY tsvector_score DESC, dc.chunk_index ASC
            LIMIT :limit_n
            """
        )
        rows = self._session.execute(sql, params).mappings().all()
        return [
            RetrievedClause(
                chunk_id=r["chunk_id"],
                doc_id=r["doc_id"],
                doc_type=str(r["doc_type"]),
                title=str(r["title"]),
                version=str(r["version"]),
                section_ref=str(r["section_ref"]),
                content=str(r["content"]),
                effective_from=r["effective_from"],
                effective_to=r["effective_to"],
                vendor_id=r["vendor_id"],
                entity_code=r["entity_code"],
                s3_key=str(r["s3_key"]),
                tsvector_score=round(float(r["tsvector_score"]), 6),
                final_score=round(float(r["tsvector_score"]), 6),
            )
            for r in rows
        ]


class PineconeStore:
    """Swappable Pinecone Data Plane REST adapter honoring the identical VectorStore port."""

    backend_name = "pinecone"

    def __init__(self, settings: RagSettings, *, timeout: float = 15.0) -> None:
        self._settings = settings
        self._timeout = timeout

    def _require_config(self) -> tuple[str, str]:
        if not self._settings.pinecone_api_key or not self._settings.pinecone_index_host:
            msg = (
                "PineconeStore requires PINECONE_API_KEY and PINECONE_INDEX_HOST "
                "when VECTOR_STORE_BACKEND=pinecone."
            )
            raise RuntimeError(msg)
        return self._settings.pinecone_api_key, self._settings.pinecone_index_host.rstrip("/")

    def upsert_embeddings(
        self,
        chunk_embeddings: list[tuple[UUID, list[float], str]],
    ) -> int:
        api_key, host = self._require_config()
        vectors = [
            {"id": str(chunk_id), "values": vec, "metadata": {"embedding_model": model}}
            for chunk_id, vec, model in chunk_embeddings
        ]
        with httpx.Client(timeout=self._timeout) as client:
            resp = client.post(
                f"{host}/vectors/upsert",
                headers={"Api-Key": api_key, "Content-Type": "application/json"},
                json={"vectors": vectors},
            )
            resp.raise_for_status()
        return len(vectors)

    def search_temporal_candidates(
        self,
        *,
        query_text: str,
        query_embedding: list[float],
        scope: TemporalScopeFilter,
        top_k: int = 30,
    ) -> list[RetrievedClause]:
        api_key, host = self._require_config()
        tx_ord = scope.tx_date.toordinal()
        pc_filter: dict[str, Any] = {
            "effective_from_ord": {"$lte": tx_ord},
            "effective_to_ord": {"$gte": tx_ord},
        }
        if scope.vendor_id is not None:
            pc_filter["vendor_id"] = {"$in": ["*", str(scope.vendor_id)]}
        if scope.entity_code is not None:
            pc_filter["entity_code"] = {"$in": ["*", scope.entity_code]}

        with httpx.Client(timeout=self._timeout) as client:
            resp = client.post(
                f"{host}/query",
                headers={"Api-Key": api_key, "Content-Type": "application/json"},
                json={
                    "vector": query_embedding,
                    "topK": top_k,
                    "includeMetadata": True,
                    "filter": pc_filter,
                },
            )
            resp.raise_for_status()
            matches = resp.json().get("matches", [])

        results: list[RetrievedClause] = []
        for m in matches:
            meta = m.get("metadata", {})
            results.append(
                RetrievedClause(
                    chunk_id=UUID(str(m["id"])),
                    doc_id=UUID(str(meta["doc_id"])),
                    doc_type=str(meta["doc_type"]),
                    title=str(meta["title"]),
                    version=str(meta["version"]),
                    section_ref=str(meta["section_ref"]),
                    content=str(meta["content"]),
                    effective_from=scope.tx_date.fromisoformat(str(meta["effective_from"])),
                    effective_to=(
                        scope.tx_date.fromisoformat(str(meta["effective_to"]))
                        if meta.get("effective_to")
                        else None
                    ),
                    vendor_id=UUID(str(meta["vendor_id"]))
                    if meta.get("vendor_id") not in (None, "*")
                    else None,
                    entity_code=None
                    if meta.get("entity_code") in (None, "*")
                    else str(meta["entity_code"]),
                    s3_key=str(meta.get("s3_key", "")),
                    vector_score=round(float(m.get("score", 0.0)), 6),
                    final_score=round(float(m.get("score", 0.0)), 6),
                )
            )
        return results
