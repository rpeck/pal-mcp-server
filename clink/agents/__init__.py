"""Agent factory for clink CLI integrations."""

from __future__ import annotations

from clink.models import ResolvedCLIClient

from .agy import AgyAgent
from .base import AgentOutput, BaseCLIAgent, CLIAgentError, CLISessionNotFoundError
from .claude import ClaudeAgent
from .codex import CodexAgent
from .gemini import GeminiAgent

_AGENTS: dict[str, type[BaseCLIAgent]] = {
    "gemini": GeminiAgent,
    "codex": CodexAgent,
    "claude": ClaudeAgent,
    "agy": AgyAgent,
}


def agent_class_for(runner_name: str) -> type[BaseCLIAgent]:
    """The agent class of a runner, which also tells which per-call settings the CLI takes."""
    return _AGENTS.get(runner_name.lower(), BaseCLIAgent)


def create_agent(client: ResolvedCLIClient) -> BaseCLIAgent:
    return agent_class_for(client.runner or client.name)(client)


__all__ = [
    "AgentOutput",
    "BaseCLIAgent",
    "CLIAgentError",
    "CLISessionNotFoundError",
    "agent_class_for",
    "create_agent",
]
