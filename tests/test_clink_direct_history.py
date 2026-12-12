"""
A direct clink continuation sends the CLI the conversation history (issue #54).

Through server.py, server.reconstruct_thread_context builds the history from the turns before the new one and puts
it in the prompt field, with the follow-up instructions, and clink keeps that text in front of the request. A direct
continuation (a call to CLinkTool.execute with a continuation_id, not through server.py) sent the CLI only the new
prompt. Now clink builds the history itself, in the same layout, so the CLI gets the same prompt on both paths.
"""

import json
from pathlib import Path
from unittest.mock import patch

import pytest

from clink.agents import AgentOutput, CLIAgentError
from clink.parsers.base import ParsedCLIResponse
from providers.registry import ModelProviderRegistry
from server import handle_call_tool
from tests.mock_helpers import create_mock_provider
from tools.clink import CLinkTool
from tools.shared.exceptions import ToolExecutionError
from utils.conversation_memory import CONVERSATION_HISTORY_HEADER, add_turn, create_thread, get_thread

FIRST_PROMPT = "FIRST_QUESTION_MARK: what does first.py do?"
FIRST_REPLY = "FIRST_REPLY_MARK: it sets a constant."
SECOND_PROMPT = "SECOND_QUESTION_MARK: and what about the rest?"
PROMPT_FILE_TEXT = "PROMPT_FILE_MARK: the real question"
NEW_INPUT = "=== NEW USER INPUT ==="
FOLLOW_UP_MARK = "CONVERSATION CONTINUATION:"
# A model with a 20K context window: 3,600 file tokens and 6,000 history tokens (see ModelContext)
SMALL_CONTEXT_WINDOW = 20_000


@pytest.fixture
def workspace(tmp_path):
    """A resolved directory, so that paths match the resolved paths that read_files embeds."""
    directory = (tmp_path / "workspace").resolve()
    directory.mkdir()
    return directory


def write_file(directory: Path, name: str, text: str) -> str:
    path = directory / name
    path.write_text(text)
    return str(path)


class PromptCapturingAgent:
    """A clink CLI agent that records the call it gets, then answers, or fails with `error`."""

    def __init__(self, calls: list, cli_name: str, error: Exception = None):
        self.calls = calls
        self.cli_name = cli_name
        self.error = error

    async def run(self, **kwargs):
        self.calls.append({**kwargs, "cli_name": self.cli_name})
        if self.error:
            raise self.error
        return AgentOutput(
            parsed=ParsedCLIResponse(content="CLI_ANSWER_MARK", metadata={}),
            sanitized_command=["gemini"],
            returncode=0,
            stdout="CLI_ANSWER_MARK",
            stderr="",
            duration_seconds=0.1,
            parser_name="gemini_json",
            output_file_content=None,
        )


def clink_thread(history_file: str = None, extra_turns: tuple = ()) -> str:
    """A clink thread with one exchange, as the first clink call leaves it."""
    thread_id = create_thread("clink", {"prompt": FIRST_PROMPT, "cli_name": "gemini", "role": "default"})
    add_turn(thread_id, "user", FIRST_PROMPT, files=[history_file] if history_file else None)
    add_turn(thread_id, "assistant", FIRST_REPLY, tool_name="clink", model_provider="gemini")
    for role, content in extra_turns:
        add_turn(thread_id, role, content, tool_name="clink" if role == "assistant" else None)
    return thread_id


def clink_arguments(thread_id: str, **extra) -> dict:
    return {"prompt": SECOND_PROMPT, "continuation_id": thread_id, "cli_name": "gemini", "role": "default", **extra}


async def run_clink(monkeypatch, arguments: dict, through_server: bool, provider=None, error: Exception = None):
    """Call clink with a fake CLI. Returns the tool output (None on an error) and the prompt that the CLI got."""
    calls = fake_cli(monkeypatch, error)
    provider = provider or create_mock_provider()
    with patch.object(ModelProviderRegistry, "get_provider_for_model", return_value=provider):
        if error:
            with pytest.raises(ToolExecutionError):
                if through_server:
                    await handle_call_tool("clink", arguments)
                else:
                    await CLinkTool().execute(arguments)
            output = None
        elif through_server:
            output = json.loads((await handle_call_tool("clink", arguments))[0].text)
        else:
            output = json.loads((await CLinkTool().execute(arguments))[0].text)
    assert len(calls) == 1
    return output, calls[0]["prompt"]


def fake_cli(monkeypatch, error: Exception = None) -> list:
    """Replace the CLI with PromptCapturingAgent. Returns the list of the calls it gets."""
    calls: list = []
    monkeypatch.setattr("tools.clink.create_agent", lambda client: PromptCapturingAgent(calls, client.name, error))
    return calls


