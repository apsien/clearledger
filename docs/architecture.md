# ClearLedger Architecture

> **Status:** Target architecture blueprint. Phase 0 establishes the repository skeleton, local Docker stack, and CI; domain engines, MCP tools, model routing, retrieval, shadow mode, UI workflows, and AWS infrastructure land incrementally across Phases 1–7 (see [implementation.md](implementation.md)).

## 1. Engineering Principles

1. **Deterministic Code for Math & Rules; LLMs Only for Judgment & Unstructured Reasoning:** Totals, line-item rollups, FX conversions, tax calculations, clean 2-way/3-way matching, materiality checks, duplicate/structuring rules, and journal-entry balance checks execute in verified Python (`Decimal`) and SQL. LLMs are invoked only where unstructured reasoning or judgment is required (parsing messy PDFs and lump-sum remittance emails, interpreting contract clauses, diagnosing conflicting ERP records, and drafting policy-cited dispute memos).
2. **Temporal, Hybrid Retrieval:** Contract and policy lookup filters by `effective_date` on the transaction date and combines exact lexical matching (`tsvector` + `pg_trgm` + Okapi BM25) with dense financial embeddings (`pgvector` HNSW + reranking).
3. **Controls & Auditability First:** Hard accounting invariants (`sum(debits) == sum(credits)`, open fiscal periods, Segregation of Duties), adversarial fraud traps, immutable SOX audit bundles in S3, and progressive rollout (`Shadow -> HITL Copilot -> Guardrailed Auto-Post <= $500`).

---

## 2. System Topology

```mermaid
flowchart TB
    subgraph Edge["Edge & User Interface"]
        User["Finance Users (AP Clerk, Controller, Auditor, Admin)"]
        CF["CloudFront + ALB (Origin-Verify Header)"]
        Web["web (Next.js Dashboard)"]
        User --> CF --> Web
    end

    subgraph Core["ClearLedger Core Services"]
        API["api (FastAPI: Fast-Path Matcher, OIDC/JWT, HITL)"]
        QLive[["SQS: reconciliation-exceptions + DLQ"]]
        QShadow[["SQS: shadow-fanout + DLQ"]]
        Worker["worker (LangGraph + MCP Client)"]
        Shadow["worker (Shadow Read-Only Runner)"]

        CF --> API
        Web --> API
        API --> QLive --> Worker
        API --> QShadow --> Shadow
    end

    subgraph Upstream["Customer Systems Boundary (Simulated in Dev/Demo)"]
        MCP["erp-mcp (MCP Server: Procurement, Subledger, Bank)"]
        Worker -->|MCP HTTP| MCP
        Shadow -->|MCP HTTP| MCP
    end

    subgraph ModelBoundary["Single-Egress Model & Retrieval Gateway"]
        GW["gateway (Tiered Router, Budgets, Circuit Breaker)"]
        Redis[("Redis (RPM/TPM Caps & Failover State)")]
        Anthropic["Anthropic Direct (Haiku / Sonnet)"]
        Bedrock["AWS Bedrock (Claude / Titan v2 Fallback)"]
        Voyage["Voyage AI (Finance Embeddings & Rerank)"]

        Worker --> GW
        Shadow --> GW
        GW --> Redis
        GW --> Anthropic
        GW -.->|Failover| Bedrock
        GW --> Voyage
    end

    subgraph Storage["Data & Audit Storage"]
        PG[("PostgreSQL 17 (clearledger + stand-in ERP schemas + pgvector)")]
        S3[("S3 Bucket (Invoices, MSAs, Immutable SOX Bundles)")]

        API --> PG
        API --> S3
        MCP --> PG
        MCP --> S3
        Worker --> PG
        Worker --> S3
        Shadow --> PG
    end

    subgraph Telemetry["Observability & Evaluation"]
        Obs["observability (OTel, Prometheus, Loki, Tempo, Grafana)"]
        LangSmith["LangSmith (Traces, Offline Evals, Online Judge)"]

        API --> Obs
        MCP --> Obs
        GW --> Obs
        Worker --> Obs
        GW --> LangSmith
        Worker --> LangSmith
    end
```

---

## 3. Service & Security Boundaries

