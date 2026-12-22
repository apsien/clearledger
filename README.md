# ClearLedger

**Autonomous Financial Reconciliation & Controls Platform**

ClearLedger automates accounts payable/receivable invoice matching, multi-system exception investigation, temporal contract & policy compliance verification, and SOX-ready audit trail generation across procurement, subledger, and bank remittance feeds.

## Engineering Principles

1. **Deterministic Code for Math & Rules; LLMs Only for Judgment & Unstructured Reasoning:** Totals, FX conversions, tax calculations, clean 2-way/3-way matching, materiality checks, duplicate/structuring rules, and journal-entry balancing execute strictly in verified Python (`Decimal`) and SQL. LLMs are invoked only where judgment or unstructured reasoning is needed (parsing unstructured PDFs/remittance emails, interpreting vendor MSAs, diagnosing root causes, drafting policy-cited dispute memos).
2. **Temporal, Hybrid RAG:** Contract and policy retrieval filters by `effective_date` on the transaction date and fuses exact lexical matching (`tsvector`/`pg_trgm` + Okapi BM25) with dense financial embeddings (`pgvector` + reranking).
3. **Adversarial & Financial Controls First:** Progressive rollout (`Shadow Mode → HITL Copilot → Guardrailed Auto-Post ≤ $500`), hard accounting invariants (`sum(debits) == sum(credits)`, open fiscal periods, Segregation of Duties), and built-in anomaly blocks.

## High-Level Architecture

```mermaid
flowchart LR
    Web["web (Next.js)"] --> API["api (FastAPI)\nTier-1 Matcher + OIDC/JWT + HITL"]
    API --> PG[("PostgreSQL 17\nERP + Ledger + pgvector + Checkpoints")]
    API --> SQS[["SQS\nreconciliation-exceptions\nshadow-fanout"]]
    SQS --> Worker["worker (LangGraph + MCP Client)"]
    Worker -->|MCP| MCP["erp-mcp\nProcurement + Subledger + Bank"]
    MCP --> PG
    Worker --> GW["gateway\nClaude + Bedrock Failover + Voyage"]
    GW --> Redis[("Redis\nBudgets + Circuit Breaker")]
```

## Quick Start

```bash
cp .env.example .env
make install
make check
make up
make health
make down
```

## Documentation

* [Architecture Overview](docs/architecture.md)
* [Core Flows & Sequence Diagrams](docs/flows.md)
* [Data Model & Synthetic Seeding](docs/data-model-and-seeding.md)
* [Evaluation Gates & Shadow-Mode Rollout](docs/evals-and-shadow-mode.md)
* [Building & Running Locally](docs/building-running.md)
* [Deploying to AWS](docs/deploy-to-aws.md)
* [Repository Workflow & CI](docs/repo.md)
* [Implementation Log](docs/implementation.md)
