#!/usr/bin/env bash
# Chỉ dùng project tạm cho cả khởi tạo, restart và dọn volume.
set -euo pipefail
project="p1-$(python3 -c 'from uuid import uuid4; print(uuid4().hex)')"
tmp=$(mktemp -d)
platform=modules/platform
dc=(docker compose -p "$project" --env-file "$tmp/.env" -f compose.yaml
    -f "$platform/compose.yaml" -f "$tmp/ports.yaml")

cleanup() {
    if [[ -f "$tmp/ports.yaml" ]]; then "${dc[@]}" down --volumes; fi
    if docker image inspect "$project-minio" >/dev/null 2>&1; then
        docker image rm "$project-minio" >/dev/null
    fi
    rm -f "$tmp"/{.env,.llm.env,.env.example,ports.yaml}
    rmdir "$tmp"
    echo "Cleaned up $project"
}

trap cleanup EXIT

echo "CP1 F | $(date -u +%FT%TZ) | $project"
docker compose version
cp .env.example "$tmp/"
while read -r name; do unset "$name"; done < <(sed -n 's/^\([A-Z0-9_]*\)=$/\1/p' .env.example)
init_env() { (cd "$tmp" && python3 "$OLDPWD/modules/platform/scripts/init-env.py"); }
init_env
cat > "$tmp/ports.yaml" <<'YAML'
services:
  minio:
    ports: !override ["127.0.0.1::9000", "127.0.0.1::9001"]
  qdrant:
    ports: !override ["127.0.0.1::6333"]
YAML

start_core() {
    "${dc[@]}" up -d --wait --wait-timeout 120 postgres minio qdrant >&2
    "${dc[@]}" exec -T minio sh -e < "$platform/scripts/init-buckets.sh" >/dev/null
    "${dc[@]}" ps --format '{{.Service}} {{.Health}} {{.Ports}}'
}
start_core
sql() { "${dc[@]}" exec -T postgres psql -XqAt -U postgres -d capstone -v ON_ERROR_STOP=1 "$@"; }

# Role và DB ngoài lab không được làm thay đổi phép kiểm quyền.
sql <<'SQL'
CREATE ROLE extra_login LOGIN;
CREATE DATABASE extra_db;
CREATE SCHEMA crm;
CREATE SCHEMA erp;
CREATE SCHEMA serving;
CREATE TABLE crm.accounts(id int);
CREATE TABLE erp.orders(id int);
CREATE TABLE erp.credit_requests(id int);
CREATE TABLE serving.account_features(id int);
SQL
sql < "$platform/postgres/grants.sql"
sql < "$platform/postgres/grants.sql"
"${dc[@]}" exec -T postgres bash -e <<'POSTGRES'
pg_isready -h postgres -U postgres -d capstone
sql() { psql -XAt -v ON_ERROR_STOP=1 -U postgres -d capstone -c "$1"; }
test "$(sql 'SHOW wal_level')" = logical
sql "SELECT extname, extversion FROM pg_extension WHERE extname='vector'" | grep '^vector|'
while read -r role db secret; do
    export PGPASSWORD="${!secret}"
    psql -XAt -h postgres -U "$role" -d "$db" -c 'SELECT current_user, current_database()'
    test "$(sql "SELECT NOT rolsuper AND NOT rolcreatedb AND NOT rolcreaterole
        AND NOT rolbypassrls AND rolreplication = (rolname = 'cdc')
        FROM pg_roles WHERE rolname = '$role'")" = t
    test "$(sql "SELECT datname FROM pg_database
        WHERE datname IN ('capstone','airflow','litellm','langfuse','agent')
        AND has_database_privilege('$role', datname, 'CONNECT')")" = "$db"
done <<'ROLES'
cdc capstone CDC_PASSWORD
ingest capstone INGEST_DB_PASSWORD
agent_app capstone APP_DB_PASSWORD
airflow airflow AIRFLOW_DB_PASSWORD
litellm litellm LITELLM_DB_PASSWORD
langfuse langfuse LANGFUSE_DB_PASSWORD
agent_state agent AGENT_DB_PASSWORD
ROLES
echo 'PASS logical WAL, per-role login, replication and DB access (extra_login and extra_db present)'
if PGPASSWORD="$APP_DB_PASSWORD" psql -h postgres -U agent_app -d agent -c 'SELECT 1' >/dev/null 2>&1; then
    echo 'Unexpected agent_app access to agent DB' >&2
    exit 1
