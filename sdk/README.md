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

## Deterministic replay

Every LLM and tool call is recorded with a cache key, so a run can be replayed from its
**cassette**:

- `tools` mode serves the recorded tool results and calls the LLM live. It answers "given an
  identical environment, does the model behave the same?"
- `full` mode serves the LLM responses too, for a fully deterministic run.

```python
cassette = abb.Cassette.load("run.json")  # or fetched from GET /v1/runs/{id}/cassette
with abb.replay(cassette, mode="full", on_miss="strict"):
    answer(**cassette.input)
```

- A call that is not in the cassette stops the replay (`strict`). It can instead raise
  `abb.CassetteMissError` (`error`), or run for real (`live`).
- Drop volatile arguments before hashing with `@abb.normalizer("tool_name")`.
- Route time and randomness through `abb.now()` and `abb.random()` so replays see the same
  values.

Replays started from the UI are queued as jobs. Run them next to your code:

```bash
abb runner --entrypoint my_pkg.agent:answer     # or path/to/file.py:answer
```

The entrypoint is called with the original run's input, and it must start a run
(`@abb.trace` or `abb.run`). The server then reports where the replay diverged from the
original.

## Testing

- `from agentblackbox.testing import capture_spans` collects spans in memory.
- `ScriptedLLM(policy)` is a deterministic fake model behind a real OpenAI client.

The exporter batches spans on a background thread, retries with backoff, and never blocks
your agent. If its queue is full it drops spans and logs a warning.
