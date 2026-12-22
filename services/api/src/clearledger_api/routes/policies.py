"""Temporal policy and vendor contract search and indexing endpoints."""

from __future__ import annotations

from datetime import date
from typing import Annotated, Literal
from uuid import UUID

from fastapi import APIRouter, Depends, HTTPException, Request, status
from pydantic import BaseModel, Field
from sqlalchemy import select
from sqlalchemy.orm import Session

from clearledger_api.deps import get_current_user, get_db_session, require_roles_dep
from clearledger_core.auth import AuthenticatedUser
from clearledger_core.db import Vendor
from clearledger_core.gateway_client import GatewayClient, GatewayTraceMetadata
from clearledger_core.rag import (
    HybridTemporalRetriever,
    PgVectorStore,
    RetrievalResponse,
    TemporalScopeFilter,
    index_policy_chunks,
)

policies_router = APIRouter(prefix="/api/v1/policies", tags=["policies"])

_INDEX_ROLES = frozenset({"controller", "admin"})


class PolicySearchRequest(BaseModel):
    """Effective-dated hybrid policy and contract search payload."""

    query: str = Field(min_length=1, max_length=1000)
    tx_date: date
    vendor_id: UUID | None = None
    vendor_code: str | None = Field(default=None, min_length=1, max_length=64)
    entity_code: str | None = Field(default=None, min_length=1, max_length=32)
    doc_types: list[str] | None = None
    top_k: int = Field(default=5, ge=1, le=20)
    mode: Literal["hybrid_rerank", "hybrid_rrf", "tsvector_only"] = "hybrid_rerank"


class PolicyIndexRequest(BaseModel):
    """Optional parameters for triggering policy chunk embedding indexing."""

    only_missing: bool = False


class PolicyIndexResponse(BaseModel):
    """Summary returned after indexing policy document chunks into pgvector."""

    chunks_indexed: int
    embedding_model: str
    embedding_provider: str


@policies_router.post("/search", response_model=RetrievalResponse)
async def search_policies(
    body: PolicySearchRequest,
    request: Request,
    _user: Annotated[AuthenticatedUser, Depends(get_current_user)],
    session: Annotated[Session, Depends(get_db_session)],
) -> RetrievalResponse:
    """Search active policies and vendor MSAs effective on the transaction date."""
    resolved_vendor_id = body.vendor_id
    if resolved_vendor_id is None and body.vendor_code is not None:
        vendor = session.scalar(select(Vendor).where(Vendor.vendor_code == body.vendor_code))
        if vendor is None:
            raise HTTPException(
                status_code=status.HTTP_404_NOT_FOUND,
                detail=f"Unknown vendor_code: {body.vendor_code}",
            )
        resolved_vendor_id = vendor.vendor_id

    scope = TemporalScopeFilter(
        tx_date=body.tx_date,
        vendor_id=resolved_vendor_id,
        entity_code=body.entity_code,
        doc_types=body.doc_types,
    )
    gw_client: GatewayClient | None = request.app.state.gateway_client
    retriever = HybridTemporalRetriever(PgVectorStore(session), gateway_client=gw_client)
    return await retriever.retrieve(
        query=body.query,
        scope=scope,
        top_k=body.top_k,
        mode=body.mode,
        metadata=GatewayTraceMetadata(entity_code=body.entity_code, step_name="api_policy_search"),
    )


@policies_router.post("/index", response_model=PolicyIndexResponse)
async def reindex_policies(
    request: Request,
    _user: Annotated[AuthenticatedUser, Depends(require_roles_dep(_INDEX_ROLES))],
    session: Annotated[Session, Depends(get_db_session)],
    body: PolicyIndexRequest | None = None,
) -> PolicyIndexResponse:
    """Generate and store 1024-dim embeddings for policy/contract chunks."""
    req = body or PolicyIndexRequest()
    gw_client: GatewayClient | None = request.app.state.gateway_client
    summary = await index_policy_chunks(
        session,
        gateway_client=gw_client,
        only_missing=req.only_missing,
    )
    return PolicyIndexResponse(
        chunks_indexed=summary.chunks_indexed,
        embedding_model=summary.embedding_model,
        embedding_provider=summary.embedding_provider,
    )
