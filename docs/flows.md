# ClearLedger Flows

> **Prefer interactive, zoomable diagrams?** Open **[docs/flows.html](flows.html)** in any browser for high-resolution vector sequence diagrams with click-to-enlarge zoom.

This guide walks through ClearLedger's five core runtime flows in plain language—from automatically reconciling clean invoices in verified code, to investigating exceptions with human Controller sign-off, to safely testing workflow changes in parallel, enforcing Segregation of Duties, and surviving AI provider outages.

---

## At a Glance: Which Flow Applies When?

| Flow | When It Runs | Uses an AI Model? | Writes to the Accounting Ledger? |
| :--- | :--- | :---: | :--- |
| **1. Fast-Path 3-Way Match** | Clean invoice matching its Purchase Order (PO), Goods Receipt, and Bank settlement within `$0.05` rounding | **No (verified code only)** | Marks invoice & bank row reconciled immediately |
| **2. Exception Investigation & Controller Review** | Price/quantity variance, partial receipt, uncoded surcharge, lump-sum wire, or fraud/policy hold | Yes (via `gateway` only) | Only after deterministic control checks + Controller sign-off |
| **3. Parallel Evaluation (Shadow Mode) & Promotion Gate** | Shadow mode is turned on to test a new model, prompt, or rule alongside live operations | Yes (separate isolated budget) | **Never** (strictly read-only comparison) |
| **4. Authentication & Segregation of Duties** | Every user or automation request reaching the API | No | Enforces role permissions and `approver != preparer` |
| **5. Model Gateway Failover & Budget Protection** | Primary AI provider rate-limits/fails (`429`/`529`) or daily AI spend approaches its cap | Routes seamlessly to AWS Bedrock | No |

---

## 1. Happy Path — Deterministic 3-Way Match (No AI Model)

**What is 3-way matching?** Before paying or closing a vendor invoice, finance teams check three independent records (plus the bank settlement):
1. **Purchase Order (PO):** What the company agreed to buy and at what price.
2. **Goods Receipt:** What the warehouse or receiving team confirmed actually arrived.
3. **Vendor Invoice (and Bank Statement):** What the vendor billed and what settled in the bank.

Roughly **70–85%** of invoices match all three records cleanly (exact match or within a `$0.05` penny-rounding tolerance) with zero fraud or policy flags. ClearLedger reconciles these synchronously inside the `api` service using verified SQL and exact Python `Decimal` arithmetic—never placing them on a queue and never invoking an AI model.

```mermaid
sequenceDiagram
    autonumber
    participant Caller as Web UI / Scheduled Batch
    participant API as api (Fast-Path Matcher)
    participant DB as PostgreSQL (ERP + ClearLedger)
    participant Audit as Audit Event Log

    Caller->>API: Start reconciliation run (entity_code=US-HQ)
    API->>DB: Load unmatched invoices, POs, goods receipts, and bank rows
    API->>API: Run exact Python Decimal 3-way check (qty, price, tax, currency, vendor)
    Note over API: Variance = $0.00 (or <= $0.05 rounding) and zero fraud/policy flags
    API->>DB: Mark invoice and bank row RECONCILED in a single transaction
    API->>Audit: Append audit_event (ai_cost=$0.00, rule=exact_3way)
    API-->>Caller: Return batch summary (reconciled_count, exceptions_queued=0)
```

> **Why it works this way:** Anything that can be verified deterministically stays in plain, tested code. Keeping clean invoices out of queues and AI pipelines delivers sub-second batch completion, zero risk of AI error on routine matches, and `$0.00` model cost.

---

## 2. Exception Investigation & Controller Review

Whenever an invoice fails exact 3-way matching—such as a unit-price overbilling, partial shipment, uncoded freight charge, expired vendor rate card, split-invoice structuring anomaly, recent vendor bank change, or an unstructured lump-sum wire remittance—`api` places the exception onto an **Amazon SQS** (Simple Queue Service) queue.

