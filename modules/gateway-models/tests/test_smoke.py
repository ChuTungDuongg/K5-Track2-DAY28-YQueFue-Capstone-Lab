"""Deterministic tests at the smoke runner's HTTP boundary."""

import importlib.util
import json
from pathlib import Path

import httpx
import jwt
import pytest

SPEC = importlib.util.spec_from_file_location(
    "gateway_smoke", Path(__file__).resolve().parents[1] / "scripts" / "smoke.py"
)
smoke = importlib.util.module_from_spec(SPEC)
SPEC.loader.exec_module(smoke)

CREDS = {
    "LITELLM_AGENT_KEY": "fixture-agent",
    "LITELLM_RESEARCH_KEY": "fixture-research",
    "LITELLM_PIPELINE_KEY": "fixture-pipeline",
    "MCP_LITELLM_API_KEY": "fixture-knowledge",
    "LITELLM_METRICS_KEY": "fixture-metrics",
    "LITELLM_MASTER_KEY": "fixture-admin",
    "JWT_SECRET": "synthetic-secret-for-smoke-tests-only",
}
AGENT, RESEARCH, PIPELINE, KNOWLEDGE = (CREDS[name] for name in smoke.KEY_NAMES)
METRICS = CREDS["LITELLM_METRICS_KEY"]
ADMIN = CREDS["LITELLM_MASTER_KEY"]
SECRET = CREDS["JWT_SECRET"]
FIXED_NOW = 1_800_000_000


def route_denial(path):
    return httpx.Response(403, json={
        "detail": "Virtual key is not allowed to call this route. Only allowed to call routes: "
                  f"['/other']. Tried to call route: {path}",
    })

LEGAL = {
    "public_doc_id": "DOC-PUBLIC",
    "restricted_doc_id": "DOC-RESTRICTED",
    "absent_doc_id": "DOC-ABSENT",
    "public_citation": {"document_number": "TEST-09", "article": "7", "clause": "1"},
    "public_excerpt": "Một đoạn công khai cho phép gửi đến model.",
    "number_query": "Điều 7 khoản 1 văn bản TEST-09",
    "meaning_query": "Hỏi lại quy định bằng từ ngữ thông thường",
    "visibility_query": "Tài liệu kiểm tra quyền đọc",
    "outside_query": "Truy vấn trả kết quả rỗng trong fixture",
}


def http_client(handler):
    return httpx.Client(base_url="http://127.0.0.1:28108", transport=httpx.MockTransport(handler))


