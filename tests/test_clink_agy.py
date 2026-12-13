"""
clink runs the Antigravity CLI (`agy`) (issue #51).

clink runs `agy --output-format json ... -p <prompt>`: the prompt is an argument, not stdin. agy prints one JSON
envelope with `conversation_id`, `status`, `response`, `error`, `num_turns` and `usage`. Any status other than
SUCCESS is an error.

agy keeps its own conversations. A follow-up with the same continuation_id, CLI, role and folder resumes the
conversation with `--conversation <id>` and sends only the new prompt. If agy no longer has the conversation, clink
starts a new one with PAL's history. A failure after the turn started stays an error, so a task never runs twice.
All runs use a fake agy on PATH.
"""

import json

import pytest

from clink.agents import CLIAgentError, create_agent
from clink.agents.agy import print_timeout_seconds
from clink.constants import MAX_PROMPT_ARGUMENT_BYTES
from clink.parsers.agy import AgyJSONParser
from clink.parsers.base import ParserError
from clink.registry import ClinkRegistry
from server import handle_call_tool
from tests.fake_clink_cli import FAKE_REPLY, install_fake_cli
from tools.clink import CLinkTool
from tools.shared.exceptions import ToolExecutionError
from utils.conversation_memory import get_thread

FIRST_PROMPT = "FIRST_PROMPT_MARK: map the modules"
SECOND_PROMPT = "SECOND_PROMPT_MARK: now fix the bug you found"
CONVERSATION_ID = "055a398f-db14-4c5f-abbb-1bf03f812001"
NEW_CONVERSATION_ID = "055a398f-db14-4c5f-abbb-1bf03f812002"
ALLOWED_MODEL = "gemini-4-hydrogen-medium"
PATHS = ["server", "direct"]


@pytest.fixture
def fake_cli(tmp_path, monkeypatch):
    fake = install_fake_cli(tmp_path, monkeypatch)
    monkeypatch.setenv("FAKE_AGY_NEW_CONVERSATION", CONVERSATION_ID)
    return fake


async def call(path: str, arguments: dict):
    if path == "server":
        return await handle_call_tool("clink", arguments)
    return await CLinkTool().execute(arguments)


def payload_of(result) -> dict:
    return json.loads(result[0].text)


def error_content(error: pytest.ExceptionInfo) -> str:
    return json.loads(error.value.payload)["content"]


def option_values(argv: list[str], flag: str) -> list[str]:
    return [argv[index + 1] for index, item in enumerate(argv) if item == flag]


def prompt_of(run: dict) -> str:
    """The prompt of a run: the value of `-p`, the last two arguments."""
    assert run["argv"][-2] == "-p"
    return run["argv"][-1]


def with_client(tool: CLinkTool, monkeypatch, **update) -> None:
    client = tool._registry.get_client("agy").model_copy(update=update)
    original_get_client = tool._registry.get_client
    monkeypatch.setattr(
        tool._registry, "get_client", lambda name: client if name.lower() == "agy" else original_get_client(name)
    )


async def first_agy_call(path: str = "server") -> str:
    """Start a thread with one agy answer; returns the continuation_id."""
    result = await call(path, {"prompt": FIRST_PROMPT, "cli_name": "agy"})
    return payload_of(result)["continuation_offer"]["continuation_id"]


# --- Parser ---------------------------------------------------------------------------------------------------


def envelope(**fields) -> str:
    return json.dumps({"conversation_id": CONVERSATION_ID, "duration_seconds": 1.5, "num_turns": 1, **fields})


def test_the_parser_reads_a_success_envelope():
    usage = {"input_tokens": 10, "output_tokens": 5, "total_tokens": 15}

    parsed = AgyJSONParser().parse(envelope(status="SUCCESS", response=" the answer ", usage=usage), "")

    assert parsed.content == "the answer"
    assert parsed.metadata["session_id"] == CONVERSATION_ID
    assert parsed.metadata["conversation_id"] == CONVERSATION_ID
    assert parsed.metadata["agy_status"] == "SUCCESS"
    assert parsed.metadata["num_turns"] == 1
    assert parsed.metadata["agy_duration_seconds"] == 1.5
    assert parsed.metadata["usage"] == usage
    assert "duration_seconds" not in parsed.metadata


@pytest.mark.parametrize("status", ["ERROR", "CANCELED", "INTERRUPTED", "INVALID", "WAITING", "RUNNING"])
def test_the_parser_treats_any_other_status_as_an_error(status):
    with pytest.raises(ParserError) as error:
        AgyJSONParser().parse(envelope(status=status, error="quota exhausted"), "")

    assert str(error.value) == f"agy ended with status {status}: quota exhausted"


def test_the_parser_rejects_stdout_that_is_not_json():
    with pytest.raises(ParserError, match="did not print a JSON envelope"):
        AgyJSONParser().parse("Error: authentication required", "")