The background `worker` service picks up the exception and runs a durable **LangGraph** workflow:
1. **Gather ERP evidence (`erp-mcp`):** Calls typed, read-only tools on the **ERP Model Context Protocol (`erp-mcp`)** adapter to fetch the invoice, PO, goods receipts, vendor bank-change history, and any invoice PDFs or remittance emails stored in **Amazon S3**.
2. **Look up active policies (Temporal RAG):** Queries `gateway` to retrieve only the vendor Master Services Agreement (MSA) rate cards and Generally Accepted Accounting Principles (GAAP) policies that were legally in effect on the **invoice date** (`effective_from <= invoice_date <= effective_to`), ignoring expired or superseded contracts.
3. **Reason & compute safely:** Proposes an action—**Adjusting Journal Entry (`PROPOSE_AJE`)**, **Vendor Dispute (`DRAFT_VENDOR_DISPUTE`)**, or **Control/Fraud Escalation (`ESCALATE`)**—using verified Python `Decimal` math helpers rather than letting an AI model do arithmetic in prose.
4. **Deterministic control checks & Human-in-the-Loop pause:** Deterministic Python code verifies `debits == credits`, checks that the accounting period is open, and blocks duplicate, structuring, prompt-injection, or recent-bank-change traps. If the variance exceeds auto-post limits or triggers any control rule, the workflow pauses at a durable PostgreSQL checkpoint (`AWAITING_HITL` — Awaiting Human-in-the-Loop review).
5. **Controller approval & immutable evidence:** A **Controller** reviews the evidence, cited contract sections, and General Ledger (GL) preview in the web UI and clicks **Approve**. The `api` verifies the Controller's role and **Segregation of Duties (SoD)** (`approver != preparer`), resumes the checkpoint with a short-lived cryptographic **HS256** approval token, posts the journal entry through `erp-mcp`, and writes a tamper-evident **SHA-256** audit bundle to S3.

```mermaid
sequenceDiagram
    autonumber
    participant API as api (FastAPI)
    participant SQS as SQS (reconciliation-exceptions)
    participant W as worker (LangGraph Workflow)
    participant MCP as erp-mcp (ERP Adapter)
    participant GW as gateway (AI & Policy Search)
    participant DB as PostgreSQL + S3
    participant UI as web (Controller Review Queue)

    API->>SQS: Enqueue exception_id
    SQS->>W: Deliver exception message
    W->>MCP: Fetch invoice, PO, goods receipts, bank history & S3 PDF/email
    MCP-->>W: Structured ERP records & parsed document content
    W->>GW: Temporal policy search (effective_from <= invoice_date <= effective_to)
    GW-->>W: Top-5 active MSA & GAAP clauses (with exact section_ref)
    W->>GW: Investigate variance (using verified Python Decimal tools)
    GW-->>W: Proposed action (PROPOSE_AJE, DRAFT_VENDOR_DISPUTE, or ESCALATE)
    W->>W: Deterministic controls (debits==credits, open period, fraud/bank/dup checks)
    Note over W: Exceeds materiality cap or triggers control hold -> Durable pause
    W->>DB: Save LangGraph checkpoint & mark status=AWAITING_HITL
    UI->>API: Controller inspects evidence, citations & GL lines -> APPROVE
    API->>API: Verify JWT role=controller & Segregation of Duties (approver != preparer)
    API->>W: Resume paused checkpoint with signed HS256 approval token
    W->>MCP: post_journal_entry (verifies signed approval token)
    W->>DB: Write immutable SHA-256 audit bundle to S3 & append audit_event
```

> **Why it works this way:** Separating investigation from ledger posting—and saving the pause state in PostgreSQL—ensures that a worker crash or restart never loses an open review, and no journal entry can ever post without cryptographic proof of Controller sign-off.

---

## 3. Parallel Evaluation (Shadow Mode) & Promotion Gate

