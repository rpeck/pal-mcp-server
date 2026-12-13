"""Execute configured CLI agents for the clink tool and parse output."""

from __future__ import annotations

import asyncio
import logging
import os
import shlex
import shutil
import tempfile
import time
from collections.abc import Sequence
from dataclasses import dataclass
from pathlib import Path

from clink.constants import DEFAULT_STREAM_LIMIT, MAX_PROMPT_ARGUMENT_BYTES
from clink.models import ResolvedCLIClient, ResolvedCLIRole
from clink.parsers import BaseParser, ParsedCLIResponse, ParserError, get_parser
from utils.env import OP_REFERENCE_PREFIX, get_env
from utils.model_calls import kill_process_tree

logger = logging.getLogger("clink.agent")


def without_option(command: list[str], flags: tuple[str, ...]) -> list[str]:
    """The command without each `<flag> <value>` and `--flag=<value>` of the given flags."""
    kept: list[str] = []
    items = iter(command)
    for item in items:
        if item in flags:
            next(items, None)
        elif not any(item.startswith(f"{flag}=") for flag in flags if flag.startswith("--")):
            kept.append(item)
    return kept


@dataclass
class AgentOutput:
    """Container returned by CLI agents after successful execution."""

    parsed: ParsedCLIResponse
    sanitized_command: list[str]
    returncode: int
    stdout: str
    stderr: str
    duration_seconds: float
    parser_name: str
    output_file_content: str | None = None


class CLIAgentError(RuntimeError):
    """Raised when a CLI agent fails (non-zero exit, timeout, parse errors)."""

    def __init__(self, message: str, *, returncode: int | None = None, stdout: str = "", stderr: str = "") -> None:
        super().__init__(message)
        self.returncode = returncode
        self.stdout = stdout
        self.stderr = stderr


class CLISessionNotFoundError(CLIAgentError):
    """The CLI could not resume the session: it exited non-zero before the session started (issue #52)."""


