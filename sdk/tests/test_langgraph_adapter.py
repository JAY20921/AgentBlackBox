"""LangGraph adapter against a real StateGraph with a fake chat model and a real tool."""

from __future__ import annotations

from typing import Annotated, Any, TypedDict

import pytest
from langchain_core.language_models.fake_chat_models import GenericFakeChatModel
from langchain_core.messages import AIMessage, AnyMessage, HumanMessage, ToolMessage
from langchain_core.tools import tool
from langgraph.graph import END, START, StateGraph
from langgraph.graph.message import add_messages

import agentblackbox as abb
from agentblackbox import semconv as sc
from agentblackbox.adapters.langgraph import AgentBlackBoxCallbackHandler
from agentblackbox.testing import by_kind, root_of


class State(TypedDict):
    messages: Annotated[list[AnyMessage], add_messages]


@tool
def multiply(a: int, b: int) -> int:
    """Multiply two integers."""
    return a * b


def build_graph() -> Any:
    model = GenericFakeChatModel(
        messages=iter(
            [
                AIMessage(
                    content="",
                    tool_calls=[{"name": "multiply", "args": {"a": 6, "b": 7}, "id": "call_1"}],
                    usage_metadata={"input_tokens": 10, "output_tokens": 5, "total_tokens": 15},
                ),
                AIMessage(content="The answer is 42."),
            ]
        )
    )

    def agent(state: State) -> dict[str, Any]:
        return {"messages": [model.invoke(state["messages"])]}

    def tools(state: State) -> dict[str, Any]:
        last = state["messages"][-1]
        assert isinstance(last, AIMessage)
        results = []
        for call in last.tool_calls:
            out = multiply.invoke(call["args"])
            results.append(ToolMessage(content=str(out), tool_call_id=call["id"]))
        return {"messages": results}

    def route(state: State) -> str:
        last = state["messages"][-1]
        return "tools" if isinstance(last, AIMessage) and last.tool_calls else END

    graph = StateGraph(State)
    graph.add_node("agent", agent)
    graph.add_node("tools", tools)
    graph.add_edge(START, "agent")
    graph.add_conditional_edges("agent", route, ["tools", END])
    graph.add_edge("tools", "agent")
    return graph.compile()


def test_langgraph_run_is_recorded(exporter: abb.InMemoryExporter) -> None:
    graph = build_graph()
    handler = AgentBlackBoxCallbackHandler(run_name="math-agent")
    result = graph.invoke(
        {"messages": [HumanMessage(content="what is 6*7?")]}, config={"callbacks": [handler]}
    )
    assert result["messages"][-1].content == "The answer is 42."

    spans = exporter.spans
    root = root_of(spans)
    assert root["name"] == "math-agent"
    assert root["kind"] == "invoke_agent"
    assert root["end_time"] is not None
    assert len({s["trace_id"] for s in spans}) == 1

    nodes = [s["name"] for s in by_kind(spans, "custom")]
    assert nodes.count("agent") == 2
    assert nodes.count("tools") == 1
    assert nodes.count("route") == 2

    chats = by_kind(spans, "chat")
    assert len(chats) == 2
    first = min(chats, key=lambda s: s["attributes"][sc.ABB_SEQ])["attributes"]
    assert first[sc.GEN_AI_USAGE_INPUT_TOKENS] == 10
    assert first[sc.GEN_AI_INPUT_MESSAGES] == [
        {"role": "user", "parts": [{"type": "text", "content": "what is 6*7?"}]}
    ]
    assert first[sc.GEN_AI_OUTPUT_MESSAGES][0]["parts"] == [
        {"type": "tool_call", "id": "call_1", "name": "multiply", "arguments": {"a": 6, "b": 7}}
    ]

    (tool_span,) = by_kind(spans, "execute_tool")
    ta = tool_span["attributes"]
    assert ta[sc.GEN_AI_TOOL_NAME] == "multiply"
    assert ta[sc.GEN_AI_TOOL_CALL_ARGUMENTS] == {"a": 6, "b": 7}
    assert ta[sc.GEN_AI_TOOL_CALL_RESULT] == 42

    # Every non-root span has a parent within the trace.
    ids = {s["span_id"] for s in spans}
    assert all(s["parent_span_id"] in ids for s in spans if s is not root)


def test_langgraph_inside_abb_run_nests_under_it(exporter: abb.InMemoryExporter) -> None:
    graph = build_graph()
    with abb.run("outer") as r:
        graph.invoke(
            {"messages": [HumanMessage(content="6*7")]},
            config={"callbacks": [AgentBlackBoxCallbackHandler()]},
        )
    spans = exporter.spans
    root = root_of(spans)
    assert root["trace_id"] == r.trace_id
    assert root["name"] == "outer"


def test_tool_and_node_errors_are_recorded(exporter: abb.InMemoryExporter) -> None:
    @tool
    def broken(x: int) -> int:
        """Always fails."""
        raise ValueError("tool exploded")

    def node(state: State) -> dict[str, Any]:
        broken.invoke({"x": 1})
        return {}

    graph = StateGraph(State)
    graph.add_node("work", node)
    graph.add_edge(START, "work")
    graph.add_edge("work", END)
    compiled = graph.compile()

    with pytest.raises(ValueError, match="tool exploded"):
        compiled.invoke(
            {"messages": [HumanMessage(content="go")]},
            config={"callbacks": [AgentBlackBoxCallbackHandler(run_name="failing")]},
        )
    spans = exporter.spans
    (tool_span,) = by_kind(spans, "execute_tool")
    assert tool_span["status"] == "error"
    assert tool_span["error"]["message"] == "tool exploded"
    root = root_of(spans)
    assert root["name"] == "failing"
    assert root["status"] == "error"


def test_plain_llm_prompts_are_recorded(exporter: abb.InMemoryExporter) -> None:
    from langchain_core.language_models.fake import FakeListLLM

    llm = FakeListLLM(responses=["forty-two"])
    with abb.run("agent"):
        assert (
            llm.invoke("6*7?", config={"callbacks": [AgentBlackBoxCallbackHandler()]})
            == "forty-two"
        )
    (chat,) = by_kind(exporter.spans, "chat")
    a = chat["attributes"]
    assert a[sc.GEN_AI_INPUT_MESSAGES] == [
        {"role": "user", "parts": [{"type": "text", "content": "6*7?"}]}
    ]
    assert a[sc.GEN_AI_OUTPUT_MESSAGES][0]["parts"] == [{"type": "text", "content": "forty-two"}]
