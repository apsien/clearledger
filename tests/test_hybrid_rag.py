"""Unit and live PostgreSQL 17 integration tests for Hybrid Temporal RAG."""

from __future__ import annotations

import math
import os
import subprocess
import sys
from datetime import date
from pathlib import Path
from uuid import uuid4

import anyio
import pytest
from alembic import command
from alembic.config import Config
from fastapi.testclient import TestClient
from seed.generator import seed_database
from sqlalchemy import select

from clearledger_api.main import create_api_app
from clearledger_core.auth import AuthSettings
from clearledger_core.db import Vendor, create_session_factory, create_sync_engine
from clearledger_core.rag import (
    HybridTemporalRetriever,
    PgVectorStore,
    PineconeStore,
    RagSettings,
    RetrievedClause,
    TemporalScopeFilter,
    default_clearledger_benchmark_cases,
    deterministic_local_embed,
    index_policy_chunks,
    reciprocal_rank_fusion,
    run_retrieval_benchmark,
    score_candidates_bm25,
)

REPO_ROOT = Path(__file__).resolve().parents[1]


def _alembic_config(database_url: str) -> Config:
    cfg = Config(str(REPO_ROOT / "alembic.ini"))
    cfg.set_main_option("script_location", str(REPO_ROOT / "migrations"))
    cfg.set_main_option("sqlalchemy.url", database_url)
    return cfg


def test_deterministic_local_embed_returns_1024_unit_vector() -> None:
    vec1 = deterministic_local_embed("NorthStar Freight fuel surcharge cap $250")
    vec2 = deterministic_local_embed("NorthStar Freight fuel surcharge cap $250")
    assert len(vec1) == 1024
    assert vec1 == vec2
    norm = math.sqrt(sum(v * v for v in vec1))
    assert abs(norm - 1.0) < 1e-4


def test_bm25s_scoring_ranks_exact_accounting_clause_highest() -> None:
    c1 = RetrievedClause(
        chunk_id=uuid4(),
        doc_id=uuid4(),
        doc_type="gaap_policy",
        title="Corporate Freight Policy",
        version="2026.1",
        section_ref="Section 3.3",
        content="Early-payment discounts (2/10 Net 30) credit GL 4910 Purchase Discounts Taken.",
        effective_from=date(2026, 1, 1),
        effective_to=None,
        s3_key="policies/freight.txt",
    )
    c2 = RetrievedClause(
        chunk_id=uuid4(),
        doc_id=uuid4(),
        doc_type="approval_policy",
        title="Fraud Policy",
        version="2026.1",
        section_ref="Section 5.3",
        content="Vendor bank_updated_at within 7 calendar days triggers mandatory fraud hold.",
        effective_from=date(2026, 1, 1),
        effective_to=None,
        s3_key="policies/fraud.txt",
    )
    scores = score_candidates_bm25("GL 4910 Purchase Discounts Taken 2/10 Net 30", [c2, c1])
    assert scores[c1.chunk_id] > scores[c2.chunk_id]


def test_reciprocal_rank_fusion_combines_multiple_signals() -> None:
    a, b, c = uuid4(), uuid4(), uuid4()
    fused = reciprocal_rank_fusion([a, b, c], [b, a, c], [b, c, a], k=60)
    # b is ranked #2, #1, #1 -> highest fused score
    assert fused[b] > fused[a] > fused[c]


def test_rag_ingest_module_runs_without_runpy_warning() -> None:
    env = dict(os.environ)
    env["PYTHONPATH"] = "packages/clearledger_core/src"
    proc = subprocess.run(
        [
            sys.executable,
            "-W",
            "error::RuntimeWarning",
            "-m",
            "clearledger_core.rag.ingest",
            "--help",
        ],
        env=env,
        capture_output=True,
        text=True,
        check=False,
    )
    assert proc.returncode == 0, proc.stderr
    assert "RuntimeWarning" not in proc.stderr


def test_pinecone_store_validates_missing_configuration() -> None:
    store = PineconeStore(RagSettings(vector_store_backend="pinecone"))
    with pytest.raises(RuntimeError, match="PINECONE_API_KEY"):
        store.search_temporal_candidates(
            query_text="GPU rate",
            query_embedding=[0.0] * 1024,
            scope=TemporalScopeFilter(tx_date=date(2026, 10, 15)),
        )