def assert_history_once_before_the_request(prompt: str, request: str = SECOND_PROMPT) -> None:
    assert prompt.count(CONVERSATION_HISTORY_HEADER) == 1
    assert prompt.count(FIRST_PROMPT) == 1
    assert prompt.count(FIRST_REPLY) == 1
    assert prompt.count(NEW_INPUT) == 1
    assert prompt.count(request) == 1
    assert prompt.index(FIRST_PROMPT) < prompt.index(FIRST_REPLY) < prompt.index(NEW_INPUT) < prompt.index(request)


class TestDirectContinuationHistory:
    @pytest.mark.asyncio
    async def test_history_and_request_stay_in_the_user_request_section(self, monkeypatch):
        thread_id = clink_thread()

        _, prompt = await run_clink(monkeypatch, clink_arguments(thread_id), through_server=False)

        assert prompt.index("=== USER REQUEST ===") < prompt.index(CONVERSATION_HISTORY_HEADER)
        assert prompt.index(SECOND_PROMPT) < prompt.index("Provide your response below")

    @pytest.mark.asyncio
    async def test_server_cli_prompt_holds_the_history_once(self, monkeypatch):
        thread_id = clink_thread()

        _, prompt = await run_clink(monkeypatch, clink_arguments(thread_id), through_server=True)

        assert_history_once_before_the_request(prompt)

    @pytest.mark.asyncio
    async def test_direct_cli_prompt_matches_the_server_cli_prompt(self, monkeypatch, workspace):
        """The CLI gets the same text on both paths: the history, the request, the follow-up instructions."""
        reference = write_file(workspace, "ref.py", "REF = 1\n")
        thread_id = clink_thread()
        arguments = clink_arguments(thread_id, absolute_file_paths=[reference])

        # A CLI error stores no turn (issue #49), so the direct call continues the same thread
        _, server_prompt = await run_clink(
            monkeypatch, dict(arguments), through_server=True, error=CLIAgentError("CLI_DOWN_MARK")
        )
        assert len(get_thread(thread_id).turns) == 2
        _, direct_prompt = await run_clink(monkeypatch, dict(arguments), through_server=False)

        assert direct_prompt == server_prompt
        assert direct_prompt.count(FOLLOW_UP_MARK) == 1
        # The request file stays a reference that the CLI reads, not embedded text
        assert "=== FILE REFERENCES ===" in direct_prompt
        assert "REF = 1" not in direct_prompt

    @pytest.mark.asyncio
    async def test_prompt_file_text_is_the_request_once_after_the_history(self, monkeypatch, workspace):
        thread_id = clink_thread()
        prompt_file = write_file(workspace, "prompt.txt", PROMPT_FILE_TEXT)
        arguments = clink_arguments(thread_id, prompt="", absolute_file_paths=[prompt_file])

        _, prompt = await run_clink(monkeypatch, arguments, through_server=False)

        assert_history_once_before_the_request(prompt, request=PROMPT_FILE_TEXT)
        assert "=== FILE REFERENCES ===" not in prompt

    @pytest.mark.asyncio
    async def test_prompt_file_cli_prompt_matches_the_server_cli_prompt(self, monkeypatch, workspace):
        thread_id = clink_thread()
        prompt_file = write_file(workspace, "prompt.txt", PROMPT_FILE_TEXT)
        arguments = clink_arguments(thread_id, prompt="See prompt.txt", absolute_file_paths=[prompt_file])

        _, server_prompt = await run_clink(
            monkeypatch, dict(arguments), through_server=True, error=CLIAgentError("CLI_DOWN_MARK")
        )
        assert len(get_thread(thread_id).turns) == 2
        _, direct_prompt = await run_clink(monkeypatch, dict(arguments), through_server=False)

        assert direct_prompt == server_prompt
        assert direct_prompt.count(PROMPT_FILE_TEXT) == 1

    @pytest.mark.asyncio
    async def test_thread_without_turns_gives_no_history(self, monkeypatch):
        thread_id = create_thread("clink", {"prompt": SECOND_PROMPT})

        _, prompt = await run_clink(monkeypatch, clink_arguments(thread_id), through_server=False)

        assert CONVERSATION_HISTORY_HEADER not in prompt
        assert NEW_INPUT not in prompt
        assert prompt.count(SECOND_PROMPT) == 1
        assert prompt.count(FOLLOW_UP_MARK) == 1

    @pytest.mark.asyncio
    async def test_unknown_thread_gives_the_server_error(self, monkeypatch):
        """As on the server path: a thread that is not found gives the same error payload, and the CLI does not run."""
        calls = fake_cli(monkeypatch)
        arguments = clink_arguments("00000000-0000-4000-8000-000000000000")

        with pytest.raises(ToolExecutionError) as direct:
            await CLinkTool().execute(dict(arguments))
        with pytest.raises(ToolExecutionError) as through_server:
            await handle_call_tool("clink", dict(arguments))

        payload = json.loads(direct.value.payload)
        assert payload["status"] == "continuation_not_found"
        assert payload["metadata"]["recovery"] == "resend_without_continuation_id"
        assert payload == json.loads(through_server.value.payload)
        assert calls == []

    @pytest.mark.asyncio
    async def test_no_available_model_is_an_error(self, monkeypatch):
        """With no provider, server.py cannot size the history: the call fails, and the CLI does not run."""
        thread_id = clink_thread()
        calls = fake_cli(monkeypatch)

        with (
            patch.object(ModelProviderRegistry, "get_provider_for_model", return_value=None),
            patch.object(ModelProviderRegistry, "get_available_model_names", return_value=[]),
            pytest.raises(ToolExecutionError),
        ):
            await CLinkTool().execute(clink_arguments(thread_id))

        assert calls == []
        assert len(get_thread(thread_id).turns) == 2

    @pytest.mark.asyncio
    async def test_follow_up_takes_the_cli_role_and_files_of_the_thread(self, monkeypatch, workspace):
        """As on the server path, the thread's initial_context fills the arguments that a follow-up leaves out."""
        reference = write_file(workspace, "ref.py", "REF = 1\n")
        thread_id = create_thread(
            "clink",
            {"prompt": FIRST_PROMPT, "cli_name": "codex", "role": "planner", "absolute_file_paths": [reference]},
        )
        calls = fake_cli(monkeypatch)

        with patch.object(ModelProviderRegistry, "get_provider_for_model", return_value=create_mock_provider()):
            await CLinkTool().execute({"prompt": SECOND_PROMPT, "continuation_id": thread_id})

        assert [(call["cli_name"], call["role"].name, call["files"]) for call in calls] == [
            ("codex", "planner", [reference])
        ]

    @pytest.mark.asyncio
    async def test_stored_turns_are_one_user_turn_then_the_answer(self, monkeypatch):
        thread_id = clink_thread()

        await run_clink(monkeypatch, clink_arguments(thread_id), through_server=False)

        new_turns = get_thread(thread_id).turns[2:]
        assert [(turn.role, turn.tool_name) for turn in new_turns] == [("user", None), ("assistant", "clink")]
        # The user's turn holds the user's input, not the history
        assert new_turns[0].content == SECOND_PROMPT
        assert new_turns[1].content == "CLI_ANSWER_MARK"


