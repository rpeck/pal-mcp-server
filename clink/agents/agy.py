"""Antigravity CLI (agy) agent hooks (issue #51)."""

from __future__ import annotations

from clink.models import ResolvedCLIRole
from clink.parsers.agy import SUCCESS, agy_envelope, agy_error_text

from .base import AgentOutput, BaseCLIAgent, CLIAgentError, without_option

MODEL_FLAGS = ("--model",)
EFFORT_FLAGS = ("--effort",)
# PAL adds `-p <prompt>` at the end of the command (prompt_flag)
PROMPT_FLAGS = ("-p", "--print", "--prompt")
# `-r` and `--resume` are aliases of `--conversation` in agy 1.5.30
CONVERSATION_FLAGS = ("--conversation", "--resume", "-r")
PRINT_TIMEOUT_FLAG = "--print-timeout"
# agy stops at most this many seconds before PAL's timeout, so that it can end the run and print its envelope
PRINT_TIMEOUT_MARGIN_SECONDS = 30
EXIT_STATUS_MEANINGS = {
    1: "a general error, for example an unknown model or no sign-in",
    2: "a stream validation error",
}


def print_timeout_seconds(timeout_seconds: int) -> int:
    """The time limit for agy: the client's timeout less a margin of at most 30 seconds (a tenth of the timeout)."""
    return timeout_seconds - min(PRINT_TIMEOUT_MARGIN_SECONDS, timeout_seconds // 10)


class AgyAgent(BaseCLIAgent):
    """
    Run `agy -p <prompt> --output-format json`.

    agy keeps its own conversations: a follow-up resumes one with `--conversation <id>`. PAL never uses
    `--continue`, because the most recent conversation can be another caller's.
    """

    supports_model = True
    supports_effort = True
    supports_resume = True
    prompt_flag = "-p"

    def _build_command(self, *, role: ResolvedCLIRole, system_prompt: str | None) -> list[str]:
        """
        Add `--print-timeout` from the client's timeout, unless the config or the role sets it.

        A `-p` in the config or the role is dropped: agy would read the next argument as the prompt.
        """
        command = [
            item for item in super()._build_command(role=role, system_prompt=system_prompt) if item not in PROMPT_FLAGS
        ]
        if not any(item == PRINT_TIMEOUT_FLAG or item.startswith(f"{PRINT_TIMEOUT_FLAG}=") for item in command):
            command += [PRINT_TIMEOUT_FLAG, f"{print_timeout_seconds(self.client.timeout_seconds)}s"]
        return command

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
        Add the per-call settings. Each replaces the same setting of the config or the role.

        - model: `--model <model>`.
        - effort: `--effort <effort>`.
        - session: `--conversation <id>`.
        """
        if model:
            command = without_option(command, MODEL_FLAGS) + ["--model", model]
        if effort:
            command = without_option(command, EFFORT_FLAGS) + ["--effort", effort]
        if session_id:
            command = without_option(command, CONVERSATION_FLAGS) + ["--conversation", session_id]
        return command

    def _session_started(self, stdout: str) -> bool:
        """
        Whether agy ran a turn in the conversation: the envelope has a turn, a response or used tokens.

        A resume that fails before the turn starts (for example, agy no longer has the conversation) has none of
        them, so PAL can start a new conversation. A failure after the turn started stays an error, because the
        turn may have edited files.
        """
        envelope = agy_envelope(stdout)
        if not envelope:
            return False
        usage = envelope.get("usage")
        tokens = usage.get("total_tokens") if isinstance(usage, dict) else None
        num_turns = envelope.get("num_turns")
        return bool(
            (isinstance(num_turns, int) and num_turns > 0)
            or (isinstance(tokens, int) and tokens > 0)
            or (isinstance(envelope.get("response"), str) and envelope["response"].strip())
        )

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
        """
        Return the answer of a SUCCESS envelope. Otherwise raise an error that names the exit status and the
        envelope's status and error.
        """
        envelope = agy_envelope(stdout)
        if envelope and envelope.get("status") == SUCCESS:
            return AgentOutput(
                parsed=self._parser.parse(stdout, stderr),
                sanitized_command=sanitized_command,
                returncode=returncode,
                stdout=stdout,
                stderr=stderr,
                duration_seconds=duration_seconds,
                parser_name=self._parser.name,
                output_file_content=output_file_content,
            )

        meaning = EXIT_STATUS_MEANINGS.get(returncode, "an error")
        detail = agy_error_text(envelope) or stderr.strip() or stdout.strip() or "no output"
        raise CLIAgentError(
            f"CLI '{self.client.name}' exited with status {returncode} ({meaning}): {detail}",
            returncode=returncode,
            stdout=stdout,
            stderr=stderr,
        )
