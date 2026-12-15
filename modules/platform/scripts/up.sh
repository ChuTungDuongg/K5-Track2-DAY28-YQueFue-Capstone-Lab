#!/usr/bin/env bash
set -euo pipefail
: "${MODELS_COMMAND:?D cần bàn giao lệnh tải model}"
: "${BOOTSTRAP_COMMAND:?B và D cần bàn giao lệnh migration, seed và virtual key}"
export COMPOSE_PROJECT_NAME=vin-day28
dc=(docker compose -p "$COMPOSE_PROJECT_NAME" -f compose.yaml)
for module in platform data gateway-models mcp agent observability; do
    dc+=(-f "modules/$module/compose.yaml")
done
"${dc[@]}" config --quiet
bash -euo pipefail -c "$MODELS_COMMAND"
bash modules/platform/scripts/prepare-sandbox.sh
"${dc[@]}" build
"${dc[@]}" up -d --wait --wait-timeout 600 postgres minio qdrant kafka clickhouse redis vllm-embedding litellm
"${dc[@]}" exec -T minio sh -e < modules/platform/scripts/init-buckets.sh
# Chỉ gọi lệnh do chủ module cung cấp, không viết lại migration/seed/key.
bash -euo pipefail -c "$BOOTSTRAP_COMMAND"
mapfile -t services < <("${dc[@]}" config --services | grep -v '^register-cdc$')
"${dc[@]}" up -d --wait --wait-timeout 300 "${services[@]}"
"${dc[@]}" up -d register-cdc
id=$("${dc[@]}" ps -aq register-cdc)
for _ in {1..120}; do
    state=$(docker inspect -f '{{.State.Status}}' "$id")
    if [[ $state == exited ]]; then
        test "$(docker inspect -f '{{.State.ExitCode}}' "$id")" = 0
        echo 'register-cdc completed'
        exit 0
    fi
    sleep 1
done
echo 'register-cdc chưa hoàn tất trong 120 giây' >&2
exit 1
