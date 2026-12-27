#!/usr/bin/env bash
# Mint scoped LiteLLM virtual keys. Run once per environment; put the output in
# your secrets manager (Doppler / 1Password / AWS Secrets Manager), not in files.
set -euo pipefail
: "${LITELLM_MASTER_KEY:?}"; URL="${LITELLM_URL:-http://127.0.0.1:4000}"
MODELS='["anthropic/claude-sonnet-5-6","anthropic/claude-haiku-5-5","openai/gpt-6.2-sol","openai/gpt-6.1-terra","gemini/gemini-3.1-pro-preview","gemini/gemini-3.5-flash"]'
mint() { curl -s "$URL/key/generate" -H "Authorization: Bearer $LITELLM_MASTER_KEY" \
  -H 'Content-Type: application/json' -d "$1" | python3 -c 'import sys,json;print(json.load(sys.stdin)["key"])'; }
echo "LITELLM_VIRTUAL_KEY=$(mint "{\"key_alias\":\"triage-service\",\"models\":$MODELS,\"max_budget\":50,\"budget_duration\":\"30d\",\"rpm_limit\":120}")"
echo "LITELLM_EVAL_KEY=$(mint "{\"key_alias\":\"eval-runner\",\"models\":$MODELS,\"max_budget\":30,\"budget_duration\":\"30d\",\"rpm_limit\":60}")"
