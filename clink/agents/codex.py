"""Codex-specific CLI agent hooks."""

from __future__ import annotations

from clink.models import ResolvedCLIClient, ResolvedCLIRole
from clink.parsers.base import ParserError
from clink.parsers.codex import jsonl_events

from .base import AgentOutput, BaseCLIAgent

MODEL_FLAGS = ("-m", "--model")
EFFORT_KEY = "model_reasoning_effort"
BYPASS_FLAG = "--dangerously-bypass-approvals-and-sandbox"
# `--yolo` is Codex's alias of the bypass flag
BYPASS_FLAGS = (BYPASS_FLAG, "--yolo")
SANDBOX_FLAGS = ("-s", "--sandbox")


def _without_option(command: list[str], flags: tuple[str, ...]) -> list[str]:
    """The command without each `<flag> <value>` and `--flag=<value>` of the given flags."""
    kept: list[str] = []
    items = iter(command)
    for item in items:
        if item in flags:
            next(items, None)
        elif not any(item.startswith(f"{flag}=") for flag in flags if flag.startswith("--")):
            kept.append(item)
    return kept


class CodexAgent(BaseCLIAgent):
    """Codex CLI agent with JSONL recovery support."""

    supports_model = True
    supports_effort = True
    supports_resume = True
    # The `-s` modes of `codex exec`, and `bypass` for the bypass flag
    sandbox_modes = ("read-only", "workspace-write", "danger-full-access", "bypass")

    def __init__(self, client: ResolvedCLIClient):
        super().__init__(client)

    def _apply_call_settings(
        self,
        command: list[str],
        *,
        role: ResolvedCLIRole,
        model: str | None,
        effort: str | None,
        session_id: str | None,
    ) -> list[str]:
        """
        Add the per-call settings to `codex exec`. Each replaces the same setting of the config or role (issue #52).

        - model: `-m <model>`. Codex refuses `-m` twice.
        - effort: `-c model_reasoning_effort="<effort>"`, a key of ~/.codex/config.toml; the value is TOML, so a
          string is quoted. Codex applies `-c` overrides in order, so this last one wins over the config's.
        - sandbox (of the role): `-s <mode>`, or the bypass flag for `bypass`. It replaces the bypass flag, `--yolo`
          and `-s` of the config, so that the bypass flag and `-s` never go together (with both, Codex bypasses).
        - session: `resume <id> -` at the end. `resume` is a subcommand of `codex exec`: the exec options before it
          apply to the resumed session, and `-` reads the prompt from stdin. Never `--last`: with parallel calls,
          the most recent session can be another caller's.
        """
        if model:
            command = _without_option(command, MODEL_FLAGS) + ["-m", model]
        if effort:
            command = command + ["-c", f'{EFFORT_KEY}="{effort}"']
        if role.sandbox:
            command = [item for item in _without_option(command, SANDBOX_FLAGS) if item not in BYPASS_FLAGS]
            command += [BYPASS_FLAG] if role.sandbox == "bypass" else ["-s", role.sandbox]
        if session_id:
            command = command + ["resume", session_id, "-"]
        return command

    def _session_started(self, stdout: str) -> bool:
        """
        Whether Codex started a session: its output has a `thread.started` event, with any id.

        Codex 0.164.0 loads the session before it prints any event. With no session for the id it prints an error
        (for example "no rollout found for thread id <id>") and exits 1, so the output has no such event.
        """
        return any(event.get("type") == "thread.started" for event in jsonl_events(stdout))

    def _recover_from_error(
        self,
        *,
        returncode: int,
        stdout: str,
        stderr: str,
        sanitized_command: list[str],
        duration_seconds: float,
        output_file_content: str | None,
    ) -> AgentOutput | None:
        try:
            parsed = self._parser.parse(stdout, stderr)
        except ParserError:
            return None

        return AgentOutput(
            parsed=parsed,
            sanitized_command=sanitized_command,
            returncode=returncode,
            stdout=stdout,
            stderr=stderr,
            duration_seconds=duration_seconds,
            parser_name=self._parser.name,
            output_file_content=output_file_content,
        )
