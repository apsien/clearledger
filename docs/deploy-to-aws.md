# Deploying ClearLedger to AWS

ClearLedger runs on AWS in **`us-east-2`** (with CloudFront ACM certificates in `us-east-1` and Route 53 global DNS) using two independent Terraform roots:

* **`infra/terraform/shared/`** — One-time account-level resources that outlive individual environments (6 immutable ECR repositories, Route 53 hosted zone `clearledger.appliedaieng.com`, `clearledger/shared/api-keys` secret, and GitHub OIDC IAM roles).
* **`infra/terraform/env/`** — Complete, isolated per-environment deployments (`demo`, `staging`, `production`) driven by `infra/terraform/environments/<profile>.tfvars`.

Every environment can be created and destroyed cleanly on demand without touching shared resources or other environments.

---

## 1. Environment Profiles & Estimated AWS Cost

| Parameter | `demo` | `staging` | `production` |
| :--- | :--- | :--- | :--- |
| **Web URL** | `https://app.clearledger.appliedaieng.com` *(with 301 redirects from `clearledger.` and `demo.`)* | `https://staging.clearledger.appliedaieng.com` | `https://production.clearledger.appliedaieng.com` |
| **API & Grafana URLs** | `https://api.app.clearledger.appliedaieng.com` (`/grafana/`) | `https://api.staging.clearledger.appliedaieng.com` (`/grafana/`) | `https://api.production.clearledger.appliedaieng.com` (`/grafana/`) |
| **ECS Compute** | Public subnets, **Fargate Spot** (1x each of 6 services) | Public subnets, Regular Fargate (1x each) | Private subnets + **2 NAT Gateways**, Regular Fargate (2x `api`/`gateway`/`web`, 1x `worker`/`erp-mcp`/`observability`) |
| **RDS PostgreSQL 17** | `db.t4g.micro`, Single-AZ, 1-day backup | `db.t4g.micro`, Single-AZ, 1-day backup | `db.t4g.small`, **Multi-AZ**, **7-day backup** |
| **ElastiCache Redis 7.1** | `cache.t4g.micro`, 1 node | `cache.t4g.micro`, 1 node | `cache.t4g.small`, **2-node replication + failover** |
| **S3 Artifacts Bucket** | Encrypted, versioned, private | Encrypted, versioned, private | Encrypted, versioned, **7-year Governance Object Lock** |
| **Authentication** | `demo_idp` (`demo_admin_uses_shared_password = true`) | `demo_idp` (`demo_admin_uses_shared_password = false`) | Enterprise **OIDC only** (`demo_idp` hard-blocked) |
| **Est. AWS Cost (running)** | **~$0.13–$0.15 / hr** | **~$0.22–$0.25 / hr** | **~$0.42–$0.46 / hr** |
| **Est. AWS Cost (destroyed)** | **$0** *(shared resources ~$1.15/mo total)* | **$0** | **$0** |

---

## 2. One-Time Account Bootstrap

Prerequisites: AWS CLI v2 authenticated to the target account, Terraform `>= 1.10`, and Docker.

### Step 2.1 — Create the Terraform State Bucket
```bash
make aws-bootstrap
```
Creates `s3://clearledger-tfstate-<account_id>` in `us-east-2` with versioning, AES256 encryption, and public access blocked. Terraform uses native S3 lockfiles (`use_lockfile = true`) with no DynamoDB table.

### Step 2.2 — Apply Shared Resources
By default, `infra/terraform/shared/` reuses an existing `token.actions.githubusercontent.com` GitHub OIDC provider in the AWS account. If this AWS account does **not** already have one, pass `-var="create_github_oidc_provider=true"` once.

```bash
make aws-shared
```
Record the printed `route53_name_servers` output and add the 4 NS records for the `clearledger` subdomain at your parent DNS registrar (`appliedaieng.com`).

### Step 2.3 — Upload Model API Keys to Secrets Manager
Never commit API keys or `.env` files. Export them in your shell and upload directly to `clearledger/shared/api-keys`:
```bash
export ANTHROPIC_API_KEY="sk-ant-..."
export VOYAGE_API_KEY="pa-..."
export LANGSMITH_API_KEY="lsv2_..."   # optional
make aws-api-keys
```

### Step 2.4 — Configure GitHub Repository Variables & Environments
In GitHub **Settings → Secrets and variables → Actions → Variables**:
* `AWS_ACCOUNT_ID` — 12-digit AWS account ID
* `AWS_REGION` — `us-east-2`

In GitHub **Settings → Environments**, create:
* `demo`
* `staging`
* `production` *(recommended: add required reviewer approval; set environment variables `PROD_OIDC_ISSUER_URL`, `PROD_OIDC_JWKS_URL`, `PROD_OIDC_AUDIENCE`, `PROD_OIDC_ROLE_CLAIM`)*

