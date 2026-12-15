"""Read-only CP1/CP4/CP6 gateway smoke. Output contains check labels only."""

from __future__ import annotations

import argparse
import json
import logging
import math
import os
import re
import sys
import time
from pathlib import Path
from urllib.parse import urlsplit

import httpx
import jwt

ROOT = Path(__file__).resolve().parents[3]
KEY_NAMES = (
    "LITELLM_AGENT_KEY",
    "LITELLM_RESEARCH_KEY",
    "LITELLM_PIPELINE_KEY",
    "MCP_LITELLM_API_KEY",
)
TOOLS = {
    "data": {"describe_dataset", "read_crm", "read_erp", "query_gold", "get_lineage"},
    "knowledge": {"search_documents", "get_document"},
    "actions": {"create_credit_request"},
}
PROTOCOL = "2025-06-18"
INVALID_KEY = "sk-capstone-smoke-intentionally-invalid"
CHAT_PATH = "/v1/chat/completions"
EMBED_PATH = "/v1/embeddings"
QUERY = "Thời giờ làm việc bình thường"
PHRASES = (QUERY, "Điều kiện cấp hạn mức tín dụng", "Hồ sơ bảo vệ dữ liệu cá nhân")
ACTION_ARGS = {
    "account_id": "C-0",
    "requested_vnd": 0,  # Tool validation rejects this before any store call.
    "reason": "Validation probe",
    "idempotency_key": "gateway-smoke-validation",
}
SYNTHETIC_CITATION = {"doc_id": "DOC-SMOKE-1", "document_number": "SMOKE-01", "article": "4", "clause": "2"}
SYNTHETIC_EXCERPT = "Điều 4, khoản 2. Ca thử nghiệm kéo dài tối đa sáu giờ."
MODEL_DENIAL = "key_model_access_denied"
ROUTE_DENIAL = "key_route_denied"
TOOL_CODES = ("FORBIDDEN", "UNAUTHORIZED", "VALIDATION_ERROR", "NOT_FOUND")


class SmokeError(Exception):
    """Carries a fixed diagnostic only."""


class Rejected(SmokeError):
    """An explicit transport or MCP error classified without retaining its body."""

    def __init__(self, code):
        self.code = code
        super().__init__("request rejected")


def require(condition, diagnostic):
    if not condition:
        raise SmokeError(diagnostic)


def read_credentials(path):
    names = {*KEY_NAMES, "JWT_SECRET", "LITELLM_METRICS_KEY", "LITELLM_MASTER_KEY"}
    values = {}
    if path.exists():
        for line in path.read_text(encoding="utf-8-sig").splitlines():
            match = re.match(r"\s*(?:export\s+)?(\w+)\s*=\s*(.*)", line)
            if match is None or match[1] not in names:
                continue
            name, raw = match.groups()
            require(name not in values, "duplicate credential declaration")
            literal = re.fullmatch(r"""(?:'([^']*)'|"([^"]*)"|([^\s#]*))(?:\s+#.*)?\s*""", raw)
            require(literal is not None, "expected a single-line literal credential")
            values[name] = next(value for value in literal.groups() if value is not None)
    values = {name: os.environ.get(name, values.get(name, "")) for name in names}
    for name in names:
        require(re.fullmatch(r"[A-Za-z0-9_.~+/=-]*", values[name]), "unsupported credential format")
    for name in (*KEY_NAMES, "JWT_SECRET"):
        require(values[name], f"missing {name}")
    master = values["LITELLM_MASTER_KEY"]
    metrics = values["LITELLM_METRICS_KEY"]
    app_keys = {values[name] for name in KEY_NAMES}
    require(len(app_keys) == len(KEY_NAMES) and not app_keys.intersection({master, metrics, INVALID_KEY}),
            "application keys must be distinct from one another and the scrape credentials")
    require(metrics or master, "missing local scrape credential")
    require(not metrics or metrics != master, "dedicated scrape credential equals local admin credential")
    return values


def issue_jwt(secret, role, *, expired=False):
    now = int(time.time())
    return jwt.encode(
        {
            "sub": "gateway-smoke",
            "iss": "vin-day28",
            "role": role,
            "iat": now - 240 if expired else now,
            "exp": now - 120 if expired else now + 120,
        },
        secret,
        algorithm="HS256",
    )


