# Deploying ClearLedger to AWS

> **Want to see the cloud topology first?** Open **[docs/architecture.html](architecture.html)** (Section 07 — AWS Cloud Architecture) for an interactive diagram of the VPC, ECS services, CloudFront routing, and IAM boundaries.

ClearLedger runs on **Amazon Web Services (AWS)** (with **Amazon CloudFront**, **AWS Certificate Manager (ACM)** TLS certificates, and **Amazon Route 53** global Domain Name System (DNS)) using two independent Terraform roots (default workload region `us-east-2`, configurable via `AWS_REGION`; CloudFront ACM certificates are managed automatically by Terraform):

* **`infra/terraform/shared/`** — One-time account-level resources that outlive individual environments: 6 immutable **Amazon Elastic Container Registry (ECR)** repositories, Route 53 hosted zone, `clearledger/shared/api-keys` secret shell, and **GitHub OpenID Connect (OIDC)** **Identity and Access Management (IAM)** roles.
* **`infra/terraform/env/`** — Complete, isolated per-environment deployments (`demo`, `staging`, `production`) driven by `infra/terraform/environments/<profile>.tfvars`.

Every environment can be created and destroyed cleanly on demand without touching shared resources or other environments.

---

## 1. Environment Profiles & Estimated AWS Cost

ClearLedger ships with three ready-to-use environment profiles:

* **`demo`** (`https://app.clearledger.appliedaieng.com`, API/Grafana at `https://api.app.clearledger.appliedaieng.com`, with 301 redirect from `demo.clearledger.appliedaieng.com`; apex `clearledger.appliedaieng.com` permanently serves the GitHub Pages landing & tour site) — Lean, low-cost profile running on **Elastic Container Service (ECS) Fargate Spot** for quick testing, live walkthroughs, and demos. Uses the embedded Demo Identity Provider (`demo_idp`) with a shared demo password.
* **`staging`** (`https://staging.clearledger.appliedaieng.com`, API/Grafana at `https://api.staging.clearledger.appliedaieng.com`) — Pre-production verification environment targeted by GitHub Actions deployments (`deploy-staging.yml`) on regular Fargate capacity before promoting to production.
* **`production`** (`https://production.clearledger.appliedaieng.com`, API/Grafana at `https://api.production.clearledger.appliedaieng.com`) — High-availability **Multi-Availability-Zone (Multi-AZ)** deployment in private subnets with **Network Address Translation (NAT)** Gateways, redundant compute, 7-day database backups, **Amazon Simple Storage Service (S3)** 7-year Governance Object Lock, and enterprise **OIDC** Single Sign-On only (`demo_idp` hard-blocked). Promoted exclusively from verified `staging` image tags.

| Parameter | `demo` | `staging` | `production` |
| :--- | :--- | :--- | :--- |
| **Compute (ECS Fargate)** | Public subnets, Fargate Spot (1x each) | Public subnets, Regular Fargate (1x each) | Private subnets + 2 NAT Gateways, Regular Fargate (2x `api`/`gateway`/`web`, 1x others) |
| **RDS PostgreSQL 17** | `db.t4g.micro`, Single-AZ, 1d backup | `db.t4g.micro`, Single-AZ, 1d backup | `db.t4g.small`, Multi-AZ, 7d backup |
| **ElastiCache Redis 7.1** | `cache.t4g.micro`, 1 node | `cache.t4g.micro`, 1 node | `cache.t4g.small`, 2-node failover |
| **S3 Artifacts Bucket** | Encrypted, versioned, private | Encrypted, versioned, private | Encrypted, versioned, 7-year Object Lock |
| **Authentication** | `demo_idp` (shared password) | `demo_idp` (generated admin password) | Enterprise OIDC only (`demo_idp` blocked) |
| **Grafana Access** | 1-click read-only Viewer + Explore (`admin` in Secrets Manager) | Admin login required (Secrets Manager) | Admin login required (Secrets Manager) |
| **Est. Cost (running)** | **~$0.13–$0.15 / hr** | **~$0.22–$0.25 / hr** | **~$0.42–$0.46 / hr** |
| **Est. Cost (destroyed)** | **$0** *(shared ~$1.15/mo total)* | **$0** | **$0** |

