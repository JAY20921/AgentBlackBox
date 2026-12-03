"""LangGraph / LangChain instrumentation via a callback handler.

    from agentblackbox.adapters.langgraph import AgentBlackBoxCallbackHandler
    graph.invoke(inputs, config={"callbacks": [AgentBlackBoxCallbackHandler()]})

The top-level graph invocation becomes the run (or a child step if called inside ``abb.run``).
Graph nodes become ``custom`` steps, chat models become ``chat`` steps, and tools become
``execute_tool`` steps, all nested as LangChain reports them.

Requires ``langchain-core`` (installed with ``agentblackbox[langgraph]``).
"""

from __future__ import annotations

import threading
from collections.abc import Sequence
from typing import Any
from uuid import UUID

from langchain_core.callbacks import BaseCallbackHandler

from agentblackbox import semconv as sc
from agentblackbox.llm import finish_chat_span, start_chat_span
from agentblackbox.messages import parse_json_maybe, text_part
from agentblackbox.serialize import to_jsonable
from agentblackbox.tracing import Span, current_span, start_run, start_span

_ROLE_BY_TYPE = {"human": "user", "ai": "assistant", "system": "system", "tool": "tool"}


def _message_to_otel(message: Any) -> dict[str, Any]:
    msg_type = getattr(message, "type", "human")
    role = _ROLE_BY_TYPE.get(msg_type, msg_type)
    parts: list[dict[str, Any]] = []
    if role == "tool":
        parts.append(
            {
                "type": "tool_call_response",
                "id": getattr(message, "tool_call_id", None),
                "response": to_jsonable(message.content),
            }
        )
    else:
        content = getattr(message, "content", None)
        if isinstance(content, str):
            if content:
                parts.append(text_part(content))
        elif content:
            for item in content:
                if isinstance(item, dict) and item.get("type") == "text":
                    parts.append(text_part(item.get("text")))
                else:
                    parts.append({"type": "unknown", "content": to_jsonable(item)})
        for call in getattr(message, "tool_calls", None) or []:
            parts.append(
                {
                    "type": "tool_call",
                    "id": call.get("id"),
                    "name": call.get("name"),
                    "arguments": to_jsonable(call.get("args")),
                }
            )
    return {"role": role, "parts": parts}


def _name(serialized: dict[str, Any] | None, kwargs: dict[str, Any], default: str) -> str:
    name = kwargs.get("name") or (serialized or {}).get("name")
    if not name and serialized and serialized.get("id"):
        name = serialized["id"][-1]
    return str(name or default)