def bearer(key):
    return {"Authorization": f"Bearer {key}"} if key else {}


def expect_rejection(operation, *codes):
    try:
        operation()
    except Rejected as error:
        require(error.code in codes, "unexpected rejection category")
        return
    raise SmokeError("expected an explicit rejection")


def mcp_error_code(text):
    if not isinstance(text, str):
        return None
    text = text.removeprefix("Error: ")
    wrapper = re.match(r"Error executing tool ([a-z_]+): ", text)
    if wrapper and any(wrapper[1] in tools for tools in TOOLS.values()):
        text = text[wrapper.end():]
    for code in TOOL_CODES:
        if text == code or text.startswith(code + ":"):
            return code
    if (
        text == "User not allowed to call this tool."
        or text.startswith("The key is not allowed to access the requested MCP servers:")
        or text.startswith("The key has no MCP servers granted,")
    ):
        return "GATEWAY_MCP_DENIAL"
    return None


def tool_payload(result):
    content = result.get("content", [])
    structured = result.get("structuredContent")
    if result.get("isError") is True:
        code = mcp_error_code(structured.get("code")) if isinstance(structured, dict) else None
        if not code:
            code = next(
                (code for item in content if item.get("type") == "text"
                 if (code := mcp_error_code(item.get("text"))) is not None),
                None,
            )
        raise Rejected(code)
    require(result.get("isError", False) is False, "invalid MCP error flag")
    if structured is None:
        require(len(content) == 1 and content[0].get("type") == "text", "missing MCP object result")
        structured = json.loads(content[0]["text"])
    require(isinstance(structured, dict), "invalid MCP object result")
    return structured


def mcp_envelope(response, request_id):
    media = response.headers.get("content-type", "").split(";", 1)[0].strip()
    if media == "application/json":
        response.read()
        return response.json()
    require(media == "text/event-stream", "unexpected MCP response media type")
    lines = []
    consumed = 0
    deadline = time.monotonic() + 30
    for line in response.iter_lines():
        consumed += len(line) + 1
        require(consumed <= 2_000_000 and time.monotonic() < deadline, "MCP response exceeded smoke limits")
        if line.startswith("data:"):
            lines.append(line[5:].removeprefix(" "))
        if not line and lines:
            message = json.loads("\n".join(lines))
            if message.get("id") == request_id:
                return message
            lines.clear()
    raise SmokeError("missing MCP response for request")


class MCP:
    """A bounded, POST-only Streamable HTTP session for the pinned gateway."""

    def __init__(self, http, alias, key, token):
        self.http = http
        self.path = f"/mcp/{alias}"
        self.alias = alias
        self.headers = {**bearer(key), "Accept": "application/json, text/event-stream"}
        if token:
            self.headers[f"x-mcp-{alias}-authorization"] = f"Bearer {token}"
        self.request_id = 0

    def request(self, method, params=None, *, notification=False):
        body = {"jsonrpc": "2.0", "method": method}
        if params is not None:
            body["params"] = params
        if not notification:
            self.request_id += 1
            body["id"] = self.request_id
        with self.http.stream("POST", self.path, headers=self.headers, json=body) as response:
            expected = 202 if notification else 200
            if response.status_code != expected:
                raise Rejected(response.status_code)
            if notification:
                return None
            message = mcp_envelope(response, self.request_id)
            if method == "initialize" and "mcp-session-id" in response.headers:
                self.headers["Mcp-Session-Id"] = response.headers["mcp-session-id"]
        require(message.get("jsonrpc") == "2.0" and type(message.get("id")) is int
                and message["id"] == self.request_id, "invalid MCP response envelope")
        if "error" in message:
            raise Rejected(mcp_error_code(message["error"].get("message")))
        return message["result"]

    def initialize(self):
        result = self.request("initialize", {
            "protocolVersion": PROTOCOL,
            "capabilities": {},
            "clientInfo": {"name": "capstone-gateway-smoke", "version": "1"},
        })
        require(result.get("protocolVersion") == PROTOCOL, "unexpected MCP protocol version")
        self.headers["MCP-Protocol-Version"] = PROTOCOL
        self.request("notifications/initialized", notification=True)
        return self

    def list_tools(self):
        result = self.request("tools/list")
        actual = [tool["name"] for tool in result["tools"]]
        expected = {f"{self.alias}-{tool}" for tool in TOOLS[self.alias]}
        require(not result.get("nextCursor") and len(actual) == len(expected)
                and set(actual) == expected, "unexpected MCP tool catalog")

    def call(self, tool, arguments):
        return tool_payload(self.request("tools/call", {
            "name": f"{self.alias}-{tool}",
            "arguments": arguments,
        }))


