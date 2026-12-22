#!/usr/bin/env bash
set -euo pipefail

# Run a one-shot ECS Fargate task (e.g., alembic upgrade head, seed, or policy indexing)
# reusing the deployed `api` task definition with a custom command override.
PROFILE="${1:-demo}"
shift || true
if [[ $# -eq 0 ]]; then
  echo "Usage: $0 <profile> <command...>" >&2
  echo "Example: $0 staging alembic upgrade head" >&2
  exit 1
fi

AWS_REGION="${AWS_REGION:-us-east-2}"
ROOT_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")/../.." && pwd)"
ACCOUNT_ID="$(aws sts get-caller-identity --query Account --output text)"
STATE_BUCKET="clearledger-tfstate-${ACCOUNT_ID}"
TF_DIR="${ROOT_DIR}/infra/terraform/env"

terraform -chdir="${TF_DIR}" init -reconfigure \
  -backend-config="bucket=${STATE_BUCKET}" \
  -backend-config="key=clearledger/env/${PROFILE}/terraform.tfstate" \
  -backend-config="region=${AWS_REGION}" >/dev/null

CLUSTER="$(terraform -chdir="${TF_DIR}" output -raw ecs_cluster_name)"
TASK_DEF="$(terraform -chdir="${TF_DIR}" output -raw api_task_definition_arn)"
SG_ID="$(terraform -chdir="${TF_DIR}" output -raw services_security_group_id)"
SUBNETS="$(terraform -chdir="${TF_DIR}" output -json service_subnet_ids | python3 -c 'import json,sys; print(",".join(json.load(sys.stdin)))')"

ASSIGN_PUBLIC_IP="ENABLED"
if [[ "${PROFILE}" == "production" ]]; then
  ASSIGN_PUBLIC_IP="DISABLED"
fi

CMD_JSON="$(python3 -c 'import json,sys; print(json.dumps(sys.argv[1:]))' "$@")"
OVERRIDES="$(python3 -c '
import json, sys
print(json.dumps({
    "containerOverrides": [
        {
            "name": "api",
            "command": json.loads(sys.argv[1]),
        }
    ]
}))
' "${CMD_JSON}")"

echo "Starting one-shot ECS task on ${CLUSTER}: $*"
TASK_ARN="$(aws ecs run-task \
  --region "${AWS_REGION}" \
  --cluster "${CLUSTER}" \
  --launch-type FARGATE \
  --task-definition "${TASK_DEF}" \
  --network-configuration "awsvpcConfiguration={subnets=[${SUBNETS}],securityGroups=[${SG_ID}],assignPublicIp=${ASSIGN_PUBLIC_IP}}" \
  --overrides "${OVERRIDES}" \
  --query 'tasks[0].taskArn' \
  --output text)"

echo "Waiting for task to finish: ${TASK_ARN}"
aws ecs wait tasks-stopped --region "${AWS_REGION}" --cluster "${CLUSTER}" --tasks "${TASK_ARN}"

EXIT_CODE="$(aws ecs describe-tasks \
  --region "${AWS_REGION}" \
  --cluster "${CLUSTER}" \
  --tasks "${TASK_ARN}" \
  --query 'tasks[0].containers[0].exitCode' \
  --output text)"

if [[ "${EXIT_CODE}" != "0" ]]; then
  echo "ECS task failed with exit code ${EXIT_CODE} (${TASK_ARN})" >&2
  exit 1
fi

echo "ECS task completed successfully (exit code 0)."
