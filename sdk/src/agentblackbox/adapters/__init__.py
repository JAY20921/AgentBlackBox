"""Adapters that instrument popular LLM clients and agent frameworks."""

from agentblackbox.adapters.anthropic import wrap_anthropic
from agentblackbox.adapters.openai import wrap_openai

__all__ = ["wrap_anthropic", "wrap_openai"]