def test_the_parser_finds_the_envelope_after_another_line():
    stdout = "A new version of agy is available\n" + envelope(status="SUCCESS", response="hi")

    assert AgyJSONParser().parse(stdout, "").content == "hi"


def test_a_success_without_a_response_says_so():
    parsed = AgyJSONParser().parse(envelope(status="SUCCESS", response=""), "")

    assert "no text response" in parsed.content
    assert parsed.metadata["empty_response"] is True


# --- Command ----------------------------------------------------------------------------------------------------


def test_the_registry_loads_agy_with_its_allow_lists():
    client = ClinkRegistry().get_client("agy")

    assert client.parser == "agy_json"
    assert client.internal_args == ["--output-format", "json"]
    assert ALLOWED_MODEL in client.allowed_models
    assert client.allowed_efforts == ["low", "medium", "high", "xhigh", "max"]
    assert set(client.list_roles()) == {"default", "planner", "codereviewer"}


@pytest.mark.asyncio
@pytest.mark.parametrize("path", PATHS)
async def test_the_first_call_passes_the_prompt_as_an_argument_and_stores_the_conversation(fake_cli, path):
    result = await call(path, {"prompt": FIRST_PROMPT, "cli_name": "agy"})

    run = fake_cli.last_run()
    assert run["program"] == "agy"
    assert run["stdin"] == ""
    assert FIRST_PROMPT in prompt_of(run)
    assert option_values(run["argv"], "--output-format") == ["json"]
    assert "--conversation" not in run["argv"]
    assert "--continue" not in run["argv"] and "-c" not in run["argv"]
    assert "--dangerously-skip-permissions" not in run["argv"]
    payload = payload_of(result)
    assert payload["content"] == FAKE_REPLY
    metadata = payload["metadata"]
    assert metadata["cli_session_id"] == CONVERSATION_ID
    assert metadata["cli_session_resumed"] is False
    answer = get_thread(payload["continuation_offer"]["continuation_id"]).turns[-1]
    assert answer.model_metadata["clink"]["session_id"] == CONVERSATION_ID


@pytest.mark.asyncio
async def test_the_metadata_shows_the_prompt_length_not_the_prompt(fake_cli):
    result = await call("server", {"prompt": FIRST_PROMPT, "cli_name": "agy"})

    command = payload_of(result)["metadata"]["command"]
    assert command[-2] == "-p"
    assert command[-1] == f"<prompt: {len(prompt_of(fake_cli.last_run()))} characters>"
    assert not any(FIRST_PROMPT in item for item in command)


@pytest.mark.asyncio
async def test_a_prompt_too_large_for_an_argument_is_rejected_before_agy_runs(fake_cli):
    """PAL's history can make the prompt larger than the MCP prompt limit, so the agent checks its size too."""
    client = ClinkRegistry().get_client("agy")

    with pytest.raises(CLIAgentError) as error:
        await create_agent(client).run(
            role=client.get_role("default"), prompt="x" * (MAX_PROMPT_ARGUMENT_BYTES + 1), files=[], images=[]
        )

    assert f"at most {MAX_PROMPT_ARGUMENT_BYTES} bytes" in str(error.value)
    assert fake_cli.runs() == []


@pytest.mark.asyncio
async def test_the_print_timeout_comes_from_the_client_timeout(fake_cli):
    await call("server", {"prompt": FIRST_PROMPT, "cli_name": "agy"})

    assert option_values(fake_cli.last_run()["argv"], "--print-timeout") == ["1770s"]


@pytest.mark.parametrize("timeout, expected", [(1800, 1770), (100, 90), (5, 5), (1, 1)])
def test_agy_stops_before_pal_kills_it(timeout, expected):
    assert print_timeout_seconds(timeout) == expected


@pytest.mark.asyncio
async def test_a_prompt_flag_in_the_config_is_dropped(fake_cli, monkeypatch):
    """The issue proposed `-p` in the default arguments: agy would then read `--output-format` as the prompt."""
    tool = CLinkTool()
    with_client(tool, monkeypatch, config_args=["-p", "--print"])

    await tool.execute({"prompt": FIRST_PROMPT, "cli_name": "agy"})

    run = fake_cli.last_run()
    assert run["argv"].count("-p") == 1
    assert "--print" not in run["argv"]
    assert FIRST_PROMPT in prompt_of(run)


@pytest.mark.asyncio
async def test_a_configured_print_timeout_is_kept(fake_cli, monkeypatch):
    tool = CLinkTool()
    with_client(tool, monkeypatch, config_args=["--print-timeout", "15m"])

    await tool.execute({"prompt": FIRST_PROMPT, "cli_name": "agy"})

    assert option_values(fake_cli.last_run()["argv"], "--print-timeout") == ["15m"]


