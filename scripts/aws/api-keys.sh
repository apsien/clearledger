#!/usr/bin/env bash
set -euo pipefail

AWS_REGION="${AWS_REGION:-us-east-2}"
SECRET_ID="clearledger/shared/api-keys"

if [[ -z "${ANTHROPIC_API_KEY:-}" || -z "${VOYAGE_API_KEY:-}" ]]; then
  echo "Export ANTHROPIC_API_KEY and VOYAGE_API_KEY (and optional LANGSMITH_API_KEY) before running." >&2
  exit 1
fi

PAYLOAD="$(python3 -c '
import json, os
print(json.dumps({
    "ANTHROPIC_API_KEY": os.environ["ANTHROPIC_API_KEY"],
    "VOYAGE_API_KEY": os.environ["VOYAGE_API_KEY"],
    "LANGSMITH_API_KEY": os.environ.get("LANGSMITH_API_KEY", ""),
}))
')"

aws secretsmanager put-secret-value \
  --region "${AWS_REGION}" \
  --secret-id "${SECRET_ID}" \
  --secret-string "${PAYLOAD}" >/dev/null

echo "Updated ${SECRET_ID} in AWS Secrets Manager (${AWS_REGION})."
