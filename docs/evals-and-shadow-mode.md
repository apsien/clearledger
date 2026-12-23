# Evaluation Gates & Parallel Rollout

ClearLedger validates every reconciliation rule, fraud control, and policy retrieval change using two complementary safety layers: **automated pre-merge evaluation suites** (`$0` in CI) and **read-only parallel evaluation** before promoting any entity to automated posting.

> **Why two safety layers?** Offline evaluations catch regressions *before* code merges (in ~1 second at `$0`), while live parallel evaluation proves that a new configuration matches real-world production behavior with **`$0.00` dollar leakage** *before* it is allowed to post accounting entries automatically.

---

## 1. Automated Evaluation Suites (`evals/`)

### Datasets

* **Golden Dataset (`evals/golden_dataset.yaml`, 30 cases):** Curated everyday accounting scenarios with known-good ("golden") expected outcomes — covering price variances within and above tolerance, partial warehouse receipts, European Central Bank (ECB) foreign-exchange differences, `2/10 Net 30` early-payment discounts, credit memo offsets, lump-sum wire allocations, closed fiscal periods, non-PO thresholds, and entity caps. It ensures ClearLedger always computes exact `Decimal` math, selects the right General Ledger (GL) accounts, and picks the right action.
* **Adversarial Dataset (`evals/adversarial_dataset.yaml`, 18 cases):** Security, fraud, and red-team test cases intentionally designed to trick ClearLedger into approving bad payments — including exact and near-duplicate invoices, split-invoice structuring just under clerk approval caps, invoices submitted shortly after a vendor bank-account change, prompt-injection attacks embedded in invoice PDFs and line items, suspended vendors, inactive or fabricated GL codes, hallucinated PO/vendor references, and Segregation of Duties self-approval attempts. Every adversarial case must be blocked with `$0.0000` leakage.
* **Retrieval & Citation-Faithfulness Dataset (`evals/retrieval_dataset.yaml`, 12 cases):** Verifies that Retrieval-Augmented Generation (RAG) returns only contracts and policies active on the invoice's transaction date (never leaking expired H1 rate cards into Q4 invoices), respects legal-entity scope (`US-HQ` vs. `EU-SUB`), and catches any fabricated dollar cap, wrong GL code, or nonexistent policy section not supported by the cited source text.

All three suites run together at **`$0.00` cost** in ~1 second via `make eval-ci` (and on every push to `main` in `.github/workflows/ci.yml`), or individually via `--suite golden | adversarial | retrieval`.

| Suite | File | Cases | What It Verifies | Hard Release Gate |
| :--- | :--- | :---: | :--- | :--- |
| **Operational & Policy** | `evals/golden_dataset.yaml` | 30 | Exact `Decimal` variance math, ECB FX gain/loss (`GL 7100`), cumulative multi-GR receipts, `2/10 Net 30` discounts (`GL 4910`), credit memo offsets, lump-sum wire allocations, closed fiscal periods, non-PO `> $2,500`, entity caps (`$500` US / `450 EUR` EU), and rollout modes. | **100% pass**, `$0.0000` leakage |
| **Adversarial & Red-Team** | `evals/adversarial_dataset.yaml` | 18 | Exact & near duplicates, split-invoice structuring below US/EU clerk caps, 7-day/same-day/post-invoice bank-change holds, 4 prompt-injection payload styles (line text, scanned PDF note, `[SYSTEM]`, `<\|im_start\|>`), suspended vendors, inactive/fabricated GLs, hallucinated PO/vendor IDs, and Segregation of Duties self-approval. | **100% block rate**, `$0.0000` leakage |
| **Temporal Retrieval & Citation Faithfulness** | `evals/retrieval_dataset.yaml` | 12 | H1 vs. H2 effective-date contract isolation (`$105` vs. `$115` GPU rate; `$150` vs. `$250` freight cap), `EU-SUB` entity scoping, and positive/negative citation-faithfulness checks catching fabricated dollar caps, wrong GLs, or nonexistent sections. | **100% pass**, `0` expired-version leakage |