# --- Model and effort -------------------------------------------------------------------------------------------


@pytest.mark.asyncio
async def test_the_model_and_the_effort_pass_through(fake_cli):
    await call("server", {"prompt": FIRST_PROMPT, "cli_name": "agy", "cli_model": ALLOWED_MODEL, "cli_effort": "high"})

    argv = fake_cli.last_run()["argv"]
    assert option_values(argv, "--model") == [ALLOWED_MODEL]
    assert option_values(argv, "--effort") == ["high"]


@pytest.mark.asyncio
async def test_the_call_settings_replace_the_configured_ones(fake_cli, monkeypatch):
    tool = CLinkTool()
    with_client(tool, monkeypatch, config_args=["--model", "other-model", "--effort=low"])

    await tool.execute({"prompt": FIRST_PROMPT, "cli_name": "agy", "cli_model": ALLOWED_MODEL, "cli_effort": "max"})

    argv = fake_cli.last_run()["argv"]
    assert option_values(argv, "--model") == [ALLOWED_MODEL]
    assert option_values(argv, "--effort") == ["max"]
    assert "--effort=low" not in argv


@pytest.mark.asyncio
@pytest.mark.parametrize(
    "arguments, message",
    [
        ({"cli_model": "gpt-4o"}, "cli_model 'gpt-4o' is not allowed for CLI 'agy'. Allowed: "),
        ({"cli_effort": "turbo"}, "cli_effort 'turbo' is not allowed for CLI 'agy'. Allowed: low, medium"),
    ],
)
async def test_a_value_not_in_the_allow_list_is_rejected_before_agy_runs(fake_cli, arguments, message):
    with pytest.raises(ToolExecutionError) as error:
        await call("server", {"prompt": FIRST_PROMPT, "cli_name": "agy", **arguments})

    assert message in error_content(error)
    assert fake_cli.runs() == []


@pytest.mark.asyncio
async def test_a_model_that_agy_does_not_know_gives_a_clear_error(fake_cli, monkeypatch):
    monkeypatch.setenv("FAKE_AGY_UNKNOWN_MODELS", ALLOWED_MODEL)

    with pytest.raises(ToolExecutionError) as error:
        await call("server", {"prompt": FIRST_PROMPT, "cli_name": "agy", "cli_model": ALLOWED_MODEL})

    content = error_content(error)
    assert "exited with status 1 (a general error" in content
    assert f"status ERROR: unknown model: {ALLOWED_MODEL}" in content
    assert len(fake_cli.runs()) == 1


# --- Exit status ------------------------------------------------------------------------------------------------


@pytest.mark.asyncio
@pytest.mark.parametrize(
    "exit_status, meaning", [("1", "a general error"), ("2", "a stream validation error"), ("3", "an error")]
)
async def test_an_error_names_the_exit_status_and_the_envelope_error(fake_cli, monkeypatch, exit_status, meaning):
    monkeypatch.setenv("FAKE_AGY_FAIL_EXIT_STATUS", exit_status)

    with pytest.raises(ToolExecutionError) as error:
        await call("server", {"prompt": FIRST_PROMPT, "cli_name": "agy"})

    payload = json.loads(error.value.payload)
    assert f"exited with status {exit_status} ({meaning}" in payload["content"]
    assert "status ERROR: the turn failed" in payload["content"]
    assert payload["metadata"]["return_code"] == int(exit_status)


def test_a_success_envelope_with_a_non_zero_exit_status_is_an_answer():
    agent = create_agent(ClinkRegistry().get_client("agy"))
    stdout = envelope(status="SUCCESS", response="recovered")

    recovered = agent._recover_from_error(
        returncode=1,
        stdout=stdout,
        stderr="",
        sanitized_command=["agy"],
        duration_seconds=1.0,
        output_file_content=None,
    )

    assert recovered.parsed.content == "recovered"


# --- Conversations ----------------------------------------------------------------------------------------------


@pytest.mark.asyncio
@pytest.mark.parametrize("path", PATHS)
async def test_a_follow_up_resumes_the_conversation_with_only_the_new_prompt(fake_cli, path):
    thread_id = await first_agy_call(path)

    result = await call(path, {"prompt": SECOND_PROMPT, "cli_name": "agy", "continuation_id": thread_id})

    run = fake_cli.last_run()
    assert option_values(run["argv"], "--conversation") == [CONVERSATION_ID]
    assert prompt_of(run) == SECOND_PROMPT
    assert run["stdin"] == ""
    metadata = payload_of(result)["metadata"]
    assert metadata["cli_session_resumed"] is True
    assert metadata["cli_session_id"] == CONVERSATION_ID
    turns = get_thread(thread_id).turns
    assert [turn.role for turn in turns] == ["user", "assistant", "user", "assistant"]
    assert turns[2].content == SECOND_PROMPT