**What is Shadow Mode (parallel evaluation)?** Before finance teams trust a new AI model, prompt revision, or policy rule with real accounting entries—or before enabling **Guardrailed Auto-Post** (`auto_post`) for small, low-risk adjustments—they turn on **Shadow Mode** (`shadow`).

When Shadow Mode is enabled, every incoming exception is sent to **two independent SQS queues** at once:
1. **`reconciliation-exceptions` (Live Path):** Continues operating normally (sending exceptions to human review or the current approved rollout mode).
2. **`shadow-fanout` (Parallel Evaluation Path):** Runs the candidate workflow in a strictly **read-only Parallel Runner** that is physically prevented from posting journal entries or modifying ERP records.

Both pipelines analyze the exact same invoice independently. ClearLedger's **Comparator** then scores every side-by-side pair on three metrics:
* **Decision Agreement:** Did the candidate choose the same action (e.g., hold, dispute, or adjust) as the verified baseline?
* **Exact General Ledger (GL) Coding Match:** Did it propose the exact same debit/credit GL account numbers and amounts?
* **Dollar Leakage:** Any dollar discrepancy where the candidate would have mistakenly approved a blocked/fraudulent invoice or overpaid/under-accrued.

Promotion to **Guardrailed Auto-Post** requires **`$0.00` Dollar Leakage** and **`>= 95%` agreement** across evaluated comparisons. Even `$0.01` of dollar leakage causes the promotion API to reject the change with `HTTP 409 Conflict`.

```mermaid
sequenceDiagram
    autonumber
    participant API as api (FastAPI)
    participant QLive as SQS (reconciliation-exceptions)
    participant QShadow as SQS (shadow-fanout)
    participant LiveW as Live Worker
    participant ParallelW as Parallel Runner (Read-Only)
    participant GW as gateway (Isolated Budget)
    participant Comp as Comparator + PostgreSQL

    API->>QLive: Enqueue exception (live workflow)
    API->>QShadow: Mirror duplicate copy (parallel evaluation)
    QLive->>LiveW: Process live workflow (review queue or current policy)
    LiveW->>Comp: Record live decision, GL lines, cost & latency
    QShadow->>ParallelW: Process candidate workflow (read-only, zero ERP writes)
    ParallelW->>GW: Model & policy calls under isolated budget (sheds first at 80%)
    GW-->>ParallelW: Candidate recommendation & GL coding
    ParallelW->>Comp: Score Decision Agreement, Exact GL Match & Dollar Leakage
    Note over Comp: Promotion to Guardrailed Auto-Post requires $0.00 Dollar Leakage & >= 95% match
```

> **Why it works this way:** Finance teams get real production proof before turning on automated posting. Candidate bugs or AI budget limits are completely isolated from live operations, and the `$0.00` dollar-leakage gate prevents unsafe rollouts automatically.

---

## 4. Authentication & Segregation of Duties (SoD)

Every request reaching ClearLedger's API is authenticated with a cryptographically signed **JSON Web Token (JWT)** issued via **OpenID Connect (OIDC)** and signed using **RS256** (asymmetric public/private key signatures):
* In **production**, ClearLedger connects directly to your organization's enterprise **Single Sign-On (SSO)** provider (such as Okta, Microsoft Entra ID, Ping Identity, or Keycloak).
* In **local, CI, and demo** environments, ClearLedger includes a lightweight **Demo Identity Provider (Demo IdP)** that issues real RS256 tokens for 1-click persona switching—running the **exact same verification code** as production (and hard-blocked from starting in production).

Once `api` verifies the token signature against the provider's **JSON Web Key Set (JWKS)** public keys, it enforces both **Role-Based Access Control (RBAC)** and **Segregation of Duties (SoD)**:
* **AP Clerk (`ap_clerk`):** Can run reconciliations, inspect exceptions, and prepare adjustments, but cannot approve journal entries or change rollout policy.
* **Controller (`controller`):** Can approve or reject exceptions and manage rollout policy, **except** on entries they prepared themselves (`approver_id != preparer_id`).
* **Auditor (`auditor`):** Strictly read-only across dashboards, journal entries, and SOX audit bundles.
* **Admin (`admin`):** System administration; cannot self-approve journal entries.