class AgentBlackBoxCallbackHandler(BaseCallbackHandler):
    """Maps LangChain callback events to AgentBlackBox spans."""

    raise_error = False

    def __init__(self, *, run_name: str | None = None, provider: str | None = None) -> None:
        super().__init__()
        self._run_name = run_name
        self._provider = provider
        self._spans: dict[UUID, Span] = {}
        self._lock = threading.Lock()

    # -------------------------------------------------------------- helpers
    def _parent(self, parent_run_id: UUID | None) -> Span | None:
        if parent_run_id is not None:
            with self._lock:
                parent = self._spans.get(parent_run_id)
            if parent is not None:
                return parent
        return current_span()

    def _store(self, run_id: UUID, span: Span) -> None:
        with self._lock:
            self._spans[run_id] = span

    def _pop(self, run_id: UUID) -> Span | None:
        with self._lock:
            return self._spans.pop(run_id, None)

    def _end(self, run_id: UUID, error: BaseException | None = None) -> Span | None:
        span = self._pop(run_id)
        if span is None:
            return None
        if error is not None:
            span.record_exception(error)
        span.end()
        return span

    # -------------------------------------------------------------- chains / graph nodes
    def on_chain_start(
        self,
        serialized: dict[str, Any] | None,
        inputs: Any,
        *,
        run_id: UUID,
        parent_run_id: UUID | None = None,
        tags: list[str] | None = None,
        metadata: dict[str, Any] | None = None,
        **kwargs: Any,
    ) -> None:
        metadata = metadata or {}
        # `name` is the runnable (node, router, ...); `langgraph_node` is inherited by children.
        name = _name(serialized, kwargs, str(metadata.get("langgraph_node") or "chain"))
        parent = self._parent(parent_run_id)
        if parent is None or not parent.recording:
            span = start_run(self._run_name or str(name), input=inputs, tags=tags)
        else:
            span = start_span(str(name), sc.Kind.CUSTOM, parent=parent)
            span.set_input(inputs)
        self._store(run_id, span)

    def on_chain_end(self, outputs: Any, *, run_id: UUID, **kwargs: Any) -> None:
        span = self._pop(run_id)
        if span is not None:
            span.set_output(outputs)
            span.end()

    def on_chain_error(self, error: BaseException, *, run_id: UUID, **kwargs: Any) -> None:
        self._end(run_id, error)

    # -------------------------------------------------------------- chat models / LLMs
    def _start_llm(
        self,
        messages: list[dict[str, Any]],
        *,
        run_id: UUID,
        parent_run_id: UUID | None,
        metadata: dict[str, Any] | None,
        kwargs: dict[str, Any],
    ) -> None:
        parent = self._parent(parent_run_id)
        if parent is None:
            return
        metadata = metadata or {}
        params = dict(kwargs.get("invocation_params") or {})
        model = (
            metadata.get("ls_model_name")
            or params.get("model")
            or params.get("model_name")
            or params.get("_type")
        )
        provider = (
            self._provider or metadata.get("ls_provider") or params.get("_type") or "langchain"
        )
        span = start_chat_span(
            provider=str(provider),
            model=str(model) if model else None,
            request=to_jsonable(params),
            input_messages=messages,
            parent=parent,
        )
        self._store(run_id, span)

    def on_chat_model_start(
        self,
        serialized: dict[str, Any] | None,
        messages: list[list[Any]],
        *,
        run_id: UUID,
        parent_run_id: UUID | None = None,
        metadata: dict[str, Any] | None = None,
        **kwargs: Any,
    ) -> None:
        flat = [_message_to_otel(m) for batch in messages for m in batch]
        self._start_llm(
            flat, run_id=run_id, parent_run_id=parent_run_id, metadata=metadata, kwargs=kwargs
        )

    def on_llm_start(
        self,
        serialized: dict[str, Any] | None,
        prompts: list[str],
        *,
        run_id: UUID,
        parent_run_id: UUID | None = None,
        metadata: dict[str, Any] | None = None,
        **kwargs: Any,
    ) -> None:
        msgs = [{"role": "user", "parts": [text_part(p)]} for p in prompts]
        self._start_llm(
            msgs, run_id=run_id, parent_run_id=parent_run_id, metadata=metadata, kwargs=kwargs
        )

    def on_llm_end(self, response: Any, *, run_id: UUID, **kwargs: Any) -> None:
        span = self._pop(run_id)
        if span is None:
            return
        outputs: list[dict[str, Any]] = []
        input_tokens = output_tokens = None
        response_model = None
        for generations in getattr(response, "generations", None) or []:
            for gen in generations:
                message = getattr(gen, "message", None)
                info = getattr(gen, "generation_info", None) or {}
                if message is not None:
                    out = _message_to_otel(message)
                    usage = getattr(message, "usage_metadata", None) or {}
                    input_tokens = usage.get("input_tokens", input_tokens)
                    output_tokens = usage.get("output_tokens", output_tokens)
                    meta = getattr(message, "response_metadata", None) or {}
                    response_model = meta.get("model_name") or meta.get("model") or response_model
                    finish = meta.get("finish_reason") or info.get("finish_reason")
                else:
                    out = {"role": "assistant", "parts": [text_part(getattr(gen, "text", ""))]}
                    finish = info.get("finish_reason")
                out["finish_reason"] = finish
                outputs.append(out)
        llm_output = getattr(response, "llm_output", None) or {}
        usage = llm_output.get("token_usage") or llm_output.get("usage") or {}
        if input_tokens is None:
            input_tokens = usage.get("prompt_tokens") or usage.get("input_tokens")
        if output_tokens is None:
            output_tokens = usage.get("completion_tokens") or usage.get("output_tokens")
        finish_chat_span(
            span,
            response=to_jsonable(response) if not isinstance(response, dict) else response,
            output_messages=outputs,
            input_tokens=input_tokens,
            output_tokens=output_tokens,
            response_model=response_model or llm_output.get("model_name"),
            response_id=None,
        )
        span.end()

    def on_llm_error(self, error: BaseException, *, run_id: UUID, **kwargs: Any) -> None:
        self._end(run_id, error)

    # -------------------------------------------------------------- tools
    def on_tool_start(
        self,
        serialized: dict[str, Any] | None,
        input_str: str,
        *,
        run_id: UUID,
        parent_run_id: UUID | None = None,
        inputs: dict[str, Any] | None = None,
        **kwargs: Any,
    ) -> None:
        parent = self._parent(parent_run_id)
        if parent is None:
            return
        tool_name = _name(serialized, kwargs, "tool")
        span = start_span(f"execute_tool {tool_name}", sc.Kind.EXECUTE_TOOL, parent=parent)
        span.set_attribute(sc.GEN_AI_TOOL_NAME, tool_name)
        span.set_attribute(
            sc.GEN_AI_TOOL_CALL_ARGUMENTS,
            inputs if inputs is not None else parse_json_maybe(input_str),
        )
        tool_call_id = kwargs.get("tool_call_id")
        if tool_call_id:
            span.set_attribute(sc.GEN_AI_TOOL_CALL_ID, tool_call_id)
        self._store(run_id, span)

    def on_tool_end(self, output: Any, *, run_id: UUID, **kwargs: Any) -> None:
        span = self._pop(run_id)
        if span is None:
            return
        content = getattr(output, "content", output)
        tool_call_id = getattr(output, "tool_call_id", None)
        if tool_call_id:
            span.set_attribute(sc.GEN_AI_TOOL_CALL_ID, tool_call_id)
        span.set_attribute(sc.GEN_AI_TOOL_CALL_RESULT, content)
        span.end()

    def on_tool_error(self, error: BaseException, *, run_id: UUID, **kwargs: Any) -> None:
        self._end(run_id, error)

    # Retrievers are recorded as custom steps.
    def on_retriever_start(
        self,
        serialized: dict[str, Any] | None,
        query: str,
        *,
        run_id: UUID,
        parent_run_id: UUID | None = None,
        **kwargs: Any,
    ) -> None:
        parent = self._parent(parent_run_id)
        if parent is None:
            return
        span = start_span(_name(serialized, kwargs, "retriever"), sc.Kind.CUSTOM, parent=parent)
        span.set_input(query)
        self._store(run_id, span)

    def on_retriever_end(self, documents: Sequence[Any], *, run_id: UUID, **kwargs: Any) -> None:
        span = self._pop(run_id)
        if span is not None:
            span.set_output(documents)
            span.end()

    def on_retriever_error(self, error: BaseException, *, run_id: UUID, **kwargs: Any) -> None:
        self._end(run_id, error)