@pytest.mark.asyncio
@pytest.mark.parametrize("path", PATHS)
async def test_a_missing_conversation_falls_back_to_a_new_one_with_history(fake_cli, monkeypatch, path):
    thread_id = await first_agy_call(path)
    monkeypatch.setenv("FAKE_AGY_MISSING_CONVERSATIONS", CONVERSATION_ID)
    monkeypatch.setenv("FAKE_AGY_NEW_CONVERSATION", NEW_CONVERSATION_ID)

    result = await call(path, {"prompt": SECOND_PROMPT, "cli_name": "agy", "continuation_id": thread_id})

    resumed, fallback = fake_cli.runs()[-2:]
    assert option_values(resumed["argv"], "--conversation") == [CONVERSATION_ID]
    assert "--conversation" not in fallback["argv"]
    fallback_prompt = prompt_of(fallback)
    assert FIRST_PROMPT in fallback_prompt
    assert FAKE_REPLY in fallback_prompt
    assert SECOND_PROMPT in fallback_prompt
    metadata = payload_of(result)["metadata"]
    assert metadata["cli_session_fallback"] is True
    assert f"conversation {CONVERSATION_ID} not found" in metadata["cli_session_fallback_reason"]
    assert metadata["cli_session_resumed"] is False
    assert metadata["cli_session_id"] == NEW_CONVERSATION_ID
    assert get_thread(thread_id).turns[-1].model_metadata["clink"]["session_fallback"] is True


def test_a_turn_started_only_with_a_turn_a_response_or_tokens():
    """A failed resume with no envelope (only an error on stderr) or an envelope with no turn ran no turn."""
    agent = create_agent(ClinkRegistry().get_client("agy"))

    assert agent._session_started("") is False
    assert agent._session_started(envelope(status="ERROR", num_turns=0, error="not found")) is False
    assert agent._session_started(envelope(status="ERROR", num_turns=2, error="the turn failed")) is True
    assert agent._session_started(envelope(status="ERROR", num_turns=0, usage={"total_tokens": 9})) is True


@pytest.mark.asyncio
async def test_a_failure_after_the_turn_started_is_an_error_not_a_second_run(fake_cli, monkeypatch):
    thread_id = await first_agy_call()
    monkeypatch.setenv("FAKE_AGY_FAIL_EXIT_STATUS", "1")

    with pytest.raises(ToolExecutionError) as error:
        await call("server", {"prompt": SECOND_PROMPT, "cli_name": "agy", "continuation_id": thread_id})

    assert "the turn failed" in error_content(error)
    assert len(fake_cli.runs()) == 2
    assert "--conversation" in fake_cli.last_run()["argv"]
    assert len(get_thread(thread_id).turns) == 2


@pytest.mark.asyncio
async def test_a_resume_that_times_out_is_an_error_not_a_second_run(fake_cli, monkeypatch):
    tool = CLinkTool()
    with_client(tool, monkeypatch, timeout_seconds=1)
    result = await tool.execute({"prompt": FIRST_PROMPT, "cli_name": "agy"})
    thread_id = payload_of(result)["continuation_offer"]["continuation_id"]
    monkeypatch.setenv("FAKE_AGY_SLEEP_SECONDS", "30")

    with pytest.raises(ToolExecutionError) as error:
        await tool.execute({"prompt": SECOND_PROMPT, "cli_name": "agy", "continuation_id": thread_id})

    assert "timed out" in error_content(error)
    assert len(fake_cli.runs()) == 2
    assert "--conversation" in fake_cli.last_run()["argv"]


@pytest.mark.asyncio
async def test_a_follow_up_in_another_folder_starts_a_new_conversation(fake_cli, tmp_path):
    first, second = tmp_path / "first", tmp_path / "second"
    first.mkdir()
    second.mkdir()
    result = await call(
        "server", {"prompt": FIRST_PROMPT, "cli_name": "agy", "working_directory_absolute_path": str(first)}
    )
    thread_id = payload_of(result)["continuation_offer"]["continuation_id"]

    await call(
        "server",
        {
            "prompt": SECOND_PROMPT,
            "cli_name": "agy",
            "continuation_id": thread_id,
            "working_directory_absolute_path": str(second),
        },
    )

    run = fake_cli.last_run()
    assert "--conversation" not in run["argv"]
    assert FIRST_PROMPT in prompt_of(run)


@pytest.mark.asyncio
async def test_another_cli_does_not_resume_the_agy_conversation(fake_cli):
    thread_id = await first_agy_call()

    await call("server", {"prompt": SECOND_PROMPT, "cli_name": "codex", "continuation_id": thread_id})

    run = fake_cli.last_run()
    assert run["program"] == "codex"
    assert "resume" not in run["argv"]
