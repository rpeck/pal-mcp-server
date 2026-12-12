"""
A clink follow-up resumes the Codex session (issue #52).

Codex keeps its own sessions: `codex exec resume <id> -` continues one, with Codex's own tool results and working
state. clink stores the session id of each Codex answer in the assistant turn (`model_metadata["clink"]`). A
follow-up with the same continuation_id, the same CLI and the same role resumes that session and sends only the
user's new input: no PAL history, role prompt or guidance.

If Codex no longer has the session (the resume exits non-zero before it starts the session), clink runs a new
session with PAL's history, as before, and says so in `cli_session_fallback`. The thread stores one user turn and
one answer per call in every case (#49).
"""

import json

import pytest

from clink.agents.codex import CodexAgent
from clink.parsers.codex import CodexJSONLParser
from clink.registry import ClinkRegistry
from server import handle_call_tool
from tests.fake_clink_cli import FAKE_REPLY, install_fake_cli
from tools.clink import CLinkTool
from tools.shared.exceptions import ToolExecutionError
from utils.conversation_memory import add_turn, create_thread, get_thread

FIRST_PROMPT = "FIRST_PROMPT_MARK: map the modules"
SECOND_PROMPT = "SECOND_PROMPT_MARK: now fix the bug you found"
SESSION_ID = "019a0000-0000-7000-8000-000000000001"
NEW_SESSION_ID = "019a0000-0000-7000-8000-000000000002"
PATHS = ["server", "direct"]


@pytest.fixture
def fake_cli(tmp_path, monkeypatch):
    fake = install_fake_cli(tmp_path, monkeypatch)
    monkeypatch.setenv("FAKE_CODEX_NEW_SESSION", SESSION_ID)
    return fake


async def call(path: str, arguments: dict):
    if path == "server":
        return await handle_call_tool("clink", arguments)
    return await CLinkTool().execute(arguments)


def payload_of(result) -> dict:
    return json.loads(result[0].text)


async def first_codex_call(path: str = "server", role: str = "default") -> str:
    """Start a thread with one Codex answer; returns the continuation_id."""
    result = await call(path, {"prompt": FIRST_PROMPT, "cli_name": "codex", "role": role})
    return payload_of(result)["continuation_offer"]["continuation_id"]


def resume_tail(argv: list[str]) -> list[str]:
    return argv[argv.index("resume") :] if "resume" in argv else []


@pytest.mark.asyncio
@pytest.mark.parametrize("path", PATHS)
async def test_the_first_call_starts_a_session_and_stores_its_id(fake_cli, path):
    result = await call(path, {"prompt": FIRST_PROMPT, "cli_name": "codex"})

    assert "resume" not in fake_cli.last_run()["argv"]
    payload = payload_of(result)
    assert payload["metadata"]["cli_session_id"] == SESSION_ID
    assert payload["metadata"]["cli_session_resumed"] is False
    answer = get_thread(payload["continuation_offer"]["continuation_id"]).turns[-1]
    assert answer.role == "assistant"
    assert answer.model_metadata["clink"] == {
        "cli_name": "codex",
        "role": "default",
        "working_dir": None,
        "session_id": SESSION_ID,
        "session_resumed": False,
        "session_fallback": False,
    }


@pytest.mark.asyncio
@pytest.mark.parametrize("path", PATHS)
async def test_a_follow_up_resumes_the_session_with_only_the_new_prompt(fake_cli, path):
    thread_id = await first_codex_call(path)

    result = await call(path, {"prompt": SECOND_PROMPT, "cli_name": "codex", "continuation_id": thread_id})

    run = fake_cli.last_run()
    assert resume_tail(run["argv"]) == ["resume", SESSION_ID, "-"]
    assert run["argv"].index("--json") < run["argv"].index("resume")
    assert run["stdin"] == SECOND_PROMPT
    metadata = payload_of(result)["metadata"]
    assert metadata["cli_session_resumed"] is True
    assert metadata["cli_session_id"] == SESSION_ID
    assert metadata["dropped_turns"] == 0
    assert metadata["embedded_files"] == []