| Service | Responsibility | Credential & Network Boundary |
| :--- | :--- | :--- |
| **`web`** (`apps/web`) | Next.js dashboard for exception triage, Controller approval workflows, SOX audit inspection, shadow parity, and executive metrics. | Public HTTPS via CloudFront/ALB; holds zero DB, AWS, or LLM credentials; sends user Bearer JWT to `api`. |
| **`api`** (`services/api`) | OIDC/JWT validation + RBAC/SoD enforcement, deterministic 2-way/3-way fast-path matching, REST endpoints, approval resume, SQS enqueueing. | Private/internal access to PostgreSQL, S3, and SQS; **zero LLM provider keys or Bedrock IAM access**. |
| **`erp-mcp`** (`services/erp-mcp`) | Standalone MCP server exposing Procurement, AP/AR Subledger, and Bank Feed read tools plus approval-gated `post_journal_entry`. | Internal-only over Docker / Cloud Map with bearer token auth; isolates agents from upstream ERP implementations. |
| **`gateway`** (`services/gateway`) | Single egress router for `/v1/chat` (Haiku/Sonnet tiering), `/v1/embed`, and `/v1/rerank`; Redis RPM/TPM limits, daily spend caps, and Anthropic -> Bedrock failover circuit breaker. | **Only** service permitted to hold Anthropic/Voyage API keys and AWS Bedrock IAM permissions; authenticates internal callers via `X-Gateway-Key`. |
| **`worker`** (`services/worker`) | Consumes `reconciliation-exceptions` and `shadow-fanout` SQS queues; runs the LangGraph state machine (`AsyncPostgresSaver`), MCP client calls, deterministic controls verifier, and S3 SOX bundle writer. | Calls `erp-mcp` and `gateway` internally; zero direct external LLM egress. |
| **`observability`** (`infra/observability`) | OpenTelemetry Collector, Prometheus, Alertmanager, Loki, Tempo, and Grafana dashboards (SLOs, SQS/DLQ lag, failover counts, spend, shadow parity). | Internal telemetry sink; Grafana exposed via authenticated route. |

---

## 4. Data, Storage & Retrieval Architecture

ClearLedger keeps all relational state, workflow checkpoints, and vector chunks in a single ACID **PostgreSQL 17** database (plus an encrypted **S3** bucket for raw documents and audit bundles), while drawing a hard boundary between ClearLedger's own data and simulated customer systems.

### 4.1 ClearLedger-Owned Data vs. Simulated Customer Databases (Schema Separation)

In a production customer deployment, procurement, accounting subledger, and bank data live in the customer's own external systems (such as SAP, NetSuite, and bank feeds), which ClearLedger reaches through MCP adapters. For local development, automated evaluation, and live demos, ClearLedger hosts realistic stand-ins for those three customer systems inside the same PostgreSQL instance—separated into distinct PostgreSQL schemas so ownership and integration boundaries remain explicit:

| Ownership | PostgreSQL Schema | What It Represents | Key Tables |
| :--- | :--- | :--- | :--- |
| **ClearLedger-Owned (Hosted by ClearLedger)** | `clearledger` | Application state, policy/contract retrieval store, reconciliation workflow checkpoints, controls, shadow parity, and SOX audit logs. | `policy_documents`, `document_chunks` (`vector(1024)`, `tsvector`, `pg_trgm`), `reconciliation_runs`, `reconciliation_exceptions`, `journal_entries`, `journal_entry_lines`, `dispute_memos`, `audit_events`, `shadow_comparisons`, LangGraph checkpoint tables |
| **Simulated Customer ERP (Stand-In)** | `procurement` | Stand-in for an upstream procurement ERP (SAP-style). Accessed by agents strictly through `erp-mcp`. | `entities`, `vendors` (with `bank_updated_at`), `purchase_orders`, `po_line_items`, `goods_receipts`, `gr_line_items` |
| **Simulated Customer Subledger (Stand-In)** | `subledger` | Stand-in for an upstream AP/AR accounting subledger (NetSuite-style). Accessed by agents strictly through `erp-mcp`. | `gl_accounts`, `fiscal_periods` (`open`/`closed`), `fx_rates`, `invoices`, `invoice_line_items`, `credit_memos` |
| **Simulated Customer Bank Feed (Stand-In)** | `bank` | Stand-in for bank settlement feeds and remittance advices. Accessed by agents strictly through `erp-mcp`. | `bank_transactions` |

**Why separate these schemas?** Keeping the stand-in customer tables in `procurement`, `subledger`, and `bank`—and restricting agent access to `erp-mcp` tool calls—means ClearLedger's core logic never couples directly to upstream ERP table structures. Replacing a simulated schema with a live SAP or NetSuite MCP server requires no rewrite of the reconciliation engine.

### 4.2 Legal Entities, Financial Precision & Document Storage

