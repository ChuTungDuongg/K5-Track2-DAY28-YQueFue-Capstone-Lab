"""Offline contracts, no Docker daemon, provider key or model download."""

import asyncio
import hashlib
import importlib.util
import io
import json
import sys
from pathlib import Path
from types import SimpleNamespace

import httpx
import pytest
import yaml

MODULE = Path(__file__).resolve().parents[1]
ROOT = MODULE.parents[1]
REVISION = "e8f8c211226b894fcb81acc59f3b34ba3efd5f42"


def load_script(relative):
    path = MODULE / relative
    spec = importlib.util.spec_from_file_location(path.stem, path)
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


def read_yaml(path):
    return yaml.safe_load(path.read_text(encoding="utf-8"))


def test_network_and_model_lock():
    lock = json.loads((MODULE / "models.lock").read_text())
    assert lock["revision"] == REVISION
    assert lock["model"] == "sentence-transformers/paraphrase-multilingual-MiniLM-L12-v2"
    assert {"1_Pooling/config.json", "config.json", "tokenizer.json", "model.safetensors"} <= lock["sha256"].keys()
    assert read_yaml(ROOT / "compose.yaml")["networks"]["models"]["internal"]
    services = read_yaml(MODULE / "compose.yaml")["services"]
    vllm = services["vllm-embedding"]
    assert vllm["image"] == "vllm/vllm-openai-cpu:v0.35.0"
    assert vllm["networks"] == ["models"] and "ports" not in vllm
    assert vllm["shm_size"] == "512m"
    assert vllm["volumes"][0]["read_only"]
    assert vllm["volumes"][0]["source"] == f"./models/{REVISION}"
    assert vllm["environment"]["HF_HUB_OFFLINE"] == "1"
    assert vllm["command"][:7] == [
        "/models/embed", "--runner", "pooling", "--served-model-name", "embed", "--max-model-len", "512"
    ]
    assert int(vllm["healthcheck"]["start_period"].removesuffix("s")) >= 30
    gateway = services["litellm"]
    assert gateway["image"] == "ghcr.io/berriai/litellm:v1.111.0"
    assert gateway["ports"] == ["127.0.0.1:28108:4000"]
    assert gateway["env_file"] == ["./.llm.env"]
    assert gateway["environment"]["DATABASE_URL"].endswith("@postgres:5432/litellm")
    dev = read_yaml(MODULE / "compose.dev.yaml")["services"]
    assert dev["litellm"]["environment"]["DATABASE_URL"].endswith("@gateway-db:5432/litellm")
    assert dev["gateway-db"]["environment"]["POSTGRES_DB"] == "litellm"
    assert "ports" not in dev["gateway-db"]


def test_gateway_and_consumers():
    config = read_yaml(MODULE / "litellm/config.yaml")
    assert config["general_settings"]["disable_spend_logs"]
    assert not config["general_settings"]["forward_client_headers_to_llm_api"]
    assert config["litellm_settings"]["turn_off_message_logging"]
    assert config["litellm_settings"]["require_auth_for_metrics_endpoint"]
    assert config["litellm_settings"]["callbacks"] == ["prometheus", "telemetry.handler"]
    settings = config["litellm_settings"]
    assert list(settings).index("prometheus_exclude_labels") < list(settings).index("callbacks")
    excluded = set(settings["prometheus_exclude_labels"])
    assert {"user", "end_user", "user_email", "user_alias", "hashed_api_key", "client_ip", "user_agent",
            "requested_model", "tag", "route", "mcp_tool_name", "mcp_server_name", "api_base"} <= excluded
    assert excluded.isdisjoint({"model_group", "api_key_alias", "status_code", "exception_status"})
    models = {item["model_name"]: item["litellm_params"] for item in config["model_list"]}
    assert models["llm"]["api_key"] == "os.environ/LLM_API_KEY"
    assert models["llm"]["model"] == "os.environ/LLM_MODEL"
    assert models["embed"]["model"] == "openai/embed"
    assert models["embed"]["api_base"] == "os.environ/EMBEDDING_API_BASE"
    assert models["embed"]["api_key"] == "os.environ/EMBEDDING_API_KEY"
    gateway_env = read_yaml(MODULE / "compose.yaml")["services"]["litellm"]["environment"]
    assert gateway_env["EMBEDDING_API_BASE"] == "http://vllm-embedding:8000/v1"
    assert gateway_env["EMBEDDING_API_KEY"] == "local-only"
    assert models["embed"]["input_cost_per_token"] == models["embed"]["output_cost_per_token"] == 0
    for port, name in enumerate(("data", "knowledge", "actions"), 28112):
        server = config["mcp_servers"][name]
        assert server["url"] == f"http://mcp-{name}:{port}/mcp"
        assert server["server_id"] == name
        assert server["transport"] == "http" and server["auth_type"] == "none"
        assert not server["allow_all_keys"]
        assert not server.get("extra_headers")
    for name in ("agent", "mcp"):
        for service in read_yaml(ROOT / "modules" / name / "compose.yaml")["services"].values():
            assert "LITELLM_MASTER_KEY" not in str(service)
            assert "LLM_API_KEY" not in service["environment"]
            assert ".llm.env" not in str(service)
            assert "models" not in service["networks"]


