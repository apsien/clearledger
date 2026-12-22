#!/usr/bin/env bash
set -euo pipefail

PROFILE="${1:-demo}"
EXPECTED_SHA="${2:-}"
DOMAIN="${DOMAIN_NAME:-clearledger.appliedaieng.com}"

case "${PROFILE}" in
  demo)
    WEB_URL="https://app.${DOMAIN}"
    API_URL="https://api.app.${DOMAIN}"
    ;;
  staging)
    WEB_URL="https://staging.${DOMAIN}"
    API_URL="https://api.staging.${DOMAIN}"
    ;;
  production)
    WEB_URL="https://production.${DOMAIN}"
    API_URL="https://api.production.${DOMAIN}"
    ;;
  *)
    echo "Unknown profile: ${PROFILE}" >&2
    exit 1
    ;;
esac

echo "Smoke testing ClearLedger (${PROFILE})..."
API_HEALTH="$(curl -fsS "${API_URL}/healthz")"
echo "API /healthz: ${API_HEALTH}"

if [[ -n "${EXPECTED_SHA}" ]]; then
  echo "${API_HEALTH}" | python3 -c "import json,sys; d=json.load(sys.stdin); assert d['git_sha']=='${EXPECTED_SHA}', f'Expected ${EXPECTED_SHA}, got {d}'"
fi

WEB_HEALTH="$(curl -fsS "${WEB_URL}/api/healthz")"
echo "Web /api/healthz: ${WEB_HEALTH}"

GRAFANA_HEALTH="$(curl -fsS "${API_URL}/grafana/api/health")"
echo "Grafana /grafana/api/health: ${GRAFANA_HEALTH}"

echo "All ClearLedger (${PROFILE}) smoke checks passed."
