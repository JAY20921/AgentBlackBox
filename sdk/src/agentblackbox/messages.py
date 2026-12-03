"""Normalize provider-specific chat messages into the OTel GenAI message format.

Each message is ``{"role": str, "parts": [part, ...]}``, and output messages also carry
``finish_reason``. Part types:

- ``{"type": "text", "content": str}``
- ``{"type": "tool_call", "id": str|None, "name": str, "arguments": Any}``
- ``{"type": "tool_call_response", "id": str|None, "response": Any}``
- anything else: ``{"type": <original type>, "content": <raw>}``
"""

from __future__ import annotations

import json
from collections.abc import Mapping, Sequence
from typing import Any

Message = dict[str, Any]
Part = dict[str, Any]


def _get(obj: Any, key: str, default: Any = None) -> Any:
    if isinstance(obj, Mapping):
        return obj.get(key, default)
    return getattr(obj, key, default)


def parse_json_maybe(value: Any) -> Any:
    """Tool-call arguments arrive as JSON strings from OpenAI; decode when possible."""
    if isinstance(value, str):
        try:
            return json.loads(value)
        except ValueError:
            return value
    return value


def text_part(content: Any) -> Part:
    return {"type": "text", "content": content}


# ------------------------------------------------------------------ OpenAI-compatible
def _openai_content_parts(content: Any) -> list[Part]:
    if content is None:
        return []
    if isinstance(content, str):
        return [text_part(content)]
    parts: list[Part] = []
    for item in content if isinstance(content, Sequence) else [content]:
        item_type = _get(item, "type")
        if item_type == "text":
            parts.append(text_part(_get(item, "text")))
        else:
            parts.append({"type": item_type or "unknown", "content": item})
    return parts


def _openai_tool_call_parts(tool_calls: Any) -> list[Part]:
    parts: list[Part] = []
    for call in tool_calls or []:
        fn = _get(call, "function") or {}
        parts.append(
            {
                "type": "tool_call",
                "id": _get(call, "id"),
                "name": _get(fn, "name"),
                "arguments": parse_json_maybe(_get(fn, "arguments")),
            }
        )
    return parts


def openai_input_messages(messages: Any) -> list[Message]:
    result: list[Message] = []
    for msg in messages or []:
        role = _get(msg, "role", "user")
        if role == "tool":
            parts: list[Part] = [
                {
                    "type": "tool_call_response",
                    "id": _get(msg, "tool_call_id"),
                    "response": _get(msg, "content"),
                }
            ]
        else:
            parts = _openai_content_parts(_get(msg, "content"))
            parts += _openai_tool_call_parts(_get(msg, "tool_calls"))
        result.append({"role": role, "parts": parts})
    return result


def openai_output_messages(response: Mapping[str, Any]) -> list[Message]:
    result: list[Message] = []
    for choice in response.get("choices") or []:
        msg = choice.get("message") or {}
        parts = _openai_content_parts(msg.get("content"))
        parts += _openai_tool_call_parts(msg.get("tool_calls"))
        result.append(
            {
                "role": msg.get("role") or "assistant",
                "parts": parts,
                "finish_reason": choice.get("finish_reason"),
            }
        )
    return result


# ------------------------------------------------------------------ Anthropic
def _anthropic_block_parts(content: Any) -> list[Part]:
    if content is None:
        return []
    if isinstance(content, str):
        return [text_part(content)]
    parts: list[Part] = []
    for block in content:
        block_type = _get(block, "type")
        if block_type == "text":
            parts.append(text_part(_get(block, "text")))
        elif block_type == "tool_use":
            parts.append(
                {
                    "type": "tool_call",
                    "id": _get(block, "id"),
                    "name": _get(block, "name"),
                    "arguments": _get(block, "input"),
                }
            )
        elif block_type == "tool_result":
            parts.append(
                {
                    "type": "tool_call_response",
                    "id": _get(block, "tool_use_id"),
                    "response": _get(block, "content"),
                }
            )
        else:
            parts.append({"type": block_type or "unknown", "content": block})
    return parts


def anthropic_input_messages(messages: Any, system: Any = None) -> list[Message]:
    result: list[Message] = []
    if system:
        result.append({"role": "system", "parts": _anthropic_block_parts(system)})
    for msg in messages or []:
        result.append(
            {
                "role": _get(msg, "role", "user"),
                "parts": _anthropic_block_parts(_get(msg, "content")),
            }
        )
    return result


def anthropic_output_messages(response: Mapping[str, Any]) -> list[Message]:
    return [
        {
            "role": response.get("role") or "assistant",
            "parts": _anthropic_block_parts(response.get("content")),
            "finish_reason": response.get("stop_reason"),
        }
    ]
