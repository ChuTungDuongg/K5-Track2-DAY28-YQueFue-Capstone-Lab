#!/usr/bin/env bash
# Job register-cdc: đăng ký (hoặc cập nhật) connector Debezium rồi chờ RUNNING. Thoát 0 khi đạt.
# PUT /connectors/<name>/config là idempotent: chạy lại `make up` không tạo connector trùng.
# Mật khẩu không nằm trong JSON: worker đọc ${env:CDC_PASSWORD} qua EnvVarConfigProvider.
set -euo pipefail

CONNECT_URL="${CONNECT_URL:-http://connect:8083}"
NAME="${CONNECTOR_NAME:-day28-postgres}"
CONFIG="${CONNECTOR_CONFIG:-/scripts/connector.json}"
TIMEOUT="${REGISTER_TIMEOUT_SECONDS:-180}"

deadline=$((SECONDS + TIMEOUT))
until curl -fsS "$CONNECT_URL/connectors" >/dev/null 2>&1; do
  if (( SECONDS > deadline )); then echo "register-cdc: Kafka Connect chưa sẵn sàng" >&2; exit 1; fi
  sleep 3
done

while true; do
  code=$(curl -sS --max-time 15 -o /dev/null -w '%{http_code}' -X PUT -H 'Content-Type: application/json' \
    --data @"$CONFIG" "$CONNECT_URL/connectors/$NAME/config" || true)
  case "$code" in
    200|201) break ;;
    000|409|429|500|502|503|504) ;;
    *) echo "register-cdc: PUT config trả HTTP $code" >&2; exit 1 ;;
  esac
  if (( SECONDS >= deadline )); then
    echo "register-cdc: quá hạn đăng ký, HTTP $code" >&2
    exit 1
  fi
  sleep 3
done

while true; do
  status=$(curl -fsS "$CONNECT_URL/connectors/$NAME/status" || true)
  connector_state=$(echo "$status" | grep -o '"connector":{"state":"[A-Z]*"' | grep -o '[A-Z]*"$' | tr -d '"' || true)
  task_states=$(echo "$status" | grep -o '"tasks":\[.*\]' | grep -o '"state":"[A-Z]*"' | grep -o '[A-Z]*"$' | tr -d '"' | sort -u | tr '\n' ' ' || true)
  echo "register-cdc: connector=$connector_state tasks=$task_states"
  if [[ "$connector_state" == RUNNING && "$task_states" == "RUNNING " ]]; then
    echo "register-cdc: $NAME RUNNING"
    exit 0
  fi
  if (( SECONDS > deadline )); then
    echo "register-cdc: quá hạn chờ RUNNING, xem: curl $CONNECT_URL/connectors/$NAME/status" >&2
    exit 1
  fi
  if [[ "$task_states" == *FAILED* || "$connector_state" == FAILED ]]; then
    # Thường do Postgres/publication chưa sẵn sàng: khởi động lại connector và chờ tiếp.
    echo "register-cdc: FAILED, thử khởi động lại connector" >&2
    curl -fsS -X POST "$CONNECT_URL/connectors/$NAME/restart?includeTasks=true&onlyFailed=true" >/dev/null || true
    sleep 5
  fi
  sleep 3
done