* **Legal Entities (`entity_code`) & Multi-Currency Modeling:** Large organizations typically operate multiple legal subsidiaries (known as *Company Codes* in SAP or *Subsidiaries* in NetSuite), each with its own base currency, fiscal calendar, approval limits, and statutory ledger. Every transaction is tagged with an `entity_code` (for example `US-HQ` in USD or `EU-SUB` in EUR) and an ISO-4217 currency code so FX conversions, fiscal-period checks, and journal entries stay scoped to the correct subsidiary.
* **Exact Arithmetic Storage:** All monetary columns use `NUMERIC(18, 4)` in SQL and Python `Decimal` in application code—never floating point.
* **Object Storage (S3):** Each environment provisions a dedicated encrypted S3 bucket storing raw invoice PDFs, unstructured lump-sum remittance emails, vendor MSA source documents, and immutable JSON SOX audit bundles (with versioning enabled, and optional Object Lock in `production`).

### 4.3 Retrieval Architecture & Swappable Ports

Different enterprise deployments face different infrastructure constraints: some teams prefer zero external SaaS dependencies (staying 100% inside AWS RDS and Bedrock), others standardize on a managed vector database like Pinecone, and automated CI tests must run offline at `$0` API cost.

To support these choices without changing reconciliation or agent code, ClearLedger isolates retrieval infrastructure behind typed Python **ports** (interfaces) in `packages/clearledger_core`, with concrete **adapters** selected via configuration:

| Port Interface | Default Adapter | Swappable Enterprise Adapter | Offline / CI Stub |
| :--- | :--- | :--- | :--- |
| **`VectorStore`** | `PgVectorStore` (PostgreSQL `pgvector` HNSW) | `PineconeStore` (managed vector DB) | In-memory store |
| **`EmbeddingProvider`** *(1024-dim)* | `VoyageEmbeddingProvider` (`voyage-finance-2` / `voyage-3.5`) | `BedrockTitanEmbeddingProvider` (AWS-native Titan v2) | `DeterministicTestEmbedder` |
| **`Reranker`** | `VoyageReranker` (`rerank-2.5`) | Custom / Bedrock reranker | `NoOpReranker` |

#### Two-Stage Hybrid Temporal Retrieval
Contract rates and accounting policies expire and get superseded. Retrieval runs in two stages so every cited clause is both **temporally valid** on the transaction date and **lexically exact** for SKUs, GL codes, and section numbers:

1. **Stage 1 — SQL Filter & Candidate Recall (PostgreSQL):** Filter strictly by `effective_from <= tx_date AND (effective_to IS NULL OR tx_date <= effective_to)` plus vendor/entity scope, then pull candidate chunks via `pgvector` HNSW (semantic) and `tsvector` + `pg_trgm` (exact tokens and typo tolerance).
2. **Stage 2 — Stateless Scoring, Fusion & Rerank (In-Process):** Score the filtered candidate pool with Okapi BM25 (`bm25s`), fuse dense and lexical rankings via Reciprocal Rank Fusion (RRF), and pass the top candidates through the `Reranker` port to return the top-5 cited clauses.

---

## 5. Authentication & Segregation of Duties

### 5.1 Authentication Approach (Customer SSO in Production, Embedded Demo IdP in Non-Prod)

ClearLedger is designed to plug directly into a customer's existing enterprise identity provider in production—ClearLedger never owns production user directories or passwords. At the same time, local development, CI tests, staging verification, and interactive demos need working role-based sign-in without the operational cost of running a separate identity server container (such as Keycloak).

ClearLedger resolves both needs with a **single RS256 OIDC/JWT verification code path**:

* **In Production (Customer SSO):** Point `OIDC_ISSUER_URL`, `OIDC_JWKS_URL`, `OIDC_AUDIENCE`, and claim-mapping settings at the customer's Okta, Microsoft Entra ID, Ping, or Keycloak instance. No code changes are required.
* **In Local, CI, Demo & Staging (`AUTH_MODE=demo_idp`):** A lightweight built-in OIDC-compliant token issuer inside `api` serves standard `/.well-known/openid-configuration` and `/.well-known/jwks.json` endpoints and mints real RS256-signed JWTs for four seeded personas (`alex.clerk`, `priya.controller`, `david.auditor`, `maya.admin`). A hard startup check refuses to boot if `AUTH_MODE=demo_idp` is ever enabled when `CLEARLEDGER_ENV=production`.

### 5.2 Role Mapping & Segregation of Duties (SoD)

After validating a Bearer JWT's signature, issuer, audience, and expiry, `api` runs a configurable `ClaimsMapper` adapter to translate external IdP group/role claims into ClearLedger's four domain roles:

| Role | Capabilities | Control Boundaries (SoD) |
| :--- | :--- | :--- |
| **`ap_clerk`** | View queue, triage exceptions, draft resolutions, approve minor items up to entity clerk cap (`$5,000`). | Cannot approve their own drafted journal entries; cannot approve above clerk cap or override fraud holds. |
| **`controller`** | Full approval/rejection authority, journal-entry posting, rollout-mode promotion (`shadow -> hitl_copilot -> auto_post`). | Every approval requires verified identity (`sub`) and is logged in the immutable SOX audit bundle. |
| **`auditor`** | Full read-only visibility across exceptions, journal entries, SOX audit bundles, and shadow parity logs. | Strictly read-only; all mutating API endpoints return `403 Forbidden`. |
| **`admin`** | System configuration, rollout policy settings, and non-prod chaos scenario triggers. | Administrative actions are audit-logged separately from accounting approvals. |

---

## 6. AWS Deployment Overview

ClearLedger deploys to AWS using a single **Terraform** codebase split into two layers: `infra/terraform/shared/` (account-wide resources created once and kept across environment lifecycles) and `infra/terraform/env/` (complete, isolated environments built from `demo.tfvars`, `staging.tfvars`, and `production.tfvars` profiles). Every environment is self-contained, promotes immutable commit-SHA container images from `staging` to `production`, and tears down cleanly when not in use.

### AWS Services Used & Rationale

| AWS Service | Scope | Why ClearLedger Uses It |
| :--- | :--- | :--- |
| **Amazon ECS (Fargate & Fargate Spot)** | Per environment | Runs all 6 services (`api`, `erp-mcp`, `gateway`, `worker`, `web`, `observability`) serverless without managing EC2 hosts; uses Fargate Spot in `demo` for low cost and multi-replica regular Fargate in `production` for availability. |
| **Amazon RDS (PostgreSQL 17)** | Per environment | Managed relational database hosting both ClearLedger tables (with `pgvector`, `pg_trgm`, and LangGraph checkpoints) and non-prod stand-in ERP schemas; Single-AZ in `demo`/`staging`, Multi-AZ with 7-day automated backups in `production`. |
| **Amazon ElastiCache (Redis)** | Per environment | Low-latency shared state for `gateway` RPM/TPM rate limiting, per-environment daily spend caps, and the Anthropic -> Bedrock failover circuit breaker; Single-node in `demo`/`staging`, replicated with failover in `production`. |
| **Amazon SQS (+ Dead-Letter Queues)** | Per environment | Decouples exception ingestion (`reconciliation-exceptions`) to absorb month-end close spikes and isolates parallel shadow evaluation (`shadow-fanout`) so candidate failures never affect live accounting. DLQs surface poison messages with alarms. |
| **Amazon S3 (+ S3 VPC Gateway Endpoint)** | Shared + Per environment | Shared bucket stores Terraform state with native S3 state locking (`use_lockfile = true`, no DynamoDB lock table). Per-environment encrypted buckets store raw invoice PDFs, remittance emails, MSAs, and immutable SOX audit bundles. A free S3 VPC Gateway Endpoint keeps `production` S3 traffic off NAT Gateways. |
| **Amazon CloudFront, ALB, ACM & Route 53** | Shared + Per environment | Route 53 manages DNS (`clearledger.appliedaieng.com`); ACM provides free TLS certificates; CloudFront terminates HTTPS globally and forwards only to the ALB using a secret `X-Origin-Verify` header enforced on ALB listener rules. |
| **Amazon VPC & NAT Gateways** | Per environment | Isolates each environment's network. `demo`/`staging` run tasks in public subnets to avoid NAT costs; `production` isolates all tasks and data stores in private subnets behind dual-AZ NAT Gateways. |
| **Amazon ECR** | Shared | Stores immutable commit-SHA container images (x86 and ARM) with vulnerability scanning on push and lifecycle policies keeping the last 20 tagged builds. |
| **AWS Secrets Manager** | Shared + Per environment | Holds shared external API keys (Anthropic, Voyage) readable *only* by `gateway`, plus per-environment generated DB passwords, internal `X-Gateway-Key` / `erp-mcp` tokens, and Grafana/admin credentials. |
| **AWS IAM (GitHub OIDC + Task Roles)** | Shared + Per environment | GitHub OIDC eliminates long-lived AWS keys in GitHub Actions, using a scoped deploy role limited to ClearLedger-managed resources. Per-service ECS task roles enforce least privilege (only `gateway` receives `bedrock:InvokeModel`). |
| **Amazon Bedrock** | On-demand (`gateway`) | Provides automatic AWS-native failover for Claude models when Anthropic Direct rate-limits or degrades, and supports optional AWS-native Titan v2 embeddings. |
| **Amazon CloudWatch Logs** | Per environment | Centralized container log retention (3 days `demo`, 7 days `staging`, 30 days `production`) and DLQ alarms alongside the in-environment OTel/Grafana observability task. |
