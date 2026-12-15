from __future__ import annotations

import hashlib
import json
import re
import unicodedata
from decimal import Decimal
from typing import Annotated, Any, Callable, Literal

from langchain_core.messages import AIMessage, AnyMessage, HumanMessage
from langchain_core.tools import StructuredTool
from langgraph.prebuilt import InjectedState
from langgraph.types import interrupt
from pydantic import BaseModel, Field

from agent_api import a2a_client, mcp_client, sandbox
from agent_api.auth import TOOL_ROLES, allowed
from agent_api.metrics import tool_denied_total
from agent_api.tracing import traced_tool

ACCOUNT_RE = re.compile(r"^C-\d+$")
AMOUNT_RE = re.compile(r"(?<![\w-])(\d+(?:[., ]\d+)*)(?:\s*(nghìn|ngàn|triệu|tỷ|tỉ))?(?!\w)")
AMOUNT_UNITS = {"nghìn": 1_000, "ngàn": 1_000, "triệu": 1_000_000, "tỷ": 1_000_000_000, "tỉ": 1_000_000_000}
SHORT_NAMES = set(TOOL_ROLES)


class CrmArgs(BaseModel):
    account_id: str | None = None
    region: str | None = None
    segment: str | None = None
    limit: int | None = None


class ErpArgs(BaseModel):
    account_id: str | None = None
    kind: str = "orders"
    status: str | None = None
    limit: int | None = None


class GoldArgs(BaseModel):
    view: str = "account_facts"
    account_id: str | None = None


class LineageArgs(BaseModel):
    limit: int = 20


class DatasetArgs(BaseModel):
    name: str | None = None


class SearchArgs(BaseModel):
    query: str
    top_k: int = 5
    category: Literal["agent", "credit", "data", "legal", "ops", "order", "privacy", "vendor"] | None = None


class DocArgs(BaseModel):
    doc_id: str


class CreditArgs(BaseModel):
    account_id: str
    requested_vnd: int = Field(strict=True)
    reason: str
    messages: Annotated[list[AnyMessage], InjectedState("messages")]


class PythonArgs(BaseModel):
    code: str = Field(..., min_length=1, max_length=8000)


class ResearchArgs(BaseModel):
    question: str


def idempotency_key(thread_key: str, account_id: str, requested_vnd: int, reason: str) -> str:
    raw = f"{thread_key}|{account_id}|{requested_vnd}|{reason}"
    return hashlib.sha256(raw.encode("utf-8")).hexdigest()[:32]


def _normalized(text: str) -> str:
    return " ".join(unicodedata.normalize("NFC", text).casefold().split())


def can_request_credit(message: str) -> bool:
    text = _normalized(message)
    return bool(re.search(r"(?<![\w-])c-\d+(?![\w-])", text) and AMOUNT_RE.search(text))


def _user_supplied_request(messages: list[AnyMessage], account: str, amount: int, reason: str) -> bool:
    user_message = next((msg.content for msg in reversed(messages) if isinstance(msg, HumanMessage)), "")
    if not isinstance(user_message, str):
        return False
    text = _normalized(user_message)
    if not re.search(rf"(?<![\w-]){re.escape(account.casefold())}(?![\w-])", text):
        return False
    if not re.search(rf"(?<!\w){re.escape(_normalized(reason))}(?!\w)", text):
        return False
    for number, unit in AMOUNT_RE.findall(text):
        groups = re.split(r"[., ]", number)
        if len(groups) == 1 or all(len(group) == 3 for group in groups[1:]):
            value = Decimal("".join(groups))
        elif unit and len(groups) == 2 and " " not in number:
            value = Decimal(".".join(groups))
        else:
            continue
        if value * AMOUNT_UNITS.get(unit, 1) == amount:
            return True
    return False


def _single_credit_call(messages: list[AnyMessage]) -> bool:
    calls = 0
    for message in reversed(messages):
        if isinstance(message, HumanMessage):
            break
        if isinstance(message, AIMessage):
            calls += sum(call["name"] == "create_credit_request" for call in message.tool_calls)
    return calls == 1


def short_name(name: str) -> str:
    if name in SHORT_NAMES:
        return name
    for short in SHORT_NAMES:
        if name.endswith(short) or short in name:
            return short
    return name


def _denied(tool: str, role: str) -> str:
    tool_denied_total.labels(tool=tool, role=role).inc()
    return f"TỪ CHỐI: vai trò {role} không được dùng {tool}"