def test_live_hybrid_temporal_rag_enforces_effective_dates_and_benchmarks_modes() -> None:
    db_url = os.getenv("CLEARLEDGER_TEST_DATABASE_URL")
    if not db_url:
        pytest.skip(
            "Set CLEARLEDGER_TEST_DATABASE_URL to run live Hybrid Temporal RAG integration tests."
        )

    command.upgrade(_alembic_config(db_url), "head")
    seed_database(db_url, reset=True, artifact_store=None)

    engine = create_sync_engine(db_url)
    session_factory = create_session_factory(engine)

    try:
        with session_factory() as session:
            summary = anyio.run(lambda: index_policy_chunks(session))
            assert summary.chunks_indexed == 28
            assert summary.embedding_provider == "stub"

            vendors_by_code = {
                v.vendor_code: v.vendor_id for v in session.scalars(select(Vendor)).all()
            }
            retriever = HybridTemporalRetriever(PgVectorStore(session))

            # 1. Temporal isolation: H1 (2026-04-15) returns v1.0 ($105) and ZERO v2.0 chunks
            h1_cloud = anyio.run(
                lambda: retriever.retrieve(
                    query="SKU-CLD-GPU contracted unit rate",
                    scope=TemporalScopeFilter(
                        tx_date=date(2026, 4, 15),
                        vendor_id=vendors_by_code["VEND-CLOUD"],
                        entity_code="US-HQ",
                    ),
                    top_k=5,
                    mode="hybrid_rerank",
                )
            )
            assert h1_cloud.clauses
            assert h1_cloud.clauses[0].version == "1.0"
            assert "$105.00" in h1_cloud.clauses[0].content
            assert all(c.version != "2.0" for c in h1_cloud.clauses)

            # 2. Temporal isolation: H2 (2026-10-15) returns v2.0 ($115) and ZERO v1.0 chunks
            h2_cloud = anyio.run(
                lambda: retriever.retrieve(
                    query="SKU-CLD-GPU contracted unit rate",
                    scope=TemporalScopeFilter(
                        tx_date=date(2026, 10, 15),
                        vendor_id=vendors_by_code["VEND-CLOUD"],
                        entity_code="US-HQ",
                    ),
                    top_k=5,
                    mode="hybrid_rerank",
                )
            )
            assert h2_cloud.clauses
            assert h2_cloud.clauses[0].version == "2.0"
            assert "$115.00" in h2_cloud.clauses[0].content
            assert all(c.version != "1.0" for c in h2_cloud.clauses)

            # 3. 8-case ablation benchmark: tsvector_only vs hybrid_rrf vs hybrid_rerank
            cases = default_clearledger_benchmark_cases(vendors_by_code)
            metrics = anyio.run(lambda: run_retrieval_benchmark(retriever, cases))
            by_mode = {m.mode: m for m in metrics}
            for m in metrics:
                assert m.temporal_leakage_count == 0
            assert by_mode["hybrid_rerank"].recall_at_5 == 1.0
            assert by_mode["hybrid_rerank"].mrr >= 0.85
            assert by_mode["hybrid_rerank"].recall_at_5 >= by_mode["tsvector_only"].recall_at_5

        # 4. Verify REST endpoints (/api/v1/policies/search and /index) + RBAC
        auth_settings = AuthSettings(
            clearledger_env="local",
            auth_mode="demo_idp",
            oidc_issuer_url="http://testserver/auth/demo",
            oidc_jwks_url="http://testserver/auth/demo/.well-known/jwks.json",
            oidc_audience="clearledger-api",
            demo_shared_password="try-clearledger",
            demo_admin_use_shared_password=True,
        )
        app = create_api_app(
            auth_settings=auth_settings,
            database_url=db_url,
            enable_sqs=False,
        )
        with TestClient(app) as client:
            auditor_token = client.post(
                "/auth/demo/token",
                json={"username": "david.auditor", "password": "try-clearledger"},
            ).json()["access_token"]
            ctrl_token = client.post(
                "/auth/demo/token",
                json={"username": "priya.controller", "password": "try-clearledger"},
            ).json()["access_token"]

            # Auditor can search policies temporally, but cannot trigger re-indexing
            search_resp = client.post(
                "/api/v1/policies/search",
                headers={"Authorization": f"Bearer {auditor_token}"},
                json={
                    "query": "freight fuel surcharge cap NorthStar",
                    "tx_date": "2026-10-15",
                    "vendor_code": "VEND-FREIGHT",
                    "entity_code": "US-HQ",
                    "top_k": 3,
                },
            )
            assert search_resp.status_code == 200, search_resp.text
            clauses = search_resp.json()["clauses"]
            assert clauses[0]["version"] == "2.0"
            assert "$250.00" in clauses[0]["content"]
            assert all(c["version"] != "1.0" for c in clauses)

            denied_index = client.post(
                "/api/v1/policies/index",
                headers={"Authorization": f"Bearer {auditor_token}"},
                json={},
            )
            assert denied_index.status_code == 403

            ctrl_index = client.post(
                "/api/v1/policies/index",
                headers={"Authorization": f"Bearer {ctrl_token}"},
                json={"only_missing": False},
            )
            assert ctrl_index.status_code == 200
            assert ctrl_index.json()["chunks_indexed"] == 28
    finally:
        engine.dispose()
