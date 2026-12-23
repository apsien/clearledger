# ClearLedger

**Autonomous Financial Reconciliation & Controls Platform**

ClearLedger helps finance teams process, match, and reconcile vendor invoices, purchase orders, goods receipts, and bank settlements across multiple legal entities (`US-HQ` in USD, `EU-SUB` in EUR) — automatically reconciling clean transactions at `$0` AI cost, investigating variances against active vendor contracts and accounting policies, blocking fraud/policy violations, and generating verifiable audit records.

---

## What ClearLedger Does for Finance Teams

| Workspace View | Who Uses It | What It Does |
| :--- | :--- | :--- |
| **Executive Overview** | Controller, CFO, Auditor | Live counts of Reconciled Invoices, Open Exceptions, Active Control Holds, Posted Journal Entries, Straight-Through Match Rate, and estimated analyst hours saved across entities. |
| **Exception Review Queue** | AP Clerk, Financial Controller | Split-pane triage queue showing flagged variances, active contract & GAAP policy citations, balanced debit/credit Adjusting Journal Entry previews, dispute notices, and Segregation-of-Duties sign-off. |
| **Journal Entries** | Controller, Auditor | Ledger view of posted balanced adjusting entries with preparer, approver, GL account lines, and entity/period scoping. |
| **Audit & Evidence** | Auditor, Controller | Filterable immutable audit log with inline JSON inspection and one-click `.json` download of SHA-256 verified evidence bundles stored in S3. |
| **Parallel Rollout** | Financial Controller, Admin | Evaluate workflow changes in parallel without affecting live ledgers, requiring `$0.00` dollar leakage and `>= 95%` agreement before enabling guardrailed auto-posting (`<= $500 US / 450 EUR EU`). |

---

## Core Design Principles

1. **Exact Math & Rules in Code; AI Only for Judgment & Unstructured Documents:** Totals, line-item math, FX conversions, tax tolerances, clean 2-way/3-way matching, duplicate/structuring checks, and balanced journal-entry checks run strictly in verified SQL and Python (`Decimal`). AI models are used only for unstructured invoice PDFs/remittance emails, contract interpretation, and dispute drafting.
2. **Date-Accurate Policy & Contract Lookup:** Every policy or vendor rate-card lookup enforces `effective_from <= transaction_date <= effective_to` in PostgreSQL before combining dense financial embeddings with exact keyword matching (`tsvector` + Okapi BM25) and reranking — preventing expired contracts from leaking into decisions.
3. **Controls, Segregation of Duties & Zero-Leakage Gates:** Hard accounting invariants (`debits == credits`, open fiscal periods, active GL codes, `approver != preparer`), built-in fraud traps, immutable SHA-256 audit bundles, and progressive rollout (`Parallel Observation → Assisted Review → Guardrailed Auto-Post`).

---

## Quality & Control Gates (Shipped)

* **Automated Test Suite (`make test`):** 56 unit, security, Terraform, and workflow integrity tests + live PostgreSQL/Redis/Moto integration tests.
* **Offline Evaluation Gates (`make eval-ci`, `$0.00`):** 60 curated cases — **30** operational/policy, **18** adversarial/fraud red-team, **12** temporal retrieval & citation-faithfulness — enforcing **100% pass**, **100% adversarial block**, **`$0.0000` dollar leakage**, and **`0` expired-contract leakage** on every CI run.
* **Dual Observability (`make up-obs`):** OpenTelemetry Collector, Prometheus + 5 financial-control alert rules, Alertmanager, Loki, Tempo, and 3 pre-provisioned Grafana dashboards.

---

## Quick Start (Local Stack)

```bash
# 1. Install pinned Python 3.12 (uv) and Next.js (pnpm) dependencies
cp .env.example .env
make install

# 2. Boot PostgreSQL 17, Redis, Moto (S3/SQS), and all 5 ClearLedger services
make up
make init-aws
make migrate
make seed
make index-policies

# 3. Open the finance workspace in your browser
#    http://localhost:20300  (Demo personas: Alex Rivera, Priya Patel, David Kim, Maya Admin)
```

* Optional local observability stack (Grafana at `http://localhost:20301`, Prometheus, Loki, Tempo): `make up-obs` / `make down-obs`
* Run all local quality gates (lint, strict typecheck, tests, 60-case evals, web build): `make check`
* Validate AWS Terraform offline (`$0`): `make tf-fmt && make tf-validate`

---

## Documentation Guide

Start with the **Visual Architecture Guide** (`open docs/architecture.html` in any browser) for clean, high-resolution system diagrams, then dive into the topic guides below:

* **[Visual Architecture Guide (HTML + Diagrams)](docs/architecture.html)** — Best starting point: interactive layout with custom vector diagrams covering invoice flow, service security boundaries, schema ownership, RAG ingestion & runtime retrieval, controls/rollout, and AWS deployment.
* **[Visual Core Flows Guide (HTML + Sequence Diagrams)](docs/flows.html)** — Self-contained walkthrough of all 5 runtime flows: 3-way matching, exception investigation & Controller review, parallel evaluation (shadow mode), OIDC/SoD authentication, and Anthropic → AWS Bedrock gateway failover.
* **[Visual Data Model & Seeding Guide (HTML + ERDs)](docs/data-model-and-seeding.html)** — Interactive four-schema overview, full Entity-Relationship Diagrams for all 22 tables, Good vs. Operational vs. Adversarial datasets, and digital/scanned PDF generation.
* **[Visual Observability & Alerting Guide (HTML + Diagrams)](docs/observability.html)** — Plain-language guide to OpenTelemetry, Prometheus, Alertmanager, Grafana Tempo, Grafana Loki, and Grafana, with telemetry flow, trace-to-log correlation, 3 pre-built dashboards, and 5 financial-control alert rules.
* [Architecture Blueprint (Markdown)](docs/architecture.md) — Concise Markdown architecture reference.
* [Core Flows & Sequence Diagrams](docs/flows.md) — Step-by-step sequence diagrams for fast-path matching, exception escalation, parallel rollout, auth/SoD, and gateway failover.
* [Data Model & Synthetic Seeding (Markdown)](docs/data-model-and-seeding.md) — Markdown reference for schemas, PDF generation, and YAML scenario packs.
* [Evaluation Gates & Parallel Rollout](docs/evals-and-shadow-mode.md) — 60-case `$0` CI evaluation suites, citation-faithfulness checks, and parallel rollout promotion gates.
* [Building & Running Locally](docs/building-running.md) — Prerequisites, first-5-minute walkthrough, `20xxx` local ports, and Grafana/Tempo/Loki usage.
* [Deploying to AWS](docs/deploy-to-aws.md) — Terraform shared/env deployment, GitHub Actions OIDC promotion (`staging → production`), cost estimates, and operational drills.
* [Repository Workflow & CI](docs/repo.md) — Branching, merge gates, GitHub Actions security baseline, and directory layout.
* [Implementation Log](docs/implementation.md) — Chronological record of all shipped phases (`0A`–`7D`) and engineering trade-offs.