def http_json(http, path, key, body):
    with http.stream("POST", path, headers=bearer(key), json=body) as response:
        if response.status_code == 403 and response.read():
            try:
                body = response.json()
                error = body.get("error", {})
                if error.get("type") == MODEL_DENIAL:
                    raise Rejected(MODEL_DENIAL)
                message = body.get("detail", error.get("message", ""))
                if message.startswith("Virtual key is not allowed to call this route"):
                    raise Rejected(ROUTE_DENIAL)
            except (AttributeError, ValueError):
                pass
        if response.status_code != 200:
            raise Rejected(response.status_code)
        return response.read() and response.json()


def chat(http, key, messages, **options):
    body = {"model": "llm", "messages": messages, **options}
    choice = http_json(http, CHAT_PATH, key, body)["choices"][0]
    return choice["message"]


def forced_search(http, key, query=QUERY):
    question = (
        "Hãy dùng công cụ tìm tài liệu để trả lời về thời giờ làm việc bình thường. "
        f"Truyền nguyên văn truy vấn «{query}» và lấy đúng 3 kết quả."
    )
    messages = [{"role": "user", "content": question}]
    message = chat(http, key, messages,
                   tools=[{"type": "function", "function": {
                       "name": "search_documents",
                       "description": "Tìm tài liệu theo truy vấn tiếng Việt.",
                       "strict": True,
                       "parameters": {
                           "type": "object",
                           "properties": {"query": {"type": "string"}, "top_k": {"type": "integer"}},
                           "required": ["query", "top_k"],
                           "additionalProperties": False,
                       },
                   }}],
                   tool_choice={"type": "function", "function": {"name": "search_documents"}},
                   parallel_tool_calls=False)
    calls = message.get("tool_calls", [])
    require(len(calls) == 1, "expected one forced tool call")
    call = calls[0]
    require(call.get("type") == "function" and call["function"].get("name") == "search_documents"
            and isinstance(call.get("id"), str) and call["id"], "unexpected forced tool call")
    arguments = json.loads(call["function"]["arguments"])
    require(arguments == {"query": query, "top_k": 3} and type(arguments["top_k"]) is int,
            "unexpected forced tool arguments")
    # Rebuild the message from the validated call before sending it back to the provider.
    messages.append({"role": "assistant", "tool_calls": [{
        "id": call["id"], "type": "function",
        "function": {"name": "search_documents", "arguments": json.dumps(arguments, ensure_ascii=False)},
    }]})
    return messages, call["id"], arguments


def summarize(http, key, messages, call_id, evidence):
    citation = evidence[0]["citation"] if evidence else None
    instruction = (
        "Chỉ dùng kết quả công cụ. Trả JSON gồm answer và citation. "
        "Viết câu trả lời tiếng Việt, sao chép nguyên đối tượng citation. "
        "Nếu danh sách rỗng, answer phải đúng là 'Không đủ căn cứ.' và citation là null."
    )
    reply = chat(http, key, [
        {"role": "system", "content": instruction},
        *messages,
        {"role": "tool", "tool_call_id": call_id,
         "content": json.dumps({"results": evidence}, ensure_ascii=False)},
    ], response_format={"type": "json_object"})
    require(not reply.get("tool_calls"), "unexpected tool call during synthesis")
    result = json.loads(reply["content"])
    answer = result["answer"]
    require("citation" in result and result["citation"] == citation, "citation changed during synthesis")
    if evidence:
        require(re.search(r"[àáảãạăằắẳẵặâầấẩẫậđèéẻẽẹêềếểễệìíỉĩịòóỏõọôồốổỗộơờớởỡợùúủũụưừứửữựỳýỷỹỵ]",
                          answer, re.IGNORECASE) and len(answer.split()) >= 4
                and answer != "Không đủ căn cứ.", "expected a substantive Vietnamese answer")
        if citation == SYNTHETIC_CITATION:
            require(re.search(r"\b(?:6|sáu)\s+giờ\b", answer, re.IGNORECASE),
                    "synthetic answer omitted the fixture's time limit")
    else:
        require(answer == "Không đủ căn cứ.", "model failed to abstain on empty evidence")


