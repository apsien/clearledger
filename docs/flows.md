# ClearLedger Flows

Sequence diagrams for ClearLedger's primary operational, escalation, evaluation, and authentication workflows.

---

## 1. Happy Path — Deterministic 3-Way Match ($0 LLM)

Clean invoices where Purchase Order, Goods Receipt, Invoice, and Bank Settlement align within policy rounding tolerance reconcile synchronously in SQL/Python without touching SQS or any LLM.

```mermaid
sequenceDiagram
    autonumber
    participant Caller as API / Batch Trigger
    participant Matcher as Fast-Path Matcher (Python/SQL)
    participant DB as PostgreSQL (ERP + ClearLedger)
    participant Audit as SOX Audit Log

    Caller->>Matcher: Start reconciliation run (entity_code=US-HQ)
    Matcher->>DB: Fetch unmatched invoices, POs, goods receipts, and bank rows
    Matcher->>Matcher: Exact Decimal 3-way check (qty, unit price, tax, currency, vendor)
    Note over Matcher: Variance = $0.00 (or <= $0.05 rounding) and no anomaly flags
    Matcher->>DB: Mark invoice and bank row RECONCILED in one transaction
    Matcher->>Audit: Append audit_event (tier=1, llm_cost=$0.00, rule=exact_3way)
    Matcher-->>Caller: Return batch summary (reconciled_count, exceptions_queued=0)
```

---

## 2. Exception Investigation & Controller HITL Escalation

When an invoice fails exact matching (price variance, partial receipt, uncoded surcharge, expired rate, structuring anomaly, or unstructured remittance email), the worker investigates via `erp-mcp` and `gateway`, enforces deterministic accounting controls, pauses at a durable Postgres checkpoint for Controller review, and writes an immutable S3 SOX bundle on approval.

```mermaid
sequenceDiagram
    autonumber
    participant API as api (FastAPI)
    participant SQS as SQS (reconciliation-exceptions)
    participant W as worker (LangGraph + MCP Client)
    participant MCP as erp-mcp (MCP Server)
    participant GW as gateway (Claude + Voyage)
    participant DB as PostgreSQL + S3
    participant UI as web (Controller Queue)

    API->>SQS: Enqueue exception_id
    SQS->>W: Deliver exception message
    W->>MCP: get_invoice, get_purchase_order, list_goods_receipts, get_vendor_bank_history
    MCP-->>W: Cross-system ERP records and S3 PDF or remittance content
    W->>GW: Query rewrite and temporal hybrid retrieval (effective_from <= invoice_date <= effective_to)
    GW-->>W: Top-5 active MSA and GAAP policy clauses (with section_ref)
    W->>GW: Variance investigation (calling verified Python Decimal tools only)
    GW-->>W: Structured proposal (PROPOSE_AJE, DRAFT_VENDOR_DISPUTE, or ESCALATE)
    W->>W: Deterministic controls check (debits==credits, open period, dup/structuring/bank check)
    Note over W: Exceeds auto-post cap or triggers fraud/policy control -> LangGraph interrupt()
    W->>DB: Save checkpoint and status=PENDING_APPROVAL
    UI->>API: Controller reviews evidence, contract clauses, and JE preview -> APPROVE
    API->>API: Validate JWT role=controller and Segregation of Duties (approver != creator)
    API->>W: Resume checkpoint with signed approval token
    W->>MCP: post_journal_entry (signed approval token verified)
    W->>DB: Write immutable SOX Audit Bundle to S3 and append audit_event
```

---

## 3. Parallel Shadow Evaluation & Promotion Gate

Every incoming exception can be mirrored asynchronously to a candidate configuration (`shadow-fanout`) running strictly read-only with an isolated budget cap, so live accounting outcomes and latency are never impacted.

```mermaid
sequenceDiagram
    autonumber
    participant API as api (FastAPI)
    participant QLive as SQS reconciliation-exceptions
    participant QShadow as SQS shadow-fanout
    participant LiveW as Live Worker
    participant ShadowW as Shadow Worker (Read-Only)
    participant GW as gateway (Isolated Budget)
    participant Comp as Shadow Comparator + Postgres

    API->>QLive: Enqueue exception (variant=live)
    API->>QShadow: Mirror exception (variant=shadow)
    QLive->>LiveW: Process live workflow (HITL or guardrailed posting)
    LiveW->>Comp: Record live outcome, GL codes, cost, and latency
    QShadow->>ShadowW: Process candidate workflow (read-only, no JE posts or alerts)
    ShadowW->>GW: Model and RAG calls under shadow budget bucket (sheds load first)
    GW-->>ShadowW: Candidate proposal
    ShadowW->>Comp: Record candidate outcome and compute parity metrics
    Note over Comp: Tracks Decision Agreement, GL Exact-Match, $0.00 Dollar Leakage gate, Cost and p95 Delta
```

---

## 4. OIDC/JWT Authentication & Segregation of Duties

Identical RS256 JWT validation and RBAC enforcement run across local, CI, demo, staging, and production.

```mermaid
sequenceDiagram
    autonumber
    participant User as Finance User
    participant Web as web (Next.js)
    participant IdP as Enterprise SSO (or Demo IdP in non-prod)
    participant API as api (FastAPI)

    User->>Web: Open ClearLedger and sign in
    Web->>IdP: OIDC sign-in flow (or Demo Persona selection in non-prod)
    IdP-->>Web: RS256 signed JWT
    Web->>API: POST /api/v1/exceptions/{id}/decision (Bearer JWT)
    API->>IdP: Fetch and cache JWKS public keys (/.well-known/jwks.json)
    API->>API: Verify signature, issuer, audience, and expiry
    API->>API: ClaimsMapper -> role (ap_clerk, controller, auditor, admin)
    API->>API: Enforce RBAC and SoD (auditor read-only, approver != creator, cap checks)
    API-->>Web: 200 OK (or 403 Forbidden with audit log entry)
```
