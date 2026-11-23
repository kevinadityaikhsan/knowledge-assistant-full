#!/bin/sh
# Creates each virtual key with its daily budget and keeps existing keys at that budget. A key
# rotated in .env replaces the key its alias held. A missing or malformed key, or a lookup that
# fails, stops startup.
set -eu

admin() {
  curl -sS --connect-timeout 5 --max-time 30 --fail-with-body \
    -H "Authorization: Bearer ${LITELLM_MASTER_KEY}" "$@"
}

post() {
  admin -X POST "http://litellm:4000$1" -H "Content-Type: application/json" -d "$2"
}

key() {
  # Keys hold only these characters, so they are safe inside the JSON bodies below.
  case "$2" in
    sk-*[!A-Za-z0-9_-]* | sk-) echo "The $1 key must be sk- followed by letters, digits, _ or -." >&2; exit 1 ;;
    sk-*) ;;
    *) echo "The $1 key must start with sk-." >&2; exit 1 ;;
  esac
  # LiteLLM looks a key up by its SHA-256, which keeps the key itself out of request logs.
  hash=$(printf %s "$2" | sha256sum | cut -d " " -f 1)
  # Only a key LiteLLM reports missing is created again; any other reply stops startup, so a
  # passing failure can't replace a key and reset its spend.
  status=$(admin -o /dev/null -w "%{http_code}" "http://litellm:4000/key/info?key=${hash}" \
    2>/dev/null || true)
  case "${status}" in
    200)
      post /key/update "{\"key\": \"${hash}\", \"max_budget\": $3}" > /dev/null
      echo "kept key $1"
      return
      ;;
    404) ;;
    *) echo "Could not look up the $1 key (HTTP ${status:-000})." >&2; exit 1 ;;
  esac
  post /key/delete "{\"key_aliases\": [\"$1\"]}" > /dev/null 2>&1 || true
  if answer=$(post /key/generate \
    "{\"key\": \"$2\", \"key_alias\": \"$1\", \"max_budget\": $3, \"budget_duration\": \"1d\"}"); then
    echo "created key $1"
  else
    echo "could not create key $1: ${answer}" | sed -E 's/sk-[A-Za-z0-9_-]+/sk-***/g' >&2
    exit 1
  fi
}

key api "${LITELLM_KEY_API}" 10
key worker "${LITELLM_KEY_WORKER}" 10
key evaluation "${LITELLM_KEY_EVALUATION}" 10
# Online judges and issue detection run in MLflow's server jobs.
key mlflow "${LITELLM_KEY_MLFLOW}" 2
