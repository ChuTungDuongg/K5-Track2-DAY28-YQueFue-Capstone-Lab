#!/usr/bin/env bash
set -euo pipefail

dc=(docker compose -p vin-day28 -f compose.yaml)
for module in platform data gateway-models mcp agent front-end; do
    dc+=(-f "modules/$module/compose.yaml")
done

"${dc[@]}" config --quiet
python3 modules/gateway-models/scripts/models.py
bash modules/platform/scripts/prepare-sandbox.sh
"${dc[@]}" up -d --build --wait --wait-timeout 600 postgres minio qdrant kafka litellm
"${dc[@]}" exec -T minio sh -e < modules/platform/scripts/init-buckets.sh
python3 modules/gateway-models/scripts/provision.py --metrics
"${dc[@]}" up -d --build --wait --wait-timeout 600 pipeline connect
"${dc[@]}" up -d register-cdc
id=$("${dc[@]}" ps -aq register-cdc)
if [[ "$(timeout 180 docker wait "$id")" != 0 ]]; then
    echo 'register-cdc failed or did not finish in 180 seconds' >&2
    exit 1
fi
"${dc[@]}" exec -T pipeline python - <<'PY'
import json
import os
from urllib.request import Request, urlopen

for corpus in ("policies", "legal"):
    for step in ("docs_bronze", "docs_silver", "docs_contract", "docs_embed"):
        body = json.dumps({"airflow_run_id": "demo-" + corpus, "corpus": corpus}).encode()
        req = Request(f"http://127.0.0.1:28116/steps/{step}", data=body, headers={
            "Authorization": "Bearer " + os.environ["PIPELINE_TOKEN"],
            "Content-Type": "application/json",
        })
        with urlopen(req, timeout=180):
            print(f"{corpus}: {step} done")
PY
"${dc[@]}" up -d --build --wait --wait-timeout 600 \
    airflow scheduler sandbox-runner mcp-data mcp-knowledge mcp-actions agent-api research-agent front-end
printf '\nLuật Việt: http://127.0.0.1:28117/\n'