class FixtureGateway:
    """Wire responses from the pinned transport and the partner tool contracts."""

    def __init__(self, *, metrics_key=METRICS):
        self.metrics_key = metrics_key
        self.calls = []
        self.public = {
            "doc_id": LEGAL["public_doc_id"], "min_role": "viewer",
            "citation": LEGAL["public_citation"],
            "content": LEGAL["public_excerpt"] + " omit-extra-context",
        }
        self.restricted = {
            "doc_id": LEGAL["restricted_doc_id"], "min_role": "analyst", "content": "restricted-context",
        }

    def __call__(self, request):
        path = request.url.path
        body = json.loads(request.content or b"null")
        key = request.headers.get("authorization", "").removeprefix("Bearer ")
        self.calls.append((request.method, path))
        jwt_headers = [name for name in request.headers if name.startswith("x-mcp-")]
        assert key != ADMIN or path == "/metrics/"
        assert not jwt_headers or path.startswith("/mcp/")
        if path == "/health/liveliness":
            assert not key
            return httpx.Response(200, json={"status": "ok"})
        if path == "/metrics/":
            if key != (self.metrics_key or ADMIN):
                return httpx.Response(401, text="private metrics denial")
            return httpx.Response(200, text="# TYPE litellm_test_total counter\nlitellm_test_total 1\n")
        if path == "/key/list":
            assert key == self.metrics_key
            return httpx.Response(403)
        if path.startswith("/mcp/"):
            return self.mcp(request, body, key, path.split("/")[-1], jwt_headers)
        return self.model(path, body, key)

    def model(self, path, body, key):
        if key == smoke.INVALID_KEY:
            return httpx.Response(401)
        if (key == self.metrics_key or path == smoke.CHAT_PATH and key in (PIPELINE, KNOWLEDGE)
                or path == smoke.EMBED_PATH and key in (AGENT, RESEARCH)):
            return route_denial(path)
        if path == smoke.CHAT_PATH and body["model"] != "llm":
            return httpx.Response(403, json={"error": {"type": smoke.MODEL_DENIAL}})
        if path == smoke.EMBED_PATH:
            phrases = body["input"] if isinstance(body["input"], list) else [body["input"]]
            return httpx.Response(200, json={"data": [
                {"index": index, "embedding": [0.1 + smoke.PHRASES.index(phrase)] * 384}
                for index, phrase in enumerate(phrases)
            ]})
        assert path == smoke.CHAT_PATH and key in (AGENT, RESEARCH)
        if "tools" in body:
            assert body["tool_choice"]["function"]["name"] == "search_documents"
            assert body["parallel_tool_calls"] is False
            query = LEGAL["number_query"] if LEGAL["number_query"] in str(body["messages"]) else smoke.QUERY
            message = {"tool_calls": [{
                "type": "function", "id": "fixture-call",
                "function": {"name": "search_documents", "arguments": json.dumps({"query": query, "top_k": 3})},
            }]}
        else:
            tool_message = body["messages"][-1]
            assert tool_message["role"] == "tool" and tool_message["tool_call_id"] == "fixture-call"
            results = json.loads(tool_message["content"])["results"]
            if results:
                assert results[0]["content"] in (smoke.SYNTHETIC_EXCERPT, LEGAL["public_excerpt"])
            citation = results[0]["citation"] if results else None
            answer = "Điều khoản này giới hạn tối đa sáu giờ." if results else "Không đủ căn cứ."
            message = {"content": json.dumps({"answer": answer, "citation": citation})}
        return httpx.Response(200, json={"choices": [{"message": message}]})

    def mcp(self, request, body, key, alias, jwt_headers):
        def envelope(result, *, sse=False):
            message = {"jsonrpc": "2.0", "id": body["id"], "result": result}
            if not sse:
                return httpx.Response(200, headers={"content-type": "application/json"},
                                      stream=httpx.ByteStream(json.dumps(message).encode()))
            packed = json.dumps(message, ensure_ascii=False)
            return httpx.Response(200, headers={"content-type": "text/event-stream; charset=utf-8"},
                                  text=f": comment\nevent: message\ndata: {packed}\n\n")

        auth_header = f"x-mcp-{alias}-authorization"
        assert jwt_headers in ([], [auth_header])
        method = body["method"]
        if method == "initialize":
            assert body["params"]["protocolVersion"] == smoke.PROTOCOL
            assert "mcp-protocol-version" not in request.headers
            if key in (PIPELINE, self.metrics_key) or key == RESEARCH and alias == "data":
                return httpx.Response(403)
            response = envelope({"protocolVersion": smoke.PROTOCOL}, sse=True)
            response.headers["mcp-session-id"] = "fixture-session"
            return response
        assert request.headers["mcp-session-id"] == "fixture-session"
        assert request.headers["mcp-protocol-version"] == smoke.PROTOCOL
        assert "text/event-stream" in request.headers["accept"]
        if method == "notifications/initialized":
            assert "id" not in body
            return httpx.Response(202)
        if method == "tools/list":
            assert key == AGENT or key == RESEARCH and alias == "knowledge"
            return envelope({"tools": [{"name": f"{alias}-{name}"} for name in sorted(smoke.TOOLS[alias])]})
        assert method == "tools/call"
        name = body["params"]["name"]
        short_name = name.removeprefix(alias + "-")
        assert name.startswith(alias + "-") and short_name in smoke.TOOLS[alias]
        args = body["params"]["arguments"]

        def failure(text):
            prefix = "" if text.startswith("Error:") else f"Error executing tool {short_name}: "
            return envelope({"isError": True, "content": [{"type": "text", "text": prefix + text}]}, sse=True)

        if key == KNOWLEDGE or key == RESEARCH and alias == "actions":
            return failure("Error: User not allowed to call this tool.")
        token = request.headers.get(auth_header, "").removeprefix("Bearer ")
        if not token:
            return failure("UNAUTHORIZED: protected fixture context")
        claims = jwt.decode(token, SECRET, algorithms=["HS256"], issuer="vin-day28",
                            options={"verify_exp": False, "verify_iat": False})
        if claims["exp"] < FIXED_NOW:
            return failure("UNAUTHORIZED: protected fixture context")
        assert claims["exp"] - claims["iat"] == 120
        role = claims["role"]
        if short_name in ("read_erp", "create_credit_request") and role == "viewer":
            return failure("FORBIDDEN: protected fixture context")
        if short_name == "create_credit_request":
            assert role == "analyst" and args["requested_vnd"] == 0
            return failure("VALIDATION_ERROR: protected fixture context")
        if short_name == "describe_dataset":
            return envelope({"structuredContent": {"datasets": {"crm.accounts": {}}}, "isError": False})
        if short_name == "search_documents":
            query = args["query"]
            rows = [] if query == LEGAL["outside_query"] else [self.public]
            if role == "analyst" and query == LEGAL["visibility_query"]:
                rows.append(self.restricted)
            result = {"results": rows, "count": len(rows), "role": role, "query": query}
            return envelope({"structuredContent": result, "isError": False}, sse=True)
        assert short_name == "get_document"
        if args["doc_id"] == "!":
            return failure("VALIDATION_ERROR: protected fixture context")
        if args["doc_id"] == LEGAL["public_doc_id"]:
            return envelope({"structuredContent": {"document": self.public}})
        if args["doc_id"] == LEGAL["restricted_doc_id"] and role == "analyst":
            return envelope({"structuredContent": {"document": self.restricted}})
        return failure("NOT_FOUND: protected fixture context")