@pytest.mark.asyncio
@pytest.mark.parametrize("path", PATHS)
async def test_the_thread_stores_one_user_turn_then_the_answer(fake_cli, path):
    thread_id = await first_codex_call(path)

    await call(path, {"prompt": SECOND_PROMPT, "cli_name": "codex", "continuation_id": thread_id})

    turns = get_thread(thread_id).turns
    assert [turn.role for turn in turns] == ["user", "assistant", "user", "assistant"]
    assert turns[2].content == SECOND_PROMPT
    assert turns[3].content == FAKE_REPLY
    assert turns[3].model_metadata["clink"]["session_id"] == SESSION_ID
    assert turns[3].model_metadata["clink"]["session_resumed"] is True


@pytest.mark.asyncio
@pytest.mark.parametrize("path", PATHS)
async def test_a_resume_with_prompt_file_sends_its_text_once_and_the_file_references(fake_cli, tmp_path, path):
    thread_id = await first_codex_call(path)
    prompt_file = tmp_path / "prompt.txt"
    prompt_file.write_text("PROMPT_FILE_MARK: the long question")
    reference = tmp_path / "notes.md"
    reference.write_text("notes")

    await call(
        path,
        {
            "prompt": "",
            "cli_name": "codex",
            "continuation_id": thread_id,
            "absolute_file_paths": [str(prompt_file), str(reference)],
        },
    )

    run = fake_cli.last_run()
    assert resume_tail(run["argv"]) == ["resume", SESSION_ID, "-"]
    assert run["stdin"].startswith("PROMPT_FILE_MARK: the long question\n\n=== FILE REFERENCES ===\n")
    assert run["stdin"].count("PROMPT_FILE_MARK") == 1
    assert str(reference) in run["stdin"]
    assert str(prompt_file) not in run["stdin"]
    assert get_thread(thread_id).turns[2].content == "PROMPT_FILE_MARK: the long question"


@pytest.mark.asyncio
@pytest.mark.parametrize("path", PATHS)
async def test_a_missing_session_falls_back_to_a_new_session_with_history(fake_cli, monkeypatch, path):
    thread_id = await first_codex_call(path)
    monkeypatch.setenv("FAKE_CODEX_MISSING_SESSIONS", SESSION_ID)
    monkeypatch.setenv("FAKE_CODEX_NEW_SESSION", NEW_SESSION_ID)

    result = await call(path, {"prompt": SECOND_PROMPT, "cli_name": "codex", "continuation_id": thread_id})

    resumed, fallback = fake_cli.runs()[-2:]
    assert resume_tail(resumed["argv"]) == ["resume", SESSION_ID, "-"]
    assert "resume" not in fallback["argv"]
    assert FIRST_PROMPT in fallback["stdin"]
    assert FAKE_REPLY in fallback["stdin"]
    assert SECOND_PROMPT in fallback["stdin"]
    metadata = payload_of(result)["metadata"]
    assert metadata["cli_session_fallback"] is True
    assert "no rollout found" in metadata["cli_session_fallback_reason"]
    assert metadata["cli_session_resumed"] is False
    assert metadata["cli_session_id"] == NEW_SESSION_ID
    turns = get_thread(thread_id).turns
    assert [turn.role for turn in turns] == ["user", "assistant", "user", "assistant"]
    assert turns[3].model_metadata["clink"]["session_id"] == NEW_SESSION_ID
    assert turns[3].model_metadata["clink"]["session_fallback"] is True


@pytest.mark.asyncio
async def test_a_failure_after_the_session_started_is_an_error_not_a_fallback(fake_cli, monkeypatch):
    thread_id = await first_codex_call()
    monkeypatch.setenv("FAKE_CODEX_FAIL_AFTER_START", "1")

    with pytest.raises(ToolExecutionError) as error:
        await call("server", {"prompt": SECOND_PROMPT, "cli_name": "codex", "continuation_id": thread_id})

    assert "execution failed" in json.loads(error.value.payload)["content"]
    assert len(fake_cli.runs()) == 2
    assert "resume" in fake_cli.last_run()["argv"]
    assert len(get_thread(thread_id).turns) == 2