```mermaid
sequenceDiagram
    autonumber
    participant User as Finance User
    participant Web as web (Next.js Dashboard)
    participant IdP as Enterprise SSO (or Demo IdP in non-prod)
    participant API as api (FastAPI)

    User->>Web: Open ClearLedger and sign in
    Web->>IdP: OIDC sign-in (or 1-click Demo Persona in non-prod)
    IdP-->>Web: RS256-signed Bearer JWT
    Web->>API: POST /api/v1/exceptions/{id}/decision (Authorization: Bearer JWT)
    API->>IdP: Fetch & cache public signing keys (/.well-known/jwks.json)
    API->>API: Verify RS256 signature, issuer, audience & expiry
    API->>API: Map claims to role (ap_clerk, controller, auditor, admin)
    API->>API: Enforce RBAC & SoD (auditor read-only, approver != preparer, caps)
    API-->>Web: 200 OK (or 403 Forbidden + immutable audit event)
```

---

## 5. Model Gateway Failover & Budget Protection

No ClearLedger service holds raw AI provider keys except `services/gateway`. Centralizing all model, embedding, and reranking traffic behind one gateway gives ClearLedger three production resilience guarantees coordinated via **Redis**:

1. **Rate-Limit & Daily Spend Enforcement:** Tracks **Requests Per Minute (RPM)**, **Tokens Per Minute (TPM)**, and exact micro-dollar daily spend in Redis so runaway loops or month-end bursts can never cause surprise AI bills.
2. **Priority Budget Shedding (Protecting Live Operations):** Once daily spend reaches **80%** of the configured cap, the gateway sheds non-critical **parallel evaluation (`shadow`)** traffic first (`HTTP 429 Too Many Requests`), reserving the remaining 20% strictly for live accounting operations.
3. **Automatic Circuit-Breaker Failover:** If the primary **Anthropic Direct** API returns consecutive `429`/`529` overload or network errors, the gateway retries with jittered backoff, then trips a **Redis circuit breaker** (opening it for a cooldown window) and automatically routes requests to **Amazon Web Services (AWS) Bedrock** using the gateway's IAM task role—with zero code changes or manual intervention.

```mermaid
sequenceDiagram
    autonumber
    participant W as worker (Live or Parallel)
    participant GW as gateway (Central AI Router)
    participant Redis as Redis (Budgets & Circuit Breaker)
    participant Anth as Anthropic Direct (Primary)
    participant Bed as AWS Bedrock (Failover)
    participant Obs as OTel / Prometheus / Grafana

    W->>GW: POST /v1/chat (X-Gateway-Key, tier=reasoning, variant=live)
    GW->>Redis: Check RPM/TPM rate limit & daily micro-USD spend cap
    Note over GW,Redis: At >= 80% daily cap, parallel traffic sheds first (HTTP 429) while live continues
    GW->>Anth: Call primary Claude model (jittered retry on 429/529)
    Anth-->>GW: 529 Overloaded / consecutive failures
    GW->>Redis: Trip Anthropic circuit breaker (open for cooldown window)
    GW->>Bed: Automatic failover via ECS IAM role (us.anthropic.claude-*)
    Bed-->>GW: Model response & token usage
    GW->>Redis: Record exact micro-dollar spend
    GW->>Obs: Emit gateway_requests_total(failover=true), cost_usd & latency_ms
    GW-->>W: 200 OK (X-Gateway-Failover: true, X-Gateway-Cost-USD)
```

> **Why it works this way:** External API keys never leave a single hardened container, provider outages degrade gracefully to AWS Bedrock instead of halting month-end close, and every failover event immediately fires the `ClearLedgerLlmFailoverActive` alert in Prometheus and Grafana.
