from __future__ import annotations

from typing import Any

from langchain_core.messages import AIMessage, HumanMessage, ToolMessage
from langchain_openai import ChatOpenAI
from langgraph.prebuilt import create_react_agent
from langgraph.types import Command, Interrupt

from agent_api.config import settings
from agent_api.prompt import SYSTEM_PROMPT
from agent_api.tools import build_tools, short_name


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
    )


def build_agent(user_jwt: str, role: str, thread_key: str, checkpointer: Any):
    tools = build_tools(user_jwt, role, thread_key)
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
    invoke = invoke or agent.ainvoke
    if resume is not None:
        result = await invoke(Command(resume=resume), config)
    else:
        result = await invoke(
            {"messages": [HumanMessage(content=message or "")]},
            config,
        )
    payload = interrupt_payload(result)
    messages = result.get("messages") or []
    if payload:
        called, denied = extract_tool_names(messages)
        return {
            "status": "approval_required",
            "answer": "",
            "tool_calls": called,
            "denied_tools": denied,
            "interrupt": payload,
        }
    answer = last_answer(messages)
    if not answer.strip():
        result = await invoke(
            {"messages": [HumanMessage(content="Hãy tổng hợp câu trả lời cuối cùng bằng tiếng Việt, không gọi thêm công cụ ghi.")]},
            config,
        )
        payload = interrupt_payload(result)
        messages = result.get("messages") or messages
        if payload:
            called, denied = extract_tool_names(messages)
            return {
                "status": "approval_required",
                "answer": "",
                "tool_calls": called,
                "denied_tools": denied,
                "interrupt": payload,
            }
        answer = last_answer(messages)
    called, denied = extract_tool_names(messages)
    return {
        "status": "done",
        "answer": answer,
        "tool_calls": called,
        "denied_tools": denied,
    }