class BaseCLIAgent:
    """Execute a configured CLI command and parse its output."""

    # The per-call settings that this CLI takes (issue #52). The registry rejects a config that allows the others.
    supports_model = False
    supports_effort = False
    supports_resume = False
    # The values that a role's `sandbox` may take. Empty: the CLI has no role sandbox setting.
    sandbox_modes: tuple[str, ...] = ()
    # The flag that takes the prompt as its value, at the end of the command (issue #51). None: the CLI reads the
    # prompt on stdin.
    prompt_flag: str | None = None

    def __init__(self, client: ResolvedCLIClient):
        self.client = client
        self._parser: BaseParser = get_parser(client.parser)
        self._logger = logging.getLogger(f"clink.runner.{client.name}")

    async def run(
        self,
        *,
        role: ResolvedCLIRole,
        prompt: str,
        system_prompt: str | None = None,
        files: Sequence[str],
        images: Sequence[str],
        working_dir: str | Path | None = None,
        model: str | None = None,
        effort: str | None = None,
        session_id: str | None = None,
    ) -> AgentOutput:
        # Files and images are already embedded into the prompt by the tool; they are
        # accepted here only to keep parity with SimpleTool callers.
        _ = (files, images)
        # The runner simply executes the configured CLI command for the selected role.
        command = self._build_command(role=role, system_prompt=system_prompt)
        command = self._apply_call_settings(command, role=role, model=model, effort=effort, session_id=session_id)
        env = self._build_environment()

        # Resolve executable path for cross-platform compatibility (especially Windows)
        executable_name = command[0]
        resolved_executable = shutil.which(executable_name)
        if resolved_executable is None:
            raise CLIAgentError(
                f"Executable '{executable_name}' not found in PATH for CLI '{self.client.name}'. "
                f"Ensure the command is installed and accessible."
            )
        command[0] = resolved_executable

        sanitized_command = list(command)
        stdin_text = prompt
        if self.prompt_flag:
            # The CLI takes the prompt as an argument. The metadata and the log show only its length.
            prompt_bytes = len(prompt.encode("utf-8"))
            if prompt_bytes > MAX_PROMPT_ARGUMENT_BYTES:
                raise CLIAgentError(
                    f"The prompt for CLI '{self.client.name}' has {prompt_bytes} bytes. The CLI takes the prompt as "
                    f"an argument, which can hold at most {MAX_PROMPT_ARGUMENT_BYTES} bytes. Send a shorter prompt "
                    "or start a new thread with less history."
                )
            command += [self.prompt_flag, prompt]
            sanitized_command += [self.prompt_flag, f"<prompt: {len(prompt)} characters>"]
            stdin_text = ""

        # The caller's folder wins over the client config's working_dir (issue #52)
        working_dir = working_dir or self.client.working_dir
        cwd = str(working_dir) if working_dir else None
        limit = DEFAULT_STREAM_LIMIT

        stdout_text = ""
        stderr_text = ""
        output_file_content: str | None = None
        start_time = time.monotonic()

        output_file_path: Path | None = None
        command_with_output_flag = list(command)

        if self.client.output_to_file:
            fd, tmp_path = tempfile.mkstemp(prefix="clink-", suffix=".json")
            os.close(fd)
            output_file_path = Path(tmp_path)
            flag_template = self.client.output_to_file.flag_template
            try:
                rendered_flag = flag_template.format(path=str(output_file_path))
            except KeyError as exc:  # pragma: no cover - defensive
                raise CLIAgentError(f"Invalid output flag template '{flag_template}': missing placeholder {exc}")
            command_with_output_flag.extend(shlex.split(rendered_flag))
            sanitized_command.extend(shlex.split(rendered_flag))

        self._logger.debug("Executing CLI command: %s", " ".join(sanitized_command))
        if cwd:
            self._logger.debug("Working directory: %s", cwd)

        try:
            process = await asyncio.create_subprocess_exec(
                *command_with_output_flag,
                stdin=asyncio.subprocess.PIPE,
                stdout=asyncio.subprocess.PIPE,
                stderr=asyncio.subprocess.PIPE,
                cwd=cwd,
                limit=limit,
                env=env,
                start_new_session=True,  # its own process group, so a kill reaches the CLI's child processes
            )
        except FileNotFoundError as exc:
            raise CLIAgentError(f"Executable not found for CLI '{self.client.name}': {exc}") from exc

        try:
            stdout_bytes, stderr_bytes = await asyncio.wait_for(
                process.communicate(stdin_text.encode("utf-8")),
                timeout=self.client.timeout_seconds,
            )
        except asyncio.CancelledError:
            # The client canceled the tool call: stop the CLI and its child processes, which may be editing files.
            kill_process_tree(process)
            if output_file_path:
                output_file_path.unlink(missing_ok=True)
            raise
        except asyncio.TimeoutError as exc:
            kill_process_tree(process)
            await process.communicate()
            if output_file_path:
                output_file_path.unlink(missing_ok=True)
            raise CLIAgentError(
                f"CLI '{self.client.name}' timed out after {self.client.timeout_seconds} seconds",
                returncode=None,
            ) from exc

        duration = time.monotonic() - start_time
        return_code = process.returncode
        stdout_text = stdout_bytes.decode("utf-8", errors="replace")
        stderr_text = stderr_bytes.decode("utf-8", errors="replace")

        if output_file_path and output_file_path.exists():
            output_file_content = output_file_path.read_text(encoding="utf-8", errors="replace")
            if self.client.output_to_file and self.client.output_to_file.cleanup:
                try:
                    output_file_path.unlink()
                except OSError:  # pragma: no cover - best effort cleanup
                    pass

            if output_file_content and not stdout_text.strip():
                stdout_text = output_file_content

        if return_code != 0 and session_id and not self._session_started(stdout_text):
            # Checked before the recovery hook, which could turn an error event into an answer. A session that
            # started (under any id) may have edited files, so its failure stays an error: no second run.
            raise CLISessionNotFoundError(
                f"CLI '{self.client.name}' could not resume session {session_id} (exit status {return_code}): "
                f"{stderr_text.strip() or stdout_text.strip() or 'no output'}",
                returncode=return_code,
                stdout=stdout_text,
                stderr=stderr_text,
            )

        if return_code != 0:
            recovered = self._recover_from_error(
                returncode=return_code,
                stdout=stdout_text,
                stderr=stderr_text,
                sanitized_command=sanitized_command,
                duration_seconds=duration,
                output_file_content=output_file_content,
            )
            if recovered is not None:
                return recovered

        if return_code != 0:
            raise CLIAgentError(
                f"CLI '{self.client.name}' exited with status {return_code}",
                returncode=return_code,
                stdout=stdout_text,
                stderr=stderr_text,
            )

        try:
            parsed = self._parser.parse(stdout_text, stderr_text)
        except ParserError as exc:
            raise CLIAgentError(
                f"Failed to parse output from CLI '{self.client.name}': {exc}",
                returncode=return_code,
                stdout=stdout_text,
                stderr=stderr_text,
            ) from exc

        return AgentOutput(
            parsed=parsed,
            sanitized_command=sanitized_command,
            returncode=return_code,
            stdout=stdout_text,
            stderr=stderr_text,
            duration_seconds=duration,
            parser_name=self._parser.name,
            output_file_content=output_file_content,
        )

    def _build_command(self, *, role: ResolvedCLIRole, system_prompt: str | None) -> list[str]:
        base = list(self.client.executable)
        base.extend(self.client.internal_args)
        base.extend(self.client.config_args)
        base.extend(role.role_args)

        return base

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
        Add the per-call settings to the command. This CLI takes none: the registry rejects an allow-list or a role
        sandbox for it, and the tool resumes a session only for a CLI with supports_resume.
        """
        return command

    def _session_started(self, stdout: str) -> bool:
        """Whether the output shows that the CLI started a session. Only a CLI that supports resume gets here."""
        raise NotImplementedError

    def _build_environment(self) -> dict[str, str]:
        env = os.environ.copy()
        # The CLI cannot read 1Password references: give it the secret, or drop the variable if op failed.
        for name, value in os.environ.items():
            if value.startswith(OP_REFERENCE_PREFIX):
                secret = get_env(name)
                if secret is None:
                    env.pop(name)
                else:
                    env[name] = secret
        env.update(self.client.env)
        return env

    # ------------------------------------------------------------------
    # Error recovery hooks
    # ------------------------------------------------------------------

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
        """Hook for subclasses to convert CLI errors into successful outputs.

        Return an AgentOutput to treat the failure as success, or None to signal
        that normal error handling should proceed.
        """

        return None
