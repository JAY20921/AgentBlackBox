# agentblackbox (Python SDK)

Record LLM agent runs and send them to an AgentBlackBox server. Traces follow the
OpenTelemetry GenAI semantic conventions.

```bash
pip install agentblackbox            # extras: [openai] [anthropic] [langgraph] [mcp]
export ABB_API_URL=http://localhost:8000
export ABB_API_KEY=abb_...           # from the UI's Settings page
```

```python
import agentblackbox as abb
from openai import OpenAI

client = abb.wrap_openai(
    OpenAI()
)  # also AsyncOpenAI, Ollama, vLLM, ...; or abb.wrap_anthropic(...)


@abb.tool  # each call becomes an `execute_tool` step
def search(query: str) -> list[str]: ...


@abb.trace  # calling it outside a run starts a run
def answer(question: str) -> str:
    resp = client.chat.completions.create(model="gpt-4o-mini", messages=[...])
    ...


# Or record explicitly, with an outcome label:
with abb.run("research-agent", input={"q": "..."}, tags=["prod"]) as run:
    with abb.step("plan"):
        ...
    run.set_output(result)
    run.set_outcome("pass", "answer matched expected")

abb.flush()  # optional; also done at exit
```

LangGraph / LangChain:

```python
from agentblackbox.adapters.langgraph import AgentBlackBoxCallbackHandler

graph.invoke(inputs, config={"callbacks": [AgentBlackBoxCallbackHandler(run_name="my-graph")]})
```

Tests: `from agentblackbox.testing import capture_spans` collects spans in memory.

The exporter batches spans on a background thread, retries with backoff, and never blocks
your agent. If its queue is full it drops spans and logs a warning.