@pytest.mark.asyncio
async def test_a_failure_after_a_session_started_under_another_id_is_an_error_not_a_second_run(fake_cli, monkeypatch):
    """Codex may answer in another session than the one PAL resumed; once it started one, it may have edited files."""
    thread_id = await first_codex_call()
    monkeypatch.setenv("FAKE_CODEX_RESUMED_AS", NEW_SESSION_ID)
    monkeypatch.setenv("FAKE_CODEX_FAIL_AFTER_START", "1")

    with pytest.raises(ToolExecutionError) as error:
        await call("server", {"prompt": SECOND_PROMPT, "cli_name": "codex", "continuation_id": thread_id})

    assert "execution failed" in json.loads(error.value.payload)["content"]
    assert len(fake_cli.runs()) == 2
    assert "resume" in fake_cli.last_run()["argv"]


@pytest.mark.asyncio
async def test_a_follow_up_in_another_folder_starts_a_new_session(fake_cli, tmp_path):
    """The Codex session worked in the first folder, so a follow-up in another folder starts a new session."""
    first, second = tmp_path / "first", tmp_path / "second"
    first.mkdir()
    second.mkdir()
    result = await call(
        "server",
        {"prompt": FIRST_PROMPT, "cli_name": "codex", "working_directory_absolute_path": str(first)},
    )
    thread_id = payload_of(result)["continuation_offer"]["continuation_id"]

    result = await call(
        "server",
        {
            "prompt": SECOND_PROMPT,
            "cli_name": "codex",
            "continuation_id": thread_id,
            "working_directory_absolute_path": str(second),
        },
    )

    run = fake_cli.last_run()
    assert "resume" not in run["argv"]
    assert FIRST_PROMPT in run["stdin"]
    metadata = payload_of(result)["metadata"]
    assert metadata["cli_session_resumed"] is False
    assert "cli_session_fallback" not in metadata


@pytest.mark.asyncio
async def test_an_answer_from_another_session_is_not_reported_as_resumed(fake_cli, monkeypatch):
    thread_id = await first_codex_call()
    monkeypatch.setenv("FAKE_CODEX_RESUMED_AS", NEW_SESSION_ID)

    result = await call("server", {"prompt": SECOND_PROMPT, "cli_name": "codex", "continuation_id": thread_id})

    metadata = payload_of(result)["metadata"]
    assert metadata["cli_session_resumed"] is False
    assert metadata["cli_session_id"] == NEW_SESSION_ID
    assert "cli_session_fallback" not in metadata
    assert get_thread(thread_id).turns[-1].model_metadata["clink"]["session_id"] == NEW_SESSION_ID


@pytest.mark.asyncio
async def test_the_same_folder_with_a_trailing_slash_resumes_the_session(fake_cli, tmp_path):
    """The folder is normalized, so another spelling of the same folder does not start a new session."""
    project = tmp_path / "project"
    project.mkdir()
    result = await call(
        "server",
        {"prompt": FIRST_PROMPT, "cli_name": "codex", "working_directory_absolute_path": str(project)},
    )
    thread_id = payload_of(result)["continuation_offer"]["continuation_id"]

    result = await call(
        "server",
        {
            "prompt": SECOND_PROMPT,
            "cli_name": "codex",
            "continuation_id": thread_id,
            "working_directory_absolute_path": f"{project}/",
        },
    )

    run = fake_cli.last_run()
    assert resume_tail(run["argv"]) == ["resume", SESSION_ID, "-"]
    assert run["cwd"] == str(project.resolve())
    assert payload_of(result)["metadata"]["working_dir"] == str(project)


