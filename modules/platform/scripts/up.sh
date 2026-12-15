#!/usr/bin/env bash
set -euo pipefail
: "${MODELS_COMMAND:?D cần bàn giao lệnh tải model}"
: "${BOOTSTRAP_COMMAND:?B và D cần bàn giao lệnh migration, seed và virtual key}"
export DAY28_TRACING_ENABLED=true
dc=("$@")
"${dc[@]}" config --quiet
bash -euo pipefail -c "$MODELS_COMMAND"
bash modules/platform/scripts/prepare-sandbox.sh
"${dc[@]}" build
"${dc[@]}" up -d --wait --wait-timeout 600 postgres minio qdrant kafka clickhouse redis vllm-embedding litellm
"${dc[@]}" exec -T minio sh -e < modules/platform/scripts/init-buckets.sh
# Chỉ gọi lệnh do chủ module cung cấp, không viết lại migration/seed/key.
bash -euo pipefail -c "$BOOTSTRAP_COMMAND"
gateway=$("${dc[@]}" port litellm 4000)
python3 modules/gateway-models/scripts/provision.py --env-file "${COMPOSE_ENV_FILES:-.env}" --port "${gateway##*:}" --metrics
"${dc[@]}" up -d --wait --wait-timeout 240 pipeline connect
"${dc[@]}" up -d register-cdc
id=$("${dc[@]}" ps -aq register-cdc)
if [[ "$(timeout 200 docker wait "$id")" != 0 ]]; then
    echo 'register-cdc failed or timed out' >&2
    exit 1
fi
"${dc[@]}" exec -T pipeline python - < modules/platform/scripts/init-documents.py
mapfile -t services < <("${dc[@]}" config --services | grep -v '^register-cdc$')
"${dc[@]}" up -d --wait --wait-timeout 300 "${services[@]}"
python3 modules/platform/scripts/verify-runtime.py "${dc[@]}"
