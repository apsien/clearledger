"""Domain models and settings for ClearLedger Hybrid Temporal RAG."""

from __future__ import annotations

from datetime import date
from typing import Literal
from uuid import UUID

from pydantic import BaseModel, Field
from pydantic_settings import BaseSettings, SettingsConfigDict


class RagSettings(BaseSettings):
    """Runtime settings for swappable vector store and hybrid retrieval tuning."""

    model_config = SettingsConfigDict(env_file=".env", env_file_encoding="utf-8", extra="ignore")

    vector_store_backend: Literal["pgvector", "pinecone"] = "pgvector"
    pinecone_api_key: str = ""
    pinecone_index_host: str = ""
    stage1_candidate_limit: int = 30
    rrf_k: int = 60


class TemporalScopeFilter(BaseModel):
    """Mandatory effective-date and optional vendor/entity filter enforced at Stage 1."""

    tx_date: date
    vendor_id: UUID | None = None
    entity_code: str | None = None
    doc_types: list[str] | None = None


class RetrievedClause(BaseModel):
    """Single retrieved policy/contract clause with full citation provenance and scores."""

    chunk_id: UUID
    doc_id: UUID
    doc_type: str
    title: str
    version: str
    section_ref: str
    content: str
    effective_from: date
    effective_to: date | None
    vendor_id: UUID | None = None
    entity_code: str | None = None
    s3_key: str
    vector_score: float = 0.0
    tsvector_score: float = 0.0
    trigram_score: float = 0.0
    bm25_score: float = 0.0
    rrf_score: float = 0.0
    rerank_score: float | None = None
    final_score: float = 0.0


class RetrievalResponse(BaseModel):
    """Ordered top-k policy/contract citations returned by HybridTemporalRetriever."""

    query: str
    tx_date: date
    backend: str
    mode: Literal["hybrid_rerank", "hybrid_rrf", "tsvector_only"]
    stage1_candidates: int
    clauses: list[RetrievedClause] = Field(default_factory=list)
    latency_ms: int = 0
