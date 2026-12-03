"""Attribute names: OpenTelemetry GenAI semantic conventions plus `abb.*` extensions.

The GenAI conventions are still marked "development" upstream, so every attribute name the
SDK and server use lives here. When the spec moves, change it in one place.
"""

from __future__ import annotations

# Version of the OTel GenAI semantic conventions these names follow.
SEMCONV_VERSION = "1.37.0"

# ---------------------------------------------------------------- OTel GenAI
GEN_AI_OPERATION_NAME = "gen_ai.operation.name"
GEN_AI_PROVIDER_NAME = "gen_ai.provider.name"
GEN_AI_AGENT_NAME = "gen_ai.agent.name"

GEN_AI_REQUEST_MODEL = "gen_ai.request.model"
GEN_AI_REQUEST_TEMPERATURE = "gen_ai.request.temperature"
GEN_AI_REQUEST_TOP_P = "gen_ai.request.top_p"
GEN_AI_REQUEST_MAX_TOKENS = "gen_ai.request.max_tokens"
GEN_AI_REQUEST_SEED = "gen_ai.request.seed"
GEN_AI_REQUEST_FREQUENCY_PENALTY = "gen_ai.request.frequency_penalty"
GEN_AI_REQUEST_PRESENCE_PENALTY = "gen_ai.request.presence_penalty"
GEN_AI_REQUEST_STOP_SEQUENCES = "gen_ai.request.stop_sequences"

GEN_AI_RESPONSE_ID = "gen_ai.response.id"
GEN_AI_RESPONSE_MODEL = "gen_ai.response.model"
GEN_AI_RESPONSE_FINISH_REASONS = "gen_ai.response.finish_reasons"

GEN_AI_USAGE_INPUT_TOKENS = "gen_ai.usage.input_tokens"
GEN_AI_USAGE_OUTPUT_TOKENS = "gen_ai.usage.output_tokens"

GEN_AI_INPUT_MESSAGES = "gen_ai.input.messages"
GEN_AI_OUTPUT_MESSAGES = "gen_ai.output.messages"
GEN_AI_TOOL_DEFINITIONS = "gen_ai.tool.definitions"

GEN_AI_TOOL_NAME = "gen_ai.tool.name"
GEN_AI_TOOL_CALL_ID = "gen_ai.tool.call.id"
GEN_AI_TOOL_CALL_ARGUMENTS = "gen_ai.tool.call.arguments"
GEN_AI_TOOL_CALL_RESULT = "gen_ai.tool.call.result"

ERROR_TYPE = "error.type"

# Mapping from request kwargs (OpenAI/Anthropic naming) to request attributes.
REQUEST_PARAM_ATTRS: dict[str, str] = {
    "temperature": GEN_AI_REQUEST_TEMPERATURE,
    "top_p": GEN_AI_REQUEST_TOP_P,
    "max_tokens": GEN_AI_REQUEST_MAX_TOKENS,
    "max_completion_tokens": GEN_AI_REQUEST_MAX_TOKENS,
    "seed": GEN_AI_REQUEST_SEED,
    "frequency_penalty": GEN_AI_REQUEST_FREQUENCY_PENALTY,
    "presence_penalty": GEN_AI_REQUEST_PRESENCE_PENALTY,
    "stop": GEN_AI_REQUEST_STOP_SEQUENCES,
    "stop_sequences": GEN_AI_REQUEST_STOP_SEQUENCES,
}

# ---------------------------------------------------------------- AgentBlackBox extensions
ABB_SEQ = "abb.seq"
ABB_INPUT = "abb.input"
ABB_OUTPUT = "abb.output"
ABB_COST_USD = "abb.cost_usd"
ABB_CACHE_KEY = "abb.cache_key"
ABB_STREAMING = "abb.streaming"
ABB_MCP_SERVER = "abb.mcp.server"
# Raw provider request/response, kept untruncated so runs can be replayed exactly.
ABB_LLM_REQUEST = "abb.llm.request"
ABB_LLM_RESPONSE = "abb.llm.response"
# Which client API made a chat call ("openai.chat.completions", "anthropic.messages"). Part of
# the cassette key, because the request shapes differ.
ABB_LLM_API = "abb.llm.api"

# Replay: set on the root span of a replayed run, and on each served or live step.
ABB_REPLAY_MODE = "abb.replay.mode"
ABB_REPLAY_SOURCE = "abb.replay.source"  # "cassette" (served) or "live" (cache miss, ran live)

ABB_RUN_TAGS = "abb.run.tags"
ABB_RUN_METADATA = "abb.run.metadata"
ABB_RUN_OUTCOME = "abb.run.outcome"
ABB_RUN_OUTCOME_REASON = "abb.run.outcome_reason"
ABB_REPLAY_OF = "abb.replay_of"
ABB_BRANCH_ID = "abb.branch_id"


class Kind:
    """Step kinds; values match `gen_ai.operation.name` where one exists."""

    INVOKE_AGENT = "invoke_agent"
    CHAT = "chat"
    EXECUTE_TOOL = "execute_tool"
    MCP_CALL = "mcp_call"
    CUSTOM = "custom"

    ALL = (INVOKE_AGENT, CHAT, EXECUTE_TOOL, MCP_CALL, CUSTOM)
