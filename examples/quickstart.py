"""AgentBlackBox quickstart: a tiny tool-using agent, recorded with the SDK.

    # API running with ABB_BOOTSTRAP_API_KEY=abb_dev_local_key (see .env.example)
    ABB_API_KEY=abb_dev_local_key uv run python examples/quickstart.py
    ABB_API_KEY=abb_dev_local_key uv run python examples/quickstart.py --llm ollama

By default the LLM is **offline**: an OpenAI client whose HTTP transport returns canned
completions, so the example runs with no model and no network. ``--llm ollama`` uses a real
local model through Ollama's OpenAI-compatible API instead.
"""

from __future__ import annotations

import argparse
import json
import re
from typing import Any

import httpx2
from openai import OpenAI
from openai.types.chat import ChatCompletionToolParam

import agentblackbox as abb

QUESTIONS = [
    ("What is 17 * 23?", "391"),
    ("What is 1234 + 4321?", "5555"),
    ("What is 2 ** 10?", "1024"),
    ("What is 100 / 0?", None),  # the tool fails: recorded as an error run
    ("What is 9 * 9?", "81"),
]

TOOLS: list[ChatCompletionToolParam] = [
    {
        "type": "function",
        "function": {
            "name": "calculator",
            "description": "Evaluate an arithmetic expression.",
            "parameters": {
                "type": "object",
                "properties": {"expression": {"type": "string"}},
                "required": ["expression"],
            },
        },
    }
]


@abb.tool
def calculator(expression: str) -> str:
    if not re.fullmatch(r"[\d\s+\-*/().]+", expression):
        raise ValueError(f"unsupported expression: {expression!r}")
    result = eval(expression, {"__builtins__": {}})
    return str(int(result) if float(result).is_integer() else result)


def offline_transport() -> httpx2.MockTransport:
    """Canned OpenAI responses: first ask for the calculator, then answer with its result."""

    def handler(request: httpx2.Request) -> httpx2.Response:
        body = json.loads(request.content)
        messages = body["messages"]
        last = messages[-1]
        if last["role"] == "tool":
            message: dict[str, Any] = {
                "role": "assistant",
                "content": f"The answer is {last['content']}.",
            }
            finish = "stop"
        else:
            expression = re.sub(r"[^\d+\-*/(). ]", "", last["content"]).strip()
            message = {
                "role": "assistant",
                "content": None,
                "tool_calls": [
                    {
                        "id": f"call_{abs(hash(expression)) % 10_000}",
                        "type": "function",
                        "function": {
                            "name": "calculator",
                            "arguments": json.dumps({"expression": expression}),
                        },
                    }
                ],
            }
            finish = "tool_calls"
        prompt_tokens = sum(len(str(m.get("content") or "")) for m in messages) // 4 + 20
        return httpx2.Response(
            200,
            json={
                "id": "chatcmpl-offline",
                "object": "chat.completion",
                "created": 0,
                "model": body["model"],
                "choices": [{"index": 0, "message": message, "finish_reason": finish}],
                "usage": {
                    "prompt_tokens": prompt_tokens,
                    "completion_tokens": 15,
                    "total_tokens": prompt_tokens + 15,
                },
            },
        )

    return httpx2.MockTransport(handler)


def make_client(llm: str) -> tuple[OpenAI, str]:
    if llm == "ollama":
        return abb.wrap_openai(
            OpenAI(base_url="http://localhost:11434/v1", api_key="ollama")
        ), "qwen2.5:7b-instruct"
    client = OpenAI(
        base_url="http://offline.invalid/v1",
        api_key="offline",
        http_client=httpx2.Client(transport=offline_transport()),
    )
    return abb.wrap_openai(client, provider="offline"), "gpt-4o-mini"


def answer(client: OpenAI, model: str, question: str, expected: str | None) -> str:
    with abb.run("calculator-agent", input={"question": question}, tags=["quickstart"]) as run:
        messages: list[Any] = [
            {"role": "system", "content": "Use the calculator tool for arithmetic."},
            {"role": "user", "content": question},
        ]
        for _ in range(4):
            resp = client.chat.completions.create(
                model=model, messages=messages, tools=TOOLS, temperature=0
            )
            msg = resp.choices[0].message
            if not msg.tool_calls:
                text = msg.content or ""
                run.set_output(text)
                if expected is not None:
                    ok = expected in text
                    run.set_outcome("pass" if ok else "fail", f"expected {expected!r} in answer")
                return text
            messages.append(msg.model_dump(exclude_none=True))
            for call in msg.tool_calls:
                if call.type != "function":
                    continue
                args = json.loads(call.function.arguments)
                messages.append(
                    {"role": "tool", "tool_call_id": call.id, "content": calculator(**args)}
                )
        run.set_outcome("fail", "no final answer after 4 turns")
        return ""


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--llm", choices=["offline", "ollama"], default="offline")
    args = parser.parse_args()

    abb.configure(service_name="quickstart")
    client, model = make_client(args.llm)
    for question, expected in QUESTIONS:
        try:
            print(f"{question} -> {answer(client, model, question, expected)}")
        except Exception as exc:
            print(f"{question} -> error: {exc}")
    print("flushed" if abb.flush(10) else "flush timed out")


if __name__ == "__main__":
    main()