Zero static AWS access keys are stored in GitHub — all workflows authenticate via short-lived OIDC tokens using `clearledger-github-push` (CI image builds on `main`) and the scoped `clearledger-github-deploy` role (bounded to `clearledger-<env>-*` IAM roles).

---

## 3. Deploying via GitHub Actions (Recommended Promotion Flow)

1. **Build & Push Immutable Images (`.github/workflows/ci.yml`):**
   Merging/pushing to `main` runs `python` (lint, strict mypy, pytest, `$0` 60-case eval gates), `web`, `terraform` (`fmt` + `validate`), and `docker`. Once all gates pass and `AWS_ACCOUNT_ID` is set, `push-images` builds and pushes all 6 services tagged with the immutable short git SHA (`<sha>`).
2. **Deploy to Staging (`.github/workflows/deploy-staging.yml`):**
   Trigger **Actions → Deploy to Staging → Run workflow** (optionally toggle `seed_demo_data = true` on a fresh environment). This applies `staging.tfvars`, waits for all 6 ECS services to stabilize, runs `alembic upgrade head` via `scripts/aws/run-ecs-task.sh`, optionally seeds & indexes policies, and runs HTTPS smoke checks.
3. **Promote to Production (`.github/workflows/promote-prod.yml`):**
   Trigger **Actions → Promote to Production → Run workflow** with the exact `image_tag` verified on staging. The workflow refuses to proceed unless `https://api.staging.clearledger.appliedaieng.com/healthz` is live and serving that exact `git_sha`.
4. **Clean Teardown (`.github/workflows/destroy.yml`):**
   Trigger **Actions → Destroy Environment → Run workflow**, choose `demo` / `staging` / `production`, and type `destroy-<environment>` as the confirmation guard.

---

## 4. Deploying & Operating from Local CLI

```bash
# Deploy an environment using an existing ECR image tag
make aws-up PROFILE=demo IMAGE_TAG=<short-sha>

# Run database migrations, synthetic seeding, and policy vector indexing inside ECS
bash scripts/aws/run-ecs-task.sh demo alembic upgrade head
bash scripts/aws/run-ecs-task.sh demo python -m seed.generator --seed 42
bash scripts/aws/run-ecs-task.sh demo python -m clearledger_core.rag.ingest

# Check outputs, ECS running counts, and HTTPS /healthz endpoints
make aws-status PROFILE=demo
make aws-smoke PROFILE=demo EXPECTED_SHA=<short-sha>

# Tear down cleanly to $0/hr
make aws-down PROFILE=demo
```

---

## 5. Retrieving Generated Credentials

Each environment auto-generates strong random credentials stored in AWS Secrets Manager (`us-east-2`):

```bash
# Grafana admin login (https://api.<env>.clearledger.appliedaieng.com/grafana/)
aws secretsmanager get-secret-value \
  --region us-east-2 \
  --secret-id clearledger/demo/grafana \
  --query SecretString --output text

# Demo users secret (contains maya.admin's generated password when demo_admin_uses_shared_password=false)
aws secretsmanager get-secret-value \
  --region us-east-2 \
  --secret-id clearledger/staging/demo-users \
  --query SecretString --output text
```

---

## 6. Operational Drills

### Anthropic → AWS Bedrock Failover Drill
1. Open Grafana (`https://api.<env>.clearledger.appliedaieng.com/grafana/`) → **ClearLedger — LLM Gateway, Failover & Cost**.
2. Temporarily point `clearledger/shared/api-keys` `ANTHROPIC_API_KEY` to an invalid key (or simulate upstream `529`), force a new gateway deployment, and trigger a reconciliation run.
3. Verify the Redis circuit breaker trips after consecutive failures, `gateway` routes automatically to `us.anthropic.claude-*` on AWS Bedrock via its task IAM role, `X-Gateway-Failover: true` is returned, and **Bedrock Failover Calls** increments in Grafana while the `ClearLedgerLlmFailoverActive` alert fires in Prometheus/Alertmanager.
4. Restore the valid `ANTHROPIC_API_KEY` in Secrets Manager.

### Month-End Chaos Burst Drill
```bash
bash scripts/aws/run-ecs-task.sh demo python -m seed.chaos --scenario month_end_burst --count 100 --seed 2026
```
Trigger reconciliation from the web dashboard, confirm clean invoices auto-reconcile at `$0` LLM cost, high-risk items are held with `$0.00` dollar leakage, SQS DLQ depth stays `0`, and Tempo/Loki record correlated traces and logs.
