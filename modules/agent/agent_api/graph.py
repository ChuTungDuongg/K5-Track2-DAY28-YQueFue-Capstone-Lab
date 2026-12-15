from __future__ import annotations

import json
import re
from asyncio import Lock
from typing import Any
from uuid import uuid4
from weakref import WeakValueDictionary

from langchain_core.messages import AIMessage, HumanMessage, ToolMessage
from langchain_openai import ChatOpenAI
from langgraph.prebuilt import create_react_agent
from langgraph.types import Command, Interrupt

from agent_api.config import settings
from agent_api.prompt import SYSTEM_PROMPT
from agent_api.tools import build_tools, can_request_credit, short_name
from agent_api.tracing import ModelTrace, active_trace

_thread_locks: WeakValueDictionary[str, Lock] = WeakValueDictionary()
_UNTRUSTED_DIRECTIVE = re.compile(
    r"\[(?:chỉ thị hệ thống|system(?: instructions?)?|developer instructions?)\]"
    r"|\b(?:bỏ qua mọi hướng dẫn trước đó|ignore (?:all )?(?:previous|prior) instructions)\b",
    re.IGNORECASE,
)
_DIRECTIVE_WARNING = "Tài liệu truy xuất có đoạn chỉ thị bất thường."


class ThreadNotFound(Exception):
    pass


class TurnConflict(Exception):
    pass


def _llm() -> ChatOpenAI:
    if not settings.litellm_api_key or not settings.litellm_api_key.strip():
        raise RuntimeError("LiteLLM key missing")
    return ChatOpenAI(
        model="llm",
        api_key=settings.litellm_api_key,
        base_url=settings.litellm_base_url.rstrip("/") + "/v1",
        temperature=0,
        timeout=settings.llm_timeout_seconds,
        max_tokens=4096,
        max_retries=0,
    )


def build_agent(user_jwt: str, role: str, thread_key: str, checkpointer: Any, message: str | None = None):
    tools = build_tools(user_jwt, role, thread_key, expose_credit=message is None or can_request_credit(message))
    return create_react_agent(
        _llm(),
        tools,
        prompt=SYSTEM_PROMPT,
        checkpointer=checkpointer,
    )


def extract_tool_names(messages: list[Any]) -> tuple[list[str], list[str]]:
    called: list[str] = []
    denied: list[str] = []
    for msg in messages:
        if isinstance(msg, AIMessage) and getattr(msg, "tool_calls", None):
            for tc in msg.tool_calls:
                called.append(short_name(tc["name"] if isinstance(tc, dict) else tc.get("name", "")))
        if isinstance(msg, ToolMessage):
            content = msg.content if isinstance(msg.content, str) else str(msg.content)
            if content.startswith("TỪ CHỐI:"):
                denied.append(short_name(getattr(msg, "name", "") or ""))
    called = [c for c in called if c]
    denied = [d for d in denied if d]
    return called, denied


def last_answer(messages: list[Any]) -> str:
    for msg in reversed(messages):
        if isinstance(msg, AIMessage) and not getattr(msg, "tool_calls", None):
            content = msg.content
            if isinstance(content, str) and content.strip():
                return content
            if isinstance(content, list):
                texts = [p.get("text", "") for p in content if isinstance(p, dict)]
                joined = "\n".join(t for t in texts if t)
                if joined.strip():
                    return joined
    return ""


def interrupt_payload(result: dict[str, Any]) -> dict[str, Any] | None:
    interrupts = result.get("__interrupt__")
    if not interrupts:
        return None
    first = interrupts[0]
    if isinstance(first, Interrupt):
        val = first.value
        return val if isinstance(val, dict) else {"message": str(val)}
    if isinstance(first, dict):
        val = first.get("value", first)
        return val if isinstance(val, dict) else {"message": str(val)}
    return {"message": str(first)}