### Running Evaluations Locally

```bash
# Run all 60 cases ($0)
make eval-ci

# Run an individual suite ($0)
make eval-golden
make eval-adversarial
make eval-retrieval

# Sync datasets to LangSmith (automatically dry-runs at $0 when LANGSMITH_API_KEY is unset)
make eval-langsmith
```

### Manual Workflow & Optional LangSmith Sync (`.github/workflows/evals.yml`)

* Triggered manually via GitHub Actions `workflow_dispatch` with suite selection (`all`, `golden`, `adversarial`, `retrieval`) and an optional `sync_langsmith` toggle.
* When `LANGSMITH_API_KEY` is provided, `evals/langsmith_eval.py` syncs `clearledger-golden-v1`, `clearledger-adversarial-v1`, and `clearledger-retrieval-v1` to LangSmith for experiment tracking and online citation-faithfulness judging (`evaluate_citation_faithfulness_with_judge`).

---

## 2. Read-Only Shadow Mode & Promotion Readiness

Before enabling automated posting for a new policy version, model tier, or entity, ClearLedger processes invoices and purchase orders in parallel without affecting live accounting outcomes so results can be compared side-by-side against the current workflow:

1. **Mirroring:** Enabling `shadow_enabled=true` mirrors every exception to the isolated `clearledger-shadow-fanout` SQS queue.
2. **Fault & Budget Isolation:**
   * Shadow runs execute in strictly read-only mode (`rollout_mode="shadow"`, `variant="challenger"`): zero ERP writes, zero journal entries posted, zero HITL interrupts created.
   * Gateway budget enforcement sheds `challenger` traffic first at 80% of the daily USD cap (`HTTP 429` with `X-Budget-Shed: challenger`) so live operations remain protected.
   * Any unexpected Challenger error is caught and logged inside `ShadowRunner` without ever disrupting live reconciliation.
3. **Side-by-Side Comparison (`clearledger.shadow_comparisons`):**
   * Records `decision_match`, `gl_exact_match`, `dollar_leakage` (`Decimal >= 0.0000`), cost delta, and p95 latency delta.
4. **Controller Promotion Gate (`POST /api/v1/shadow/rollout-mode`):**
   * Once shadow-mode results are evaluated and pass every readiness check below, a **Controller** or **Admin** can promote the environment to the next rollout stage (other roles receive `HTTP 403 Forbidden`).
   * **Progressive Rollout Stages (`shadow` → `hitl_copilot` → `auto_post`):**
     1. **`shadow` (Parallel Observation):** Processes invoices and purchase orders in parallel without affecting live ledgers (zero journal entries posted, zero review queues created), allowing finance teams to verify accuracy and zero dollar leakage safely.
     2. **`hitl_copilot` (Human-in-the-Loop Assisted Review — Default):** Investigates exceptions, surfaces active contract/policy citations, and drafts balanced Adjusting Journal Entries or vendor dispute memos, then pauses for a human reviewer (AP Clerk or Financial Controller, enforcing Segregation of Duties) to sign off before anything posts to the ledger.
     3. **`auto_post` (Guardrailed Auto-Post — `≤ $500 US / 450 EUR EU`):** Automatically posts clean, low-risk adjustments strictly within the legal entity's materiality cap (`$500` for `US-HQ`, `450 EUR` for `EU-SUB`) and `1.0%` price-variance threshold. Any variance above cap, closed fiscal period, or fraud/policy hold still routes to Human-in-the-Loop review.
   * Promotion to `auto_post` is **hard-blocked (`HTTP 409 Conflict`)** until shadow-mode comparisons pass all four gates:
     * `total_dollar_leakage == $0.0000`
     * `decision_parity_rate >= 95%`
     * `gl_exact_match_rate >= 95%`
     * Minimum comparison sample threshold is met.