def embeddings(http, key, value, count):
    body = http_json(http, EMBED_PATH, key, {"model": "embed", "input": value})
    rows = body["data"]
    require(isinstance(rows, list) and len(rows) == count, "embedding count mismatch")
    vectors = []
    for index, row in enumerate(rows):
        require(type(row.get("index")) is int and row["index"] == index, "embedding index mismatch")
        vector = row["embedding"]
        require(isinstance(vector, list) and len(vector) == 384
                and all(type(x) in (int, float) and math.isfinite(x) for x in vector),
                "expected 384 finite embedding numbers")
        vectors.append(vector)
    return vectors


def same_vector(left, right):
    return all(math.isclose(a, b, rel_tol=1e-4, abs_tol=1e-5) for a, b in zip(left, right, strict=True))


def check_embeddings(http, pipeline_key, knowledge_key):
    batch = embeddings(http, pipeline_key, list(PHRASES), len(PHRASES))
    singles = [embeddings(http, knowledge_key, phrase, 1)[0] for phrase in PHRASES]
    for index, vector in enumerate(batch):
        matches = [i for i, single in enumerate(singles) if same_vector(vector, single)]
        require(matches == [index], "batch and singleton embeddings disagree or are indistinguishable")


def check_mcp(http, agent, research, embed_keys, secret):
    viewer = issue_jwt(secret, "viewer")
    analyst = issue_jwt(secret, "analyst")
    researcher = issue_jwt(secret, "research")
    sessions = {alias: MCP(http, alias, agent, viewer).initialize() for alias in TOOLS}
    for session in sessions.values():
        session.list_tools()
    data = sessions["data"].call("describe_dataset", {"name": "crm.accounts"})
    require("crm.accounts" in data["datasets"], "dataset catalog entry missing")
    expect_rejection(lambda: sessions["data"].call("read_erp", {"limit": 1}), "FORBIDDEN")
    for token in (None, issue_jwt(secret, "viewer", expired=True)):
        expect_rejection(lambda: MCP(http, "data", agent, token).initialize().call(
            "describe_dataset", {"name": "crm.accounts"}), "UNAUTHORIZED")
    expect_rejection(lambda: sessions["knowledge"].call("get_document", {"doc_id": "!"}), "VALIDATION_ERROR")
    research_session = MCP(http, "knowledge", research, researcher).initialize()
    research_session.list_tools()
    expect_rejection(lambda: research_session.call("get_document", {"doc_id": "!"}), "VALIDATION_ERROR")
    expect_rejection(lambda: sessions["actions"].call("create_credit_request", ACTION_ARGS), "FORBIDDEN")
    expect_rejection(lambda: MCP(http, "actions", agent, analyst).initialize().call(
        "create_credit_request", ACTION_ARGS), "VALIDATION_ERROR")

    for key, aliases in ((research, ("data", "actions")), *((key, TOOLS) for key in embed_keys)):
        for alias in aliases:
            check_mcp_scope(http, alias, key, viewer)


def check_mcp_scope(http, alias, key, token, *transport_codes):
    probes = {
        "data": ("describe_dataset", {"name": "crm.accounts"}),
        "knowledge": ("get_document", {"doc_id": "!"}),
        "actions": ("create_credit_request", ACTION_ARGS),
    }
    tool, args = probes[alias]
    expect_rejection(lambda: MCP(http, alias, key, token).initialize().call(tool, args),
                     403, "GATEWAY_MCP_DENIAL", *transport_codes)