def test_download_cache_and_corruption(tmp_path, monkeypatch):
    models = load_script("scripts/models.py")
    expected = b"fixture"
    models.LOCK["sha256"] = {"nested/weights": hashlib.sha256(expected).hexdigest()}
    calls = []

    def fetch(url, timeout):
        calls.append(url)
        return io.BytesIO(expected if len(calls) == 1 else b"incomplete")

    monkeypatch.setattr(models, "urlopen", fetch)
    with pytest.raises(ValueError):
        models.prepare(tmp_path, check=True)
    models.prepare(tmp_path)
    models.prepare(tmp_path)
    models.prepare(tmp_path, check=True)
    assert len(calls) == 1 and f"/resolve/{REVISION}/nested/weights" in calls[0]
    path = tmp_path / "nested/weights"
    path.write_bytes(b"corrupt")
    with pytest.raises(ValueError):
        models.prepare(tmp_path, check=True)
    with pytest.raises(ValueError):
        models.prepare(tmp_path)
    assert path.read_bytes() == b"corrupt"


@pytest.mark.parametrize("failed", [True, False])
def test_langfuse_sends_only_numeric_usage_and_fixed_fields(monkeypatch, failed):
    # Exercise the actual callback body with a stand-in for LiteLLM's base class.
    monkeypatch.setitem(sys.modules, "litellm.integrations.custom_logger", SimpleNamespace(CustomLogger=object))
    telemetry = load_script("litellm/telemetry.py")
    sent = []

    async def capture(self, url, *, auth, json):
        sent.append(json)

    monkeypatch.setattr(httpx.AsyncClient, "post", capture)
    monkeypatch.setenv("LLM_MODEL", "gpt-4.1-mini")
    monkeypatch.setenv("DAY28_TRACING_ENABLED", "true")
    monkeypatch.delenv("GATEWAY_LANGFUSE_PUBLIC_KEY", raising=False)
    payload = dict(model_group="llm", startTime=100, endTime=101, response_cost=0.003,
                   prompt_tokens=23, completion_tokens=5, metadata={"jwt": "private"},
                   messages=["private"], error_str="private", response="private", id="private")
    callback = telemetry.handler.async_log_failure_event if failed else telemetry.handler.async_log_success_event
    args = ({"standard_logging_object": payload}, "private", None, None)
    asyncio.run(callback(*args))
    assert not sent
    monkeypatch.setenv("GATEWAY_LANGFUSE_PUBLIC_KEY", "private")
    monkeypatch.setenv("GATEWAY_LANGFUSE_SECRET_KEY", "private")
    asyncio.run(callback(*args))
    assert "private" not in json.dumps(sent)
    generation = sent[0]["batch"][1]["body"]
    assert generation["usageDetails"] == {"input": 23, "output": 5}
    assert generation["costDetails"] == {"total": 0.003}
    assert generation["level"] == ("ERROR" if failed else "DEFAULT")
    payload["model_group"] = "unknown"
    asyncio.run(callback(*args))
    assert len(sent) == 1
