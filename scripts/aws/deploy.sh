#!/usr/bin/env bash
set -euo pipefail

ACTION="${1:-}"
PROFILE="${2:-demo}"
IMAGE_TAG="${3:-$(git rev-parse --short HEAD)}"
AWS_REGION="${AWS_REGION:-us-east-2}"

ROOT_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")/../.." && pwd)"
ACCOUNT_ID="$(aws sts get-caller-identity --query Account --output text)"
STATE_BUCKET="clearledger-tfstate-${ACCOUNT_ID}"

case "${ACTION}" in
  shared)
    TF_DIR="${ROOT_DIR}/infra/terraform/shared"
    terraform -chdir="${TF_DIR}" init -reconfigure \
      -backend-config="bucket=${STATE_BUCKET}" \
      -backend-config="region=${AWS_REGION}"
    terraform -chdir="${TF_DIR}" apply -auto-approve
    ;;

  up)
    VAR_FILE="${ROOT_DIR}/infra/terraform/environments/${PROFILE}.tfvars"
    if [[ ! -f "${VAR_FILE}" ]]; then
      echo "Unknown profile '${PROFILE}' (expected ${VAR_FILE})" >&2
      exit 1
    fi
    TF_DIR="${ROOT_DIR}/infra/terraform/env"
    terraform -chdir="${TF_DIR}" init -reconfigure \
      -backend-config="bucket=${STATE_BUCKET}" \
      -backend-config="key=clearledger/env/${PROFILE}/terraform.tfstate" \
      -backend-config="region=${AWS_REGION}"
    terraform -chdir="${TF_DIR}" apply -auto-approve \
      -var-file="${VAR_FILE}" \
      -var="image_tag=${IMAGE_TAG}"
    ;;

  down)
    VAR_FILE="${ROOT_DIR}/infra/terraform/environments/${PROFILE}.tfvars"
    if [[ ! -f "${VAR_FILE}" ]]; then
      echo "Unknown profile '${PROFILE}' (expected ${VAR_FILE})" >&2
      exit 1
    fi
    TF_DIR="${ROOT_DIR}/infra/terraform/env"
    terraform -chdir="${TF_DIR}" init -reconfigure \
      -backend-config="bucket=${STATE_BUCKET}" \
      -backend-config="key=clearledger/env/${PROFILE}/terraform.tfstate" \
      -backend-config="region=${AWS_REGION}"
    terraform -chdir="${TF_DIR}" destroy -auto-approve \
      -var-file="${VAR_FILE}" \
      -var="image_tag=${IMAGE_TAG}"
    ;;

  status)
    TF_DIR="${ROOT_DIR}/infra/terraform/env"
    terraform -chdir="${TF_DIR}" init -reconfigure \
      -backend-config="bucket=${STATE_BUCKET}" \
      -backend-config="key=clearledger/env/${PROFILE}/terraform.tfstate" \
      -backend-config="region=${AWS_REGION}" >/dev/null
    terraform -chdir="${TF_DIR}" output
    CLUSTER="clearledger-${PROFILE}"
    aws ecs describe-services \
      --region "${AWS_REGION}" \
      --cluster "${CLUSTER}" \
      --services "${CLUSTER}-api" "${CLUSTER}-erp-mcp" "${CLUSTER}-gateway" "${CLUSTER}-worker" "${CLUSTER}-web" "${CLUSTER}-observability" \
      --query 'services[].{service:serviceName,status:status,desired:desiredCount,running:runningCount}' \
      --output table
    ;;

  *)
    echo "Usage: $0 {shared|up|down|status} [profile] [image_tag]" >&2
    exit 1
    ;;
esac