@pytest.mark.asyncio
async def test_a_resume_that_times_out_is_an_error_not_a_second_run(fake_cli, monkeypatch):
    """A timed-out session may have edited files, so clink does not start a new session for the task."""
    tool = CLinkTool()
    client = tool._registry.get_client("codex").model_copy(update={"timeout_seconds": 1})
    monkeypatch.setattr(tool._registry, "get_client", lambda name: client)
    result = await tool.execute({"prompt": FIRST_PROMPT, "cli_name": "codex"})
    thread_id = payload_of(result)["continuation_offer"]["continuation_id"]
    monkeypatch.setenv("FAKE_CODEX_SLEEP_SECONDS", "30")

    with pytest.raises(ToolExecutionError) as error:
        await tool.execute({"prompt": SECOND_PROMPT, "cli_name": "codex", "continuation_id": thread_id})

    assert "timed out" in json.loads(error.value.payload)["content"]
    assert len(fake_cli.runs()) == 2
    assert "resume" in fake_cli.last_run()["argv"]
    assert len(get_thread(thread_id).turns) == 2


@pytest.mark.asyncio
async def test_a_thread_whose_last_answer_is_from_another_tool_starts_a_new_session(fake_cli):
    thread_id = create_thread("chat", {"prompt": "first"})
    add_turn(thread_id, "user", "first", tool_name="chat")
    add_turn(thread_id, "assistant", "chat answer", tool_name="chat", model_name="gemini-2.5-flash")

    await call("server", {"prompt": SECOND_PROMPT, "cli_name": "codex", "continuation_id": thread_id})

    assert "resume" not in fake_cli.last_run()["argv"]
    assert "chat answer" in fake_cli.last_run()["stdin"]


@pytest.mark.asyncio
async def test_a_chat_turn_after_the_codex_answer_starts_a_new_session(fake_cli):
    """Codex's session does not hold the chat exchange, so clink sends PAL's history to a new session."""
    thread_id = await first_codex_call()
    add_turn(thread_id, "user", "a chat question", tool_name="chat")
    add_turn(thread_id, "assistant", "a chat answer", tool_name="chat", model_name="gemini-2.5-flash")

    await call("server", {"prompt": SECOND_PROMPT, "cli_name": "codex", "continuation_id": thread_id})

    assert "resume" not in fake_cli.last_run()["argv"]


@pytest.mark.asyncio
async def test_another_role_starts_a_new_session(fake_cli):
    thread_id = await first_codex_call(role="planner")

    await call(
        "server", {"prompt": SECOND_PROMPT, "cli_name": "codex", "role": "default", "continuation_id": thread_id}
    )

    assert "resume" not in fake_cli.last_run()["argv"]


@pytest.mark.asyncio
async def test_another_cli_does_not_resume_the_codex_session(fake_cli):
    thread_id = await first_codex_call()

    await call("server", {"prompt": SECOND_PROMPT, "cli_name": "gemini", "continuation_id": thread_id})

    run = fake_cli.last_run()
    assert run["program"] == "gemini"
    assert "resume" not in run["argv"]


@pytest.mark.asyncio
async def test_the_agent_puts_resume_after_the_exec_options(fake_cli):
    client = ClinkRegistry().get_client("codex")

    result = await CodexAgent(client).run(
        role=client.get_role("default"),
        prompt="go on",
        files=[],
        images=[],
        model="gpt-5.6-terra",
        effort="high",
        session_id=SESSION_ID,
    )

    argv = fake_cli.last_run()["argv"]
    assert argv[0] == "exec"
    assert argv[-3:] == ["resume", SESSION_ID, "-"]
    assert argv.index("-m") < argv.index("resume")
    assert fake_cli.last_run()["stdin"] == "go on"
    assert result.parsed.metadata["session_id"] == SESSION_ID


def test_the_parser_reads_the_session_id():
    stdout = "\n".join(
        [
            json.dumps({"type": "thread.started", "thread_id": SESSION_ID}),
            json.dumps({"type": "item.completed", "item": {"type": "agent_message", "text": "hi"}}),
        ]
    )

    assert CodexJSONLParser().parse(stdout, "").metadata["session_id"] == SESSION_ID