fi
echo 'PASS agent_app denied access to agent DB'
POSTGRES

# Quyền đọc/ghi trên bảng mẫu, không thay migration của Data.
echo 'Test tables after grants.sql x2: r=SELECT i=INSERT u=UPDATE d=DELETE'
while read -r role expected; do
    actual=$(sql -c "SELECT string_agg(CASE
        WHEN has_schema_privilege('$role', split_part(t,'.',1), 'USAGE') THEN concat(
        CASE WHEN has_table_privilege('$role', t, 'SELECT') THEN 'r' END,
        CASE WHEN has_table_privilege('$role', t, 'INSERT') THEN 'i' END,
        CASE WHEN has_table_privilege('$role', t, 'UPDATE') THEN 'u' END,
        CASE WHEN has_table_privilege('$role', t, 'DELETE') THEN 'd' END) ELSE '-' END, ',' ORDER BY n)
        FROM unnest(ARRAY['crm.accounts','erp.orders','erp.credit_requests','serving.account_features'])
        WITH ORDINALITY AS tables(t,n)" </dev/null)
    echo "$role accounts,orders,credit_requests,account_features: $actual"
    test "$actual" = "$expected"
done <<'GRANTS'
cdc r,r,r,-
agent_app r,r,ri,r
ingest -,-,-,riud
GRANTS

minio="http://$("${dc[@]}" port minio 9000)"
curl -fsS --max-time 5 "$minio/minio/health/live" >/dev/null
status=$(curl -sS --max-time 5 -o /dev/null -w '%{http_code}' "$minio/lake/")
test "$status" = 403
echo "MinIO: anonymous list lake -> $status"
mc() {
    "${dc[@]}" exec -T minio sh -ec '
        export MC_HOST_day28="http://${MINIO_ROOT_USER}:${MINIO_ROOT_PASSWORD}@127.0.0.1:9000"
        exec mc "$@"' sh "$@"
}
for bucket in lake artifacts langfuse; do
    mc stat "day28/$bucket" >/dev/null
    echo "MinIO: $bucket OK"
done

url="http://$("${dc[@]}" port qdrant 6333)/collections"
for header in '' 'api-key: invalid'; do
    status=$(curl -sS --max-time 5 -o /dev/null -w '%{http_code}' -H "$header" "$url")
    [[ $status == 401 || $status == 403 ]]
    echo "Qdrant: ${header:-no key} -> $status"
done
qdrant() {
    "${dc[@]}" exec -T qdrant printenv QDRANT__SERVICE__API_KEY |
        sed 's/^/api-key: /' | curl -fsS --max-time 10 -H @- "$@"
}

sql -c 'INSERT INTO crm.accounts VALUES (42)'
printf '%s' "$project" | mc pipe day28/artifacts/test-core >/dev/null
qdrant -X PUT "$url/probe" --json '{"vectors":{"size":384,"distance":"Cosine"}}' >/dev/null
point=$(python3 -c 'import json, sys; print(json.dumps({"points": [{"id": 1, "vector": [1] * 384, "payload": {"tag": sys.argv[1]}}]}))' "$project")
qdrant -X PUT "$url/probe/points?wait=true" --json "$point" >/dev/null

verify_data() {
    test "$(sql -c 'SELECT id FROM crm.accounts')" = 42
    test "$(mc cat day28/artifacts/test-core)" = "$project"
    # Docker có thể cấp lại cổng host sau restart.
    local url="http://$("${dc[@]}" port qdrant 6333)/collections"
    test "$(qdrant "$url/probe/points/1" | python3 -c 'import json, sys; print(json.load(sys.stdin)["result"]["payload"]["tag"])')" = "$project"
    echo "PASS $1: PostgreSQL row, MinIO object, Qdrant point (384 dimensions)"
}
verify_data initial
before=$(sha256sum "$tmp/.env" "$tmp/.llm.env")
init_env
test "$before" = "$(sha256sum "$tmp/.env" "$tmp/.llm.env")"
echo "PASS secret files unchanged"
start_core
verify_data bootstrap
"${dc[@]}" restart postgres minio qdrant
"${dc[@]}" up -d --wait --wait-timeout 120 postgres minio qdrant >&2
"${dc[@]}" ps --format '{{.Service}} {{.Health}} {{.Ports}}'
verify_data restart