---

## 2. One-Time Account Bootstrap

Prerequisites: AWS CLI v2 authenticated to the target account, Terraform `>= 1.10`, and Docker.

### Step 2.1 — Create the Terraform State Bucket
```bash
AWS_REGION=<aws-region> make aws-bootstrap
```
Creates `s3://clearledger-tfstate-<account_id>` in your target region (defaults to `us-east-2` if `AWS_REGION` is omitted) with versioning, AES256 encryption, and public access blocked. Terraform uses native S3 lockfiles (`use_lockfile = true`) with no DynamoDB table.

### Step 2.2 — Apply Shared Resources
By default, `infra/terraform/shared/` reuses an existing `token.actions.githubusercontent.com` GitHub OIDC provider in the AWS account, targets `github_repo = "apsien/clearledger"`, and creates the Route 53 zone `domain_name = "clearledger.appliedaieng.com"`.

* If this AWS account does **not** already have a GitHub OIDC provider, pass `-var="create_github_oidc_provider=true"` once.
* If deploying from a different repository or domain, override `-var="github_repo=<owner>/<repo>"` and `-var="domain_name=<your-domain>"`.

```bash
AWS_REGION=<aws-region> make aws-shared
```
Record the printed `route53_name_servers` output and add the 4 Name Server (NS) records for your subdomain at your parent DNS registrar.

### Step 2.3 — Upload Model API Keys to Secrets Manager
Never commit API keys or `.env` files. Export them in your shell and upload directly to `clearledger/shared/api-keys`:
```bash
export ANTHROPIC_API_KEY="sk-ant-..."
export VOYAGE_API_KEY="pa-..."
export LANGSMITH_API_KEY="lsv2_..."   # optional
AWS_REGION=<aws-region> make aws-api-keys
```

### Step 2.4 — Configure GitHub Repository Variables & Environments
In GitHub **Settings → Secrets and variables → Actions → Variables**:
* `AWS_ACCOUNT_ID` — 12-digit AWS account ID
* `AWS_REGION` — `<aws-region>`

In GitHub **Settings → Environments**, create:
* `demo`
* `staging`
* `production` *(recommended: add required reviewer approval; set environment variables `PROD_OIDC_ISSUER_URL`, `PROD_OIDC_JWKS_URL`, `PROD_OIDC_AUDIENCE`, `PROD_OIDC_ROLE_CLAIM`)*

Zero static AWS access keys are stored in GitHub — all workflows authenticate via short-lived OIDC tokens using `clearledger-github-push` (CI image builds on `main`) and the scoped `clearledger-github-deploy` role (bounded to `clearledger-<env>-*` IAM roles).

---

## 3. Deploying via GitHub Actions (Recommended Promotion Flow)

1. **Build & Push Immutable Images (`.github/workflows/ci.yml`):**
   Merging/pushing to `main` runs `python` (lint, strict mypy, pytest, `$0` 60-case eval gates), `web`, `terraform` (`fmt` + `validate`), and `docker`. Once all gates pass and `AWS_ACCOUNT_ID` is set, `push-images` builds and pushes all 6 services tagged with the immutable short git Secure Hash Algorithm (SHA) commit hash (`<short-sha>`).
2. **Deploy to Staging (`.github/workflows/deploy-staging.yml`):**
   Trigger **Actions → Deploy to Staging → Run workflow** (optionally toggle `seed_demo_data = true` on a fresh environment). This applies `staging.tfvars`, waits for all 6 ECS services to stabilize, runs `alembic upgrade head` via `scripts/aws/run-ecs-task.sh`, optionally seeds & indexes policies, and runs HTTPS smoke checks.
