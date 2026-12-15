#!/usr/bin/env bash
# Migration trên volume hiện có; seed chỉ khi yêu cầu rõ và nguồn đang trống.
set -euo pipefail
sql_dir=${1:-modules/data/sql}
mode=${2:-migrate}
[[ $mode == migrate || $mode == seed ]] || { echo 'Chọn migrate hoặc seed' >&2; exit 2; }
dc=(docker compose -p "${COMPOSE_PROJECT_NAME:-vin-day28}" -f compose.yaml -f modules/platform/compose.yaml)
sql() { "${dc[@]}" exec -T postgres psql -XqAt -U postgres -d capstone -v ON_ERROR_STOP=1 "$@"; }
for file in 10-schema.sql 20-seed.sql 30-grants.sql; do
    test -f "$sql_dir/$file" || { echo "Thiếu Data SQL: $file" >&2; exit 2; }
done
sql < "$sql_dir/10-schema.sql"
sql < "$sql_dir/30-grants.sql"
sql < modules/platform/postgres/grants.sql
if [[ $mode == seed ]]; then
    count=$(sql -c 'SELECT (SELECT count(*) FROM crm.accounts) + (SELECT count(*) FROM erp.orders) + (SELECT count(*) FROM erp.credit_requests)')
    [[ $count == 0 ]] || { echo 'Không seed lại: nguồn đã có dữ liệu' >&2; exit 1; }
    sql < "$sql_dir/20-seed.sql"
fi
echo 'Data schema/publication và quyền đã áp dụng; dữ liệu nguồn giữ nguyên khi migrate'
