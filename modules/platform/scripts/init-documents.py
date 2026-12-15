"""Load both document corpora using the idempotent Pipeline steps."""

import json
import os
from urllib.request import Request, urlopen
from uuid import uuid4

headers = {"Authorization": "Bearer " + os.environ["PIPELINE_TOKEN"],
           "Content-Type": "application/json"}
for corpus in ("policies", "legal"):
    body = json.dumps({"airflow_run_id": "bootstrap-" + uuid4().hex, "corpus": corpus}).encode()
    for step in ("docs_bronze", "docs_silver", "docs_contract", "docs_embed"):
        req = Request(f"http://127.0.0.1:28116/steps/{step}", data=body, headers=headers)
        with urlopen(req, timeout=180) as response:
            json.load(response)
        print(f"{corpus}: {step} ready", flush=True)
