"""Serve the pinned CPU embedding container from its Modal model volume."""

import json
import subprocess
from pathlib import Path

import modal

revision = json.loads(Path(__file__).with_name("models.lock").read_text(encoding="utf-8"))["revision"]
app = modal.App("day28-vllm-embedding")
image = modal.Image.from_registry("docker.io/vllm/vllm-openai-cpu:v0.35.0").entrypoint([])
weights = modal.Volume.from_name("day28-minilm-embedding-models")


@app.function(
    image=image,
    volumes={"/models": weights.with_mount_options(read_only=True)},
    cpu=4,
    memory=5120,
    max_containers=1,
    scaledown_window=300,
    env={
        "HF_HUB_OFFLINE": "1",
        "TRANSFORMERS_OFFLINE": "1",
        "VLLM_NO_USAGE_STATS": "1",
        "VLLM_ALLOW_LONG_MAX_MODEL_LEN": "1",
        "VLLM_CPU_KVCACHE_SPACE": "1",
    },
)
@modal.web_server(8000, startup_timeout=180, requires_proxy_auth=True)
def embeddings():
    subprocess.Popen([
        "vllm", "serve", f"/models/{revision}", "--runner", "pooling",
        "--served-model-name", "embed", "--max-model-len", "512",
        "--host", "0.0.0.0", "--port", "8000",
    ])