def build_tools(
    user_jwt: str, role: str, thread_key: str, *, expose_credit: bool = True,
) -> list[StructuredTool]:
    async def call_mcp(name: str, args: dict[str, Any]) -> str:
        if not allowed(name, role):
            return _denied(name, role)
        try:
            result = await mcp_client.mcp_call(name, args, user_jwt)
        except PermissionError:
            return _denied(name, role)
        except Exception:
            return f"LỖI CÔNG CỤ {name}: dịch vụ không khả dụng"
        if isinstance(result, str):
            return result
        return json.dumps(result, ensure_ascii=False)

    async def describe_dataset(name: str | None = None) -> str:
        args = {} if not name else {"name": name}
        return await call_mcp("describe_dataset", args)

    async def read_crm(
        account_id: str | None = None,
        region: str | None = None,
        segment: str | None = None,
        limit: int | None = None,
    ) -> str:
        args = {k: v for k, v in {
            "account_id": account_id, "region": region, "segment": segment, "limit": limit
        }.items() if v is not None}
        return await call_mcp("read_crm", args)

    async def read_erp(
        account_id: str | None = None,
        kind: str = "orders",
        status: str | None = None,
        limit: int | None = None,
    ) -> str:
        args = {k: v for k, v in {
            "account_id": account_id, "kind": kind, "status": status, "limit": limit
        }.items() if v is not None}
        return await call_mcp("read_erp", args)

    async def query_gold(view: str = "account_facts", account_id: str | None = None) -> str:
        args: dict[str, Any] = {"view": view}
        if account_id:
            args["account_id"] = account_id
        return await call_mcp("query_gold", args)

    async def get_lineage(limit: int = 20) -> str:
        return await call_mcp("get_lineage", {"limit": limit})

    async def search_documents(query: str, top_k: int = 5, category: str | None = None) -> str:
        args: dict[str, Any] = {"query": query, "top_k": top_k}
        if category:
            args["category"] = category
        return await call_mcp("search_documents", args)

    async def get_document(doc_id: str) -> str:
        return await call_mcp("get_document", {"doc_id": doc_id})

    async def create_credit_request(
        account_id: str, requested_vnd: int, reason: str, messages: list[AnyMessage],
    ) -> str:
        if not allowed("create_credit_request", role):
            return _denied("create_credit_request", role)
        if not ACCOUNT_RE.match(account_id or ""):
            return "THAM SỐ KHÔNG HỢP LỆ: account_id phải dạng C-<số>"
        if not 0 < requested_vnd <= 5_000_000_000:
            return "THAM SỐ KHÔNG HỢP LỆ: requested_vnd phải từ 1 đến 5.000.000.000 VND"
        if not reason or not str(reason).strip():
            return "THAM SỐ KHÔNG HỢP LỆ: cần lý do"
        if not _user_supplied_request(messages, account_id, requested_vnd, reason):
            return "TỪ CHỐI: mã khách, số tiền và lý do phải do người dùng nêu trong lượt hiện tại."
        if not _single_credit_call(messages):
            return "TỪ CHỐI: chỉ xử lý một yêu cầu hạn mức mỗi lượt. Hãy gửi từng yêu cầu riêng."
        decision = interrupt(
            {
                "action": "create_credit_request",
                "account_id": account_id,
                "requested_vnd": requested_vnd,
                "reason": reason,
                "message": f"Duyệt nâng hạn mức {requested_vnd} VND cho {account_id}?",
            }
        )
        if not isinstance(decision, dict) or decision.get("approved") is not True:
            return "Người duyệt đã từ chối"
        key = idempotency_key(thread_key, account_id, requested_vnd, reason)
        return await call_mcp(
            "create_credit_request",
            {
                "account_id": account_id,
                "requested_vnd": requested_vnd,
                "reason": reason,
                "idempotency_key": key,
            },
        )

    async def run_python(code: str) -> str:
        if not allowed("run_python", role):
            return _denied("run_python", role)
        try:
            result = await sandbox.run_python(code)
        except Exception:
            return "LỖI SANDBOX: dịch vụ không khả dụng"
        return json.dumps(result, ensure_ascii=False)

    async def ask_research_agent(question: str) -> str:
        if not allowed("ask_research_agent", role):
            return _denied("ask_research_agent", role)
        try:
            result = await a2a_client.ask_research(question)
        except Exception:
            return "LỖI A2A: dịch vụ không khả dụng"
        return json.dumps(result, ensure_ascii=False)

    specs: list[tuple[str, Callable, type[BaseModel], str]] = [
        ("describe_dataset", describe_dataset, DatasetArgs, "Mô tả bảng/dataset khi cần biết schema."),
        ("read_crm", read_crm, CrmArgs, "Đọc CRM: hạn mức, vùng, phân khúc theo account_id C-xxxx."),
        ("read_erp", read_erp, ErpArgs, "Đọc ERP đơn hàng hoặc credit_requests. Analyst/admin."),
        ("query_gold", query_gold, GoldArgs, "Đọc Gold account_facts hoặc region_summary; nêu gold_version."),
        ("get_lineage", get_lineage, LineageArgs, "Lấy lineage/phiên bản dữ liệu đã publish."),
        ("search_documents", search_documents, SearchArgs, "Tìm tài liệu chính sách."),
        ("get_document", get_document, DocArgs, "Lấy một tài liệu theo doc_id."),
        ("create_credit_request", create_credit_request, CreditArgs, "Tạo yêu cầu hạn mức. Chỉ khi người dùng nêu mã khách, số tiền và lý do trong lượt hiện tại. Giữ nguyên lý do họ nhập. Cần duyệt HITL."),
        ("run_python", run_python, PythonArgs, "Chạy Python trong sandbox (không mạng)."),
        ("ask_research_agent", ask_research_agent, ResearchArgs, "Nhờ research-agent tìm và tổng hợp tài liệu."),
    ]
    tools = []
    for name, fn, schema, desc in specs:
        if name == "create_credit_request" and not expose_credit:
            continue
        tools.append(
            StructuredTool.from_function(
                coroutine=traced_tool(fn),
                name=name,
                description=desc,
                args_schema=schema,
            )
        )
    return tools
