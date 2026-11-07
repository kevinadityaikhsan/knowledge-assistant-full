#!/bin/sh
# Creates the api, worker, evaluation and mlflow virtual keys, each with a daily budget in USD;
# existing keys are kept. A key that is missing and can't be created stops the script with
# LiteLLM's answer.
set -u

admin() {
  curl -sS --fail-with-body -H "Authorization: Bearer ${LITELLM_MASTER_KEY}" "$@"
}

create_key() {
  # LiteLLM looks a key up by its SHA-256, which keeps the key itself out of the request log.
  hash=$(printf %s "$2" | sha256sum | cut -d " " -f 1)
  if admin -o /dev/null "http://litellm:4000/key/info?key=${hash}" 2>/dev/null; then
    echo "kept key $1"
  elif answer=$(admin -X POST http://litellm:4000/key/generate \
    -H "Content-Type: application/json" \
    -d "{\"key\": \"$2\", \"key_alias\": \"$1\", \"max_budget\": $3, \"budget_duration\": \"1d\"}"); then
    echo "created key $1"
  else
    echo "could not create key $1: ${answer}" | sed -E 's/sk-[A-Za-z0-9_-]+/sk-***/g' >&2
    exit 1
  fi
}

create_key api "${LITELLM_KEY_API}" 10
create_key worker "${LITELLM_KEY_WORKER}" 10
create_key evaluation "${LITELLM_KEY_EVALUATION}" 10
# Online judges and issue detection run in MLflow's server jobs.
create_key mlflow "${LITELLM_KEY_MLFLOW}" 2