def check_legal(http, agent, research, secret, fixture, *, no_provider=False):
    public_id = fixture["public_doc_id"]
    restricted_id = fixture["restricted_doc_id"]
    absent_id = fixture["absent_doc_id"]
    excerpt = fixture["public_excerpt"]
    citation = fixture["public_citation"]
    require(len({public_id, restricted_id, absent_id}) == 3
            and all(isinstance(value, str) and value for value in (public_id, restricted_id, absent_id, excerpt))
            and isinstance(citation, dict) and citation, "invalid legal fixture")
    viewer = MCP(http, "knowledge", agent, issue_jwt(secret, "viewer")).initialize()
    analyst = MCP(http, "knowledge", agent, issue_jwt(secret, "analyst")).initialize()
    researcher = MCP(http, "knowledge", research, issue_jwt(secret, "research")).initialize()

    def search(session, query, role, top_k=20):
        result = session.call("search_documents", {"query": query, "top_k": top_k, "category": "legal"})
        rows = result["results"]
        require(result["role"] == role and result["query"] == query
                and len(rows) == result["count"] <= top_k, "unexpected legal search result")
        return rows

    if no_provider:
        arguments = {"query": fixture["number_query"], "top_k": 5}
    else:
        messages, call_id, arguments = forced_search(http, agent, fixture["number_query"])
    rows = search(viewer, arguments["query"], "viewer", arguments["top_k"])
    evidence = next((row for row in rows if row["doc_id"] == public_id), None)
    require(evidence is not None and evidence["min_role"] == "viewer"
            and evidence.get("citation") == citation and excerpt in evidence["content"],
            "numbered legal search did not return the approved public evidence")
    print(f"PASS legal retrieval rank {rows.index(evidence) + 1}")
    rows = search(viewer, fixture["meaning_query"], "viewer")
    rank = next((index for index, row in enumerate(rows, 1)
                 if row["doc_id"] == public_id and row.get("citation") == citation), None)
    require(rank is not None, "public citation missing from paraphrased legal query")
    print(f"PASS legal retrieval rank {rank}")

    query = fixture["visibility_query"]
    viewer_rows = search(viewer, query, "viewer")
    analyst_rows = search(analyst, query, "analyst")
    require(all(row["min_role"] == "viewer" and row["doc_id"] != restricted_id for row in viewer_rows)
            and any(row["doc_id"] == public_id for row in viewer_rows)
            and any(row["doc_id"] == restricted_id and row["min_role"] == "analyst" for row in analyst_rows),
            "legal search visibility mismatch")
    for session in (viewer, researcher):
        document = session.call("get_document", {"doc_id": public_id})["document"]
        require(document["doc_id"] == public_id and document["min_role"] == "viewer"
                and document.get("citation") == citation and excerpt in document["content"],
                "public document evidence mismatch")
    document = analyst.call("get_document", {"doc_id": restricted_id})["document"]
    require(document["doc_id"] == restricted_id and document["min_role"] == "analyst",
            "restricted document missing for analyst")
    for doc_id in (restricted_id, absent_id):
        expect_rejection(lambda: viewer.call("get_document", {"doc_id": doc_id}), "NOT_FOUND")
    if "outside_query" in fixture:
        require(not search(viewer, fixture["outside_query"], "viewer"),
                "outside-corpus query returned search results")
    if not no_provider:
        # Only the operator-approved excerpt and citation are sent to the model.
        summarize(http, agent, messages, call_id, [{"citation": evidence["citation"], "content": excerpt}])


def check_metrics(http, creds, secret, *, no_provider=False):
    def scrape(key):
        with http.stream("GET", "/metrics/", headers=bearer(key)) as response:
            if response.status_code != 200:
                raise Rejected(response.status_code)
            found = False
            for line in response.iter_lines():
                if re.match(r"^litellm_[a-zA-Z0-9_]+(?:[ {])", line):
                    found = True
                    require(not re.search(
                        r'[{,]\s*(?:user|end_user|user_email|user_alias|hashed_api_key|client_ip|user_agent|'
                        r'requested_model|tag|route|api_base|mcp_tool_name|mcp_server_name)="', line
                    ), "sensitive label in LiteLLM scrape")
            return found

    expect_rejection(lambda: scrape(None), 401, 403)
    for name in KEY_NAMES:
        expect_rejection(lambda: scrape(creds[name]), 401, 403)
    dedicated = creds["LITELLM_METRICS_KEY"]
    require(scrape(dedicated or creds["LITELLM_MASTER_KEY"]), "no LiteLLM metric samples in scrape")
    if not dedicated:
        print("SKIP dedicated metrics key scope checks (local admin scrape)")
        return
    if not no_provider:
        expect_rejection(lambda: chat(http, dedicated, [{"role": "user", "content": "Xin chào"}]),
                         ROUTE_DENIAL, MODEL_DENIAL)
    expect_rejection(lambda: embeddings(http, dedicated, QUERY, 1), ROUTE_DENIAL, MODEL_DENIAL)
    token = issue_jwt(secret, "viewer")
    for alias in TOOLS:
        check_mcp_scope(http, alias, dedicated, token, 401)
    with http.stream("GET", "/key/list", headers=bearer(dedicated)) as response:
        require(response.status_code in (401, 403), "dedicated metrics key admin read was not denied")