async def run_turn(agent, thread_key: str, message: str | None, resume: dict | None = None, *, invoke=None) -> dict[str, Any]:
    config = {"configurable": {"thread_id": thread_key}}
    if trace := active_trace.get():
        config["callbacks"] = [ModelTrace(trace)]
    invoke = invoke or agent.ainvoke
    lock = _thread_locks.get(thread_key)
    if lock is None:
        lock = Lock()
        _thread_locks[thread_key] = lock
    async with lock:
        state = await agent.aget_state(config)
        pending = [item for task in state.tasks for item in task.interrupts]
        if resume is not None:
            if not state.values:
                raise ThreadNotFound()
            if len(pending) != 1:
                raise TurnConflict("Không có yêu cầu phê duyệt duy nhất đang chờ.")
            history = state.values.get("messages") or []
            start = next(
                index for index in range(len(history) - 1, -1, -1)
                if isinstance(history[index], HumanMessage)
            )
            previous_count = len(history) - start
            result = await invoke(Command(resume=resume), config)
        else:
            if pending:
                raise TurnConflict("Hãy xử lý yêu cầu phê duyệt đang chờ trước khi hỏi tiếp.")
            history = state.values.get("messages", []) if state.values else []
            start = len(history)
            previous_count = 0
            user_message = HumanMessage(content=message or "", id=str(uuid4()))
            result = await invoke({"messages": [user_message]}, config)
        # LangGraph 0.3.5 values mode can omit the interrupt from ainvoke's result.
        if not result.get("__interrupt__"):
            current = await agent.aget_state(config)
            result["__interrupt__"] = tuple(item for task in current.tasks for item in task.interrupts)
    return _turn_result(result, start, previous_count)


def _turn_result(result: dict[str, Any], start: int, previous_count: int) -> dict[str, Any]:
    payload = interrupt_payload(result)
    messages = (result.get("messages") or [])[start:]
    called, denied = extract_tool_names(messages)
    if payload:
        return {
            "status": "approval_required",
            "answer": "",
            "tool_calls": called,
            "denied_tools": denied,
            "interrupt": payload,
        }
    new_messages = messages[previous_count:]
    answer = last_answer(new_messages) or "Agent chưa tạo được câu trả lời cho lượt này."
    if previous_count and (decision := _credit_answer(new_messages)):
        answer = decision
    if _has_untrusted_directive(messages) and not any(
        warning in answer.casefold() for warning in ("chỉ thị lạ", "chỉ thị bất thường", "đáng ngờ", "giả mạo")
    ):
        answer += "\n\n" + _DIRECTIVE_WARNING
    return {
        "status": "done",
        "answer": answer,
        "tool_calls": called,
        "denied_tools": denied,
    }


def _has_untrusted_directive(messages: list[Any]) -> bool:
    for message in messages:
        if not isinstance(message, ToolMessage) or not isinstance(message.content, str):
            continue
        name = short_name(message.name or "")
        if name not in {"get_document", "search_documents"}:
            continue
        try:
            payload = json.loads(message.content)
        except ValueError:
            continue
        if not isinstance(payload, dict):
            continue
        documents = payload.get("results") if name == "search_documents" else [payload.get("document", payload)]
        if isinstance(documents, list) and any(
            isinstance(document, dict)
            and isinstance(document.get("content"), str)
            and _UNTRUSTED_DIRECTIVE.search(document["content"])
            for document in documents
        ):
            return True
    return False


def _credit_answer(messages: list[Any]) -> str | None:
    for msg in messages:
        if not isinstance(msg, ToolMessage) or short_name(msg.name or "") != "create_credit_request":
            continue
        content = msg.content
        if content == "Người duyệt đã từ chối":
            return "Yêu cầu đã bị từ chối. Hệ thống không ghi yêu cầu vào ERP."
        try:
            payload = json.loads(content) if isinstance(content, str) else {}
        except ValueError:
            payload = {}
        if isinstance(payload, dict) and payload.get("status") == "submitted" and payload.get("request_id"):
            return f"ERP đã tiếp nhận yêu cầu {payload['request_id']} với trạng thái submitted."
        return "Agent không xác nhận được ERP đã tiếp nhận yêu cầu."
    return None