@pytest.mark.parametrize("fixture,dedicated", [(None, False), (LEGAL, True)])
def test_smoke_through_http_boundary(monkeypatch, capsys, fixture, dedicated):
    monkeypatch.setattr(smoke.time, "time", lambda: FIXED_NOW)
    metrics_key = METRICS if dedicated else ""
    gateway = FixtureGateway(metrics_key=metrics_key)
    with http_client(gateway) as http:
        smoke.run(http, {**CREDS, "LITELLM_METRICS_KEY": metrics_key}, fixture)
    output = capsys.readouterr().out
    assert "PASS CP6" in output
    assert ("PASS CP4 seeded legal" in output) == bool(fixture)
    assert ("local admin scrape" in output) != dedicated
    assert not any(value in output for value in CREDS.values())
    assert "protected fixture context" not in output
    assert (("GET", "/key/list") in gateway.calls) == dedicated


def test_no_provider_skips_all_chat(monkeypatch, capsys):
    monkeypatch.setattr(smoke.time, "time", lambda: FIXED_NOW)
    gateway = FixtureGateway()
    with http_client(gateway) as http:
        smoke.run(http, CREDS, no_provider=True)
    assert ("POST", smoke.CHAT_PATH) not in gateway.calls
    assert "SKIP all chat requests" in capsys.readouterr().out


def test_route_denial_does_not_prove_unknown_model_rejection():
    gateway = FixtureGateway()

    def handler(request):
        return route_denial(request.url.path) if request.url.path == smoke.CHAT_PATH else gateway(request)

    with http_client(handler) as http, pytest.raises(smoke.SmokeError, match="unexpected rejection category"):
        smoke.run(http, CREDS)


def test_unrelated_403_is_not_a_model_or_route_denial():
    with http_client(lambda _: httpx.Response(403, json={"error": {"message": "unrelated"}})) as http:
        with pytest.raises(smoke.SmokeError, match="unexpected rejection category"):
            smoke.expect_rejection(lambda: smoke.embeddings(http, AGENT, "fixture", 1),
                                   smoke.MODEL_DENIAL, smoke.ROUTE_DENIAL)


def test_scrape_checks_every_sample_for_private_labels():
    def handler(request):
        if request.headers.get("authorization") == f"Bearer {METRICS}":
            return httpx.Response(200, text='litellm_ok 1\nlitellm_tokens{user_agent="private"} 2\n')
        return httpx.Response(401)

    with http_client(handler) as http, pytest.raises(smoke.SmokeError, match="sensitive label"):
        smoke.check_metrics(http, CREDS, SECRET)