def run(http, creds, fixture=None, *, no_provider=False):
    agent, research, pipeline, knowledge = (creds[name] for name in KEY_NAMES)
    secret = creds["JWT_SECRET"]
    require(http.get("/health/liveliness").status_code == 200, "gateway liveness failed")
    print("PASS CP1 liveness")
    expect_rejection(lambda: embeddings(http, INVALID_KEY, QUERY, 1), 401)
    for key in (agent, research):
        expect_rejection(lambda: embeddings(http, key, QUERY, 1), MODEL_DENIAL, ROUTE_DENIAL)
    print("PASS CP1 invalid key and embedding scope denials")
    check_embeddings(http, pipeline, knowledge)
    print("PASS CP1 ordered finite 384-dimensional embeddings")
    if no_provider:
        print("SKIP all chat requests including chat scope, unknown model, tool calling and synthesis")
    else:
        prompt = [{"role": "user", "content": "Xin chào"}]
        for key in (pipeline, knowledge):
            expect_rejection(lambda: chat(http, key, prompt), MODEL_DENIAL, ROUTE_DENIAL)
        expect_rejection(lambda: http_json(http, CHAT_PATH, agent, {
            "model": "capstone-smoke-unknown-model", "messages": prompt,
        }), MODEL_DENIAL)
        print("PASS CP1 chat scope and unknown model denials")
        messages, call_id, _ = forced_search(http, agent)
        summarize(http, agent, messages, call_id, [{"citation": SYNTHETIC_CITATION, "content": SYNTHETIC_EXCERPT}])
        summarize(http, research, messages, call_id, [])
        print("PASS CP1/CP4 Vietnamese tool call, synthetic citation and empty-evidence abstention")
    check_mcp(http, agent, research, (pipeline, knowledge), secret)
    print("PASS CP4 MCP catalogs, forwarded JWTs and explicit scope denials")
    check_metrics(http, creds, secret, no_provider=no_provider)
    print("PASS CP6 authorized LiteLLM scrape and application key denials")
    if fixture is None:
        print("SKIP CP4 seeded legal retrieval, visibility and citation roundtrip")
    else:
        check_legal(http, agent, research, secret, fixture, no_provider=no_provider)
        print("PASS CP4 seeded legal retrieval, visibility and citation roundtrip")


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--env-file", type=Path, default=ROOT / ".env")
    parser.add_argument("--base-url", default="http://127.0.0.1:28108")
    parser.add_argument("--no-provider", action="store_true", help="Skip all chat requests for local-only checks")
    parser.add_argument("--legal-fixture", type=Path, help="Opt in to checks against a pre-seeded public legal fixture")
    args = parser.parse_args(argv)
    logging.disable(logging.CRITICAL)
    try:
        endpoint = urlsplit(args.base_url)
        require(endpoint.scheme == "http" and endpoint.hostname in {"localhost", "127.0.0.1", "litellm"}
                and endpoint.port and endpoint.path in ("", "/") and not endpoint.query and not endpoint.fragment
                and endpoint.username is None and endpoint.password is None, "expected a local gateway origin")
        credentials = read_credentials(args.env_file)
        fixture = None
        if args.legal_fixture:
            fixture = json.loads(args.legal_fixture.read_text(encoding="utf-8-sig"))
            require(isinstance(fixture, dict), "expected a legal fixture object")
        with httpx.Client(base_url=args.base_url, timeout=30, follow_redirects=False, trust_env=False) as http:
            run(http, credentials, fixture, no_provider=args.no_provider)
    except SmokeError as error:
        print(f"FAIL {error}", file=sys.stderr)
        return 1
    except httpx.TimeoutException:
        print("FAIL gateway request timed out", file=sys.stderr)
        return 1
    except httpx.HTTPError:
        print("FAIL gateway transport error", file=sys.stderr)
        return 1
    except Exception:
        print("FAIL invalid configuration or gateway response", file=sys.stderr)
        return 1
    return 0


if __name__ == "__main__":
    sys.exit(main())
