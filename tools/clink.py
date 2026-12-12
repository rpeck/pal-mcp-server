"""clink tool - bridge PAL MCP requests to external AI CLIs."""

from __future__ import annotations

import functools
import logging
import os
import re
from datetime import datetime, timezone
from pathlib import Path
from typing import Any

from mcp.types import TextContent
from pydantic import BaseModel, Field, field_validator

from clink import get_registry
from clink.agents import AgentOutput, CLIAgentError, CLISessionNotFoundError, agent_class_for, create_agent
from clink.models import ResolvedCLIClient, ResolvedCLIRole
from config import TEMPERATURE_BALANCED
from tools.models import ToolModelCategory, ToolOutput
from tools.shared.argument_errors import build_request
from tools.shared.base_models import COMMON_FIELD_DESCRIPTIONS
from tools.shared.exceptions import ToolExecutionError
from tools.simple.base import SchemaBuilder, SimpleTool
from utils.context_report import ContextReport
from utils.conversation_memory import get_thread

logger = logging.getLogger(__name__)

WORKING_DIRECTORY_DESCRIPTION = (
    "Absolute path of an existing directory that the CLI runs in (its process folder), for example the project to "
    "work on ('~' is expanded). Optional: by default the CLI runs in the client config's working_dir, else in the PAL "
    "server's folder."
)

# The CLI's own model and effort. Not named `model`: server.py resolves `model` as a PAL model, and on a continuation
# it copies the model of the thread's last assistant turn into it (issue #52).
CLI_MODEL_DESCRIPTION = (
    "Optional model of the CLI itself (not a PAL model), for example a Codex model. It must be in the client "
    "config's allowed_models."
)
CLI_EFFORT_DESCRIPTION = (
    "Optional reasoning effort of the CLI itself (not PAL's thinking_mode). It must be in the client config's "
    "allowed_efforts."
)

MAX_RESPONSE_CHARS = 20_000
SUMMARY_PATTERN = re.compile(r"<SUMMARY>(.*?)</SUMMARY>", re.IGNORECASE | re.DOTALL)


class CLinkRequest(BaseModel):
    """Request model for clink tool."""

    prompt: str = Field(..., description="Prompt forwarded to the target CLI.")
    cli_name: str | None = Field(
        default=None,
        description="Configured CLI client name to invoke. Defaults to the first configured CLI if omitted.",
    )
    role: str | None = Field(
        default=None,
        description="Optional role preset defined in the CLI configuration (defaults to 'default').",
    )
    absolute_file_paths: list[str] = Field(
        default_factory=list,
        description=COMMON_FIELD_DESCRIPTIONS["absolute_file_paths"],
    )
    images: list[str] = Field(
        default_factory=list,
        description=COMMON_FIELD_DESCRIPTIONS["images"],
    )
    continuation_id: str | None = Field(
        default=None,
        description=COMMON_FIELD_DESCRIPTIONS["continuation_id"],
    )
    working_directory_absolute_path: str | None = Field(default=None, description=WORKING_DIRECTORY_DESCRIPTION)
    cli_model: str | None = Field(default=None, description=CLI_MODEL_DESCRIPTION)
    cli_effort: str | None = Field(default=None, description=CLI_EFFORT_DESCRIPTION)

    @field_validator("working_directory_absolute_path")
    @classmethod
    def _existing_directory(cls, value: str | None) -> str | None:
        """
        An absolute path ('~' is expanded) of an existing directory, as chat requires; a bad path runs nothing.

        The path is normalized, so that "/a/b/" and "/a/b" are the same folder for a session resume.
        """
        if not value:
            return value
        expanded = os.path.expanduser(value)
        if not os.path.isabs(expanded):
            raise ValueError(f"must be an absolute path (you may use '~'). Received: {value}")
        if not os.path.isdir(expanded):
            raise ValueError(f"must reference an existing directory. Received: {value}")
        return os.path.normpath(expanded)