3. **Promote to Production (`.github/workflows/promote-prod.yml`):**
   Trigger **Actions → Promote to Production → Run workflow** with the exact `image_tag` verified on staging. The workflow refuses to proceed unless `https://api.staging.clearledger.appliedaieng.com/healthz` is live and serving that exact `git_sha`.
4. **Clean Teardown (`.github/workflows/destroy.yml`):**
   Trigger **Actions → Destroy Environment → Run workflow**, choose `demo` / `staging` / `production`, and type `destroy-<environment>` as the confirmation guard.

---

## 4. Deploying & Operating from Local CLI

Use any immutable `<short-sha>` image tag pushed to ECR by `.github/workflows/ci.yml` (set `AWS_REGION=<aws-region>` before commands if deploying outside the default `us-east-2` region):

```bash
# Deploy an environment using an existing ECR image tag
make aws-up PROFILE=demo IMAGE_TAG=<short-sha>

# Run database migrations, synthetic seeding, and policy vector indexing inside ECS
bash scripts/aws/run-ecs-task.sh demo alembic upgrade head
bash scripts/aws/run-ecs-task.sh demo python -m seed.generator --seed 42
bash scripts/aws/run-ecs-task.sh demo python -m clearledger_core.rag.ingest

# Check Terraform outputs, live URLs, ECS running counts, and HTTPS /healthz endpoints
make aws-status PROFILE=demo
make aws-smoke PROFILE=demo EXPECTED_SHA=<short-sha>

# Tear down cleanly to $0/hr
make aws-down PROFILE=demo
```

---

## 5. Retrieving Generated Credentials

Each environment auto-generates strong random credentials stored in **AWS Secrets Manager** in your configured `<aws-region>`. In **`demo`**, visitors can click **Observability (Grafana) ↗** in the ClearLedger header for 1-click read-only Viewer + Explore access (`grafana_anonymous_viewer_enabled = true`), while **`staging`** and **`production`** require the Grafana admin login below (`grafana_anonymous_viewer_enabled = false`):

```bash
# Grafana admin login (https://api.<env>.clearledger.appliedaieng.com/grafana/)
aws secretsmanager get-secret-value --region <aws-region> --secret-id clearledger/demo/grafana --query SecretString --output text

# Demo users secret (contains jim.admin's generated password when demo_admin_uses_shared_password=false)
aws secretsmanager get-secret-value --region <aws-region> --secret-id clearledger/staging/demo-users --query SecretString --output text
```

---

## 6. Operational Drills

### Anthropic → AWS Bedrock Failover Drill
*Prerequisite:* Confirm **Anthropic Claude** model access is enabled in **Amazon Bedrock** for your deployed `<aws-region>`.

1. Open Grafana (`https://api.<env>.clearledger.appliedaieng.com/grafana/`) → **ClearLedger — LLM Gateway, Failover & Cost**.
2. Temporarily set `ANTHROPIC_API_KEY` inside `clearledger/shared/api-keys` to an invalid key (or simulate upstream `529`), force a new `gateway` deployment, and trigger a reconciliation run.
3. Verify the Redis circuit breaker trips after consecutive failures, `gateway` routes automatically to `us.anthropic.claude-*` on AWS Bedrock via its task IAM role, `X-Gateway-Failover: true` is returned, and **Bedrock Failover Calls** increments in Grafana while the `ClearLedgerLlmFailoverActive` alert fires in Prometheus/Alertmanager.
4. Restore the valid `ANTHROPIC_API_KEY` in Secrets Manager.

### Month-End Chaos Burst Drill
```bash
bash scripts/aws/run-ecs-task.sh demo python -m seed.chaos --scenario month_end_burst --count 100 --seed 2026
```
Trigger reconciliation from the web dashboard, confirm clean invoices auto-reconcile at `$0` AI cost, high-risk items are held with `$0.00` dollar leakage, **Amazon Simple Queue Service (SQS)** **Dead-Letter Queue (DLQ)** depth stays `0`, and Tempo/Loki record correlated traces and logs.
