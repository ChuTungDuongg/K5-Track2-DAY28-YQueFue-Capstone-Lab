#!/usr/bin/env bash
set -euo pipefail

: "${BOOTSTRAP_COMMAND:?Chạy make demo để nạp lệnh bootstrap Platform}"
export COMPOSE_PROJECT_NAME=vin-day28
dc=(docker compose -p "$COMPOSE_PROJECT_NAME" -f compose.yaml)
for module in platform data gateway-models mcp agent front-end; do
    dc+=(-f "modules/$module/compose.yaml")
done

if [[ "${EMBEDDING_BACKEND:-local}" == modal ]]; then
    dc+=(-f modules/gateway-models/compose.modal.yaml)
fi

"${dc[@]}" config --quiet
if [[ "${EMBEDDING_BACKEND:-local}" != modal ]]; then
    : "${MODELS_COMMAND:?Chạy make demo để nạp lệnh tải model}"
    bash -euo pipefail -c "$MODELS_COMMAND"
fi
bash modules/platform/scripts/prepare-sandbox.sh
"${dc[@]}" up -d --build --wait --wait-timeout 600 postgres minio qdrant kafka litellm
if [[ "${EMBEDDING_BACKEND:-local}" == modal ]]; then
    "${dc[@]}" exec -T litellm python - <<'PY'
import json
import os
from urllib.request import Request, urlopen

req = Request(os.environ["EMBEDDING_API_BASE"].rstrip("/") + "/embeddings",
              data=json.dumps({"model": "embed", "input": ["kiểm tra embedding"]}).encode(),
              headers={"Authorization": "Bearer " + os.environ["EMBEDDING_API_KEY"],
                       "Content-Type": "application/json"})
with urlopen(req, timeout=180) as response:
    if len(json.load(response)["data"][0]["embedding"]) != 384:
        raise SystemExit("Modal embedding must have 384 dimensions")
print("Modal embedding: 384 dimensions")
PY
fi
"${dc[@]}" exec -T minio sh -e < modules/platform/scripts/init-buckets.sh
bash -euo pipefail -c "$BOOTSTRAP_COMMAND"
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