@pytest.mark.parametrize("error_text", [
    "Tool not found", "Upstream timeout", "NOT_FOUND: hidden",
    "Error executing tool unknown: FORBIDDEN: protected fixture context",
    "Error executing tool read_erp: Upstream 403: not an authorization outcome",
])
def test_nested_unrelated_errors_do_not_count_as_permissions_denial(error_text):
    with pytest.raises(smoke.SmokeError, match="unexpected rejection category"):
        smoke.expect_rejection(lambda: smoke.tool_payload({
            "isError": True, "content": [{"type": "text", "text": error_text}],
        }), "FORBIDDEN", "UNAUTHORIZED", "GATEWAY_MCP_DENIAL")


@pytest.mark.parametrize("text,code", [
    ("Error executing tool read_erp: FORBIDDEN: protected fixture context", "FORBIDDEN"),
    ("Error: Error executing tool get_document: UNAUTHORIZED: protected fixture context", "UNAUTHORIZED"),
])
def test_installed_mcp_tool_error_wrappers(text, code):
    smoke.expect_rejection(lambda: smoke.tool_payload({
        "isError": True, "content": [{"type": "text", "text": text}],
    }), code)


def test_structured_error_precedes_success_payload_and_legacy_text_works():
    result = {"isError": True, "structuredContent": {"code": "FORBIDDEN", "document": "private"}}
    smoke.expect_rejection(lambda: smoke.tool_payload(result), "FORBIDDEN")
    assert smoke.tool_payload({"content": [{"type": "text", "text": '{"count":0}'}]}) == {"count": 0}
    with pytest.raises(smoke.SmokeError, match="invalid MCP error flag"):
        smoke.tool_payload({"isError": "false", "structuredContent": {"count": 0}})


@pytest.mark.parametrize("status", [404, 429, 500, 503])
def test_transport_failures_do_not_count_as_permissions_denial(status):
    with http_client(lambda _: httpx.Response(status)) as http:
        with pytest.raises(smoke.SmokeError, match="unexpected rejection category"):
            smoke.check_mcp_scope(http, "data", PIPELINE, "fixture-token")


@pytest.mark.parametrize("mutate", ["order", "index", "nan", "bool", "count", "dimension"])
def test_batch_embedding_regression_is_detected(mutate):
    gateway = FixtureGateway()

    def handler(request):
        response = gateway(request)
        if request.url.path != smoke.EMBED_PATH or not isinstance(json.loads(request.content)["input"], list):
            return response
        body = response.json()
        rows = body["data"]
        if mutate == "order":
            rows[0]["embedding"], rows[1]["embedding"] = rows[1]["embedding"], rows[0]["embedding"]
        elif mutate == "index":
            rows[0]["index"] = 1
        elif mutate == "nan":
            rows[0]["embedding"][0] = float("nan")
        elif mutate == "bool":
            rows[0]["embedding"][0] = True
        elif mutate == "count":
            rows.pop()
        else:
            rows[0]["embedding"].pop()
        return httpx.Response(200, content=json.dumps(body))

    with http_client(handler) as http, pytest.raises(smoke.SmokeError):
        smoke.check_embeddings(http, PIPELINE, KNOWLEDGE)


def test_main_redacts_gateway_exception_and_does_not_retry(monkeypatch, capsys, tmp_path):
    for key, value in CREDS.items():
        monkeypatch.setenv(key, value)
    attempts = []

    def handler(request):
        attempts.append(request)
        raise httpx.ReadTimeout("private diagnostic fixture", request=request)

    http = http_client(handler)
    monkeypatch.setattr(smoke.httpx, "Client", lambda **_: http)
    assert smoke.main(["--env-file", str(tmp_path / ".env")]) == 1
    assert capsys.readouterr().err == "FAIL gateway request timed out\n"
    assert len(attempts) == 1


def test_root_dotenv_literals_and_shell_override(monkeypatch, tmp_path):
    for name in CREDS:
        monkeypatch.delenv(name, raising=False)
    path = tmp_path / ".env"
    path.write_text("\n".join(f"{name}='{value}' # example" for name, value in CREDS.items()), encoding="utf-8")
    monkeypatch.setenv("LITELLM_AGENT_KEY", "shell-agent")
    assert smoke.read_credentials(path) == {**CREDS, "LITELLM_AGENT_KEY": "shell-agent"}