class TestDirectContinuationReport:
    @pytest.mark.asyncio
    async def test_history_file_is_embedded_and_reported(self, monkeypatch, workspace):
        history_file = write_file(workspace, "first.py", "HISTORY_FILE_MARK = 1\n")
        thread_id = clink_thread(history_file=history_file)

        output, prompt = await run_clink(monkeypatch, clink_arguments(thread_id), through_server=False)

        assert prompt.count("HISTORY_FILE_MARK") == 1
        assert prompt.index("HISTORY_FILE_MARK") < prompt.index(NEW_INPUT)
        assert output["metadata"]["embedded_files"] == [history_file]
        assert output["metadata"]["omitted_files"] == []
        assert output["metadata"]["dropped_turns"] == 0

    @pytest.mark.asyncio
    async def test_report_matches_the_server_report(self, monkeypatch, workspace):
        """A turn too large for the history budget is dropped and counted, as on the server path."""
        history_file = write_file(workspace, "first.py", "HISTORY_FILE_MARK = 1\n")
        long_turns = (("user", "LONG_TURN_MARK " + "z" * 40_000), ("assistant", "short answer"))
        report_keys = ("embedded_files", "omitted_files", "dropped_turns")

        server_output, _ = await run_clink(
            monkeypatch,
            clink_arguments(clink_thread(history_file, long_turns)),
            through_server=True,
            provider=create_mock_provider(context_window=SMALL_CONTEXT_WINDOW),
        )
        direct_output, direct_prompt = await run_clink(
            monkeypatch,
            clink_arguments(clink_thread(history_file, long_turns)),
            through_server=False,
            provider=create_mock_provider(context_window=SMALL_CONTEXT_WINDOW),
        )

        assert "LONG_TURN_MARK" not in direct_prompt
        assert direct_output["metadata"]["dropped_turns"] == 1
        assert direct_output["metadata"]["embedded_files"] == [history_file]
        for key in report_keys:
            assert direct_output["metadata"][key] == server_output["metadata"][key]
