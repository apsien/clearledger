"""Policy and contract chunk embedding pipeline (Gateway-backed or $0 deterministic local)."""

from __future__ import annotations

import argparse
import asyncio
import hashlib
import math
import re
from dataclasses import dataclass
from uuid import UUID

from sqlalchemy import select
from sqlalchemy.orm import Session, selectinload

from clearledger_core.db import DocumentChunk, create_session_factory, create_sync_engine
from clearledger_core.gateway_client import (
    EmbedRequest,
    GatewayClient,
    GatewayTraceMetadata,
)
from clearledger_core.rag.store import PgVectorStore

EMBEDDING_DIMENSIONS = 1024
LOCAL_STUB_MODEL = "deterministic-stub-1024"


@dataclass(frozen=True)
class IndexSummary:
    """Summary returned after indexing policy document chunks."""

    chunks_indexed: int
    embedding_model: str
    embedding_provider: str


def deterministic_local_embed(text: str) -> list[float]:
    """Generate a $0 deterministic 1024-dim unit-norm vector for offline indexing and tests."""
    vec = [0.0] * EMBEDDING_DIMENSIONS
    tokens = re.findall(r"[a-z0-9]+", text.lower()) or ["empty"]
    for tok in tokens:
        digest = hashlib.sha256(tok.encode("utf-8")).digest()
        idx = int.from_bytes(digest[:4], "big") % EMBEDDING_DIMENSIONS
        sign = 1.0 if (digest[4] & 1) == 0 else -1.0
        vec[idx] += sign
    norm = math.sqrt(sum(v * v for v in vec)) or 1.0
    return [round(v / norm, 6) for v in vec]


def format_chunk_for_embedding(chunk: DocumentChunk) -> str:
    """Combine document title, version, section reference, and body text for rich retrieval."""
    doc = chunk.document
    return f"{doc.title} (v{doc.version}) | {chunk.section_ref}: {chunk.content}"


async def index_policy_chunks(
    session: Session,
    *,
    gateway_client: GatewayClient | None = None,
    batch_size: int = 32,
    only_missing: bool = False,
) -> IndexSummary:
    """Embed policy/contract chunks via ClearLedger Gateway (or $0 local stub) into pgvector."""
    stmt = (
        select(DocumentChunk)
        .options(selectinload(DocumentChunk.document))
        .order_by(DocumentChunk.doc_id.asc(), DocumentChunk.chunk_index.asc())
    )
    if only_missing:
        stmt = stmt.where(DocumentChunk.embedding.is_(None))
    chunks = list(session.scalars(stmt).all())
    if not chunks:
        return IndexSummary(
            chunks_indexed=0,
            embedding_model=LOCAL_STUB_MODEL,
            embedding_provider="stub",
        )

    store = PgVectorStore(session)
    updates: list[tuple[UUID, list[float], str]] = []
    model_used = LOCAL_STUB_MODEL
    provider_used = "stub"

    for start in range(0, len(chunks), batch_size):
        batch = chunks[start : start + batch_size]
        texts = [format_chunk_for_embedding(c) for c in batch]
        if gateway_client is not None:
            resp = await gateway_client.embed(
                EmbedRequest(
                    texts=texts,
                    input_type="document",
                    metadata=GatewayTraceMetadata(step_name="policy_index"),
                )
            )
            vectors = resp.embeddings
            model_used = resp.model
            provider_used = resp.provider
        else:
            vectors = [deterministic_local_embed(t) for t in texts]

        for chunk, vec in zip(batch, vectors, strict=True):
            updates.append((chunk.chunk_id, vec, model_used))

    indexed = store.upsert_embeddings(updates)
    return IndexSummary(
        chunks_indexed=indexed,
        embedding_model=model_used,
        embedding_provider=provider_used,
    )


def _main() -> None:
    parser = argparse.ArgumentParser(
        description="Index ClearLedger policy_documents chunks into pgvector."
    )
    parser.add_argument("--database-url", default=None)
    parser.add_argument("--use-gateway", action="store_true")
    parser.add_argument("--only-missing", action="store_true")
    args = parser.parse_args()

    engine = create_sync_engine(args.database_url)
    session_factory = create_session_factory(engine)
    gw = GatewayClient() if args.use_gateway else None
    try:
        with session_factory() as session:
            summary = asyncio.run(
                index_policy_chunks(session, gateway_client=gw, only_missing=args.only_missing)
            )
            print(
                f"Indexed {summary.chunks_indexed} policy chunks "
                f"(provider={summary.embedding_provider}, model={summary.embedding_model})."
            )
    finally:
        engine.dispose()


if __name__ == "__main__":
    _main()