class CLinkTool(SimpleTool):
    """Bridge MCP requests to configured CLI agents.

    Schema metadata is cached at construction time and execution relies on the shared
    SimpleTool hooks for conversation memory. Prompt preparation is customised so we
    pass instructions and file references suitable for another CLI agent.
    """

    def __init__(self) -> None:
        # Cache registry metadata so the schema surfaces concrete enum values.
        self._registry = get_registry()
        self._cli_names = self._registry.list_clients()
        self._role_map: dict[str, list[str]] = {name: self._registry.list_roles(name) for name in self._cli_names}
        self._all_roles: list[str] = sorted({role for roles in self._role_map.values() for role in roles})
        if "gemini" in self._cli_names:
            self._default_cli_name = "gemini"
        else:
            self._default_cli_name = self._cli_names[0] if self._cli_names else None
        self._active_system_prompt: str = ""
        super().__init__()

    def get_name(self) -> str:
        return "clink"

    def get_description(self) -> str:
        return (
            "Link a request to an external AI CLI (Gemini CLI, Qwen CLI, etc.) through PAL MCP to reuse "
            "their capabilities inside existing workflows."
        )

    def get_annotations(self) -> dict[str, Any]:
        # The CLIs run with approvals bypassed and can edit files in the working directory.
        return {"readOnlyHint": False}

    def supports_parallel_calls(self) -> bool:
        """The CLIs run with approvals bypassed and can edit files in the working directory, so one call at a time."""
        return False

    def requires_model(self) -> bool:
        return False

    def get_model_category(self) -> ToolModelCategory:
        return ToolModelCategory.BALANCED

    def get_default_temperature(self) -> float:
        return TEMPERATURE_BALANCED

    def get_system_prompt(self) -> str:
        return self._active_system_prompt or ""

    def get_request_model(self):
        return CLinkRequest

    def get_input_schema(self) -> dict[str, Any]:
        # Surface configured CLI names and roles directly in the schema so MCP clients
        # (and downstream agents) can discover available options without consulting
        # a separate registry call.
        role_descriptions = []
        for name in self._cli_names:
            roles = ", ".join(sorted(self._role_map.get(name, ["default"]))) or "default"
            role_descriptions.append(f"{name}: {roles}")

        if role_descriptions:
            cli_available = ", ".join(self._cli_names) if self._cli_names else "(none configured)"
            default_text = (
                f" Default: {self._default_cli_name}." if self._default_cli_name and len(self._cli_names) <= 1 else ""
            )
            cli_description = (
                "Configured CLI client name (from conf/cli_clients). Available: " + cli_available + default_text
            )
            role_description = (
                "Optional role preset defined for the selected CLI (defaults to 'default'). Roles per CLI: "
                + "; ".join(role_descriptions)
            )
        else:
            cli_description = "Configured CLI client name (from conf/cli_clients)."
            role_description = "Optional role preset defined for the selected CLI (defaults to 'default')."

        properties = {
            "prompt": {
                "type": "string",
                "description": "User request forwarded to the CLI (conversation context is pre-applied).",
            },
            "cli_name": {
                "type": "string",
                "enum": self._cli_names,
                "description": cli_description,
            },
            "role": {
                "type": "string",
                "enum": self._all_roles or ["default"],
                "description": role_description,
            },
            "absolute_file_paths": SchemaBuilder.SIMPLE_FIELD_SCHEMAS["absolute_file_paths"],
            "images": SchemaBuilder.COMMON_FIELD_SCHEMAS["images"],
            "continuation_id": SchemaBuilder.COMMON_FIELD_SCHEMAS["continuation_id"],
            "working_directory_absolute_path": {"type": "string", "description": WORKING_DIRECTORY_DESCRIPTION},
            "cli_model": {
                "type": "string",
                "description": CLI_MODEL_DESCRIPTION + self._allowed_values_text("allowed_models"),
            },
            "cli_effort": {
                "type": "string",
                "description": CLI_EFFORT_DESCRIPTION + self._allowed_values_text("allowed_efforts"),
            },
        }

        schema = {
            "type": "object",
            "properties": properties,
            "required": ["prompt"],
            "additionalProperties": False,
        }

        if len(self._cli_names) > 1:
            schema["required"].append("cli_name")

        return schema

    def get_tool_fields(self) -> dict[str, dict[str, Any]]:
        """Unused by clink because we override the schema end-to-end."""
        return {}

    async def execute(self, arguments: dict[str, Any]) -> list[TextContent]:
        if arguments.get("continuation_id") and "_original_user_prompt" not in arguments:
            # A direct continuation (no server.py): prepare it as server.py does, so the CLI gets the same prompt (#54)
            from server import reconstruct_thread_context

            try:
                arguments = await reconstruct_thread_context(dict(arguments))
            except ValueError as exc:
                self._raise_tool_error(str(exc))
        self._current_arguments = arguments
        # The prompt.txt text of this call, which handle_prompt_file_with_fallback reads for the stored user turn
        self._prompt_file_text = None
        # The user's turn that server.py prepared, which _record_assistant_turn stores just before the answer (issue #49)
        self._pending_user_turn = arguments.get("_pending_user_turn")
        # The CLI reads absolute_file_paths itself, so the report covers only the conversation history
        self._start_context_report(arguments)
        request = build_request(self.get_name(), self.get_request_model(), arguments)

        path_error = self._validate_file_paths(request)
        if path_error:
            self._raise_tool_error(path_error)

        selected_cli = request.cli_name or self._default_cli_name
        if not selected_cli:
            self._raise_tool_error("No CLI clients are configured for clink.")

        try:
            client_config = self._registry.get_client(selected_cli)
        except KeyError as exc:
            self._raise_tool_error(str(exc))

        try:
            role_config = client_config.get_role(request.role)
        except KeyError as exc:
            self._raise_tool_error(str(exc))

        setting_error = self._cli_setting_error(client_config, request)
        if setting_error:
            self._raise_tool_error(setting_error)

        images = self.get_request_images(request)
        continuation_id = self.get_request_continuation_id(request)

        self._model_context = arguments.get("_model_context")

        system_prompt_text = role_config.prompt_path.read_text(encoding="utf-8")
        include_system_prompt = not self._use_external_system_prompt(client_config)

        try:
            prompt_text = await self._prepare_prompt_for_role(
                request,
                role_config,
                system_prompt=system_prompt_text,
                include_system_prompt=include_system_prompt,
            )
        except Exception as exc:
            if str(exc).startswith("MCP_SIZE_CHECK:"):
                # The prompt field is too large for the MCP transport: return the resend_prompt answer as is, as
                # SimpleTool does, so that the client saves the prompt to prompt.txt
                raise ToolExecutionError(str(exc)[len("MCP_SIZE_CHECK:") :]) from exc
            logger.exception("Failed to prepare clink prompt")
            self._raise_tool_error(f"Failed to prepare prompt: {exc}")

        # Read after the prompt step, which took prompt.txt out of the request files
        absolute_file_paths = self.get_request_files(request)
        # The caller's folder, else the client config's; None runs the CLI in the server's folder (issue #52)
        working_dir = request.working_directory_absolute_path or client_config.working_dir
        working_dir = str(working_dir) if working_dir else None
        agent = create_agent(client_config)
        run_cli = functools.partial(
            agent.run,
            role=role_config,
            system_prompt=system_prompt_text if system_prompt_text.strip() else None,
            files=absolute_file_paths,
            images=images,
            working_dir=working_dir,
            model=request.cli_model or None,
            effort=request.cli_effort or None,
        )
        session_id, resume_prompt = self._session_to_resume(
            continuation_id, client_config, role_config, working_dir, absolute_file_paths
        )
        fallback_reason: str | None = None
        try:
            result = None
            if session_id:
                try:
                    result = await run_cli(prompt=resume_prompt, session_id=session_id)
                    # The resumed session got no PAL history, so the response reports none
                    self._context_report = ContextReport()
                except CLISessionNotFoundError as exc:
                    # The CLI no longer has the session: start a new one with PAL's history (issue #52)
                    logger.info("clink could not resume CLI session %s; starting a new session: %s", session_id, exc)
                    fallback_reason = str(exc)
                    session_id = None
            if result is None:
                result = await run_cli(prompt=prompt_text)
        except CLIAgentError as exc:
            metadata = self._build_error_metadata(client_config, exc)
            self._raise_tool_error(
                f"CLI '{client_config.name}' execution failed: {exc}",
                metadata=metadata,
            )

        metadata = self._build_success_metadata(client_config, role_config, result)
        metadata["working_dir"] = working_dir
        turn_metadata = None
        if self._resumes_sessions(client_config):
            answer_session = result.parsed.metadata.get("session_id")
            resumed = session_id is not None and answer_session == session_id
            if session_id and not resumed:
                logger.warning(
                    "CLI '%s' answered in session %s, not in %s", client_config.name, answer_session, session_id
                )
            metadata.update({"cli_session_id": answer_session, "cli_session_resumed": resumed})
            if fallback_reason:
                metadata.update({"cli_session_fallback": True, "cli_session_fallback_reason": fallback_reason})
            # The assistant turn keeps the session, which the thread's next call resumes
            turn_metadata = {
                "clink": {
                    "cli_name": client_config.name,
                    "role": role_config.name,
                    "working_dir": working_dir,
                    "session_id": answer_session,
                    "session_resumed": resumed,
                    "session_fallback": fallback_reason is not None,
                }
            }
        metadata = self._prune_metadata(metadata, client_config, reason="normal")

        content, metadata = self._apply_output_limit(
            client_config,
            result.parsed.content,
            metadata,
        )
        metadata = {**metadata, **self._context_report_metadata()}

        model_info = {
            "provider": client_config.name,
            "model_name": result.parsed.metadata.get("model_used"),
            "turn_metadata": turn_metadata,
        }

        if continuation_id:
            try:
                self._record_assistant_turn(continuation_id, content, request, model_info)
            except Exception:
                logger.debug("Failed to record assistant turn for continuation %s", continuation_id, exc_info=True)

        continuation_offer = self._create_continuation_offer(request, model_info)
        if continuation_offer:
            tool_output = self._create_continuation_offer_response(
                content,
                continuation_offer,
                request,
                model_info,
            )
            tool_output.metadata = self._merge_metadata(tool_output.metadata, metadata)
        else:
            tool_output = ToolOutput(
                status="success",
                content=content,
                content_type="text",
                metadata=metadata,
            )

        return [TextContent(type="text", text=tool_output.model_dump_json())]

    async def prepare_prompt(self, request) -> str:
        client_config = self._registry.get_client(request.cli_name)
        role_config = client_config.get_role(request.role)
        system_prompt_text = role_config.prompt_path.read_text(encoding="utf-8")
        include_system_prompt = not self._use_external_system_prompt(client_config)
        return await self._prepare_prompt_for_role(
            request,
            role_config,
            system_prompt=system_prompt_text,
            include_system_prompt=include_system_prompt,
        )

    async def _prepare_prompt_for_role(
        self,
        request: CLinkRequest,
        role: ResolvedCLIRole,
        *,
        system_prompt: str,
        include_system_prompt: bool,
    ) -> str:
        """Load the role prompt and assemble the final user message."""
        self._active_system_prompt = system_prompt
        try:
            user_content = self.handle_prompt_file_with_fallback(request).strip()
            guidance = self._agent_capabilities_guidance()
            file_section = self._format_file_references(self.get_request_files(request))

            sections: list[str] = []
            active_prompt = self.get_system_prompt().strip()
            if include_system_prompt and active_prompt:
                sections.append(active_prompt)
            sections.append(guidance)
            sections.append("=== USER REQUEST ===\n" + user_content)
            if file_section:
                sections.append("=== FILE REFERENCES ===\n" + file_section)
            sections.append("Provide your response below using your own CLI tools as needed:")
            return "\n\n".join(sections)
        finally:
            self._active_system_prompt = ""

    def _resumes_sessions(self, client: ResolvedCLIClient) -> bool:
        return agent_class_for(client.runner or client.name).supports_resume

    def _session_to_resume(
        self,
        continuation_id: str | None,
        client: ResolvedCLIClient,
        role: ResolvedCLIRole,
        working_dir: str | None,
        files: list[str],
    ) -> tuple[str | None, str]:
        """
        The CLI session that a follow-up resumes, and the prompt for it; (None, "") for a new session (issue #52).

        The thread's last turn must be a clink answer from the same CLI, role and folder, with a session id.
        Otherwise the session lacks a later turn (for example a chat exchange), has another role prompt or worked in
        another folder, so the call starts a new session with PAL's history. The user's new turn is not stored yet:
        it waits for the answer (#49).

        The prompt is the user's own input (the pending turn, with the prompt.txt text) and the file references:
        no PAL history, role prompt or guidance, which the session already holds.
        """
        if not continuation_id or not self._resumes_sessions(client) or not self._pending_user_turn:
            return None, ""
        thread = get_thread(continuation_id)
        last_turn = thread.turns[-1] if thread and thread.turns else None
        if not last_turn or last_turn.role != "assistant" or last_turn.tool_name != self.get_name():
            return None, ""
        session = (last_turn.model_metadata or {}).get("clink") or {}
        session_id = session.get("session_id")
        same_run = (session.get("cli_name"), session.get("role"), session.get("working_dir")) == (
            client.name,
            role.name,
            working_dir,
        )
        if not same_run or not session_id:
            return None, ""
        prompt = self._pending_user_turn[0]
        file_section = self._format_file_references(files)
        if file_section:
            prompt += "\n\n=== FILE REFERENCES ===\n" + file_section
        return session_id, prompt

    def _cli_setting_error(self, client: ResolvedCLIClient, request: CLinkRequest) -> str | None:
        """Reject a cli_model or cli_effort that the client config does not allow, before the CLI runs (issue #52)."""
        for field, value, key in (
            ("cli_model", request.cli_model, "allowed_models"),
            ("cli_effort", request.cli_effort, "allowed_efforts"),
        ):
            allowed = getattr(client, key)
            if not value or value in allowed:
                continue
            if not allowed:
                return (
                    f"CLI '{client.name}' does not take {field}: its client config has no {key}. Remove {field}; a "
                    f'follow-up that takes it from the thread\'s first call can clear it with {field}: "".'
                )
            return f"{field} '{value}' is not allowed for CLI '{client.name}'. Allowed: {', '.join(allowed)}."
        return None

    def _allowed_values_text(self, key: str) -> str:
        """The allowed values per CLI, for the schema description."""
        parts = [
            f"{name}: {', '.join(values)}"
            for name in self._cli_names
            if (values := getattr(self._registry.get_client(name), key))
        ]
        if not parts:
            return " No configured CLI takes it."
        return " Allowed per CLI: " + "; ".join(parts) + ". Other CLIs do not take it."

    def _use_external_system_prompt(self, client: ResolvedCLIClient) -> bool:
        runner_name = (client.runner or client.name).lower()
        return runner_name == "claude"

    def _build_success_metadata(
        self,
        client: ResolvedCLIClient,
        role: ResolvedCLIRole,
        result: AgentOutput,
    ) -> dict[str, Any]:
        """Capture execution metadata for successful CLI calls."""
        metadata: dict[str, Any] = {
            "cli_name": client.name,
            "role": role.name,
            "command": result.sanitized_command,
            "duration_seconds": round(result.duration_seconds, 3),
            "parser": result.parser_name,
            "return_code": result.returncode,
        }
        metadata.update(result.parsed.metadata)

        if result.stderr.strip():
            metadata.setdefault("stderr", result.stderr.strip())
        if result.output_file_content and "raw" not in metadata:
            metadata["raw_output_file"] = result.output_file_content
        return metadata

    def _merge_metadata(self, base: dict[str, Any] | None, extra: dict[str, Any]) -> dict[str, Any]:
        merged = dict(base or {})
        merged.update(extra)
        return merged

    def _apply_output_limit(
        self,
        client: ResolvedCLIClient,
        content: str,
        metadata: dict[str, Any],
    ) -> tuple[str, dict[str, Any]]:
        if len(content) <= MAX_RESPONSE_CHARS:
            return content, metadata

        summary = self._extract_summary(content)
        if summary:
            summary_text = summary
            if len(summary_text) > MAX_RESPONSE_CHARS:
                logger.debug(
                    "Clink summary from %s exceeded %d chars; truncating summary to fit.",
                    client.name,
                    MAX_RESPONSE_CHARS,
                )
                summary_text = summary_text[:MAX_RESPONSE_CHARS]
            summary_metadata = self._prune_metadata(metadata, client, reason="summary")
            summary_metadata.update(
                {
                    "output_summarized": True,
                    "output_original_length": len(content),
                    "output_summary_length": len(summary_text),
                    "output_limit": MAX_RESPONSE_CHARS,
                }
            )
            logger.info(
                "Clink compressed %s output via <SUMMARY>: original=%d chars, summary=%d chars",
                client.name,
                len(content),
                len(summary_text),
            )
            return summary_text, summary_metadata

        truncated_metadata = self._prune_metadata(metadata, client, reason="truncated")
        truncated_metadata.update(
            {
                "output_truncated": True,
                "output_original_length": len(content),
                "output_limit": MAX_RESPONSE_CHARS,
            }
        )

        excerpt_limit = min(4000, MAX_RESPONSE_CHARS // 2)
        excerpt = content[:excerpt_limit]
        truncated_metadata["output_excerpt_length"] = len(excerpt)

        logger.warning(
            "Clink truncated %s output: original=%d chars exceeds limit=%d; excerpt_length=%d",
            client.name,
            len(content),
            MAX_RESPONSE_CHARS,
            len(excerpt),
        )

        message = (
            f"CLI '{client.name}' produced {len(content)} characters, exceeding the configured clink limit "
            f"({MAX_RESPONSE_CHARS} characters). The full output was suppressed to stay within MCP response caps. "
            "Please narrow the request (review fewer files, summarize results) or run the CLI directly for the full log.\n\n"
            f"--- Begin excerpt ({len(excerpt)} of {len(content)} chars) ---\n{excerpt}\n--- End excerpt ---"
        )

        return message, truncated_metadata

    def _extract_summary(self, content: str) -> str | None:
        match = SUMMARY_PATTERN.search(content)
        if not match:
            return None
        summary = match.group(1).strip()
        return summary or None

    def _prune_metadata(
        self,
        metadata: dict[str, Any],
        client: ResolvedCLIClient,
        *,
        reason: str,
    ) -> dict[str, Any]:
        cleaned = dict(metadata)
        events = cleaned.pop("events", None)
        if events is not None:
            cleaned[f"events_removed_for_{reason}"] = True
            logger.debug(
                "Clink dropped %s events metadata for %s response (%s)",
                client.name,
                reason,
                type(events).__name__,
            )
        return cleaned

    def _build_error_metadata(self, client: ResolvedCLIClient, exc: CLIAgentError) -> dict[str, Any]:
        """Assemble metadata for failed CLI calls."""
        metadata: dict[str, Any] = {
            "cli_name": client.name,
            "return_code": exc.returncode,
        }
        if exc.stdout:
            metadata["stdout"] = exc.stdout.strip()
        if exc.stderr:
            metadata["stderr"] = exc.stderr.strip()
        return metadata

    def _raise_tool_error(self, message: str, metadata: dict[str, Any] | None = None) -> None:
        error_output = ToolOutput(status="error", content=message, content_type="text", metadata=metadata)
        raise ToolExecutionError(error_output.model_dump_json())

    def _agent_capabilities_guidance(self) -> str:
        return (
            "You are operating through the Gemini CLI agent. You have access to your full suite of "
            "CLI capabilities—including launching web searches, reading files, and using any other "
            "available tools. Gather current information yourself and deliver the final answer without "
            "asking the PAL MCP host to perform searches or file reads."
        )

    def _format_file_references(self, files: list[str]) -> str:
        if not files:
            return ""

        references: list[str] = []
        for file_path in files:
            try:
                path = Path(file_path)
                stat = path.stat()
                modified = datetime.fromtimestamp(stat.st_mtime, tz=timezone.utc).isoformat()
                size = stat.st_size
                references.append(f"- {file_path} (last modified {modified}, {size} bytes)")
            except OSError:
                references.append(f"- {file_path} (unavailable)")
        return "\n".join(references)
